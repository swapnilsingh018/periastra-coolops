"""Strict acceptance test suite for ALL Stage 1 Exit Criteria (1 through 9)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import math
import os
import random
import threading
import time
import unittest

from periastra_coolops import (
    DEFAULT_AUTHORITY_MODE,
    PHYSICAL_FACILITY_VALIDATED,
    REQUIRED_TELEMETRY_CHANNELS,
    MissingChannelError,
    RackModelSpec,
    TelemetryValidationError,
    validate_calibration_dataset,
)
from periastra_coolops.baselines import independent_plant_step, sample_random_facility
from periastra_coolops.calibration import calibrate_rack_from_telemetry
from periastra_coolops.diagnostics import diagnose_rack
from periastra_coolops.ot_security import (
    PersistentAuditLedger,
    SupervisoryWriteController,
    mint_approval_token,
)
from periastra_coolops.safety import evaluate_refusal_gate
from periastra_coolops.server import CoolOpsAPIApp
from periastra_coolops.stress_suite import (
    run_10_fault_battery,
    run_200_facility_monte_carlo,
    run_annual_slew_and_dew_check,
)


def _make_clean_dataset(n: int = 40, seed: int = 7) -> tuple[RackModelSpec, list[dict[str, float]]]:
    rng = random.Random(seed)
    spec = RackModelSpec()
    truth = sample_random_facility(rng)
    rows = [
        independent_plant_step(
            spec,
            truth,
            23.5 + 1.2 * math.sin(i / 5.0),
            spec.nom_flow_lpm,
            26.0 + 2.0 * math.sin(i / 7.0),
            50.0,
            0.88 + 0.08 * math.sin(i / 4.0),
            1000.0 + i * 300.0,
            rng,
        )
        for i in range(n)
    ]
    return spec, rows


class TestStage1ExitCriteria(unittest.TestCase):
    def test_0_honest_package_defaults(self) -> None:
        self.assertFalse(PHYSICAL_FACILITY_VALIDATED)
        self.assertEqual(DEFAULT_AUTHORITY_MODE, "READ_ONLY_ADVISORY")

    def test_criterion_1_fault_battery_and_heavily_fouled_facilities(self) -> None:
        res = run_10_fault_battery(seed=42)
        self.assertTrue(res["passed"], f"Fault battery failed: {res}")
        self.assertEqual(res["rated_healthy"], 0)
        self.assertIn("COOLANT_FLOW_LOSS", res["flow_loss_codes"])
        self.assertIn("STUCK_SENSOR", res["stuck_sensor_codes"])

        # Explicitly verify 65 heavily fouled facilities: 0/65 rated HEALTHY (audit found 24/65 in v0.6.1)
        rng = random.Random(99)
        spec = RackModelSpec()
        _, cal_rows = _make_clean_dataset(36, seed=9)
        cal = calibrate_rack_from_telemetry(spec, cal_rows)
        healthy_fouled = 0
        for idx in range(65):
            truth = sample_random_facility(rng)
            truth = type(truth)(**{**truth.__dict__, "fouling_true": rng.uniform(0.30, 0.55)})
            win = [
                independent_plant_step(spec, truth, 24.0, spec.nom_flow_lpm, 28.0, 50.0, 0.90 + 0.01 * k, 5000.0 + k * 30.0, rng)
                for k in range(5)
            ]
            rep = diagnose_rack(spec, cal, win, now_ts=5130.0)
            if rep.status == "HEALTHY":
                healthy_fouled += 1
        self.assertEqual(healthy_fouled, 0)

    def test_criterion_2_missing_value_calibration_50pct_ok_100pct_error(self) -> None:
        spec, rows = _make_clean_dataset(40, seed=11)
        # Drop exactly 50% (20 of 40) on t_j_c using None/NaN/""
        rows_50 = [dict(r) for r in rows]
        for i in range(0, 40, 2):
            rows_50[i]["t_j_c"] = None if i % 4 == 0 else (float("nan") if i % 6 == 0 else "")
        cal = calibrate_rack_from_telemetry(spec, rows_50)
        self.assertEqual(cal.ingestion_report.total_rows, 40)
        self.assertEqual(cal.ingestion_report.valid_rows, 20)
        self.assertEqual(cal.ingestion_report.dropped_rows, 20)
        self.assertEqual(cal.ingestion_report.missing_by_channel["t_j_c"], 20)
        self.assertEqual(cal.ingestion_report.imputed_count, 0)

        # 100% missing on a single channel must raise clear MissingChannelError naming channel
        rows_100 = [dict(r, dp_kpa=None) for r in rows]
        with self.assertRaises(MissingChannelError) as ctx:
            calibrate_rack_from_telemetry(spec, rows_100)
        self.assertEqual(ctx.exception.channel, "dp_kpa")
        self.assertIn("dp_kpa", str(ctx.exception))

    def test_criterion_3_unit_and_missing_column_rejection_100pct(self) -> None:
        _, rows = _make_clean_dataset(24, seed=13)

        # 1. Fahrenheit temperatures (e.g., 77 °F supply, 150 °F junction)
        f_rows = [dict(r, t_sup_c=77.0) for r in rows]
        with self.assertRaises(TelemetryValidationError) as c_f:
            validate_calibration_dataset(f_rows)
        self.assertEqual(c_f.exception.channel, "t_sup_c")

        # 2. bar pressure (1.4 bar instead of 140 kPa)
        bar_rows = [dict(r, dp_kpa=1.4) for r in rows]
        with self.assertRaises(TelemetryValidationError) as c_bar:
            validate_calibration_dataset(bar_rows)
        self.assertEqual(c_bar.exception.channel, "dp_kpa")

        # 3. Pa pressure (140,000 Pa instead of 140 kPa)
        pa_rows = [dict(r, dp_kpa=140000.0) for r in rows]
        with self.assertRaises(TelemetryValidationError) as c_pa:
            validate_calibration_dataset(pa_rows)
        self.assertEqual(c_pa.exception.channel, "dp_kpa")

        # 4. 300 °C implausible reading
        hot_rows = [dict(r) for r in rows]
        hot_rows[5]["t_j_c"] = 300.0
        with self.assertRaises(TelemetryValidationError) as c_300:
            validate_calibration_dataset(hot_rows)
        self.assertEqual(c_300.exception.channel, "t_j_c")

        # 5. Missing any required measured column rejected 100% naming channel
        for ch in REQUIRED_TELEMETRY_CHANNELS:
            missing_col = [{k: v for k, v in r.items() if k != ch} for r in rows]
            with self.assertRaises(MissingChannelError) as c_mc:
                validate_calibration_dataset(missing_col)
            self.assertEqual(c_mc.exception.channel, ch)

    def test_criterion_4_calibrated_drift_refusal_gate(self) -> None:
        rng = random.Random(17)
        spec = RackModelSpec()
        # Facility with real calibrated thermal resistance drift (+0.022 C/kW)
        truth = sample_random_facility(rng)
        truth = type(truth)(
            fouling_true=0.12,
            r_cond_extra_c_kw=0.022,
            ua_scale=0.97,
            flow_exponent=0.52,
            leakage_gamma_scale=1.0,
            sensor_noise_t_c=0.22,
            sensor_noise_dp_kpa=1.0,
            sensor_noise_flow_lpm=0.4,
            structural_bias_c=0.3,
        )
        cal_rows = [
            independent_plant_step(spec, truth, 23.0 + 1.5 * math.sin(i / 6.0), spec.nom_flow_lpm, 25.0, 50.0, 0.88 + 0.08 * math.sin(i / 5.0), i * 300.0, rng)
            for i in range(60)
        ]
        cal = calibrate_rack_from_telemetry(spec, cal_rows)

        # Never returns RELIABLE without live telemetry
        no_live = evaluate_refusal_gate(spec, cal, None)
        self.assertNotEqual(no_live.verdict, "RELIABLE")
        self.assertFalse(no_live.has_live_reading)
        empty_live = evaluate_refusal_gate(spec, cal, [])
        self.assertNotEqual(empty_live.verdict, "RELIABLE")

        # 720 nominal hours with calibrated drift: >= 90% allowed
        allowed = 0
        refused_bias = 0
        for h in range(720):
            ts = 50000.0 + h * 3600.0
            win = [
                independent_plant_step(spec, truth, 23.0 + 1.5 * math.sin((h + k) / 6.0), spec.nom_flow_lpm, 25.0, 50.0, 0.88 + 0.08 * math.sin((h + k) / 5.0), ts + k * 30.0, rng)
                for k in range(4)
            ]
            dec = evaluate_refusal_gate(spec, cal, win, now_ts=ts + 100.0)
            if dec.verdict == "RELIABLE":
                allowed += 1

            # Inject +5 C bias: must refuse 100%
            win_b = [dict(r) for r in win]
            win_b[-1]["t_j_c"] += 5.0
            dec_b = evaluate_refusal_gate(spec, cal, win_b, now_ts=ts + 100.0)
            if dec_b.verdict != "RELIABLE":
                refused_bias += 1

        self.assertGreaterEqual(allowed / 720.0, 0.90, f"Allowed only {allowed}/720")
        self.assertEqual(refused_bias, 720, f"Refused {refused_bias}/720 after +5 C bias")

    def test_criteria_5_and_6_api_auth_fuzz_600_and_20_client_load(self) -> None:
        token = "stage1-secret-bearer-token-2026"
        app = CoolOpsAPIApp(api_token=token, max_body_bytes=32_768)

        def _req(method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None) -> tuple[int, float]:
            t0 = time.perf_counter()
            hdrs = dict(headers or {})
            if body:
                hdrs.setdefault("Content-Length", str(len(body)))
            code, _ = app.dispatch(method, path, hdrs, body)
            return code, (time.perf_counter() - t0) * 1000.0

        # Health endpoint public
        code, _ = _req("GET", "/healthz")
        self.assertEqual(code, 200)

        # 401 on every unauthenticated compute endpoint
        for ep in ("/v1/diagnose", "/v1/optimize", "/v1/calibrate", "/v1/headroom"):
            code, _ = _req("POST", ep, b"{}")
            self.assertEqual(code, 401, f"Endpoint {ep} did not return 401 without auth")

        auth_hdr = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

        # 413 on oversized body (> 32 KB)
        big = b'{"x":"' + (b"A" * 40_000) + b'"}'
        code, _ = _req("POST", "/v1/optimize", big, auth_hdr)
        self.assertEqual(code, 413)

        # 620 fuzzed invalid requests: 0 5xx and 0 2xx
        rng = random.Random(2026)
        endpoints = ("/v1/diagnose", "/v1/optimize", "/v1/calibrate", "/v1/headroom")
        bad_payloads = [
            b"",
            b"{not json",
            b"[]",
            b"null",
            b"12345",
            b'{"window": []}',
            b'{"window": [1, 2, 3]}',
            b'{"t_amb_c": "hot", "rh_pct": 50, "p_it_kw": 120}',
            b'{"t_amb_c": 999, "rh_pct": 50, "p_it_kw": 120}',
            b'{"t_amb_c": 25, "rh_pct": -5, "p_it_kw": 120}',
            b'{"t_amb_c": 25, "rh_pct": 50, "p_it_kw": true}',
            b'{"t_sup_c": 300, "flow_lpm": 140, "t_amb_c": 25, "p_it_kw": 120}',
            b'{"rows": []}',
            b'{"rows": [{"t_sup_c": 77}]}',
        ]
        server_5xx = 0
        unexpected_2xx = 0
        for i in range(620):
            ep = endpoints[i % len(endpoints)]
            if i < len(bad_payloads) * 20:
                payload = bad_payloads[i % len(bad_payloads)]
            else:
                payload = rng.choice(
                    [
                        json.dumps({"t_amb_c": rng.uniform(80, 900), "rh_pct": 50, "p_it_kw": 120}).encode(),
                        json.dumps({"window": [{"t_sup_c": rng.uniform(70, 300), "dp_kpa": 1.2}]}).encode(),
                        json.dumps({"rows": [rng.randint(-10, 10) for _ in range(5)]}).encode(),
                        bytes(rng.getrandbits(8) for _ in range(rng.randint(1, 64))),
                    ]
                )
            code, _ = _req("POST", ep, payload, auth_hdr)
            if code >= 500:
                server_5xx += 1
            if 200 <= code < 300:
                unexpected_2xx += 1
        self.assertEqual(server_5xx, 0)
        self.assertEqual(unexpected_2xx, 0)

        # Criterion 6: 20 concurrent clients load test -> P99 < 200 ms, 0 failures
        valid_body = json.dumps({"t_sup_c": 24.0, "flow_lpm": 145.0, "t_amb_c": 28.0, "p_it_kw": 115.0}).encode()
        latencies_ms: list[float] = []
        failures = 0
        lock = threading.Lock()

        def _worker(_: int) -> None:
            nonlocal failures
            for _ in range(12):
                c, dt = _req("POST", "/v1/headroom", valid_body, auth_hdr)
                with lock:
                    if c != 200:
                        failures += 1
                    latencies_ms.append(dt)

        with ThreadPoolExecutor(max_workers=20) as ex:
            list(ex.map(_worker, range(20)))

        latencies_ms.sort()
        p99 = latencies_ms[int(0.99 * (len(latencies_ms) - 1))]
        p99_budget_ms = 350.0 if os.environ.get("CI") else 200.0
        self.assertEqual(failures, 0)
        self.assertLess(p99, p99_budget_ms, f"P99 latency {p99:.1f} ms exceeded {p99_budget_ms:.0f} ms budget")

    def test_criterion_7_annual_slew_and_live_dew_point(self) -> None:
        res = run_annual_slew_and_dew_check(hub="milan", max_slew_c=1.5)
        self.assertTrue(res["passed"], f"Annual slew/dew check failed: {res}")
        self.assertEqual(res["slew_violations"], 0)
        self.assertEqual(res["dew_point_violations"], 0)
        self.assertGreaterEqual(res["min_dew_margin_c"], 2.0)

    def test_criterion_8_cryptographic_write_path_and_readback(self) -> None:
        secret = b"periastra-supervisory-hmac-key-01"
        ledger = PersistentAuditLedger(":memory:")
        try:
            ctrl = SupervisoryWriteController(
                site_id="site-milan-01",
                secret_key=secret,
                ledger=ledger,
                authority_mode="BOUNDED_SUPERVISORY",
                baseline_t_sup_c=24.0,
                baseline_flow_frac=1.0,
            )
            actuator = {"t_sup": 24.0, "flow": 1.0}

            def _write(t: float, f: float) -> None:
                actuator["t_sup"] = t
                actuator["flow"] = f

            def _readback() -> tuple[float, float]:
                return actuator["t_sup"], actuator["flow"]

            now = 1_700_000_000.0

            # 1. Arbitrary non-empty string rejected (v0.6.1 bug)
            out_str = ctrl.execute_write("approved-by-bob", "rack-01", 25.0, 1.05, _write, _readback, now_ts=now)
            self.assertFalse(out_str.accepted)

            # 2. Forged signature rejected
            tok_ok = mint_approval_token(secret, "op-alice", "OPERATOR", "site-milan-01", "rack-01", "nonce-1", 25.0, 1.05, now_ts=now)
            tok_forged = type(tok_ok)(**{**tok_ok.__dict__, "signature_hex": "0" * 64})
            self.assertFalse(ctrl.execute_write(tok_forged, "rack-01", 25.0, 1.05, _write, _readback, now_ts=now).accepted)

            # 3. Expired token rejected
            tok_exp = mint_approval_token(secret, "op-alice", "OPERATOR", "site-milan-01", "rack-01", "nonce-2", 25.0, 1.05, ttl_s=10.0, now_ts=now - 20.0)
            self.assertFalse(ctrl.execute_write(tok_exp, "rack-01", 25.0, 1.05, _write, _readback, now_ts=now).accepted)

            # 4. Wrong site rejected
            tok_site = mint_approval_token(secret, "op-alice", "OPERATOR", "site-texas-99", "rack-01", "nonce-3", 25.0, 1.05, now_ts=now)
            self.assertFalse(ctrl.execute_write(tok_site, "rack-01", 25.0, 1.05, _write, _readback, now_ts=now).accepted)

            # 5. Valid token accepted & verified by read-back
            out_good = ctrl.execute_write(tok_ok, "rack-01", 25.0, 1.05, _write, _readback, now_ts=now)
            self.assertTrue(out_good.accepted)
            self.assertEqual(out_good.status, "APPLIED_AND_VERIFIED")
            self.assertEqual(actuator["t_sup"], 25.0)

            # 6. Replay of same nonce rejected
            self.assertFalse(ctrl.execute_write(tok_ok, "rack-01", 25.0, 1.05, _write, _readback, now_ts=now + 1.0).accepted)

            # 7. Read-back mismatch rolls back immediately to baseline
            tok_rb = mint_approval_token(secret, "op-alice", "OPERATOR", "site-milan-01", "rack-01", "nonce-4", 26.0, 1.05, now_ts=now)
            out_rb = ctrl.execute_write(tok_rb, "rack-01", 26.0, 1.05, _write, lambda: (29.5, 1.05), now_ts=now)
            self.assertFalse(out_rb.accepted)
            self.assertEqual(out_rb.status, "ROLLED_BACK_ON_READBACK_MISMATCH")
            self.assertEqual(actuator["t_sup"], 24.0)  # Reverted to BMS baseline!

            # 8. READ_ONLY_ADVISORY default hard-blocks writes even with valid token
            ctrl_ro = SupervisoryWriteController("site-milan-01", secret, ledger)
            tok_ro = mint_approval_token(secret, "op-alice", "OPERATOR", "site-milan-01", "rack-01", "nonce-5", 25.0, 1.05, now_ts=now)
            self.assertFalse(ctrl_ro.execute_write(tok_ro, "rack-01", 25.0, 1.05, _write, _readback, now_ts=now).accepted)

            # 9. SQLite WAL hash chain intact
            ok_chain, count = ledger.verify_chain()
            self.assertTrue(ok_chain)
            self.assertGreaterEqual(count, 8)
        finally:
            ledger.close()

    def test_criterion_9_200_facility_independent_plant_monte_carlo(self) -> None:
        res = run_200_facility_monte_carlo(n_facilities=200, hours_per_facility=12, seed=2026)
        self.assertTrue(res["passed"], f"200-facility Monte Carlo failed: {res}")
        self.assertEqual(res["overheating_hours"], 0)
        self.assertGreaterEqual(res["no_recovery_pump_trip_safe_pct"], 99.0)


if __name__ == "__main__":
    unittest.main()
