"""Tests for v1.2.0 3D FVM-CHT reverse-engineered physics & heteroscedastic conformal UQ."""

import unittest

from periastra_coolops import (
    DEFAULT_AUTHORITY_MODE,
    PHYSICAL_FACILITY_VALIDATED,
    Module3DReducedResult,
    RackModelSpec,
    __version__,
    mgx_vr_nvl144_rack_spec,
    predict_module_3d_reduced,
    solve_mgx_rack_3d_digital_twin,
    solve_rack_steady_state,
)
from periastra_coolops.calibration import calibrate_rack_from_telemetry, predict_calibrated


class TestV12ThreeDimensionalReverseEngineering(unittest.TestCase):
    def test_honesty_invariants_and_version_120(self) -> None:
        self.assertEqual(__version__, "1.2.0")
        self.assertFalse(PHYSICAL_FACILITY_VALIDATED)
        self.assertEqual(DEFAULT_AUTHORITY_MODE, "READ_ONLY_ADVISORY")

    def test_adaptive_fluid_cht_water_vs_pg25_and_skew_sensitivity(self) -> None:
        pg_spec = RackModelSpec(fluid="pg25", adaptive_fluid_cht=True, plenum_skew=0.14)
        w_spec = RackModelSpec(fluid="water", adaptive_fluid_cht=True, plenum_skew=0.14)
        ss_pg = solve_rack_steady_state(pg_spec, t_sup_c=24.0, flow_frac=1.0, fouling=0.10, t_amb_c=28.0)
        ss_w = solve_rack_steady_state(w_spec, t_sup_c=24.0, flow_frac=1.0, fouling=0.10, t_amb_c=28.0)
        self.assertTrue(ss_pg.converged and ss_w.converged)
        self.assertLess(ss_w.t_j_c, ss_pg.t_j_c)
        self.assertLess(ss_w.dp_kpa, ss_pg.dp_kpa)

        skew_spec = RackModelSpec(fluid="pg25", adaptive_fluid_cht=True, plenum_skew=0.45)
        ss_skew = solve_rack_steady_state(skew_spec, t_sup_c=24.0, flow_frac=1.0, fouling=0.10, t_amb_c=28.0)
        self.assertGreater(ss_skew.t_j_c, ss_pg.t_j_c)

    def test_predict_module_3d_reduced_physical_monotonicity(self) -> None:
        clean = predict_module_3d_reduced(fluid="pg25", power_w=1750.0, flow_lpm=3.2, tin_c=24.0)
        self.assertIsInstance(clean, Module3DReducedResult)
        self.assertGreater(clean.t_j_max_c, 55.0)
        self.assertLess(clean.t_j_max_c, 75.0)
        self.assertGreater(clean.q_total_w, 1500.0)

        water = predict_module_3d_reduced(fluid="water", power_w=1750.0, flow_lpm=3.2, tin_c=24.0)
        self.assertLess(water.t_j_max_c, clean.t_j_max_c)
        self.assertLess(water.dp_kpa, clean.dp_kpa)
        self.assertGreater(water.re_mean, clean.re_mean)

        # Localized TIM delamination on upstream Die-1 should make Die-1 hotter than Die-2
        tim_fault = predict_module_3d_reduced(fluid="pg25", power_w=1950.0, flow_lpm=3.2, tin_c=24.0, tim_void=0.75, die_skew=0.20)
        self.assertGreater(tim_fault.t_die1_c, tim_fault.t_die2_c)

        # KV-cache high HBM fraction raises HBM4 temperature vs nominal 0.14
        kv = predict_module_3d_reduced(fluid="pg25", power_w=1850.0, flow_lpm=2.8, tin_c=28.0, hbm_frac=0.34)
        nom_h = predict_module_3d_reduced(fluid="pg25", power_w=1850.0, flow_lpm=2.8, tin_c=28.0, hbm_frac=0.14)
        self.assertGreater(kv.t_hbm_max_c, nom_h.t_hbm_max_c)

        # Fouling increases dP monotonically
        foul = predict_module_3d_reduced(fluid="pg25", power_w=1750.0, flow_lpm=3.2, tin_c=24.0, foul_frac=0.40)
        self.assertGreater(foul.dp_kpa, clean.dp_kpa)

        with self.assertRaises(ValueError):
            predict_module_3d_reduced(power_w=-100.0)

    def test_heteroscedastic_conformal_and_mgx_3d_coupling(self) -> None:
        spec_nom = mgx_vr_nvl144_rack_spec(fluid="pg25", adaptive_fluid_cht=True, plenum_skew=0.10, die_skew=0.0)
        rows = []
        for idx in range(20):
            flow = 135.0 + (idx % 4) * 10.0
            p_kw = 105.0 + (idx % 5) * 7.0
            ss = solve_rack_steady_state(spec_nom, t_sup_c=24.0, flow_frac=flow / spec_nom.nom_flow_lpm, fouling=0.18, t_amb_c=28.0, load_frac=p_kw / 132.0)
            rows.append(
                {
                    "timestamp": float(1000 + idx * 10),
                    "rack_id": spec_nom.rack_id,
                    "t_sup_c": 24.0,
                    "t_out_c": ss.t_out_c,
                    "t_amb_c": 28.0,
                    "rh_pct": 45.0,
                    "flow_lpm": flow,
                    "dp_kpa": ss.dp_kpa,
                    "p_it_kw": ss.q_total_kw,
                    "t_j_c": ss.t_j_c + (0.2 if idx % 2 else -0.2),
                    "t_hbm_c": ss.t_hbm_c + 0.1,
                }
            )
        cal = calibrate_rack_from_telemetry(spec_nom, rows)
        self.assertTrue(cal.heteroscedastic_scale)
        self.assertAlmostEqual(cal.fouling_est, 0.18, delta=0.03)

        pred_nom = predict_calibrated(spec_nom, cal, t_sup_c=24.0, flow_lpm=150.0, t_amb_c=28.0, p_it_kw=132.0)
        pred_low = predict_calibrated(spec_nom, cal, t_sup_c=24.0, flow_lpm=120.0, t_amb_c=28.0, p_it_kw=120.0)
        self.assertTrue(pred_nom.converged and pred_low.converged)
        hw_nom = pred_nom.t_j_ucb95_c - pred_nom.t_j_mean_c
        hw_low = pred_low.t_j_ucb95_c - pred_low.t_j_mean_c
        self.assertGreater(hw_low, hw_nom)

        twin_skew = solve_mgx_rack_3d_digital_twin(t_sup_c=24.0, topology="u_type", tim_void_frac=0.35, die_skew=0.15)
        twin_clean = solve_mgx_rack_3d_digital_twin(t_sup_c=24.0, topology="z_type", tim_void_frac=0.0, die_skew=0.0)
        self.assertGreater(twin_skew.peak_t_j_c, twin_clean.peak_t_j_c)


if __name__ == "__main__":
    unittest.main()
