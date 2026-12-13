"""Stage 2 computational validation & Breakthrough Pillars A–D test suite."""

from __future__ import annotations

import math
import unittest

from periastra_coolops import (
    CONSTANT_REGISTRY,
    RackModelSpec,
    report_savings_range,
    solve_rack_steady_state,
)
from periastra_coolops.benchmark_schema import (
    score_fault_predictions,
    score_twin_predictions,
    validate_anonymized_record,
)
from periastra_coolops.calibration import calibrate_rack_from_telemetry
from periastra_coolops.diagnostics import forecast_fouling_rul
from periastra_coolops.optimizer import compute_scheduler_headroom, optimize_single_hour
from periastra_coolops.safety import verify_certificate
from periastra_coolops.stress_suite import (
    run_conformal_coverage_check,
    run_literature_validation_product_code,
)
from tests.test_stage1_exit_criteria import _make_clean_dataset


class TestStage2AndBreakthroughPillars(unittest.TestCase):
    def test_stage2_literature_product_code_validation(self) -> None:
        res = run_literature_validation_product_code()
        self.assertTrue(res["passed"], f"Literature validation failed: {res}")
        self.assertLessEqual(res["tuckerman_pease_81f2"]["r_th_err_pct"], 10.0)
        self.assertLessEqual(res["tuckerman_pease_81f2"]["dp_err_pct"], 10.0)

    def test_stage2_conformal_coverage_93_to_97_pct(self) -> None:
        res = run_conformal_coverage_check(n_trials=300, seed=101)
        self.assertTrue(res["passed"], f"Conformal coverage out of target: {res}")
        self.assertGreaterEqual(res["empirical_coverage_95_pct"], 93.0)
        self.assertLessEqual(res["empirical_coverage_95_pct"], 97.5)

    def test_stage2_chiller_boiling_runaway_flags_never_selected_by_optimizer(self) -> None:
        spec, rows = _make_clean_dataset(36, seed=21)
        cal = calibrate_rack_from_telemetry(spec, rows)

        # 1. Chiller capacity derating flag at extreme ambient + high load
        ss_derate = solve_rack_steady_state(spec, 24.0, 1.0, 0.05, t_amb_c=52.0, load_frac=1.35)
        self.assertTrue(ss_derate.chiller_capacity_derated)

        # 2. Boiling limit flag at very high coolant supply temp
        ss_boil = solve_rack_steady_state(spec, 95.0, 0.6, 0.25, t_amb_c=35.0, load_frac=1.0)
        self.assertTrue(ss_boil.boiling_limit_flag)

        # 3. Thermal runaway fold: solver must flag runaway & return NaN (NEVER fake temperatures)
        ss_runaway = solve_rack_steady_state(spec, 45.0, 0.15, 0.85, t_amb_c=40.0, load_frac=1.4)
        self.assertFalse(ss_runaway.converged)
        self.assertTrue(ss_runaway.thermal_runaway_flag)
        self.assertTrue(math.isnan(ss_runaway.t_j_c))

        # 4. Optimizer fails closed rather than picking a chiller-derated/runaway state
        opt_bad = optimize_single_hour(spec, cal, t_amb_c=54.0, rh_pct=30.0, p_it_kw=185.0)
        self.assertEqual(opt_bad.certificate.status, "FAIL_CLOSED_BMS_BASELINE")
        self.assertIsNone(opt_bad.certificate.recommended_t_sup_c)
        self.assertTrue(verify_certificate(opt_bad.certificate))

    def test_stage2_constant_provenance_and_savings_ranges(self) -> None:
        self.assertIn("cmos_leakage_gamma_per_c", CONSTANT_REGISTRY)
        self.assertEqual(CONSTANT_REGISTRY["cmos_leakage_gamma_per_c"].status, "ASSUMED_UNMEASURED_STAGE3")
        rng_rep = report_savings_range(4000.0, 7600.0, 9100.0)
        self.assertFalse(rng_rep["physical_facility_validated"])
        self.assertEqual(rng_rep["range_low"], 4000.0)
        self.assertEqual(rng_rep["range_high"], 9100.0)

    def test_pillar_a_open_benchmark_anonymization_and_scoring(self) -> None:
        clean_rec = {
            "site_hash": "sha256:abc",
            "rack_hash": "sha256:def",
            "timestamp_rel_s": 300.0,
            "t_sup_c": 24.0,
            "t_out_c": 34.5,
            "flow_lpm": 145.0,
            "dp_kpa": 142.0,
            "p_it_kw": 118.0,
        }
        self.assertEqual(validate_anonymized_record(clean_rec), [])
        leaked = dict(clean_rec, customer_name="Acme Corp")
        self.assertTrue(any("customer_name" in e for e in validate_anonymized_record(leaked)))

        f_sc = score_fault_predictions([True] * 20 + [False] * 980, [True] * 19 + [False] * 981, rack_days_observed=500.0)
        self.assertTrue(f_sc.meets_terminal_target)
        t_sc = score_twin_predictions([65.0] * 20, [65.4] * 20, [64.0] * 19 + [66.0], [66.8] * 20)
        self.assertTrue(t_sc.meets_terminal_target)

    def test_pillar_b_fault_prediction_rul_forecast(self) -> None:
        # Fouling increasing from 0.10 to 0.24 over 14 days (0.01/day) -> 6 days to 0.30 threshold
        ts = [i * 86400.0 for i in range(15)]
        foul = [0.10 + 0.01 * i for i in range(15)]
        fc = forecast_fouling_rul(ts, foul, action_threshold=0.30, warning_horizon_days=14.0)
        self.assertTrue(fc.action_required)
        self.assertIsNotNone(fc.rul_median_days)
        self.assertAlmostEqual(fc.rul_median_days, 6.0, delta=0.5)

    def test_pillar_c_scheduler_headroom_denies_negative_headroom_rack(self) -> None:
        spec, rows = _make_clean_dataset(36, seed=31)
        cal = calibrate_rack_from_telemetry(spec, rows)
        hr_ok = compute_scheduler_headroom(spec, cal, 22.0, 150.0, 26.0, 95.0, now_ts=1000.0)
        self.assertTrue(hr_ok.placement_allowed)
        self.assertGreater(hr_ok.thermal_headroom_kw, 0.0)
        self.assertIn("ALLOW", hr_ok.slurm_gres_annotation)

        # Overloaded hot rack must report negative headroom and DENY job placement
        hr_deny = compute_scheduler_headroom(spec, cal, 35.0, 120.0, 38.0, 165.0, now_ts=1000.0)
        self.assertFalse(hr_deny.placement_allowed)
        self.assertLessEqual(hr_deny.thermal_headroom_kw, 0.0)
        self.assertIn("DENY", hr_deny.slurm_gres_annotation)
        self.assertEqual(hr_deny.k8s_node_annotations["coolops.periastra.io/placement-allowed"], "false")

    def test_pillar_d_safety_certificate_tamper_detection(self) -> None:
        spec, rows = _make_clean_dataset(36, seed=41)
        cal = calibrate_rack_from_telemetry(spec, rows)
        opt = optimize_single_hour(spec, cal, t_amb_c=26.0, rh_pct=48.0, p_it_kw=112.0)
        self.assertTrue(verify_certificate(opt.certificate))
        tampered = type(opt.certificate)(**{**opt.certificate.__dict__, "recommended_t_sup_c": 99.0})
        self.assertFalse(verify_certificate(tampered))


if __name__ == "__main__":
    unittest.main()
