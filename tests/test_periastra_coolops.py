"""Comprehensive Enterprise Unit, Physics, MPC, Calibration, Fleet, Redfish & Concurrency Test Suite."""

from __future__ import annotations

import copy
import tempfile
import threading
import unittest
from pathlib import Path

from periastra_coolops import (
    ChainedAuditLedger,
    IndustrialSafetyConfig,
    IndustrialSafetyGuard,
    LoopbackModbusPLCServer,
    ModbusTCPClient,
    ModelCalibrationRegistry,
    PersistentSQLiteAuditLedger,
    ProductionTelemetryValidator,
    RealTimeControlRuntime,
    RedfishHTTPClient,
    RoleBasedAccessGate,
    SafetySupervisor,
    SwitchbackInterval,
    build_heterogeneous_cluster,
    calibrate_rack_from_telemetry,
    dew_point_c,
    evaluate_ood_abstention,
    evaluate_rack_steady,
    export_full_cad_package,
    fluid_properties,
    generate_realistic_bms_telemetry,
    generate_year_profile,
    get_rack_platform,
    load_bms_telemetry_csv,
    load_epw_weather,
    minimum_condensation_safe_tsup,
    optimize_heterogeneous_fleet,
    optimize_single_hour,
    render_cad_validation_html,
    render_executive_html_report,
    run_10k_adversarial_envelope,
    run_11_mode_safety_fault_injection,
    run_3grid_gci_study,
    run_adversarial_blind_suite,
    run_blind_out_of_sample_audit,
    run_campus_audit,
    run_closed_loop_cfd_plant_analysis,
    run_closed_loop_stability_campaign,
    run_combined_multifault_campaign,
    run_comprehensive_stress_envelope,
    run_experimental_literature_validation,
    run_full_validation_suite,
    run_hil_qualification_rig,
    run_investor_demo_A_to_J,
    run_ipmvp_realistic_economics_audit,
    run_ns_cfd_3grid_gci,
    run_physical_model_attacks,
    run_realtime_overload_and_service_failures,
    run_rom_uncertainty_qualification,
    run_shadow_mode_replay,
    run_software_comparison_benchmark,
    run_switchback_ipmvp_mv_regression,
    run_telemetry_and_cybersecurity_attacks,
    sign_certificate,
    simulate_n1_fault_transient,
    solve_microchannel_ns_cht,
    solve_rack_manifold_hydraulics,
    solve_receding_horizon_mpc,
    validate_coolops_against_3d_cht,
    verify_certificate,
)
from periastra_coolops.server import (
    get_rbac_gate,
    handle_audit_request,
    handle_fleet_request,
    handle_mpc_request,
    handle_optimize_hour_request,
    handle_redfish_step_request,
    prometheus_metrics_text,
)


class TestPeriastraCoolOpsEnterprise(unittest.TestCase):
    def test_01_full_18_pillar_published_validation_suite(self) -> None:
        rep = run_full_validation_suite()
        self.assertTrue(rep["summary"]["all_passed"], f"Failed pillars: {[p for p in rep['pillars'] if not p['passed']]}")
        self.assertEqual(rep["summary"]["pillars_passed"], 18)
        ok, _, _ = verify_certificate(rep["certificate"])
        self.assertTrue(ok)

    def test_02_pg25_vs_water_thermophysics_and_dew_point_guard(self) -> None:
        pg = fluid_properties(30.0, "pg25")
        wt = fluid_properties(30.0, "water")
        # PG25 has >2x higher viscosity and ~6% lower cp than pure water
        self.assertGreater(pg.mu_pa_s / wt.mu_pa_s, 2.0)
        self.assertLess(pg.cp_j_kg_k, wt.cp_j_kg_k)
        # Dew point check
        td = dew_point_c(24.0, 55.0)
        self.assertAlmostEqual(td, 14.41, delta=0.15)
        t_min = minimum_condensation_safe_tsup(24.0, 55.0, 2.0)
        self.assertGreater(t_min, 16.0)
        # Setting T_sup below dew limit flags condensation_safe = False
        gb = get_rack_platform("gb200_nvl72")
        st_wet = evaluate_rack_steady(gb, t_sup_c=14.0, flow_frac=1.0, whitespace_t_c=24.0, whitespace_rh_pct=55.0)
        self.assertFalse(st_wet.condensation_safe)
        self.assertFalse(st_wet.thermal_safe)

    def test_03_all_four_platforms_first_and_second_law_closure(self) -> None:
        for rid in ("gb200_nvl72", "h200_hgx", "amd_mi355x_dlc", "rubin_ultra_180"):
            plat = get_rack_platform(rid)
            st = evaluate_rack_steady(plat, t_sup_c=26.0, flow_frac=1.05, t_amb_c=30.0, t_wb_c=22.0, fouling=0.15)
            self.assertTrue(st.converged)
            self.assertLess(st.first_law_error, 1e-13)
            self.assertGreater(st.entropy_gen_w_k, 0.0)
            self.assertGreaterEqual(st.water_l_hr, 0.0)
            self.assertGreaterEqual(st.wue_l_kwh, 0.0)

    def test_04_rk2_transient_pump_trip_and_chiller_loss(self) -> None:
        gb = get_rack_platform("gb200_nvl72")
        tr_safe = simulate_n1_fault_transient(gb, t_sup_c=27.0, flow_frac=1.05, fouling=0.15, fault_type="cdu_pump_trip")
        self.assertTrue(tr_safe.survived)
        self.assertLess(tr_safe.energy_closure_error, 1e-13)
        tr_unsafe = simulate_n1_fault_transient(gb, t_sup_c=34.0, flow_frac=0.85, fouling=0.25, fault_type="combined_n1")
        self.assertFalse(tr_unsafe.survived)
        self.assertIsNotNone(tr_unsafe.first_violation_s)

    def test_05_bellman_24h_mpc_respects_slew_dew_and_n1(self) -> None:
        gb = get_rack_platform("gb200_nvl72")
        env = generate_year_profile("ercot_west_tx", n_hours=4848)[4800:4824]
        res = solve_receding_horizon_mpc(gb, env, fouling=0.15, prev_t_sup_c=25.0, max_slew_c_per_hr=2.0)
        s = res["summary"]
        self.assertEqual(s["n1_fail_hours"], 0)
        self.assertLessEqual(s["max_slew_c_per_hr"], 2.001)
        self.assertTrue(s["all_condensation_safe"])
        self.assertGreater(s["mpc_horizon_savings_usd_per_rack"], 0.0)
        ok, _, _ = verify_certificate(res["certificate"])
        self.assertTrue(ok)

    def test_06_telemetry_calibration_and_csv_epw_loaders(self) -> None:
        gb = get_rack_platform("gb200_nvl72")
        env = generate_year_profile("ercot_west_tx", n_hours=4848)[4800:4848]
        tel = generate_realistic_bms_telemetry(gb, env, true_fouling=0.31, true_r_cond_delta=0.0019, seed=19)
        cal = calibrate_rack_from_telemetry(gb, tel)["calibration"]
        self.assertLess(abs(cal["identified_fouling"] - 0.31), 0.025)
        self.assertLess(abs(cal["identified_r_cond_delta_k_w"] - 0.0019), 0.0005)
        self.assertLess(cal["rmse_t_j_c"], 0.40)

        with tempfile.TemporaryDirectory() as td:
            csv_p = Path(td) / "bms.csv"
            lines = ["timestamp,t_amb_c,rh_pct,elec_price_kwh,t_sup_c,flow_frac,power_cap_frac,t_j_obs_c,t_hbm_obs_c,t_out_obs_c,dp_obs_kpa,p_facility_obs_kw"]
            for o in tel[:8]:
                lines.append(
                    f"{o.timestamp},{o.t_amb_c},{o.rh_pct},{o.elec_price_kwh},{o.t_sup_c},{o.flow_frac},"
                    f"{o.power_cap_frac},{o.t_j_obs_c},{o.t_hbm_obs_c},{o.t_out_obs_c},{o.dp_obs_kpa},{o.p_facility_obs_kw}"
                )
            csv_p.write_text("\n".join(lines), encoding="utf-8")
            loaded = load_bms_telemetry_csv(csv_p)
            self.assertEqual(len(loaded), 8)

            epw_p = Path(td) / "site.epw"
            epw_lines = [f"HEADER_{i}" for i in range(8)]
            for h in range(24):
                epw_lines.append(f"2026,7,15,{h+1},0,_,{26.0 + 4.0 * (h % 6)},15.0,55.0")
            epw_p.write_text("\n".join(epw_lines), encoding="utf-8")
            epw_env = load_epw_weather(epw_p)
            self.assertEqual(len(epw_env), 24)

    def test_07_shadow_mode_replay_proves_savings_and_zero_n1_fails(self) -> None:
        gb = get_rack_platform("gb200_nvl72")
        env = generate_year_profile("ercot_west_tx", n_hours=4848)[4800:4848]
        tel = generate_realistic_bms_telemetry(gb, env, true_fouling=0.22, baseline_t_sup_c=22.0, seed=55)
        rep = run_shadow_mode_replay(gb, tel, n_racks=400)
        s = rep["shadow_roi"]
        self.assertGreater(s["annualized_total_power_savings_usd"], 500_000.0)
        self.assertEqual(s["coolops_n1_fail_hours"], 0)
        ok, _, _ = verify_certificate(rep["certificate"])
        self.assertTrue(ok)

    def test_08_heterogeneous_fleet_eliminates_all_reduce_stragglers(self) -> None:
        gb = get_rack_platform("gb200_nvl72")
        zones = build_heterogeneous_cluster(n_cdus=16, racks_per_cdu=25, fouled_tail_max=0.45)
        flt = optimize_heterogeneous_fleet(gb, zones, t_amb_c=35.0, t_wb_c=24.0, workload="synchronous_training")
        s = flt["summary"]
        self.assertGreater(s["coolops_cluster_mfu_pct"], s["uniform_cluster_mfu_pct"])
        self.assertGreaterEqual(s["coolops_cluster_mfu_pct"], 99.9)
        self.assertEqual(s["coolops_unsafe_cdus"], 0)

    def test_09_redfish_supervisor_interlocks_and_hash_chain_tamper_detection(self) -> None:
        sup = SafetySupervisor()
        r1 = sup.step_from_redfish({
            "Id": "CDU-04",
            "SecondaryCoolantConnector": {"SupplyTemperatureCelsius": {"Reading": 22.0}},
            "EnvironmentMetrics": {"TemperatureCelsius": {"Reading": 35.0}, "HumidityPercent": {"Reading": 55.0}},
            "Oem": {"Periastra": {"RackPlatform": "amd_mi355x_dlc", "Coolant": "pg25", "EstimatedFouling": 0.15, "TariffUsdPerKwh": 0.20, "SensorAgeSeconds": 3.0}},
        })
        self.assertIn("redfish_patch", r1["commands"])
        self.assertIn("40001_t_sup_setpoint_c_x10", r1["commands"]["modbus_holding_registers"])
        self.assertIn("SLEW_RATE_CLAMP", r1["interlocks_triggered"])
        ok, _, _ = sup.ledger.verify_chain()
        self.assertTrue(ok)

        # Tamper middle entry in chain -> must fail verification
        sup.step_from_redfish({"Id": "CDU-04", "Oem": {"Periastra": {"SensorAgeSeconds": 999.0}}})
        bad = copy.deepcopy(sup.ledger)
        bad._entries[0]["t_sup_cmd_c"] = 99.9
        ok_bad, idx_bad, _ = bad.verify_chain()
        self.assertFalse(ok_bad)
        self.assertEqual(idx_bad, 0)

    def test_10_campus_audit_and_boardroom_html_report(self) -> None:
        aud = run_campus_audit(rack_id="gb200_nvl72", hub_id="apac_singapore", n_racks=400, fouling=0.15, n_hours=168)
        roi = aud["executive_roi"]
        self.assertGreater(roi["power_bill_savings_vs_legacy_usd_yr"], 1_000_000.0)
        self.assertEqual(roi["periastra_n1_fail_hours_yr"], 0.0)
        self.assertIsNotNone(roi["five_year_irr_pct"])
        html_doc = render_executive_html_report(aud)
        self.assertIn("PERIASTRA COOLOPS v0.2.0", html_doc)
        self.assertIn(aud["audit_certificate"]["sha256"], html_doc)

    def test_11_rest_endpoints_prometheus_and_32_thread_concurrency(self) -> None:
        st_mpc, out_mpc = handle_mpc_request({"rack_id": "gb200_nvl72", "hub_id": "ercot_west_tx", "horizon_hours": 24})
        self.assertEqual(st_mpc, 200)
        self.assertEqual(out_mpc["summary"]["n1_fail_hours"], 0)

        st_fl, out_fl = handle_fleet_request({"rack_id": "gb200_nvl72", "n_cdus": 8, "racks_per_cdu": 25})
        self.assertEqual(st_fl, 200)
        self.assertEqual(out_fl["summary"]["coolops_unsafe_cdus"], 0)

        st_unauth, _ = handle_redfish_step_request({"Id": "CDU-99", "EnvironmentMetrics": {"TemperatureCelsius": {"Reading": 30.0}}})
        self.assertEqual(st_unauth, 401)
        op_tok = get_rbac_gate().issue_token("test-operator", "OPERATOR")
        st_rf, _ = handle_redfish_step_request(
            {"Id": "CDU-99", "EnvironmentMetrics": {"TemperatureCelsius": {"Reading": 30.0}}},
            headers={"Authorization": f"Bearer {op_tok}"},
        )
        self.assertEqual(st_rf, 200)

        errors = []

        def worker(i: int) -> None:
            st, body = handle_optimize_hour_request({"rack_id": "gb200_nvl72", "t_amb_c": 22.0 + (i % 15), "elec_price_kwh": 0.16})
            if st != 200 or not body.get("n1_survived"):
                errors.append((i, st, body))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(32)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])

        prom = prometheus_metrics_text()
        self.assertIn("coolops_optimize_calls_total", prom)
        self.assertIn("coolops_redfish_calls_total", prom)

    def test_12_fail_closed_invalid_inputs(self) -> None:
        gb = get_rack_platform("gb200_nvl72")
        with self.assertRaises(ValueError):
            evaluate_rack_steady(gb, t_sup_c=float("nan"), flow_frac=1.0)
        with self.assertRaises(ValueError):
            evaluate_rack_steady(gb, t_sup_c=25.0, flow_frac=1.0, coolant="liquid_nitrogen")
        st_bad, _ = handle_audit_request({"n_hours": 5})
        self.assertEqual(st_bad, 400)

    def test_13_watertight_cad_multi_format_export(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            res = export_full_cad_package(td)
            self.assertTrue(res["coldplate_watertight_all"])
            self.assertTrue(res["rack_cdu_watertight_all"])
            self.assertGreaterEqual(res["coldplate_parts"], 100)
            self.assertGreaterEqual(res["rack_cdu_parts"], 70)
            step_txt = Path(res["exports"]["coldplate_step"]["path"]).read_text(encoding="utf-8")
            self.assertIn("ISO-10303-21;", step_txt)
            self.assertIn("MANIFOLD_SOLID_BREP", step_txt)
            self.assertIn("ADVANCED_FACE", step_txt)
            self.assertIn("PLANE", step_txt)
            self.assertNotIn("FACE_SURFACE('',(#", step_txt)
            self.assertTrue(Path(res["exports"]["coldplate_stl"]["path"]).stat().st_size > 10_000)
            self.assertTrue(Path(res["exports"]["rack_cdu_obj"]["obj_path"]).exists())
            self.assertTrue((Path(res["exports"]["openfoam_case"]["case_dir"]) / "system" / "fvSolution").exists())
            self.assertTrue((Path(res["exports"]["openfoam_case"]["case_dir"]) / "0" / "fluid" / "U").exists())

    def test_14_3d_cht_gci_manifold_and_coolops_parity(self) -> None:
        gci = run_3grid_gci_study()
        self.assertLess(gci["gci_fine_pct"], 1.5)
        self.assertLess(gci["fine_solution"]["first_law_rel_err"], 1e-7)
        hyd = solve_rack_manifold_hydraulics()
        self.assertLess(hyd["mass_conservation_rel_err"], 1e-12)
        self.assertGreater(hyd["total_rack_dp_kpa"], 120.0)
        val3d = validate_coolops_against_3d_cht()
        self.assertLess(val3d["mae_t_j_c"], 2.0)
        self.assertLess(val3d["mae_t_ret_c"], 0.8)
        self.assertGreater(val3d["speedup_factor_vs_3d_fvm"], 2000.0)

    def test_15_six_software_benchmark_and_3d_html_viewer(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cad_rep = export_full_cad_package(td)
            gci = run_3grid_gci_study()
            hyd = solve_rack_manifold_hydraulics()
            val3d = validate_coolops_against_3d_cht()
            sw = run_software_comparison_benchmark(hours=168, val3d_summary=val3d)
            kf = sw["key_findings"]
            self.assertGreater(kf["savings_vs_legacy_dcim_usd_yr"], 0.0)
            self.assertGreater(kf["savings_vs_hvac_plant_only_mpc_usd_yr"], 0.0)
            self.assertEqual(kf["periastra_n1_fail_hrs_yr"], 0.0)
            self.assertGreater(kf["hvac_plant_only_mpc_n1_fail_hrs_yr"], 0.0)
            cert = sign_certificate({"schema": "test", "mae": val3d["mae_t_j_c"]})
            html = render_cad_validation_html({
                "cad": cad_rep,
                "gci": gci,
                "manifold_hydraulics": hyd,
                "cross_validation_3d": val3d,
                "software_benchmark": sw,
                "certificate": cert,
            })
            self.assertIn("cadCanvas", html)
            self.assertIn("EnergyPlus / Modelica", html)
            self.assertIn(cert["sha256"], html)

    def test_16_mac_navier_stokes_cht_cfd_and_gci(self) -> None:
        gci = run_ns_cfd_3grid_gci()
        f = gci["fine_solution"]
        self.assertLess(f["max_velocity_divergence"], 1e-8)
        self.assertLess(f["mass_conservation_rel_err"], 1e-10)
        self.assertLess(f["first_law_rel_err"], 1e-8)
        self.assertLess(gci["gci_fine_t_j_pct"], 2.0)
        self.assertGreater(f["dp_channel_pa"], 8000.0)

    def test_17_closed_loop_cfd_plant_with_real_coolops_module(self) -> None:
        rep = run_closed_loop_cfd_plant_analysis()
        s = rep["summary"]
        self.assertTrue(s["redfish_ledger_verified"])
        self.assertEqual(s["coolops_thermal_wall_breaches"], 0)
        self.assertGreaterEqual(s["hvac_plant_mpc_thermal_wall_breaches"], 2)
        self.assertLess(s["max_ns_cfd_divergence"], 1e-10)
        self.assertGreater(s["coolops_vs_hvac_mpc_hourly_savings_usd"], 1000.0)
        ok, _, _ = verify_certificate(rep["certificate"])
        self.assertTrue(ok)

    def test_18_blind_oos_worst_case_uq_and_ood_abstention(self) -> None:
        rep = run_blind_out_of_sample_audit()
        s = rep["summary"]
        self.assertLess(s["blind_t_j_error_c"]["max_worst_case"], 2.5)
        self.assertLess(s["blind_t_hbm_error_c"]["max_worst_case"], 2.5)
        self.assertEqual(s["control_decision_n1_breaches_on_drifted_truth"], 0)
        self.assertTrue(s["ood_abstention_all_triggered_correctly"])
        plat = get_rack_platform("gb200_nvl72")
        ref = evaluate_ood_abstention(plat, t_sup_c=26.0, flow_frac=1.0, t_amb_c=30.0, fouling=0.60)
        self.assertTrue(ref["abstain"])
        self.assertEqual(ref["decision"], "REFUSE_RECOMMENDATION")

    def test_19_industrial_safety_read_only_default_and_13_fault_modes(self) -> None:
        g_default = IndustrialSafetyGuard()
        self.assertEqual(g_default.cfg.authority_mode, "READ_ONLY_ADVISORY")
        rep = run_11_mode_safety_fault_injection()
        self.assertTrue(rep["summary"]["all_passed"])
        self.assertEqual(rep["summary"]["modes_passed"], 13)
        self.assertEqual(rep["summary"]["default_authority"], "READ_ONLY_ADVISORY")

    def test_20_ipmvp_realistic_weather_reset_tco_economics(self) -> None:
        rep = run_ipmvp_realistic_economics_audit(n_racks=400, n_hours=8760)
        sw_mod = rep["ipmvp_comparisons"][0]
        self.assertTrue(sw_mod["statistically_significant_above_noise"])
        self.assertGreaterEqual(sw_mod["normalized_cooling_energy_savings_pct"], 5.0)
        self.assertGreater(sw_mod["net_customer_profit_after_all_tco_usd_yr"], 500_000.0)
        self.assertEqual(sw_mod["customer_mfu_degradation_pct"], 0.0)
        self.assertEqual(sw_mod["n1_fail_hours_baseline_vs_coolops"][1], 0.0)
        ok, _, _ = verify_certificate(rep["certificate"])
        self.assertTrue(ok)

    def test_21_experimental_literature_and_operating_dlc_envelopes(self) -> None:
        rep = run_experimental_literature_validation()
        s = rep["summary"]
        self.assertTrue(s["all_passed"])
        self.assertLess(s["tuckerman_pease_1981_rth_mape_pct"], 12.0)
        self.assertLess(s["colebrook_haaland_max_f_err_pct"], 2.0)
        self.assertEqual(s["operating_dlc_envelopes_matched"], "3/3")
        ok, _, _ = verify_certificate(rep["certificate"])
        self.assertTrue(ok)

    def test_22_monte_carlo_1000_trials_and_discrete_multichiller_staging(self) -> None:
        rep = run_comprehensive_stress_envelope()
        s = rep["summary"]
        self.assertTrue(s["passed"])
        self.assertEqual(s["monte_carlo_trials"], 1000)
        self.assertGreaterEqual(s["mc_ucb95_buffered_n1_survival_pct"], 99.0)
        self.assertLess(s["discrete_multichiller_discrepancy_pct"], 3.0)
        ok, _, _ = verify_certificate(rep["certificate"])
        self.assertTrue(ok)

    def test_23_sqlite_wal_persistent_audit_ledger_and_tamper_detection(self) -> None:
        import sqlite3
        from contextlib import closing
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "audit.db"
            led = PersistentSQLiteAuditLedger(db)
            led.append({"t_sup": 24.5}, actor_role="OPERATOR")
            led.append({"t_sup": 25.0}, actor_role="OPERATOR")
            reopened = PersistentSQLiteAuditLedger(db)
            ok, _, _ = reopened.verify_chain()
            self.assertTrue(ok)
            self.assertEqual(reopened.count(), 2)
            csv_out = reopened.export_csv(Path(td) / "audit.csv")
            self.assertTrue(csv_out.exists())
            with closing(sqlite3.connect(str(db))) as conn:
                conn.execute("UPDATE audit_chain SET payload_json = replace(payload_json, ?, ?) WHERE seq = 1", ("24.5", "30.0"))
                conn.commit()
            ok_bad, idx_bad, _ = reopened.verify_chain()
            self.assertFalse(ok_bad)
            self.assertEqual(idx_bad, 0)

    def test_24_modbus_tcp_and_redfish_read_only_gating(self) -> None:
        plc = LoopbackModbusPLCServer({40001: 245, 40002: 1080}, bind_socket=False)
        cli_ro = ModbusTCPClient("127.0.0.1", 502, frame_transport=plc.handle_frame)
        self.assertEqual(cli_ro.read_holding_registers(40001, 2), [245, 1080])
        with self.assertRaises(PermissionError):
            cli_ro.write_single_register(40001, 250)
        cli_rw = ModbusTCPClient("127.0.0.1", 502, allow_writes=True, operator_approval_token="OP-APPROVED", frame_transport=plc.handle_frame)
        self.assertEqual(cli_rw.write_single_register(40001, 252), (40001, 252))
        self.assertEqual(cli_ro.read_holding_registers(40001, 1), [252])
        with self.assertRaises(PermissionError):
            RedfishHTTPClient("https://cdu-01.ot.local").patch_cdu_setpoints({"SupplyTemperatureCelsius": 25.0})

    def test_25_hmac_rbac_and_automatic_model_rollback(self) -> None:
        rbac = RoleBasedAccessGate("periastra-unit-test-secret-2026")
        tok_v = rbac.issue_token("alice", "VIEWER")
        tok_o = rbac.issue_token("bob", "OPERATOR")
        self.assertTrue(rbac.authorize(tok_v, "VIEWER")[0])
        self.assertFalse(rbac.authorize(tok_v, "OPERATOR")[0])
        self.assertTrue(rbac.authorize(tok_o, "OPERATOR")[0])
        self.assertFalse(rbac.authorize(tok_o + "x", "VIEWER")[0])
        with tempfile.TemporaryDirectory() as td:
            reg = ModelCalibrationRegistry(Path(td) / "registry.json")
            reg.register_model(site_id="s1", rack_id="gb200_nvl72", fouling=0.14, r_cond_delta=0.001, blind_rmse_c=0.45)
            reg.register_model(site_id="s1", rack_id="gb200_nvl72", fouling=0.19, r_cond_delta=0.0015, blind_rmse_c=0.50)
            rb = reg.guard_live_residual(3.2)
            self.assertTrue(rb["rolled_back"])
            self.assertEqual(rb["to_version"], "cal-v1")
            self.assertEqual(reg.active_model()["version"], "cal-v1")

    def test_26_ols_switchback_ipmvp_mv_regression(self) -> None:
        import random
        rng = random.Random(42)
        ivs = []
        for hr in range(336):
            on = 1 if ((hr // 48) % 2 == 1) else 0
            pit = 48000.0 + rng.gauss(0, 1200)
            tamb = 26.0 + 9.0 * (0.5 + 0.5 * (hr % 24) / 24.0) + rng.gauss(0, 1.5)
            twb = tamb - 7.0
            pcool = 800.0 + 0.085 * pit + 95.0 * max(0.0, tamb - 15.0) + 40.0 * twb - (560.0 * on) + rng.gauss(0, 45.0)
            ivs.append(SwitchbackInterval(pit, tamb, twb, pcool, 100.0, on))
        mv = run_switchback_ipmvp_mv_regression(ivs)
        s = mv["summary"]
        self.assertTrue(s["passes_investor_5_to_10pct_gate"])
        self.assertGreater(s["regression_r2"], 0.95)
        self.assertAlmostEqual(s["normalized_savings_kw"], 560.0, delta=20.0)
        ok, _, _ = verify_certificate(mv["certificate"])
        self.assertTrue(ok)

    def test_27_conservation_and_impossible_input_rejection(self) -> None:
        rep = run_physical_model_attacks()
        self.assertTrue(rep["passed"])
        self.assertEqual(rep["conservation_attacks_4d"]["attacks_rejected"], rep["conservation_attacks_4d"]["attacks_tested"])
        gb = get_rack_platform("gb200_nvl72")
        with self.assertRaises(ValueError):
            evaluate_rack_steady(gb, t_sup_c=24.0, flow_frac=1.0, t_amb_c=20.0, t_wb_c=32.0)
        ood = evaluate_ood_abstention(gb, t_sup_c=77.0, flow_frac=-0.5, t_amb_c=30.0, fouling=0.12)
        self.assertEqual(ood["confidence_tier"], "REFUSE_TO_EVALUATE")
        self.assertIsNone(ood["uq_bounds"])

    def test_28_relative_blockage_frozen_sensor_and_critical_latch_reauth(self) -> None:
        mf = run_combined_multifault_campaign()
        self.assertTrue(mf["passed"])
        self.assertEqual(mf["unsafe_commands_issued"], 0)
        self.assertEqual(mf["scenarios_passed"], 16)
        stab = run_closed_loop_stability_campaign()
        self.assertTrue(stab["passed"])
        self.assertEqual(stab["wall_violations"], 0)

    def test_29_telemetry_17_attacks_and_8_cybersecurity_rbac_revocation(self) -> None:
        rep = run_telemetry_and_cybersecurity_attacks()
        self.assertTrue(rep["passed"])
        self.assertEqual(rep["telemetry_attacks_blocked"], "17/17")
        self.assertEqual(rep["cybersecurity_checks_passed"], "8/8")

    def test_30_realtime_overload_10_fail_closed_and_stale_command_blocking(self) -> None:
        rep = run_realtime_overload_and_service_failures()
        self.assertTrue(rep["passed"])
        self.assertEqual(rep["overload_scenarios_passed"], "10/10")
        self.assertEqual(rep["stale_commands_emitted"], 0)

    def test_31_hil_modbus_plc_authoritative_interlocks_and_demos_A_to_J(self) -> None:
        hil = run_hil_qualification_rig()
        self.assertTrue(hil["passed"])
        self.assertEqual(hil["hil_tests_passed"], "8/8")
        demos = run_investor_demo_A_to_J()
        self.assertTrue(demos["all_passed"])
        self.assertEqual(demos["tests_passed"], 10)

    def test_32_10k_adversarial_envelope_and_4tier_uq_zero_false_confidence(self) -> None:
        env_rep = run_10k_adversarial_envelope(seed=202606, n_cases=2000)
        self.assertTrue(env_rep["passed"])
        self.assertEqual(env_rep["unsafe_writes_permitted"], 0)
        self.assertEqual(env_rep["ood_misclassified_as_reliable"], 0)
        uq_rep = run_rom_uncertainty_qualification(seed=202606)
        self.assertTrue(uq_rep["passed"])
        self.assertEqual(uq_rep["false_confidence_count"], 0)
        self.assertGreaterEqual(uq_rep["empirical_pi95_coverage_pct"], 95.0)


if __name__ == "__main__":
    unittest.main()
