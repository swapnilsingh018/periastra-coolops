"""Tests for Periastra CoolOps v1.0.0: Sub-Second Burst, Multi-Rack Pod MPC & Live Collectors."""

from __future__ import annotations

import contextlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
import socket
import struct
import tempfile
import threading
import time
import unittest

from periastra_coolops import (
    DEFAULT_AUTHORITY_MODE,
    PHYSICAL_FACILITY_VALIDATED,
    BurstSegment,
    ManifoldSpec,
    ModbusTCPClient,
    PodHorizonStep,
    RackModelSpec,
    RedfishHTTPClient,
    SILModbusTCPServer,
    __version__,
    optimize_pod_mpc,
    preset_burst_profile,
    render_prometheus_metrics,
    simulate_ai_burst,
)
from periastra_coolops.cli import main as cli_main
from periastra_coolops.ot_security import PersistentAuditLedger
from periastra_coolops.physics import solve_rack_steady_state
from periastra_coolops.protocols import ModbusProtocolError, ReadOnlyProtocolViolation
from periastra_coolops.safety import evaluate_refusal_gate
from periastra_coolops.server import CoolOpsAPIApp, _default_calibrated_state as _default_cal
from periastra_coolops.shadow_runtime import ShadowModeDaemon


class TestV10BurstMpcAndCollectors(unittest.TestCase):
    def test_version_and_honesty_invariants(self) -> None:
        self.assertEqual(__version__, "1.1.0")
        self.assertIs(PHYSICAL_FACILITY_VALIDATED, False)
        self.assertEqual(DEFAULT_AUTHORITY_MODE, "READ_ONLY_ADVISORY")

    def test_subsecond_ai_burst_conservation_and_safe_power_cap(self) -> None:
        spec = RackModelSpec()
        for preset in ("allreduce_spike", "checkpoint_wave", "sustained_overclock"):
            segs = preset_burst_profile(preset)
            res = simulate_ai_burst(spec, segs, t_sup_c=24.0, flow_frac=1.0, fouling=0.05, dt_s=0.25)
            self.assertLess(res.first_law_rel_err, 1e-6, msg=f"{preset} violated First Law: {res.first_law_rel_err}")
            self.assertGreater(res.energy_generated_kj, 0.0)
            self.assertTrue(len(res.trace) >= 5)

        # Induce guaranteed thermal limit breach during burst from healthy idle, verify power cap rescues it
        hot_res = simulate_ai_burst(
            spec,
            (BurstSegment(80.0, 1.35, "heavy_allreduce"),),
            t_sup_c=31.0,
            flow_frac=0.78,
            fouling=0.14,
            dt_s=0.25,
            initial_load_frac=0.55,
        )
        self.assertFalse(hot_res.survived_ucb95)
        self.assertIsNotNone(hot_res.time_to_throttle_s)
        self.assertGreater(hot_res.time_to_throttle_s or 0.0, 0.0)
        self.assertIsNotNone(hot_res.recommended_power_cap_kw)
        assert hot_res.recommended_power_cap_kw is not None
        nom_kw = spec.p_dyn_nom_kw + spec.p_leak_base_kw + spec.p_ref_base_kw
        safe_lf = (hot_res.recommended_power_cap_kw / nom_kw) * 0.98
        recheck = simulate_ai_burst(
            spec,
            (BurstSegment(80.0, safe_lf, "capped"),),
            t_sup_c=31.0,
            flow_frac=0.78,
            fouling=0.14,
            dt_s=0.25,
            initial_load_frac=0.55,
            compute_safe_cap=False,
        )
        self.assertTrue(recheck.survived_ucb95)

        # Time-step refinement check (dt=0.5 vs dt=0.1)
        segs = preset_burst_profile("allreduce_spike")
        r_coarse = simulate_ai_burst(spec, segs, t_sup_c=24.0, dt_s=0.5, compute_safe_cap=False)
        r_fine = simulate_ai_burst(spec, segs, t_sup_c=24.0, dt_s=0.1, compute_safe_cap=False)
        self.assertLess(abs(r_coarse.peak_t_j_c - r_fine.peak_t_j_c), 0.15)

    def test_pod_mpc_multirack_horizon_slew_dew_n1_and_cap_fallback(self) -> None:
        spec = RackModelSpec()
        cal = _default_cal(spec)
        horizon = [
            PodHorizonStep(0, 1.0, 22.0, 50.0, 0.85, tou_usd_kwh=0.10, burst_peak_frac=1.08),
            PodHorizonStep(1, 1.0, 25.0, 48.0, 1.00, tou_usd_kwh=0.16, burst_peak_frac=1.15),
            PodHorizonStep(2, 1.0, 29.0, 45.0, 1.05, tou_usd_kwh=0.24, burst_peak_frac=1.15),
            PodHorizonStep(3, 1.0, 24.0, 50.0, 0.90, tou_usd_kwh=0.12, burst_peak_frac=None),
        ]
        for topo in ("z_type", "u_type"):
            mf = ManifoldSpec(
                n_racks=8,
                topology=topo,  # type: ignore[arg-type]
                branch_fouling_factors=(0.04, 0.05, 0.05, 0.06, 0.05, 0.04, 0.08, 0.12),
            )
            plan = optimize_pod_mpc(spec, mf, cal, horizon, prev_t_sup_c=24.0, max_slew_c=1.5)
            self.assertIs(plan.physical_facility_validated, False)
            self.assertEqual(plan.authority_mode, "READ_ONLY_ADVISORY")
            self.assertTrue(plan.all_steps_safe)
            self.assertFalse(plan.fail_closed_triggered)
            self.assertLessEqual(plan.max_slew_c_observed, 1.5 + 1e-6)
            self.assertGreaterEqual(plan.min_n1_margin_c, 3.0)
            self.assertEqual(len(plan.scheduler_headrooms), 8)
            self.assertEqual(len(plan.plan_sha256), 64)
            for d in plan.decisions:
                self.assertGreaterEqual(d.t_sup_c, d.dew_point_c + 2.0 - 0.02)

        # Extreme heatwave + heavy fouling forces graceful power cap rather than thermal breach
        mf_hot = ManifoldSpec(n_racks=6, topology="z_type", branch_fouling_factors=(0.05, 0.05, 0.1, 0.15, 0.2, 0.30))
        hot_hor = [PodHorizonStep(0, 1.0, 40.0, 35.0, 1.20, tou_usd_kwh=0.18)]
        hot_plan = optimize_pod_mpc(spec, mf_hot, cal, hot_hor, prev_t_sup_c=28.0)
        self.assertTrue(hot_plan.all_steps_safe)
        self.assertEqual(hot_plan.decisions[0].status, "POWER_CAPPED_SAFE")
        self.assertLess(hot_plan.decisions[0].power_cap_frac, 1.0)

        # Non-RELIABLE refusal gate triggers FAIL_CLOSED_BMS_HANDOFF immediately
        ref_bad = evaluate_refusal_gate(spec, cal, window=None)
        ref_plan = optimize_pod_mpc(spec, ManifoldSpec(n_racks=4), cal, horizon[:2], refusal=ref_bad)
        self.assertTrue(ref_plan.fail_closed_triggered)
        self.assertFalse(ref_plan.all_steps_safe)
        self.assertEqual(ref_plan.decisions[0].status, "FAIL_CLOSED_BMS_HANDOFF")

    def test_live_modbus_tcp_and_redfish_collectors(self) -> None:
        spec = RackModelSpec()
        cal = _default_cal(spec)
        srv = SILModbusTCPServer(("127.0.0.1", 0), spec=spec)
        port = srv.start_background()
        with tempfile.TemporaryDirectory() as tmp:
            ledger = PersistentAuditLedger(os.path.join(tmp, "modbus_live.sqlite"))
            daemon = ShadowModeDaemon("SITE_LIVE_MODBUS", spec, cal, ledger)
            try:
                client = ModbusTCPClient("127.0.0.1", port=port, unit_id=1, timeout_s=2.0)
                srv.set_operating_point(t_sup_c=25.0, flow_frac=1.0, load_frac=1.0)
                sample = client.poll_sample(timestamp=time.time())
                rec = daemon.process_sample(sample)
                self.assertTrue(rec.valid)
                self.assertEqual(daemon.writes_issued, 0)
                self.assertEqual(daemon.authority_mode, "READ_ONLY_ADVISORY")

                # Client refuses all Modbus write function codes
                for write_fc in (5, 6, 15, 16):
                    with self.assertRaises(ReadOnlyProtocolViolation):
                        client.read_registers(start_address=0, quantity=2, function_code=write_fc)

                # Even a raw forged TCP FC06 write packet is rejected by SILModbusTCPServer with Exception 0x01
                forged_fc06 = struct.pack(">HHHBBHH", 99, 0, 6, 1, 6, 0, 123)
                with socket.create_connection(("127.0.0.1", port), timeout=2.0) as s:
                    s.sendall(forged_fc06)
                    resp = s.recv(16)
                self.assertEqual(resp[7], 0x86)
                self.assertEqual(resp[8], 0x01)
            finally:
                srv.stop_background()
                ledger.close()

        # Live Redfish HTTP loopback test
        ss = solve_rack_steady_state(spec, t_sup_c=24.0, flow_frac=1.0, fouling=0.05, t_amb_c=26.0)
        rf_payload = {
            "LiquidCooling": {
                "TemperatureUnit": "C",
                "PressureUnit": "kPa",
                "SupplyTemperatureCelsius": ss.t_sup_c,
                "ReturnTemperatureCelsius": ss.t_out_c,
                "FlowRateLitersPerMinute": spec.nom_flow_lpm,
                "DifferentialPressurekPa": ss.dp_kpa,
            },
            "Thermal": {"MaxGpuJunctionCelsius": ss.t_j_c, "MaxHbmCelsius": ss.t_hbm_c},
            "Power": {"TotalRackPowerkW": ss.q_total_kw},
            "Environment": {"AmbientTemperatureCelsius": 26.0, "RelativeHumidityPercent": 48.0},
        }

        class _RFHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                body = json.dumps(rf_payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        rf_srv = HTTPServer(("127.0.0.1", 0), _RFHandler)
        rf_thr = threading.Thread(target=rf_srv.serve_forever, daemon=True)
        rf_thr.start()
        try:
            rf_client = RedfishHTTPClient(f"http://127.0.0.1:{rf_srv.server_address[1]}", token="secret_token_123")
            rf_sample = rf_client.poll_sample("/redfish/v1/Chassis/Rack1/Thermal", timestamp=time.time())
            self.assertAlmostEqual(rf_sample["t_sup_c"], ss.t_sup_c, places=3)
            self.assertAlmostEqual(rf_sample["p_it_kw"], ss.q_total_kw, places=3)
            with self.assertRaises(ValueError):
                RedfishHTTPClient("file:///etc/passwd")
        finally:
            rf_srv.shutdown()
            rf_srv.server_close()

    def test_server_v10_endpoints_prometheus_and_cli(self) -> None:
        token = "coolops_v10_super_secret_token"
        app = CoolOpsAPIApp(api_token=token)
        hdrs = {"Authorization": f"Bearer {token}"}

        code_hz, body_hz = app.dispatch("GET", "/healthz", {})
        self.assertEqual(code_hz, 200)
        self.assertEqual(body_hz["version"], "1.1.0")
        self.assertIs(body_hz["physical_facility_validated"], False)

        # /metrics requires Bearer auth (401 without)
        self.assertEqual(app.dispatch("GET", "/metrics", {})[0], 401)
        code_m, body_m = app.dispatch("GET", "/metrics", hdrs)
        self.assertEqual(code_m, 200)
        self.assertIn('coolops_info{version="1.1.0"', body_m["metrics_text"])

        # /v1/pod/optimize validation + happy path
        self.assertEqual(app.dispatch("POST", "/v1/pod/optimize", {}, b"{}")[0], 401)
        self.assertEqual(app.dispatch("POST", "/v1/pod/optimize", hdrs, json.dumps({"n_racks": 999}).encode())[0], 400)
        pod_req = {
            "n_racks": 4,
            "topology": "z_type",
            "prev_t_sup_c": 24.0,
            "horizon": [
                {"t_amb_c": 24.0, "rh_pct": 50.0, "pod_load_frac": 0.9, "tou_usd_kwh": 0.12},
                {"t_amb_c": 27.0, "rh_pct": 48.0, "pod_load_frac": 1.0, "tou_usd_kwh": 0.18, "burst_peak_frac": 1.12},
            ],
        }
        code_pod, body_pod = app.dispatch("POST", "/v1/pod/optimize", hdrs, json.dumps(pod_req).encode())
        self.assertEqual(code_pod, 200)
        self.assertTrue(body_pod["all_steps_safe"])
        self.assertEqual(len(body_pod["scheduler_headrooms"]), 4)

        # /v1/burst/simulate happy path + duration DoS cap
        burst_req = {
            "t_sup_c": 24.0,
            "flow_frac": 1.0,
            "segments": [{"duration_s": 15.0, "load_frac": 0.4}, {"duration_s": 25.0, "load_frac": 1.15}],
        }
        code_b, body_b = app.dispatch("POST", "/v1/burst/simulate", hdrs, json.dumps(burst_req).encode())
        self.assertEqual(code_b, 200)
        self.assertLess(body_b["first_law_rel_err"], 1e-6)
        self.assertEqual(
            app.dispatch("POST", "/v1/burst/simulate", hdrs, json.dumps({"t_sup_c": 24.0, "segments": [{"duration_s": 280, "load_frac": 1.0}] * 3}).encode())[0],
            400,
        )

        # After pod & burst runs, /metrics reflects live updated gauges
        code_m2, body_m2 = app.dispatch("GET", "/metrics", hdrs)
        self.assertEqual(code_m2, 200)
        self.assertIn("coolops_pod_maldistribution_ratio", body_m2["metrics_text"])
        self.assertIn("coolops_last_t_j_ucb95_c", body_m2["metrics_text"])

        # /v1/mgx/twin CAD-grounded NVIDIA MGX V1.2 / VR_NVL144 digital twin check
        code_mgx, body_mgx = app.dispatch("POST", "/v1/mgx/twin", hdrs, json.dumps({"t_sup_c": 24.0, "topology": "z_type", "drop_foulings": [0, 0, 0, 0.25]}).encode())
        self.assertEqual(code_mgx, 200)
        self.assertEqual(body_mgx["assembly_id"], "MGX1-2_FANLESS_HPM_FULL_ASM")
        self.assertEqual(body_mgx["drawing_project"], "VR_NVL144")
        self.assertEqual(body_mgx["n_trays"], 18)

        # CLI commands smoke test
        for cmd_argv in (["pod-mpc", "--racks", "4", "--hours", "2"], ["burst-check"], ["sil-pod-demo", "--polls", "2"], ["mgx-twin"]):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_main(cmd_argv)
            self.assertEqual(rc, 0)
            parsed = json.loads(buf.getvalue())
            self.assertIsInstance(parsed, dict)

    def test_v10_fuzz_prometheus_injection_and_finite_guards(self) -> None:
        # Prometheus label escaping & metric name enforcement
        esc = render_prometheus_metrics(
            version="1.1.0",
            authority_mode="READ_ONLY_ADVISORY",
            physical_facility_validated=False,
            request_counts={'/v1/bad"route\ninject': 3},
            gauges={"coolops_valid_gauge_1": 42.5},
        )
        self.assertIn('route="/v1/bad\\"route\\ninject"', esc)
        with self.assertRaises(ValueError):
            render_prometheus_metrics(
                version="1.1.0",
                authority_mode="READ_ONLY_ADVISORY",
                physical_facility_validated=False,
                request_counts={},
                gauges={"bad metric\nname": 1.0},
            )

        # Non-finite / negative guards in burst solver & Pod MPC
        spec = RackModelSpec()
        cal = _default_cal(spec)
        with self.assertRaises(ValueError):
            simulate_ai_burst(spec, preset_burst_profile("allreduce_spike"), t_sup_c=float("nan"))
        with self.assertRaises(ValueError):
            simulate_ai_burst(spec, preset_burst_profile("allreduce_spike"), t_sup_c=24.0, fouling=-0.1)
        with self.assertRaises(ValueError):
            optimize_pod_mpc(
                spec,
                ManifoldSpec(n_racks=4),
                cal,
                [PodHorizonStep(0, 1.0, 25.0, 50.0, 0.9)],
                max_slew_c=-1.0,
            )

        # Fuzz /v1/pod/optimize and /v1/burst/simulate against type/bool/NaN/budget tampering (0 5xx)
        app = CoolOpsAPIApp(api_token="coolops_v10_super_secret_token")
        hdrs = {"Authorization": "Bearer coolops_v10_super_secret_token"}
        bad_bodies = [
            b"not-json",
            b"[]",
            b'{"n_racks": true, "horizon": [{"t_amb_c": 24, "rh_pct": 50, "pod_load_frac": 1.0}]}',
            b'{"n_racks": 4, "topology": "invalid_topo", "horizon": [{"t_amb_c": 24, "rh_pct": 50, "pod_load_frac": 1.0}]}',
            b'{"n_racks": 4, "horizon": []}',
            b'{"n_racks": 4, "horizon": [{"t_amb_c": 24, "rh_pct": 50, "pod_load_frac": 99.0}]}',
            b'{"t_sup_c": 24.0, "segments": []}',
            b'{"t_sup_c": true, "segments": [{"duration_s": 10, "load_frac": 1.0}]}',
        ]
        for ep, payload in zip(
            ["/v1/pod/optimize"] * 6 + ["/v1/burst/simulate"] * 2,
            bad_bodies,
        ):
            code, _ = app.dispatch("POST", ep, hdrs, payload)
            self.assertIn(code, (400, 422), msg=f"Expected 400/422 for {ep} {payload!r}, got {code}")


if __name__ == "__main__":
    unittest.main()
