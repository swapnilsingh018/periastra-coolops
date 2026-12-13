"""Comprehensive tests for CoolOps v0.8.0:
- Read-only Modbus-TCP (FC03/FC04) & DMTF Redfish protocol adapters (structurally blocking writes)
- OpenFOAM chtMultiRegionFoam case generator, 30-pt LHS manifest, 2D FVM CHT + 3-grid Roache GCI
- Closed-loop Industrial PI + valve-lag baseline comparison with explicit leakage sensitivity range
- Stage 3 (GPU leakage fitter, cold-plate rig validator, 30-day read-only shadow evaluator)
- Stage 4 (Fault alert recall/precision/FAR scorer) & Stage 5 (Randomized switchback M&V 95% CI)
- Pillar E (Privacy-preserving federated empirical-Bayes fleet prior & 14-day cold-start adaptation)
"""

from __future__ import annotations

import io
import json
import math
import os
import random
import struct
import tempfile
import unittest
from contextlib import redirect_stdout

from periastra_coolops.baselines import independent_plant_step, sample_random_facility
from periastra_coolops.calibration import calibrate_rack_from_telemetry, predict_calibrated
from periastra_coolops.cli import main as cli_main
from periastra_coolops.fleet_learning import (
    adapt_new_site_with_fleet_prior,
    aggregate_federated_fleet_prior,
    extract_site_summary,
)
from periastra_coolops.openfoam_casegen import (
    HeldOutCasePoint,
    compute_roache_gci,
    default_coldplate_geometry,
    evaluate_openfoam_heldout_csv,
    export_openfoam_case,
    generate_lhs_30_manifest,
    solve_2d_fvm_cht_plate,
)
from periastra_coolops.physics import RackModelSpec, microchannel_cht_solve
from periastra_coolops.pid_baseline import compare_coolops_vs_pi_baseline
from periastra_coolops.protocols import (
    ModbusProtocolError,
    ReadOnlyProtocolViolation,
    RegisterChannelSpec,
    build_modbus_read_request,
    decode_modbus_read_response,
    decode_registers_to_sample,
    encode_sample_to_registers,
    encode_sil_modbus_read_response,
    extract_redfish_telemetry,
)
from periastra_coolops.stage3_harness import (
    SwitchbackBlock,
    evaluate_30day_shadow_telemetry,
    evaluate_coldplate_rig_measurements,
    evaluate_stage4_fault_alerts,
    evaluate_stage5_switchback_mv,
    fit_gpu_leakage_vs_temperature,
)
from periastra_coolops.validation import TelemetryValidationError


class TestV08ProtocolsAndStages(unittest.TestCase):
    def test_modbus_and_redfish_readonly_enforcement(self) -> None:
        # 1. All write function codes (FC05, FC06, FC15, FC16, FC22, FC23) MUST raise ReadOnlyProtocolViolation
        for write_fc in (5, 6, 15, 16, 22, 23):
            with self.assertRaises(ReadOnlyProtocolViolation):
                build_modbus_read_request(1, 1, write_fc, 0, 2, authority_mode="READ_ONLY_ADVISORY")

        # 2. Valid FC03 read frame & SIL roundtrip decoding through validate_live_sample()
        req = build_modbus_read_request(42, 1, 3, 100, 18)
        self.assertEqual(len(req), 12)
        sample = {
            "t_sup_c": 24.0,
            "t_out_c": 37.2,
            "flow_lpm": 145.0,
            "dp_kpa": 122.0,
            "t_j_c": 66.5,
            "t_hbm_c": 64.2,
            "p_it_kw": 128.0,
            "t_amb_c": 23.0,
            "rh_pct": 52.0,
        }
        regs = encode_sample_to_registers(sample)
        resp = encode_sil_modbus_read_response(42, 1, 3, regs)
        unpacked = decode_modbus_read_response(resp, expected_tx_id=42, expected_unit_id=1, expected_fc=3)
        decoded = decode_registers_to_sample(unpacked, timestamp=1700000000.0)
        self.assertAlmostEqual(decoded["t_sup_c"], 24.0, places=3)
        self.assertAlmostEqual(decoded["p_it_kw"], 128.0, places=2)

        # 3. Swapped float32 + int16/uint16 register codecs
        custom_map = (
            RegisterChannelSpec("t_sup_c", 0, "float32_swapped", 1.0, 0.0),
            RegisterChannelSpec("t_out_c", 2, "int16", 0.1, 0.0),
            RegisterChannelSpec("flow_lpm", 3, "uint16", 0.1, 0.0),
        )
        c_regs = encode_sample_to_registers(sample, register_map=custom_map)
        c_dec = decode_registers_to_sample(c_regs, timestamp=10.0, register_map=custom_map, validate=False)
        self.assertAlmostEqual(c_dec["t_sup_c"], 24.0, places=3)
        self.assertAlmostEqual(c_dec["t_out_c"], 37.2, places=1)
        self.assertAlmostEqual(c_dec["flow_lpm"], 145.0, places=1)

        # 4. Modbus exception frame & malformed MBAP rejected loudly
        exc_frame = struct.pack(">HHHB", 42, 0, 3, 1) + struct.pack(">BB", 0x83, 0x02)
        with self.assertRaises(ModbusProtocolError):
            decode_modbus_read_response(exc_frame, 42, 1, 3)
        with self.assertRaises(ModbusProtocolError):
            decode_modbus_read_response(resp, 99, 1, 3)  # tx mismatch

        # 5. Unit error inside Modbus registers (°F supply temp) rejected at ingestion boundary
        bad_regs = encode_sample_to_registers({**sample, "t_sup_c": 78.0})
        with self.assertRaises(TelemetryValidationError):
            decode_registers_to_sample(bad_regs, timestamp=1700000000.0)

        # 6. Redfish JSON extraction (W -> kW) + non-SI unit rejection
        rf_payload = {
            "LiquidCooling": {
                "TemperatureUnit": "C",
                "PressureUnit": "kPa",
                "SupplyTemperatureCelsius": 24.0,
                "ReturnTemperatureCelsius": 37.2,
                "FlowRateLitersPerMinute": 145.0,
                "DifferentialPressurekPa": 122.0,
            },
            "Thermal": {"MaxGpuJunctionCelsius": 66.5, "MaxHbmCelsius": 64.2},
            "Power": {"TotalRackPowerWatts": 128000.0},
            "Environment": {"AmbientTemperatureCelsius": 23.0, "RelativeHumidityPercent": 52.0},
        }
        rf = extract_redfish_telemetry(rf_payload, timestamp=1700000010.0)
        self.assertAlmostEqual(rf["p_it_kw"], 128.0, places=3)

        bad_rf = {**rf_payload, "LiquidCooling": {**rf_payload["LiquidCooling"], "TemperatureUnit": "F"}}
        with self.assertRaises(TelemetryValidationError):
            extract_redfish_telemetry(bad_rf, timestamp=1700000010.0)
        bad_rf_p = {**rf_payload, "LiquidCooling": {**rf_payload["LiquidCooling"], "PressureUnit": "bar"}}
        with self.assertRaises(TelemetryValidationError):
            extract_redfish_telemetry(bad_rf_p, timestamp=1700000010.0)
        with self.assertRaises(TelemetryValidationError):
            extract_redfish_telemetry(["not-a-dict"], timestamp=10.0)  # type: ignore[arg-type]

        # 7. Defensive Modbus frame & argument bounds guards
        for args in ((70000, 1, 3, 0, 2), (1, 300, 3, 0, 2), (1, 1, 3, 70000, 2), (1, 1, 3, 0, 0), (1, 1, 3, 0, 126)):
            with self.assertRaises(ModbusProtocolError):
                build_modbus_read_request(*args)
        with self.assertRaises(ModbusProtocolError):
            decode_modbus_read_response(b"\x00\x01", 1, 1, 3)  # too short
        with self.assertRaises(ModbusProtocolError):
            decode_modbus_read_response(struct.pack(">HHHB", 42, 1, 3, 1) + b"\x03\x02\x00\x01", 42, 1, 3)  # non-zero proto
        with self.assertRaises(ModbusProtocolError):
            decode_modbus_read_response(resp, 42, 9, 3)  # unit mismatch
        with self.assertRaises(ModbusProtocolError):
            decode_modbus_read_response(resp, 42, 1, 4)  # fc mismatch
        with self.assertRaises(ModbusProtocolError):
            decode_registers_to_sample([0, 0], timestamp=10.0)  # truncated register buffer

    def test_openfoam_casegen_2d_fvm_gci_and_heldout_csv(self) -> None:
        # 1. Frozen 30-point LHS manifest
        man = generate_lhs_30_manifest(30)
        self.assertEqual(man["n_points"], 30)
        self.assertFalse(man["physical_facility_validated"])
        self.assertFalse(man["external_openfoam_executed"])
        self.assertEqual(len(man["manifest_sha256"]), 64)

        # 2. Export runnable OpenFOAM chtMultiRegionFoam case directory
        pt = HeldOutCasePoint(**man["points"][0])
        with tempfile.TemporaryDirectory() as td:
            written = export_openfoam_case(td, pt)
            self.assertGreaterEqual(len(written), 10)
            self.assertTrue(os.path.exists(os.path.join(td, "system", "blockMeshDict")))
            self.assertTrue(os.path.exists(os.path.join(td, "Allrun")))

        # 3. Independent 2D FVM CHT solver + 3-grid Roache GCI
        geom = default_coldplate_geometry("pg25")
        c1 = solve_2d_fvm_cht_plate(geom, 80.0, 25.0, 1.8, nx=12, nz=4)
        c2 = solve_2d_fvm_cht_plate(geom, 80.0, 25.0, 1.8, nx=24, nz=8)
        c3 = solve_2d_fvm_cht_plate(geom, 80.0, 25.0, 1.8, nx=48, nz=16)
        self.assertTrue(c3["converged"])
        self.assertLess(c3["first_law_rel_err"], 1e-4)
        gci = compute_roache_gci(c1["t_base_max_c"], c2["t_base_max_c"], c3["t_base_max_c"])
        self.assertLess(gci.gci_fine_pct, 1.0)

        # 4. External OpenFOAM CSV comparator (30 points passing & 1 bad point failing)
        rng = random.Random(12)
        lines = ["point_id,q_flux_w_cm2,t_in_c,flow_lpm,fluid,t_max_of_c,dp_of_kpa"]
        for p in man["points"]:
            ms = default_coldplate_geometry(p["fluid"])
            pred = microchannel_cht_solve(ms, p["flow_lpm"] / 60000.0, p["q_flux_w_cm2"] * 1e4 * ms.heated_area_m2, p["t_in_c"])
            t_sim_of = pred.t_wall_max_c + rng.uniform(-0.6, 0.6)
            dp_sim_of = pred.dp_kpa * (1.0 + rng.uniform(-0.04, 0.04))
            lines.append(f"{p['point_id']},{p['q_flux_w_cm2']},{p['t_in_c']},{p['flow_lpm']},{p['fluid']},{t_sim_of:.3f},{dp_sim_of:.3f}")
        res_ok = evaluate_openfoam_heldout_csv("\n".join(lines))
        self.assertTrue(res_ok["passed"], f"Expected OpenFOAM gate pass: {res_ok}")
        self.assertLessEqual(res_ok["mae_c"], 1.0)

        # Corrupt one row by +6 C -> must fail max_err gate (>2.5 C)
        bad_lines = list(lines)
        parts = bad_lines[1].split(",")
        parts[5] = f"{float(parts[5]) + 6.0:.3f}"
        bad_lines[1] = ",".join(parts)
        res_bad = evaluate_openfoam_heldout_csv("\n".join(bad_lines))
        self.assertFalse(res_bad["passed"])

    def test_industrial_pi_baseline_safety_and_savings_range(self) -> None:
        rep = compare_coolops_vs_pi_baseline(hub="milan", hours=72, seed=808)
        self.assertFalse(rep["physical_facility_validated"])
        self.assertTrue(rep["both_baselines_safety_compliant"], f"Baseline safety audit failed: {rep['safety_audit']}")
        sr = rep["modelled_savings_range"]
        self.assertEqual(sr["status"], "MODELLED_RANGE_NOT_MEASURED")
        self.assertLessEqual(sr["range_low"], sr["nominal"])
        self.assertLessEqual(sr["nominal"], sr["range_high"])

    def test_stage3_stage4_stage5_harnesses(self) -> None:
        rng = random.Random(42)
        # 1. Stage 3 GPU leakage characterization across 3 GPUs
        true_p_dyn, true_p0, true_beta = 620.0, 48.0, 0.028
        meas = []
        for gid in ("GPU-0", "GPU-1", "GPU-2"):
            for tj in (35.0, 45.0, 55.0, 65.0, 75.0, 82.0):
                p = true_p_dyn + true_p0 * math.exp(true_beta * (tj - 25.0)) + rng.gauss(0.0, 1.5)
                meas.append({"gpu_id": gid, "t_j_c": tj, "p_gpu_w": p})
        leak_res = fit_gpu_leakage_vs_temperature(meas, n_bootstrap=100)
        self.assertTrue(leak_res["passed"], f"GPU leakage fit failed: {leak_res}")
        self.assertAlmostEqual(leak_res["beta_per_c"], true_beta, delta=0.008)

        # 2. Stage 3 cold-plate rig validator (20 points)
        geom = default_coldplate_geometry("pg25")
        rig_pts = []
        for i in range(20):
            qf = 45.0 + i * 3.5
            ti = 20.0 + (i % 5) * 3.0
            fl = 1.2 + (i % 4) * 0.4
            pr = microchannel_cht_solve(geom, fl / 60000.0, qf * 1e4 * geom.heated_area_m2, ti)
            rig_pts.append({"q_flux_w_cm2": qf, "t_in_c": ti, "flow_lpm": fl, "t_base_meas_c": pr.t_wall_max_c + rng.uniform(-0.4, 0.4), "dp_meas_kpa": pr.dp_kpa * 1.03})
        rig_res = evaluate_coldplate_rig_measurements(rig_pts, geom)
        self.assertTrue(rig_res["passed"], f"Rig validation failed: {rig_res}")

        # 3. Stage 3 30-day read-only shadow telemetry gate (zero writes enforced!)
        spec = RackModelSpec()
        truth = sample_random_facility(rng)
        # 31 days @ 4-hour intervals = 186 rows (first 7 days = 42 cal rows; days 8..31 = 144 eval rows)
        shadow_rows = []
        for step in range(31 * 6):
            ts = step * 4.0 * 3600.0
            t_sup = 23.0 + 2.0 * math.sin(step / 9.0)
            flow = spec.nom_flow_lpm * (0.97 + 0.06 * math.cos(step / 7.0))
            t_amb = 22.0 + 4.0 * math.sin(step / 12.0)
            load = 0.88 + 0.08 * math.sin(step / 6.0)
            shadow_rows.append(independent_plant_step(spec, truth, t_sup, flow, t_amb, 50.0, load, ts, rng))
        sh_ok = evaluate_30day_shadow_telemetry(shadow_rows, spec, writes_issued=0)
        self.assertLessEqual(sh_ok["mae_c"], 1.0)
        self.assertLessEqual(sh_ok["p95_err_c"], 2.0)
        # Even a single actuator write during shadow mode MUST fail the gate!
        sh_write_fail = evaluate_30day_shadow_telemetry(shadow_rows, spec, writes_issued=1)
        self.assertFalse(sh_write_fail["passed"])

        # 4. Stage 4 fault alert recall/precision/FAR gate
        gt = [{"rack_id": f"r{i}", "timestamp": 10000.0 + i * 7200.0} for i in range(20)]
        preds = [{"rack_id": f"r{i}", "timestamp": 10000.0 + i * 7200.0 + 300.0} for i in range(20)] + [{"rack_id": "r99", "timestamp": 999999.0}]
        s4 = evaluate_stage4_fault_alerts(preds, gt, n_racks=50, n_days=56.0)
        self.assertTrue(s4["passed"], f"Stage 4 alert check failed: {s4}")
        self.assertEqual(s4["recall_pct"], 100.0)
        self.assertLess(s4["false_alarms_per_100_racks_day"], 0.5)

        # 5. Stage 5 randomized ON/OFF switchback M&V (8 weeks = 56 daily blocks)
        blocks = []
        for d in range(56):
            on = (d % 2 == 0)
            e_kwh = (2880.0 if on else 3000.0) + rng.gauss(0.0, 22.0)  # ~4.0% energy saving
            jobs = (1012.0 if on else 1000.0) + rng.gauss(0.0, 4.0)    # ~1.2% compute gain
            blocks.append(SwitchbackBlock(f"day_{d}", on, e_kwh, jobs, safety_breaches=0, recommendations_total=10, recommendations_accepted=9))
        s5 = evaluate_stage5_switchback_mv(blocks)
        self.assertTrue(s5["passed"], f"Stage 5 switchback M&V failed: {s5}")
        self.assertGreater(s5["energy_saving_ci95_pct"][0], 0.0)

        # Inject 1 safety breach -> Stage 5 MUST fail immediately
        bad_blocks = list(blocks)
        bad_blocks[0] = SwitchbackBlock("day_0", True, 2850.0, 1015.0, safety_breaches=1, recommendations_total=10, recommendations_accepted=9)
        self.assertFalse(evaluate_stage5_switchback_mv(bad_blocks)["passed"])

    def test_pillar_e_federated_fleet_prior_and_14day_adaptation(self) -> None:
        rng = random.Random(707)
        spec = RackModelSpec()
        # 4 opt-in mature sites sharing ONLY anonymized scalar summaries
        summaries = []
        for s_idx in range(4):
            truth = sample_random_facility(rng)
            rows = [independent_plant_step(spec, truth, 23.0 + math.sin(i / 4.0), spec.nom_flow_lpm, 24.0, 50.0, 0.90, i * 3600.0, rng) for i in range(48)]
            cal = calibrate_rack_from_telemetry(spec, rows)
            summaries.append(extract_site_summary(f"site_sha_{s_idx}", "gb200_nvl72", cal))

        prior = aggregate_federated_fleet_prior(summaries)
        self.assertEqual(prior.n_sites, 4)

        # New cold-start site with only 14 days of sparse telemetry (24 rows)
        new_truth = sample_random_facility(rng)
        early_rows = [independent_plant_step(spec, new_truth, 23.5 + 1.5 * math.sin(i / 3.0), spec.nom_flow_lpm, 24.0, 50.0, 0.90, i * 14.0 * 3600.0, rng) for i in range(24)]
        adapted = adapt_new_site_with_fleet_prior(spec, early_rows, prior)

        # Evaluate adapted twin on unseen operating points -> MAE <= 1.5 C
        errs = []
        for k in range(30):
            pt = independent_plant_step(spec, new_truth, 22.0 + 2.5 * math.sin(k / 5.0), spec.nom_flow_lpm * 1.02, 25.0, 50.0, 0.92, (40 + k) * 3600.0, rng)
            pred = predict_calibrated(spec, adapted, pt["t_sup_c"], pt["flow_lpm"], pt["t_amb_c"], pt["p_it_kw"])
            errs.append(abs(pred.t_j_mean_c - pt["t_j_c"]))
        mae = sum(errs) / len(errs)
        self.assertLessEqual(mae, 1.5, f"Pillar E 14-day adapted MAE too high: {mae:.3f} C")

        # Privacy / minimum-site guard: <3 sites rejected
        with self.assertRaises(ValueError):
            aggregate_federated_fleet_prior(summaries[:2])

    def test_cli_openfoam_manifest_and_pid_compare(self) -> None:
        buf1 = io.StringIO()
        with redirect_stdout(buf1):
            rc1 = cli_main(["openfoam-manifest"])
        self.assertEqual(rc1, 0)
        d1 = json.loads(buf1.getvalue())
        self.assertEqual(d1["n_points"], 30)
        self.assertFalse(d1["physical_facility_validated"])


if __name__ == "__main__":
    unittest.main()
