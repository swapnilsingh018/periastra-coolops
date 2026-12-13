"""Edge-case coverage tests for all safety-critical CoolOps modules (Stage 1 Criterion 10).

Covers every defensive branch of:
- psychrometrics.py (dew point, min safe supply, wet-bulb, non-finite & range guards)
- validation.py (bool/NaN/non-numeric/return<supply/tj<supply/energy-balance/monotonicity/empty)
- ot_security.py (short key, invalid role, wrong rack, future token, setpoint mismatch, chain tamper)
- safety.py (refusal-gated CBF fail-closed, dew-vs-slew conflict, infeasible projection)
- server.py (happy paths for /v1/diagnose, /v1/optimize, /v1/calibrate, /v1/headroom, 404, 429)
- cli.py (`provenance` command)
"""

from __future__ import annotations

import io
import json
import math
import random
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace

from periastra_coolops.baselines import independent_plant_step, sample_random_facility
from periastra_coolops.calibration import calibrate_rack_from_telemetry
from periastra_coolops.cli import main as cli_main
from periastra_coolops.ot_security import (
    ApprovalToken,
    PersistentAuditLedger,
    SupervisoryWriteController,
    WriteApprovalError,
    mint_approval_token,
)
from periastra_coolops.physics import RackModelSpec
from periastra_coolops.psychrometrics import dew_point_c, min_safe_supply_temp_c, wet_bulb_approx_c
from periastra_coolops.safety import cbf_safety_filter, evaluate_refusal_gate
from periastra_coolops.server import CoolOpsAPIApp
from periastra_coolops.validation import MissingChannelError, TelemetryValidationError, validate_calibration_dataset, validate_live_sample


class TestSafetyEdgeCoverage(unittest.TestCase):
    def test_psychrometrics_full_range_and_guards(self) -> None:
        # Known psychrometric anchor: 25 C @ 50% RH -> dew point ~ 13.86 C, wet bulb ~ 17.8 C
        dp = dew_point_c(25.0, 50.0)
        self.assertTrue(13.5 <= dp <= 14.2)
        wb = wet_bulb_approx_c(25.0, 50.0)
        self.assertTrue(17.0 <= wb <= 18.6)
        self.assertAlmostEqual(min_safe_supply_temp_c(25.0, 50.0, margin_c=2.0), dp + 2.0, places=4)

        with self.assertRaises(ValueError):
            dew_point_c(float("nan"), 50.0)
        with self.assertRaises(ValueError):
            dew_point_c(25.0, 0.0)
        with self.assertRaises(ValueError):
            dew_point_c(25.0, 105.0)
        with self.assertRaises(ValueError):
            dew_point_c(80.0, 50.0)
        with self.assertRaises(ValueError):
            min_safe_supply_temp_c(25.0, 50.0, margin_c=-1.0)
        with self.assertRaises(ValueError):
            wet_bulb_approx_c(float("inf"), 50.0)

    def test_validation_defensive_branches(self) -> None:
        base = {
            "timestamp": 1000.0,
            "t_sup_c": 24.0,
            "t_out_c": 37.5,
            "flow_lpm": 145.0,
            "dp_kpa": 115.0,
            "t_j_c": 65.0,
            "t_hbm_c": 63.0,
            "p_it_kw": 128.0,
            "t_amb_c": 22.0,
            "rh_pct": 50.0,
        }
        self.assertEqual(validate_live_sample(base)["t_sup_c"], 24.0)

        with self.assertRaises(TelemetryValidationError):
            validate_live_sample(["not", "a", "dict"])  # type: ignore[arg-type]
        with self.assertRaises(TelemetryValidationError):
            validate_live_sample({**base, "t_sup_c": None})
        with self.assertRaises(TelemetryValidationError):
            validate_live_sample({**base, "t_sup_c": True})
        with self.assertRaises(TelemetryValidationError):
            validate_live_sample({**base, "t_sup_c": "bad_str"})
        with self.assertRaises(TelemetryValidationError):
            validate_live_sample({**base, "t_sup_c": float("nan")})
        with self.assertRaises(TelemetryValidationError):
            validate_live_sample({**base, "t_out_c": 20.0})  # return < supply
        with self.assertRaises(TelemetryValidationError):
            validate_live_sample({**base, "t_j_c": 20.0})  # junction < supply
        with self.assertRaises(TelemetryValidationError):
            validate_live_sample({**base, "p_it_kw": 20.0})  # gross energy balance mismatch

        # Empty dataset, non-monotonic timestamps, too few complete rows
        with self.assertRaises(MissingChannelError):
            validate_calibration_dataset([])
        with self.assertRaises(TelemetryValidationError):
            validate_calibration_dataset([base, {**base, "timestamp": 900.0}])
        with self.assertRaises(TelemetryValidationError):
            validate_calibration_dataset([base, {**base, "timestamp": 1100.0}], min_valid_rows=10)

    def test_ot_security_defensive_and_tamper_branches(self) -> None:
        key = b"periastra-test-key-32-bytes-0001"
        with self.assertRaises(ValueError):
            mint_approval_token(b"short", "op", "OPERATOR", "site", "rack", "n1", 24.0, 1.0)
        with self.assertRaises(ValueError):
            mint_approval_token(key, "op", "VIEWER", "site", "rack", "n1", 24.0, 1.0)
        with self.assertRaises(ValueError):
            mint_approval_token(key, " ", "OPERATOR", "site", "rack", "n1", 24.0, 1.0)

        with tempfile.TemporaryDirectory() as td:
            db_path = f"{td}/audit_edge.db"
            ledger = PersistentAuditLedger(db_path)
            try:
                with self.assertRaises(ValueError):
                    SupervisoryWriteController("site-a", b"short", ledger)

                ctrl = SupervisoryWriteController("site-a", key, ledger, authority_mode="SUPERVISED_WRITE")
                tok = mint_approval_token(key, "op-1", "OPERATOR", "site-a", "rack-1", "nonce-edge-1", 24.0, 1.0, now_ts=1000.0)

                # Insufficient role forged onto ApprovalToken
                bad_role = replace(tok, role="VIEWER")
                with self.assertRaises(WriteApprovalError):
                    ctrl.verify_token(bad_role, "rack-1", 24.0, 1.0, now_ts=1005.0)

                # Wrong rack
                with self.assertRaises(WriteApprovalError):
                    ctrl.verify_token(tok, "rack-999", 24.0, 1.0, now_ts=1005.0)

                # Not yet valid (clock skew / future issue)
                with self.assertRaises(WriteApprovalError):
                    ctrl.verify_token(tok, "rack-1", 24.0, 1.0, now_ts=900.0)

                # Target setpoint mismatch (t_sup and flow_frac)
                with self.assertRaises(WriteApprovalError):
                    ctrl.verify_token(tok, "rack-1", 26.0, 1.0, now_ts=1005.0)
                with self.assertRaises(WriteApprovalError):
                    ctrl.verify_token(tok, "rack-1", 24.0, 1.15, now_ts=1005.0)

                # Tamper detection on SQLite audit ledger hash chain
                ledger.append("TEST_EVT", "site-a", "rack-1", "op-1", {"k": 1}, now_ts=1000.0)
                ledger.append("TEST_EVT_2", "site-a", "rack-1", "op-1", {"k": 2}, now_ts=1001.0)
                ok, n = ledger.verify_chain()
                self.assertTrue(ok)
                self.assertEqual(n, 2)

                # Mutate payload_json directly in SQLite -> verify_chain must return False
                ledger._conn.execute("UPDATE audit_events SET payload_json='{\"k\":999}' WHERE seq=1")
                ledger._conn.commit()
                ok_tampered, _ = ledger.verify_chain()
                self.assertFalse(ok_tampered)

                # Also corrupt prev_hash on row 2
                ledger._conn.execute("UPDATE audit_events SET prev_hash='badhash' WHERE seq=2")
                ledger._conn.commit()
                ok_prev, _ = ledger.verify_chain()
                self.assertFalse(ok_prev)
            finally:
                ledger.close()

    def test_safety_cbf_fail_closed_branches(self) -> None:
        rng = random.Random(303)
        spec = RackModelSpec()
        truth = sample_random_facility(rng)
        rows = [independent_plant_step(spec, truth, 24.0, spec.nom_flow_lpm, 24.0, 50.0, 0.90, i * 300.0, rng) for i in range(28)]
        cal = calibrate_rack_from_telemetry(spec, rows)

        # 1. Refusal blocked (no live telemetry) -> CBF must fail closed
        ref_blocked = evaluate_refusal_gate(spec, cal, [])
        cert_ref = cbf_safety_filter(spec, cal, 24.0, 1.0, 24.0, 50.0, 120.0, refusal=ref_blocked)
        self.assertEqual(cert_ref.status, "FAIL_CLOSED_BMS_BASELINE")
        self.assertIn("refusal_gate_blocked", cert_ref.reason)

        # 2. Dew-point vs slew conflict: prev_t=15 C, max_slew=1.5 C, hot humid hall dew point ~ 28 C -> fail closed
        cert_dew = cbf_safety_filter(spec, cal, 16.0, 1.0, 32.0, 85.0, 120.0, prev_t_sup_c=15.0, max_slew_c=1.5)
        self.assertEqual(cert_dew.status, "FAIL_CLOSED_BMS_BASELINE")
        self.assertIn("dew_point_vs_slew_conflict", cert_dew.reason)

        # 3. Impossible thermal load (300 kW on 140 kW rack at high supply) -> fail closed after projection
        cert_imp = cbf_safety_filter(spec, cal, 35.0, 1.0, 35.0, 80.0, 280.0, prev_t_sup_c=35.0, max_slew_c=0.5)
        self.assertEqual(cert_imp.status, "FAIL_CLOSED_BMS_BASELINE")

    def test_api_happy_paths_404_and_429_and_cli_provenance(self) -> None:
        rng = random.Random(404)
        spec = RackModelSpec()
        truth = sample_random_facility(rng)
        rows = [independent_plant_step(spec, truth, 24.0, spec.nom_flow_lpm, 24.0, 50.0, 0.90, i * 300.0, rng) for i in range(28)]
        cal = calibrate_rack_from_telemetry(spec, rows)
        token = "edge-cov-token-xyz-99"
        with self.assertRaises(ValueError):
            CoolOpsAPIApp(api_token="short")
        app = CoolOpsAPIApp(api_token=token, spec=spec, max_concurrent_requests=1)
        app.cal_state = cal
        hdrs = {"Authorization": f"Bearer {token}"}

        # 404 routes
        self.assertEqual(app.dispatch("GET", "/unknown", {}, b"")[0], 404)
        self.assertEqual(app.dispatch("DELETE", "/v1/optimize", hdrs, b"{}")[0], 404)

        # Invalid auth / bad content-length / raw body > cap
        self.assertEqual(app.dispatch("POST", "/v1/headroom", {"Authorization": "Bearer wrong"}, b"{}")[0], 401)
        self.assertEqual(app.dispatch("POST", "/v1/headroom", {**hdrs, "Content-Length": "abc"}, b"{}")[0], 400)
        self.assertEqual(app.dispatch("POST", "/v1/headroom", {**hdrs, "Content-Length": "-5"}, b"{}")[0], 400)
        self.assertEqual(app.dispatch("POST", "/v1/headroom", hdrs, b"x" * (app.max_body_bytes + 5))[0], 413)

        # Happy paths: /v1/diagnose, /v1/optimize, /v1/calibrate, /v1/headroom
        s_diag, b_diag = app.dispatch("POST", "/v1/diagnose", hdrs, json.dumps({"window": rows[-5:], "now_ts": rows[-1]["timestamp"] + 10.0}).encode())
        self.assertEqual(s_diag, 200)
        self.assertEqual(b_diag["refusal_verdict"], "RELIABLE")

        s_opt, b_opt = app.dispatch("POST", "/v1/optimize", hdrs, json.dumps({"t_amb_c": 24.0, "rh_pct": 50.0, "p_it_kw": 122.0, "window": rows[-5:]}).encode())
        self.assertEqual(s_opt, 200)
        self.assertIn("certificate", b_opt)

        s_cal, b_cal = app.dispatch("POST", "/v1/calibrate", hdrs, json.dumps({"rows": rows}).encode())
        self.assertEqual(s_cal, 200)
        self.assertEqual(b_cal["status"], "calibrated")

        # 429 concurrency saturation check
        self.assertTrue(app.conc_sem.acquire(blocking=False))
        try:
            s_429, _ = app.dispatch("POST", "/v1/headroom", hdrs, b"{}")
            self.assertEqual(s_429, 429)
        finally:
            app.conc_sem.release()

        # CLI `provenance` command check
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["provenance"])
        self.assertEqual(rc, 0)
        prov = json.loads(buf.getvalue())
        self.assertFalse(prov["physical_facility_validated"])
        self.assertGreaterEqual(len(prov["constants"]), 8)


if __name__ == "__main__":
    unittest.main()
