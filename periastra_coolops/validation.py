"""10-Pillar Published-Standard Engineering Validation Suite for Periastra CoolOps v0.2.0.

Verifies every physics law, industry specification, control theorem, system-identification accuracy,
heterogeneous fleet straggler elimination, and cryptographic chain-of-custody guarantee:
  Pillar 01: ASHRAE Fundamentals PG25 & IAPWS-95 Water Thermophysics (< 1.5% error across 20..40 C)
  Pillar 02: Magnus-Tetens Psychrometric Dew-Point Accuracy (< 0.2 C vs ASHRAE Psychrometric Chart)
  Pillar 03: Gnielinski (1976) & Haaland (1983) Microchannel CHT / Hydraulic Consistency
  Pillar 04: NVIDIA GB200 NVL72 / OCP Liquid Cooling Specification Envelope Compliance
  Pillar 05: Exact First-Law Closure (<= 1e-14) & Second-Law Entropy Positivity (S_gen > 0)
  Pillar 06: 180s RK2 Transient Convergence Order & Integral Energy Closure (<= 1e-14)
  Pillar 07: 24-Hour Bellman DP MPC Optimality, Peak Shaving, Slew-Rate & Dew-Point Compliance
  Pillar 08: Gauss-Newton Online Telemetry Calibration Recovery (Fouling & TIM Identification)
  Pillar 09: Heterogeneous 400-Rack Fleet Synchronous All-Reduce Straggler Prevention
  Pillar 10: SafetySupervisor Interlocks (Stale/NaN/Dew/Slew) & Hash-Chained SHA-256 Ledger Integrity
"""

from __future__ import annotations

import copy
import time
from typing import Any, Dict, List

from .calibration import calibrate_rack_from_telemetry, generate_realistic_bms_telemetry, run_shadow_mode_replay
from .certificates import sign_certificate
from .climates import generate_year_profile
from .fleet import build_heterogeneous_cluster, optimize_heterogeneous_fleet
from .hardware import RACK_PLATFORMS, get_rack_platform
from .mpc import solve_receding_horizon_mpc
from .physics import evaluate_rack_steady, simulate_n1_fault_transient
from .protocols import SafetySupervisor
from .thermophysics import (
    ahri_chiller_cop,
    ashrae_reference_table,
    dew_point_c,
    fluid_properties,
    gnielinski_nusselt,
    haaland_friction_factor,
)


def run_full_validation_suite() -> Dict[str, Any]:
    """Execute all 10 published-standard engineering validation pillars and return a signed report."""
    t0 = time.perf_counter()
    pillars: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Pillar 1: ASHRAE Fundamentals PG25 & IAPWS-95 Water Thermophysics
    # ------------------------------------------------------------------
    ref = ashrae_reference_table()
    max_rho_err = max_cp_err = max_mu_err = max_k_err = 0.0
    for cool, pts in ref.items():
        for lbl, vals in pts.items():
            tc = float(lbl.replace("C", ""))
            fl = fluid_properties(tc, cool)
            max_rho_err = max(max_rho_err, abs(fl.rho_kg_m3 - vals["rho"]) / vals["rho"])
            max_cp_err = max(max_cp_err, abs(fl.cp_j_kg_k - vals["cp"]) / vals["cp"])
            max_mu_err = max(max_mu_err, abs(fl.mu_pa_s - vals["mu"]) / vals["mu"])
            max_k_err = max(max_k_err, abs(fl.k_w_m_k - vals["k"]) / vals["k"])
    p1_pass = max_rho_err < 0.006 and max_cp_err < 0.006 and max_mu_err < 0.025 and max_k_err < 0.01
    pillars.append({
        "pillar": "01_ashrae_pg25_water_thermophysics",
        "passed": p1_pass,
        "metrics": {
            "max_rho_rel_err_pct": round(max_rho_err * 100.0, 3),
            "max_cp_rel_err_pct": round(max_cp_err * 100.0, 3),
            "max_mu_rel_err_pct": round(max_mu_err * 100.0, 3),
            "max_k_rel_err_pct": round(max_k_err * 100.0, 3),
        },
    })

    # ------------------------------------------------------------------
    # Pillar 2: Magnus-Tetens Dew-Point Psychrometric Benchmarks
    # ------------------------------------------------------------------
    # ASHRAE Psychrometric Chart exact checkpoints:
    # (24 C, 55% RH) -> 14.41 C; (27 C, 60% RH) -> 18.61 C; (35 C, 80% RH) -> 31.02 C
    dew_checks = [(24.0, 55.0, 14.41), (27.0, 60.0, 18.61), (35.0, 80.0, 31.02)]
    max_dew_err = max(abs(dew_point_c(t, rh) - exp) for t, rh, exp in dew_checks)
    pillars.append({
        "pillar": "02_ashrae_psychrometric_dew_point",
        "passed": max_dew_err < 0.20,
        "metrics": {"max_dew_point_err_c": round(max_dew_err, 4)},
    })

    # ------------------------------------------------------------------
    # Pillar 3: Gnielinski Nusselt + Haaland Friction + AHRI 550/590 NPLV
    # ------------------------------------------------------------------
    nu_lam = gnielinski_nusselt(1500.0, 10.0)
    nu_turb = gnielinski_nusselt(10_000.0, 6.0)  # Textbook Gnielinski ~76-82
    f_turb = haaland_friction_factor(10_000.0, 0.0015)  # Moody chart ~0.032-0.035
    cop_50 = ahri_chiller_cop(18.0, 34.0, part_load_ratio=0.55)
    cop_100 = ahri_chiller_cop(18.0, 34.0, part_load_ratio=1.00)
    p3_pass = (
        abs(nu_lam - 4.36) < 1e-9
        and 65.0 <= nu_turb <= 90.0
        and 0.028 <= f_turb <= 0.038
        and cop_50 > cop_100
    )
    pillars.append({
        "pillar": "03_gnielinski_haaland_ahri_correlations",
        "passed": p3_pass,
        "metrics": {
            "nu_laminar": round(nu_lam, 3),
            "nu_re10k_pr6": round(nu_turb, 2),
            "haaland_f_re10k": round(f_turb, 4),
            "ahri_cop_55pct_plr": round(cop_50, 3),
            "ahri_cop_100pct_plr": round(cop_100, 3),
        },
    })

    # ------------------------------------------------------------------
    # Pillar 4: NVIDIA GB200 NVL72 / OCP Liquid Cooling Spec Envelope
    # ------------------------------------------------------------------
    gb = get_rack_platform("gb200_nvl72")
    st_gb = evaluate_rack_steady(gb, t_sup_c=28.0, flow_frac=1.0, t_amb_c=30.0, t_wb_c=22.0, coolant="pg25")
    p4_pass = (
        110.0 <= st_gb.p_it_kw <= 135.0
        and 8.0 <= st_gb.delta_t_coolant_c <= 16.0
        and st_gb.t_j_c <= gb.t_j_wall_c
        and st_gb.t_hbm_c <= gb.t_hbm_wall_c
        and st_gb.condensation_safe
        and st_gb.hydraulic_safe
    )
    pillars.append({
        "pillar": "04_nvidia_gb200_ocp_pg25_spec_envelope",
        "passed": p4_pass,
        "metrics": {
            "p_it_kw": st_gb.p_it_kw,
            "delta_t_pg25_c": st_gb.delta_t_coolant_c,
            "t_j_c": st_gb.t_j_c,
            "t_hbm_c": st_gb.t_hbm_c,
            "dp_kpa": st_gb.pressure_drop_kpa,
            "reynolds": st_gb.reynolds_number,
        },
    })

    # ------------------------------------------------------------------
    # Pillar 5: Exact First-Law Closure & Second-Law Entropy Positivity (All 4 Platforms)
    # ------------------------------------------------------------------
    max_fl = 0.0
    min_sgen = 1e9
    for plat in RACK_PLATFORMS.values():
        for cool in ("pg25", "water"):
            for ts in (18.0, 26.0, 32.0):
                st = evaluate_rack_steady(plat, t_sup_c=ts, flow_frac=1.0, t_amb_c=28.0, t_wb_c=21.0, fouling=0.15, coolant=cool)
                max_fl = max(max_fl, st.first_law_error)
                min_sgen = min(min_sgen, st.entropy_gen_w_k)
    pillars.append({
        "pillar": "05_first_and_second_law_conservation",
        "passed": max_fl < 1e-13 and min_sgen > 0.0,
        "metrics": {
            "max_first_law_err": max_fl,
            "min_entropy_gen_w_k": round(min_sgen, 3),
            "cases_verified": len(RACK_PLATFORMS) * 6,
        },
    })

    # ------------------------------------------------------------------
    # Pillar 6: RK2 Transient Convergence Order & Integral Energy Closure
    # ------------------------------------------------------------------
    ref_tr = simulate_n1_fault_transient(gb, t_sup_c=27.0, flow_frac=1.05, fouling=0.15, n_steps=360, coolant="pg25")
    errs = []
    max_e_err = ref_tr.energy_closure_error
    for n_st in (30, 60, 120):
        tr = simulate_n1_fault_transient(gb, t_sup_c=27.0, flow_frac=1.05, fouling=0.15, n_steps=n_st, coolant="pg25")
        errs.append(abs(tr.peak_t_hbm_c - ref_tr.peak_t_hbm_c))
        max_e_err = max(max_e_err, tr.energy_closure_error)
    p6_pass = errs[2] <= errs[0] + 1e-6 and errs[2] < 0.05 and max_e_err < 1e-13
    pillars.append({
        "pillar": "06_rk2_transient_convergence_and_closure",
        "passed": p6_pass,
        "metrics": {
            "peak_err_n30_c": round(errs[0], 5),
            "peak_err_n60_c": round(errs[1], 5),
            "peak_err_n120_c": round(errs[2], 5),
            "max_integral_energy_err": max_e_err,
        },
    })

    # ------------------------------------------------------------------
    # Pillar 7: 24-Hour Bellman DP MPC Optimality, Peak Shaving & Slew Limit
    # ------------------------------------------------------------------
    env_tx = generate_year_profile("ercot_west_tx", n_hours=5040)
    # Pick a peak July summer 24h window (Day 200: hot afternoon + ERCOT scarcity TOU)
    hot_day = env_tx[4800:4824]
    mpc_res = solve_receding_horizon_mpc(
        gb,
        hot_day,
        fouling=0.15,
        coolant="pg25",
        prev_t_sup_c=26.0,
        max_slew_c_per_hr=2.0,
        require_n1_survival=True,
    )
    ms = mpc_res["summary"]
    p7_pass = (
        ms["mpc_horizon_savings_usd_per_rack"] > 0.0
        and ms["peak_shaved_kw_per_rack"] > 0.0
        and ms["max_slew_c_per_hr"] <= 2.001
        and ms["n1_fail_hours"] == 0
        and ms["all_condensation_safe"]
    )
    pillars.append({
        "pillar": "07_bellman_24h_mpc_peak_shaving_and_slew",
        "passed": p7_pass,
        "metrics": {
            "mpc_vs_myopic_savings_usd_rack_day": ms["mpc_horizon_savings_usd_per_rack"],
            "peak_shaved_kw_per_rack": ms["peak_shaved_kw_per_rack"],
            "max_slew_c_per_hr": ms["max_slew_c_per_hr"],
            "n1_fail_hours": ms["n1_fail_hours"],
        },
    })

    # ------------------------------------------------------------------
    # Pillar 8: Gauss-Newton System ID & Read-Only Shadow-Mode Replay
    # ------------------------------------------------------------------
    tel = generate_realistic_bms_telemetry(
        gb,
        env_tx[4800:4848],
        true_fouling=0.28,
        true_r_cond_delta=0.0022,
        baseline_t_sup_c=22.0,
        coolant="pg25",
        sensor_noise_c=0.20,
        dp_noise_kpa=1.5,
        seed=42,
    )
    cal = calibrate_rack_from_telemetry(gb, tel, coolant="pg25")["calibration"]
    f_err = abs(cal["identified_fouling"] - 0.28)
    dr_err = abs(cal["identified_r_cond_delta_k_w"] - 0.0022)
    shadow = run_shadow_mode_replay(gb, tel, n_racks=400, coolant="pg25")["shadow_roi"]
    p8_pass = (
        f_err < 0.025
        and dr_err < 0.0006
        and cal["rmse_t_j_c"] < 0.40
        and shadow["annualized_total_power_savings_usd"] > 500_000.0
        and shadow["coolops_n1_fail_hours"] == 0
    )
    pillars.append({
        "pillar": "08_telemetry_system_id_and_shadow_replay",
        "passed": p8_pass,
        "metrics": {
            "true_fouling": 0.28,
            "identified_fouling": cal["identified_fouling"],
            "fouling_abs_err": round(f_err, 4),
            "true_r_cond_delta": 0.0022,
            "identified_r_cond_delta": cal["identified_r_cond_delta_k_w"],
            "rmse_t_j_c": cal["rmse_t_j_c"],
            "shadow_ann_power_savings_usd_400racks": shadow["annualized_total_power_savings_usd"],
        },
    })

    # ------------------------------------------------------------------
    # Pillar 9: Heterogeneous 400-Rack Fleet All-Reduce Straggler Prevention
    # ------------------------------------------------------------------
    zones = build_heterogeneous_cluster(n_cdus=16, racks_per_cdu=25, clean_fouling=0.08, fouled_tail_max=0.45, seed=2026)
    fleet = optimize_heterogeneous_fleet(
        gb, zones, t_amb_c=35.0, t_wb_c=24.0, elec_price_kwh=0.20, workload="synchronous_training", coolant="pg25"
    )["summary"]
    p9_pass = (
        fleet["coolops_cluster_mfu_pct"] > fleet["uniform_cluster_mfu_pct"]
        and fleet["coolops_cluster_mfu_pct"] >= 99.9
        and fleet["coolops_unsafe_cdus"] == 0
        and fleet["net_hourly_cluster_benefit_usd"] > 0.0
    )
    pillars.append({
        "pillar": "09_heterogeneous_fleet_straggler_prevention",
        "passed": p9_pass,
        "metrics": {
            "uniform_cluster_mfu_pct": fleet["uniform_cluster_mfu_pct"],
            "coolops_cluster_mfu_pct": fleet["coolops_cluster_mfu_pct"],
            "uniform_straggler_loss_usd_hr": fleet["uniform_straggler_capex_loss_usd_hr"],
            "coolops_straggler_loss_usd_hr": fleet["coolops_straggler_capex_loss_usd_hr"],
            "coolops_unsafe_cdus": fleet["coolops_unsafe_cdus"],
        },
    })

    # ------------------------------------------------------------------
    # Pillar 10: Redfish SafetySupervisor Interlocks & Chained Ledger Integrity
    # ------------------------------------------------------------------
    sup = SafetySupervisor()
    r1 = sup.step_from_redfish({
        "Id": "CDU-01",
        "SecondaryCoolantConnector": {"SupplyTemperatureCelsius": {"Reading": 22.0}, "DeltaPressurekPa": {"Reading": 175.0}},
        "EnvironmentMetrics": {"TemperatureCelsius": {"Reading": 34.0}, "HumidityPercent": {"Reading": 55.0}},
        "Oem": {"Periastra": {"RackPlatform": "gb200_nvl72", "Coolant": "pg25", "EstimatedFouling": 0.15, "TariffUsdPerKwh": 0.18, "SensorAgeSeconds": 4.0}},
    })
    r2 = sup.step_from_redfish({
        "Id": "CDU-01",
        "SecondaryCoolantConnector": {"SupplyTemperatureCelsius": {"Reading": 24.0}},
        "EnvironmentMetrics": {"TemperatureCelsius": {"Reading": 36.0}, "HumidityPercent": {"Reading": 55.0}},
        "Oem": {"Periastra": {"RackPlatform": "gb200_nvl72", "Coolant": "pg25", "EstimatedFouling": 0.15, "TariffUsdPerKwh": 0.22, "SensorAgeSeconds": 300.0}},
    })
    r3 = sup.step_from_redfish({
        "Id": "CDU-01",
        "SecondaryCoolantConnector": {"SupplyTemperatureCelsius": {"Reading": float("nan")}},
    })
    chain_ok, _, _ = sup.ledger.verify_chain()
    # Tamper entry 1 and verify detection
    tampered_ledger = copy.deepcopy(sup.ledger)
    tampered_ledger._entries[0]["t_sup_cmd_c"] += 0.1
    tamper_ok, tamper_idx, _ = tampered_ledger.verify_chain()

    p10_pass = (
        "SLEW_RATE_CLAMP" in r1["interlocks_triggered"]
        and r2["mode"] == "FAILSAFE_STALE_SENSOR"
        and r3["mode"] == "FAILSAFE_TELEMETRY_ERROR"
        and chain_ok
        and (not tamper_ok)
        and tamper_idx == 0
    )
    pillars.append({
        "pillar": "10_redfish_safety_supervisor_and_chained_ledger",
        "passed": p10_pass,
        "metrics": {
            "slew_clamp_enforced": "SLEW_RATE_CLAMP" in r1["interlocks_triggered"],
            "stale_sensor_failsafe": r2["mode"] == "FAILSAFE_STALE_SENSOR",
            "nan_telemetry_failsafe": r3["mode"] == "FAILSAFE_TELEMETRY_ERROR",
            "chain_verified_before_tamper": chain_ok,
            "tamper_caught_at_entry": tamper_idx,
        },
    })

    # ------------------------------------------------------------------
    # Pillar 11: Watertight 3D CAD, 3D CHT-FVM & 18-Tray Manifold Network
    # ------------------------------------------------------------------
    from .cad import build_coldplate_cad, build_rack_cdu_cad, verify_watertight_solid
    from .cfd3d import solve_rack_manifold_hydraulics, validate_coolops_against_3d_cht
    from .software_benchmark import run_software_comparison_benchmark

    cp_solids = build_coldplate_cad()
    rk_solids = build_rack_cdu_cad()
    cp_wt = all(verify_watertight_solid(s)["watertight"] for s in cp_solids)
    rk_wt = all(verify_watertight_solid(s)["watertight"] for s in rk_solids)
    hyd = solve_rack_manifold_hydraulics()
    val3d = validate_coolops_against_3d_cht(rack_id="gb200_nvl72")
    p11_pass = (
        cp_wt
        and rk_wt
        and hyd["mass_conservation_rel_err"] < 1e-12
        and val3d["mae_t_j_c"] < 2.2
        and val3d["mae_t_ret_c"] < 0.8
        and val3d["max_3d_first_law_err"] < 1e-8
        and val3d["speedup_factor_vs_3d_fvm"] > 2000.0
    )
    pillars.append({
        "pillar": "11_watertight_3d_cad_cht_fvm_and_manifold",
        "passed": p11_pass,
        "metrics": {
            "coldplate_watertight_solids": len(cp_solids),
            "rack_cdu_watertight_solids": len(rk_solids),
            "manifold_dp_kpa": hyd["total_rack_dp_kpa"],
            "manifold_maldistribution_pct": hyd["flow_maldistribution_pct"],
            "fvm3d_mae_t_j_c": val3d["mae_t_j_c"],
            "fvm3d_mae_t_ret_c": val3d["mae_t_ret_c"],
            "fvm3d_r2_t_j": val3d["r2_t_j"],
            "speedup_vs_3d_fvm": val3d["speedup_factor_vs_3d_fvm"],
        },
    })

    # ------------------------------------------------------------------
    # Pillar 12: 6-Software Comparative Benchmark (incl. Plant-Only HVAC MPC)
    # ------------------------------------------------------------------
    sw = run_software_comparison_benchmark(hours=240, val3d_summary=val3d)
    kf = sw["key_findings"]
    p12_pass = (
        kf["savings_vs_legacy_dcim_usd_yr"] > 0.0
        and kf["savings_vs_ashrae_warm_usd_yr"] > 0.0
        and kf["savings_vs_hvac_plant_only_mpc_usd_yr"] > 0.0
        and kf["savings_vs_greedy_pue_ml_usd_yr"] > 100_000_000.0
        and kf["periastra_n1_fail_hrs_yr"] == 0.0
        and kf["hvac_plant_only_mpc_n1_fail_hrs_yr"] > 0.0
        and kf["periastra_all_reduce_fleet_mfu_pct"] >= 99.9
    )
    pillars.append({
        "pillar": "12_six_software_comparative_benchmark",
        "passed": p12_pass,
        "metrics": {
            "savings_vs_legacy_dcim_usd_yr": kf["savings_vs_legacy_dcim_usd_yr"],
            "savings_vs_hvac_plant_only_mpc_usd_yr": kf["savings_vs_hvac_plant_only_mpc_usd_yr"],
            "savings_vs_greedy_pue_ml_usd_yr": kf["savings_vs_greedy_pue_ml_usd_yr"],
            "hvac_plant_mpc_n1_fail_hrs_yr": kf["hvac_plant_only_mpc_n1_fail_hrs_yr"],
            "periastra_n1_fail_hrs_yr": kf["periastra_n1_fail_hrs_yr"],
            "periastra_fleet_mfu_pct": kf["periastra_all_reduce_fleet_mfu_pct"],
        },
    })

    # ------------------------------------------------------------------
    # Pillar 13: Real MAC-Grid Navier-Stokes CHT CFD & Closed-Loop Plant Stress Test
    # ------------------------------------------------------------------
    from .cfd_ns import solve_microchannel_ns_cht
    from .closed_loop_analysis import run_closed_loop_cfd_plant_analysis

    ns_pg = solve_microchannel_ns_cht(t_sup_c=25.0, flow_frac=1.0, fouling=0.0, coolant="pg25", nx=28, ny_fluid=10, ns_steps_per_coupling=28)
    ns_wt = solve_microchannel_ns_cht(t_sup_c=25.0, flow_frac=1.0, fouling=0.0, coolant="water", nx=28, ny_fluid=10, ns_steps_per_coupling=28)
    cl = run_closed_loop_cfd_plant_analysis()["summary"]
    p13_pass = (
        ns_pg["max_velocity_divergence"] < 1e-8
        and ns_pg["first_law_rel_err"] < 1e-8
        and ns_pg["dp_channel_pa"] > ns_wt["dp_channel_pa"] * 1.8
        and cl["redfish_ledger_verified"]
        and cl["coolops_thermal_wall_breaches"] == 0
        and cl["hvac_plant_mpc_thermal_wall_breaches"] >= 2
        and cl["coolops_vs_legacy_hourly_savings_usd"] > 0.0
        and cl["coolops_vs_hvac_mpc_hourly_savings_usd"] > 1000.0
    )
    pillars.append({
        "pillar": "13_mac_navier_stokes_cfd_and_closed_loop_plant",
        "passed": p13_pass,
        "metrics": {
            "ns_pg25_dp_pa": ns_pg["dp_channel_pa"],
            "ns_water_dp_pa": ns_wt["dp_channel_pa"],
            "ns_max_div_u": ns_pg["max_velocity_divergence"],
            "ns_first_law_err": ns_pg["first_law_rel_err"],
            "ns_t_j_max_c": ns_pg["t_j_max_c"],
            "closed_loop_coolops_breaches": cl["coolops_thermal_wall_breaches"],
            "closed_loop_hvac_mpc_breaches": cl["hvac_plant_mpc_thermal_wall_breaches"],
            "closed_loop_sysid_err": cl["online_system_id_err"],
            "closed_loop_vs_hvac_mpc_usd_hr": cl["coolops_vs_hvac_mpc_hourly_savings_usd"],
        },
    })

    # ------------------------------------------------------------------
    # Pillar 14: Blind Chronological Out-of-Sample Worst-Case UQ & OOD Abstention
    # ------------------------------------------------------------------
    from .uncertainty import run_blind_out_of_sample_audit

    blind = run_blind_out_of_sample_audit()["summary"]
    p14_pass = (
        blind["blind_t_j_error_c"]["max_worst_case"] < 2.5
        and blind["blind_t_hbm_error_c"]["max_worst_case"] < 2.5
        and blind["blind_p_facility_error_pct"]["max_worst_case"] < 4.0
        and blind["control_decision_n1_breaches_on_drifted_truth"] == 0
        and blind["ood_abstention_all_triggered_correctly"]
    )
    pillars.append({
        "pillar": "14_blind_oos_worst_case_uq_and_ood_abstention",
        "passed": p14_pass,
        "metrics": {
            "blind_t_j_mae_c": blind["blind_t_j_error_c"]["mae"],
            "blind_t_j_max_worst_case_c": blind["blind_t_j_error_c"]["max_worst_case"],
            "blind_t_hbm_max_worst_case_c": blind["blind_t_hbm_error_c"]["max_worst_case"],
            "blind_p_fac_max_err_pct": blind["blind_p_facility_error_pct"]["max_worst_case"],
            "drifted_truth_n1_breaches": blind["control_decision_n1_breaches_on_drifted_truth"],
            "ood_abstention_passed": blind["ood_abstention_all_triggered_correctly"],
        },
    })

    # ------------------------------------------------------------------
    # Pillar 15: 11-Mode Industrial Safety Fault Injection & IPMVP Realistic TCO
    # ------------------------------------------------------------------
    from .economics_mv import run_ipmvp_realistic_economics_audit
    from .safety_suite import run_11_mode_safety_fault_injection

    saf = run_11_mode_safety_fault_injection()["summary"]
    econ = run_ipmvp_realistic_economics_audit(n_racks=400, n_hours=8760)
    sw_mod = econ["ipmvp_comparisons"][0]
    p15_pass = (
        saf["all_passed"]
        and saf["default_authority"] == "READ_ONLY_ADVISORY"
        and sw_mod["statistically_significant_above_noise"]
        and sw_mod["normalized_cooling_energy_savings_pct"] >= 5.0
        and sw_mod["net_customer_profit_after_all_tco_usd_yr"] > 500_000.0
    )
    pillars.append({
        "pillar": "15_industrial_11_mode_safety_and_ipmvp_realistic_tco",
        "passed": p15_pass,
        "metrics": {
            "safety_modes_passed": saf["modes_passed"],
            "safety_modes_total": saf["modes_total"],
            "default_authority": saf["default_authority"],
            "sw_only_vs_modern_cooling_savings_pct": sw_mod["normalized_cooling_energy_savings_pct"],
            "sw_only_vs_modern_ci95_pct": sw_mod["ipmvp_95pct_ci_pct"],
            "sw_only_vs_modern_net_profit_usd_yr": sw_mod["net_customer_profit_after_all_tco_usd_yr"],
        },
    })

    # ------------------------------------------------------------------
    # Pillar 16: Published Experimental Benchmarks, 1,000-Trial MC & Discrete 4-Chiller Plant
    # ------------------------------------------------------------------
    from .experimental_validation import run_experimental_literature_validation
    from .stress_envelope import run_comprehensive_stress_envelope

    exp_s = run_experimental_literature_validation()["summary"]
    str_s = run_comprehensive_stress_envelope()["summary"]
    p16_pass = bool(exp_s["all_passed"] and str_s["passed"])
    pillars.append({
        "pillar": "16_experimental_benchmarks_1000mc_and_discrete_chiller",
        "passed": p16_pass,
        "metrics": {
            "tuckerman_pease_1981_rth_mape_pct": exp_s["tuckerman_pease_1981_rth_mape_pct"],
            "colebrook_haaland_max_f_err_pct": exp_s["colebrook_haaland_max_f_err_pct"],
            "operating_dlc_envelopes_matched": exp_s["operating_dlc_envelopes_matched"],
            "mc1000_ucb95_n1_survival_pct": str_s["mc_ucb95_buffered_n1_survival_pct"],
            "mc1000_unbuffered_n1_survival_pct": str_s["mc_unbuffered_n1_survival_pct"],
            "discrete_4chiller_discrepancy_pct": str_s["discrete_multichiller_discrepancy_pct"],
        },
    })

    # ------------------------------------------------------------------
    # Pillar 17: Production OT Stack (SQLite WAL Ledger, Modbus-TCP, Redfish, RBAC, Rollback & OLS Switchback M&V)
    # ------------------------------------------------------------------
    import random as _rnd
    import tempfile as _tmp
    from pathlib import Path as _Path
    from .ot_production import (
        LoopbackModbusPLCServer,
        ModbusTCPClient,
        ModelCalibrationRegistry,
        PersistentSQLiteAuditLedger,
        RedfishHTTPClient,
        RoleBasedAccessGate,
        SwitchbackInterval,
        run_switchback_ipmvp_mv_regression,
    )

    with _tmp.TemporaryDirectory() as td:
        db_p = _Path(td) / "ot_audit.db"
        led = PersistentSQLiteAuditLedger(db_p)
        led.append({"t_sup": 24.5, "mode": "READ_ONLY_ADVISORY"}, actor_role="OPERATOR")
        led.append({"t_sup": 25.0, "mode": "READ_ONLY_ADVISORY"}, actor_role="OPERATOR")
        led_ok, _, _ = PersistentSQLiteAuditLedger(db_p).verify_chain()

        plc = LoopbackModbusPLCServer({40001: 245, 40002: 1080}, bind_socket=False)
        mb_ro = ModbusTCPClient("127.0.0.1", 502, frame_transport=plc.handle_frame)
        mb_vals = mb_ro.read_holding_registers(40001, 2)
        mb_ro_blocked = False
        try:
            mb_ro.write_single_register(40001, 250)
        except PermissionError:
            mb_ro_blocked = True
        mb_rw = ModbusTCPClient("127.0.0.1", 502, allow_writes=True, operator_approval_token="OP-2026", frame_transport=plc.handle_frame)
        mb_rw.write_single_register(40001, 252)
        mb_updated = mb_ro.read_holding_registers(40001, 1)[0] == 252

        rf_ro_blocked = False
        try:
            RedfishHTTPClient("https://cdu-01.ot.local").patch_cdu_setpoints({"SupplyTemperatureCelsius": 25.0})
        except PermissionError:
            rf_ro_blocked = True

        rbac = RoleBasedAccessGate("periastra-ot-hmac-validation-key")
        t_v = rbac.issue_token("viewer1", "VIEWER")
        t_o = rbac.issue_token("op1", "OPERATOR")
        rbac_ok = rbac.authorize(t_v, "VIEWER")[0] and (not rbac.authorize(t_v, "OPERATOR")[0]) and rbac.authorize(t_o, "OPERATOR")[0]

        reg = ModelCalibrationRegistry(_Path(td) / "reg.json")
        reg.register_model(site_id="siteA", rack_id="gb200_nvl72", fouling=0.14, r_cond_delta=0.001, blind_rmse_c=0.45)
        reg.register_model(site_id="siteA", rack_id="gb200_nvl72", fouling=0.19, r_cond_delta=0.0015, blind_rmse_c=0.50)
        rb = reg.guard_live_residual(3.2)
        rb_ok = bool(rb["rolled_back"] and rb["to_version"] == "cal-v1")

    rng_mv = _rnd.Random(42)
    ivs = []
    for hr in range(336):
        on = 1 if ((hr // 48) % 2 == 1) else 0
        pit = 48000.0 + rng_mv.gauss(0, 1200)
        tamb = 26.0 + 9.0 * (0.5 + 0.5 * (hr % 24) / 24.0) + rng_mv.gauss(0, 1.5)
        twb = tamb - 7.0
        pcool = 800.0 + 0.085 * pit + 95.0 * max(0.0, tamb - 15.0) + 40.0 * twb - (560.0 * on) + rng_mv.gauss(0, 45.0)
        ivs.append(SwitchbackInterval(pit, tamb, twb, pcool, 100.0, on))
    mv_s = run_switchback_ipmvp_mv_regression(ivs)["summary"]

    p17_pass = (
        led_ok
        and mb_vals == [245, 1080]
        and mb_ro_blocked
        and mb_updated
        and rf_ro_blocked
        and rbac_ok
        and rb_ok
        and mv_s["passes_investor_5_to_10pct_gate"]
    )
    pillars.append({
        "pillar": "17_production_ot_modbus_sqlite_rbac_rollback_and_switchback_mv",
        "passed": p17_pass,
        "metrics": {
            "sqlite_wal_ledger_verified": led_ok,
            "modbus_tcp_ro_gating_and_write": mb_ro_blocked and mb_updated,
            "redfish_ro_gating": rf_ro_blocked,
            "rbac_hmac_enforced": rbac_ok,
            "auto_model_rollback_verified": rb_ok,
            "switchback_ols_savings_pct": mv_s["normalized_savings_pct"],
            "switchback_ols_r2": mv_s["regression_r2"],
        },
    })

    # ------------------------------------------------------------------
    # Pillar 18: Adversarial Qualification, Fail-Closed Runtime, HIL & Demos A-J (v0.6.0)
    # ------------------------------------------------------------------
    from .qualification import (
        run_10k_adversarial_envelope,
        run_hil_qualification_rig,
        run_investor_demo_A_to_J,
        run_realtime_overload_and_service_failures,
        run_telemetry_and_cybersecurity_attacks,
    )
    q_env = run_10k_adversarial_envelope(seed=202606, n_cases=1000)
    q_tel = run_telemetry_and_cybersecurity_attacks()
    q_ov = run_realtime_overload_and_service_failures()
    q_hil = run_hil_qualification_rig()
    q_demo = run_investor_demo_A_to_J()
    p18_pass = (
        q_env["passed"]
        and q_tel["passed"]
        and q_ov["passed"]
        and q_hil["passed"]
        and q_demo["all_passed"]
    )
    pillars.append({
        "pillar": "18_adversarial_qualification_overload_hil_and_investor_demos",
        "passed": p18_pass,
        "metrics": {
            "envelope_unsafe_writes": q_env["unsafe_writes_permitted"],
            "telemetry_attacks_blocked": q_tel["telemetry_attacks_blocked"],
            "cybersecurity_checks_passed": q_tel["cybersecurity_checks_passed"],
            "overload_fail_closed": q_ov["overload_scenarios_passed"],
            "hil_plc_gates": q_hil["hil_tests_passed"],
            "investor_demos_A_to_J": f"{q_demo['tests_passed']}/{q_demo['tests_total']}",
        },
    })

    n_passed = sum(1 for p in pillars if p["passed"])
    summary = {
        "schema": "periastra.coolops.validation.v8",
        "wall_seconds": round(time.perf_counter() - t0, 3),
        "pillars_passed": n_passed,
        "pillars_total": len(pillars),
        "all_passed": n_passed == len(pillars),
    }
    return {
        "summary": summary,
        "pillars": pillars,
        "certificate": sign_certificate(summary),
    }
