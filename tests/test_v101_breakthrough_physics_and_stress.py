"""Breakthrough physics validation tests: Steady-State Burst Invariance, Fold-Aware CBF,
Separable EKF Fouling/TIM Observer & Buffer-Tank Pod MPC.
"""

from __future__ import annotations

import math
import random
import time
import unittest

from periastra_coolops import (
    BurstSegment,
    ManifoldSpec,
    MGX_CAD_PROVENANCE,
    PhysicsStateObserver,
    PodHorizonStep,
    RackModelSpec,
    compute_fold_stability,
    mgx_vr_nvl144_rack_spec,
    optimize_pod_mpc,
    simulate_ai_burst,
    solve_mgx_rack_3d_digital_twin,
    solve_mgx_tray_network,
    solve_rack_steady_state,
)
from periastra_coolops.safety import cbf_safety_filter
from periastra_coolops.server import _default_calibrated_state


class TestBreakthroughPhysicsValidation(unittest.TestCase):
    def test_burst_steady_state_exact_equilibrium_invariance(self) -> None:
        spec = RackModelSpec()
        ss0 = solve_rack_steady_state(spec, t_sup_c=24.0, flow_frac=1.0, fouling=0.05, t_amb_c=26.0, load_frac=1.0)
        self.assertTrue(ss0.converged)
        tc0 = 0.5 * (ss0.t_sup_c + ss0.t_out_c)

        # Constant 1.0x nominal load for 120s must preserve ss0 exactly with zero drift
        res = simulate_ai_burst(
            spec,
            (BurstSegment(120.0, 1.0, "steady_identity"),),
            t_sup_c=24.0,
            flow_frac=1.0,
            fouling=0.05,
            t_amb_c=26.0,
            dt_s=0.25,
            compute_safe_cap=False,
            record_stride=1,
        )
        _, _, tj_end, th_end, tc_end = res.trace[-1]
        self.assertLess(abs(tj_end - ss0.t_j_c), 1e-8)
        self.assertLess(abs(th_end - ss0.t_hbm_c), 1e-8)
        self.assertLess(abs(tc_end - tc0), 1e-8)
        self.assertLess(res.first_law_rel_err, 1e-12)

    def test_jacobian_fold_amplification_and_cbf_barrier_near_cliff(self) -> None:
        spec = RackModelSpec()
        f_benign = compute_fold_stability(spec, t_sup_c=22.0, flow_frac=1.0, fouling=0.05, t_amb_c=25.0, load_frac=0.95)
        f_cliff = compute_fold_stability(spec, t_sup_c=31.0, flow_frac=0.62, fouling=0.25, t_amb_c=31.0, load_frac=1.08)
        self.assertTrue(f_benign.converged)
        self.assertEqual(f_benign.amplified_ucb_scale, 1.0)
        self.assertGreater(f_benign.fold_margin_pct, 70.0)
        if f_cliff.converged:
            self.assertLess(f_cliff.det_j, f_benign.det_j)
            self.assertGreater(f_cliff.fold_gain, f_benign.fold_gain)
            self.assertGreater(f_cliff.amplified_ucb_scale, 1.0)
        else:
            self.assertEqual(f_cliff.amplified_ucb_scale, 4.0)

        # Near-cliff disturbance proof: fold-conditioned uncertainty expands near saddle-node
        f_near = compute_fold_stability(spec, t_sup_c=29.0, flow_frac=0.68, fouling=0.22, t_amb_c=29.0, load_frac=1.02)
        if f_near.converged:
            self.assertGreater(f_near.amplified_ucb_scale, 1.05)
            self.assertLess(f_near.fold_margin_pct, f_benign.fold_margin_pct)

        # Ensure CBF passes truly safe request unmodified, projects unsafe requests cleanly, and fails closed past cliff
        cal = _default_calibrated_state(spec)
        cert_ok = cbf_safety_filter(spec, cal, 22.0, 1.0, 24.0, 48.0, 110.0, prev_t_sup_c=22.0)
        self.assertEqual(cert_ok.status, "SAFE_ADVISORY_ONLY")
        self.assertEqual(cert_ok.recommended_t_sup_c, 22.0)
        self.assertEqual(cert_ok.recommended_flow_frac, 1.0)
        cert_proj = cbf_safety_filter(spec, cal, 28.0, 0.55, 24.0, 45.0, 118.0, prev_t_sup_c=23.0)
        self.assertEqual(cert_proj.status, "SAFE_ADVISORY_ONLY")
        self.assertIsNotNone(cert_proj.recommended_t_sup_c)
        self.assertIsNotNone(cert_proj.recommended_flow_frac)
        self.assertLess(cert_proj.recommended_t_sup_c, 28.0)
        self.assertGreater(cert_proj.recommended_flow_frac, 0.55)
        cert_cliff = cbf_safety_filter(spec, cal, 29.0, 0.72, 31.0, 50.0, 132.0, prev_t_sup_c=29.0)
        self.assertEqual(cert_cliff.status, "FAIL_CLOSED_BMS_BASELINE")

    def test_separable_physics_observer_isolates_tim_vs_fouling(self) -> None:
        spec = RackModelSpec()
        rng = random.Random(2026)

        # Case A: Pure TIM pump-out (+0.075 C/kW, clean channels f=0.04) across converged loads
        obs_tim = PhysicsStateObserver(spec)
        true_f_a, true_r_a = 0.04, 0.075
        for k in range(25):
            lf = 0.65 + 0.12 * (k % 3)
            ss = solve_rack_steady_state(spec, 24.0, 1.0, true_f_a, 26.0, lf, r_cond_delta_c_kw=true_r_a)
            self.assertTrue(ss.converged)
            snap_a = obs_tim.update({
                "timestamp": 1000.0 + k * 5.0,
                "t_sup_c": 24.0,
                "t_out_c": ss.t_out_c,
                "flow_lpm": spec.nom_flow_lpm + rng.gauss(0.0, 0.2),
                "dp_kpa": ss.dp_kpa + rng.gauss(0.0, 0.5),
                "t_j_c": ss.t_j_c + rng.gauss(0.0, 0.1),
                "t_hbm_c": ss.t_hbm_c + rng.gauss(0.0, 0.1),
                "p_it_kw": ss.q_total_kw,
                "t_amb_c": 26.0,
                "rh_pct": 48.0,
            })
        self.assertEqual(snap_a.dominant_degradation, "TIM_PUMPOUT")
        self.assertLess(abs(snap_a.fouling_est - true_f_a), 0.025)
        self.assertLess(abs(snap_a.r_cond_delta_c_kw - true_r_a), 0.015)

        # Case B: Simultaneous heavy fouling (0.24) + TIM voiding (+0.075 C/kW) across converged loads
        obs_mix = PhysicsStateObserver(spec)
        true_f_b, true_r_b = 0.24, 0.075
        for k in range(25):
            lf = 0.70 + 0.08 * (k % 3)
            ss = solve_rack_steady_state(spec, 24.0, 1.0, true_f_b, 26.0, lf, r_cond_delta_c_kw=true_r_b)
            self.assertTrue(ss.converged)
            snap_b = obs_mix.update({
                "timestamp": 2000.0 + k * 5.0,
                "t_sup_c": 24.0,
                "t_out_c": ss.t_out_c,
                "flow_lpm": spec.nom_flow_lpm,
                "dp_kpa": ss.dp_kpa,
                "t_j_c": ss.t_j_c,
                "t_hbm_c": ss.t_hbm_c,
                "p_it_kw": ss.q_total_kw,
                "t_amb_c": 26.0,
                "rh_pct": 48.0,
            })
        self.assertEqual(snap_b.dominant_degradation, "MIXED_DEGRADATION")
        self.assertLess(abs(snap_b.fouling_est - true_f_b), 0.02)
        self.assertLess(abs(snap_b.r_cond_delta_c_kw - true_r_b), 0.01)
        cal_live = obs_mix.to_calibrated_state()
        self.assertGreater(cal_live.fouling_est, 0.20)
        self.assertGreater(cal_live.r_cond_delta_c_kw, 0.06)

    def test_pod_mpc_16rack_12hr_performance_and_fold_margin(self) -> None:
        spec = RackModelSpec()
        cal = _default_calibrated_state(spec)
        hor = [
            PodHorizonStep(
                step_index=h,
                duration_hr=1.0,
                t_amb_c=20.0 + 10.0 * (0.5 - 0.5 * math.cos(2 * math.pi * h / 12.0)),
                rh_pct=50.0,
                pod_load_frac=1.0 if 3 <= h <= 9 else 0.78,
                tou_usd_kwh=0.26 if 5 <= h <= 8 else 0.09,
                burst_peak_frac=1.12 if 4 <= h <= 8 else None,
            )
            for h in range(12)
        ]
        mf16 = ManifoldSpec(n_racks=16, topology="z_type", branch_fouling_factors=tuple(0.04 + 0.01 * (i % 5) for i in range(16)))
        t0 = time.perf_counter()
        plan_buf = optimize_pod_mpc(spec, mf16, cal, hor, prev_t_sup_c=23.0, buffer_tank_kwh_per_c=12.0)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        plan_nobuf = optimize_pod_mpc(spec, mf16, cal, hor, prev_t_sup_c=23.0, buffer_tank_kwh_per_c=0.0)
        self.assertTrue(plan_buf.all_steps_safe)
        self.assertTrue(plan_nobuf.all_steps_safe)
        # Allow generous headroom on shared 2-vCPU CI runners while catching quadratic/cubic blowups
        self.assertLess(elapsed_ms, 12000.0)
        self.assertGreaterEqual(plan_buf.total_net_value_usd, plan_nobuf.total_net_value_usd)
        self.assertLessEqual(plan_buf.total_cooling_cost_usd, plan_nobuf.total_cooling_cost_usd)
        for d in plan_buf.decisions:
            self.assertGreater(d.fold_margin_pct, 30.0)

    def test_cowos_lateral_crosstalk_and_buffer_tank_arbitrage(self) -> None:
        # 2.5D CoWoS interposer lateral conductance narrows GPU-HBM4 gradient while keeping 1st Law exact
        spec_iso = RackModelSpec(r_interposer_cw=math.inf)
        spec_cw = RackModelSpec(r_interposer_cw=0.28)
        ss_iso = solve_rack_steady_state(spec_iso, 24.0, 1.0, 0.05, 26.0, 1.0)
        ss_cw = solve_rack_steady_state(spec_cw, 24.0, 1.0, 0.05, 26.0, 1.0)
        self.assertTrue(ss_iso.converged and ss_cw.converged)
        self.assertLess(ss_cw.first_law_rel_err, 1e-12)
        self.assertLess(abs(ss_cw.t_hbm_c - ss_cw.t_j_c), abs(ss_iso.t_hbm_c - ss_iso.t_j_c))

        res_cw = simulate_ai_burst(spec_cw, (BurstSegment(60.0, 1.0, "cowos_steady"),), 24.0, 1.0, 0.05, 26.0, dt_s=0.25, compute_safe_cap=False)
        self.assertLess(res_cw.first_law_rel_err, 1e-12)
        self.assertLess(abs(res_cw.peak_t_j_c - ss_cw.t_j_c), 1e-8)

        # High-ambient TOU peak tariff triggers real pre-cooling vs discharge arbitrage with buffer tank
        cal = _default_calibrated_state(spec_iso)
        mf8 = ManifoldSpec(n_racks=8, topology="z_type")
        hot_hor = [
            PodHorizonStep(
                step_index=h,
                duration_hr=1.0,
                t_amb_c=24.0 if h < 3 else (40.0 if h < 7 else 27.0),
                rh_pct=35.0,
                pod_load_frac=0.90,
                tou_usd_kwh=0.06 if h < 3 else (0.42 if h < 7 else 0.12),
            )
            for h in range(8)
        ]
        p_buf = optimize_pod_mpc(spec_iso, mf8, cal, hot_hor, prev_t_sup_c=23.0, actuation_penalty_usd_per_c2=0.02, buffer_tank_kwh_per_c=24.0)
        p_nobuf = optimize_pod_mpc(spec_iso, mf8, cal, hot_hor, prev_t_sup_c=23.0, actuation_penalty_usd_per_c2=0.02, buffer_tank_kwh_per_c=0.0)
        self.assertTrue(p_buf.all_steps_safe and p_nobuf.all_steps_safe)
        self.assertLess(p_buf.total_cooling_cost_usd, p_nobuf.total_cooling_cost_usd)

    def test_nvidia_mgx_v12_vr_nvl144_cad_digital_twin(self) -> None:
        self.assertEqual(MGX_CAD_PROVENANCE["source_assembly"], "MGX1-2_FANLESS_HPM_FULL_ASM")
        self.assertEqual(MGX_CAD_PROVENANCE["drawing_project"], "VR_NVL144")
        self.assertEqual(MGX_CAD_PROVENANCE["uqd08_span_mm"], 402.0)

        tray_ok = solve_mgx_tray_network(tray_flow_lpm=8.33, t_sup_c=24.0, tray_heat_kw=7.33)
        self.assertLess(tray_ok.kirchhoff_rel_err, 1e-11)
        self.assertLess(tray_ok.first_law_rel_err, 1e-11)
        self.assertEqual(len(tray_ok.drops), 8)
        self.assertEqual(tray_ok.diagnosed_bottleneck, "NOMINAL_BALANCED_MGX_V12")

        # Fouling single MQD-03 quick-disconnect drop (#3) must isolate drop #3 starvation cleanly
        tray_foul = solve_mgx_tray_network(drop_foulings=[0.0, 0.0, 0.0, 0.28, 0.0, 0.0, 0.0, 0.0])
        self.assertEqual(tray_foul.worst_drop_index, 3)
        self.assertEqual(tray_foul.diagnosed_bottleneck, "MQD03_DROP_3_FOULING_STARVATION")
        self.assertGreater(tray_foul.drop_maldistribution_ratio, 1.15)
        self.assertGreater(tray_foul.peak_coldplate_wall_c, tray_ok.peak_coldplate_wall_c)

        rack = solve_mgx_rack_3d_digital_twin(t_sup_c=24.0, rack_flow_frac=1.0, t_amb_c=28.0, load_frac=1.0)
        self.assertEqual(rack.n_trays, 18)
        self.assertLess(rack.peak_t_j_c, mgx_vr_nvl144_rack_spec().t_j_limit_c)
        self.assertLess(rack.structural_load_utilization_pct, 70.0)
        self.assertEqual(len(rack.cad_provenance_sha256), 64)


if __name__ == "__main__":
    unittest.main()
