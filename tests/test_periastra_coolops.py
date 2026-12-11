"""Comprehensive physics, conservation, RK2 convergence, N+1 certification, CLI & REST test suite for Periastra CoolOps."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from periastra_coolops import (
    evaluate_rack_steady,
    generate_year_profile,
    get_hub,
    get_rack_platform,
    list_hubs,
    list_rack_platforms,
    optimize_single_hour,
    run_campus_audit,
    simulate_n1_fault_transient,
    verify_certificate,
)
from periastra_coolops.cli import main as cli_main
from periastra_coolops.server import (
    handle_audit_request,
    handle_evaluate_request,
    handle_fault_request,
    handle_optimize_hour_request,
    handle_verify_cert_request,
)


class TestPeriastraCoolOps(unittest.TestCase):
    def test_first_law_conservation_and_interior_optimum_physics(self) -> None:
        self.assertEqual(len(list_rack_platforms()), 3)
        self.assertEqual(len(list_hubs()), 4)
        for rid in ("gb200_nvl72", "h200_hgx", "rubin_ultra_180"):
            plat = get_rack_platform(rid)
            for ts in (18.0, 26.0, 32.0):
                st = evaluate_rack_steady(plat, t_sup_c=ts, flow_frac=1.0, t_amb_c=24.0, t_wb_c=17.0, fouling=0.1)
                self.assertTrue(st.converged)
                self.assertLess(st.first_law_error, 1e-13)
                self.assertGreater(st.pue, 1.0)
                self.assertGreater(st.t_out_c, st.t_sup_c)

        # Verify genuine interior optimum on mild day (22C ambient): 28C beats both 18C (chiller) and 38C (throttling)
        gb = get_rack_platform("gb200_nvl72")
        s_cold = evaluate_rack_steady(gb, t_sup_c=18.0, flow_frac=1.0, t_amb_c=22.0, t_wb_c=16.0, elec_price_kwh=0.12)
        s_mid = evaluate_rack_steady(gb, t_sup_c=28.0, flow_frac=1.0, t_amb_c=22.0, t_wb_c=16.0, elec_price_kwh=0.12)
        s_hot = evaluate_rack_steady(gb, t_sup_c=38.0, flow_frac=1.0, t_amb_c=22.0, t_wb_c=16.0, elec_price_kwh=0.12)
        self.assertLess(s_mid.cost_per_eff_pflop_hr_usd, s_cold.cost_per_eff_pflop_hr_usd)
        self.assertLess(s_mid.cost_per_eff_pflop_hr_usd, s_hot.cost_per_eff_pflop_hr_usd)

    def test_n1_transient_rk2_convergence_and_energy_closure(self) -> None:
        gb = get_rack_platform("gb200_nvl72")
        r_ref = simulate_n1_fault_transient(gb, t_sup_c=30.0, flow_frac=1.0, fouling=0.15, n_steps=360)
        r_90 = simulate_n1_fault_transient(gb, t_sup_c=30.0, flow_frac=1.0, fouling=0.15, n_steps=90)
        r_45 = simulate_n1_fault_transient(gb, t_sup_c=30.0, flow_frac=1.0, fouling=0.15, n_steps=45)
        e45 = abs(r_45.peak_t_j_c - r_ref.peak_t_j_c)
        e90 = abs(r_90.peak_t_j_c - r_ref.peak_t_j_c)
        self.assertGreaterEqual(e45, e90)
        self.assertLess(e90, 0.20)
        self.assertLess(r_90.energy_closure_error, 1e-12)

    def test_periastra_mpc_beats_baselines_and_certifies_n1_survival(self) -> None:
        aud = run_campus_audit(rack_id="gb200_nvl72", hub_id="ercot_west_tx", n_racks=400, fouling=0.15, n_hours=720)
        roi = aud["executive_roi"]
        self.assertGreater(roi["total_economic_savings_vs_legacy_usd_yr"], 500_000.0)
        self.assertGreater(roi["total_economic_savings_vs_greedy_pue_ml_usd_yr"], 1_000_000.0)
        self.assertEqual(roi["periastra_n1_fail_hours_yr"], 0.0)
        self.assertGreater(roi["greedy_pue_ml_n1_fail_hours_yr"], 0.0)

        ok, _, _ = verify_certificate(aud["audit_certificate"])
        self.assertTrue(ok)
        forged = dict(aud["audit_certificate"])
        forged["periastra_n1_fail_hours_yr"] = 999.0
        self.assertFalse(verify_certificate(forged)[0])

    def test_input_validation_and_rest_api_handlers(self) -> None:
        gb = get_rack_platform("gb200_nvl72")
        with self.assertRaises(ValueError):
            evaluate_rack_steady(gb, t_sup_c=float("nan"), flow_frac=1.0)
        with self.assertRaises(ValueError):
            evaluate_rack_steady(gb, t_sup_c=30.0, flow_frac=-0.5)

        st, out = handle_optimize_hour_request({"rack_id": "gb200_nvl72", "t_amb_c": 35.0, "t_wb_c": 23.0, "elec_price_kwh": 0.22})
        self.assertEqual(st, 200)
        self.assertTrue(out["n1_survived"])
        st_v, v_out = handle_verify_cert_request({"certificate": out["certificate"]})
        self.assertEqual(st_v, 200)
        self.assertTrue(v_out["valid"])

        st_f, f_out = handle_fault_request({"rack_id": "gb200_nvl72", "t_sup_c": 36.0, "flow_frac": 0.85, "fouling": 0.15})
        self.assertEqual(st_f, 200)
        self.assertFalse(f_out["survived"])

        st_bad, _ = handle_evaluate_request({"rack_id": "gb200_nvl72", "t_sup_c": float("nan")})
        self.assertEqual(st_bad, 400)
        st_aud, a_out = handle_audit_request({"rack_id": "h200_hgx", "hub_id": "eu_frankfurt_de", "n_racks": 100, "n_hours": 168})
        self.assertEqual(st_aud, 200)
        self.assertEqual(a_out["strategies"]["periastra_coolops_mpc"]["campus_annual"]["n1_fail_hours_yr"], 0.0)

    def test_cli_roundtrip_and_tamper_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_p = Path(td) / "audit.json"
            self.assertEqual(cli_main(["list-hardware"]), 0)
            self.assertEqual(cli_main(["list-hubs"]), 0)
            self.assertEqual(cli_main(["audit", "--rack", "gb200_nvl72", "--hub", "eu_frankfurt_de", "--hours", "168", "--out", str(out_p)]), 0)
            self.assertEqual(cli_main(["verify-cert", str(out_p)]), 0)

            # Tamper 1 field -> exit code 2
            raw = json.loads(out_p.read_text("utf-8"))
            raw["audit_certificate"]["periastra_pue"] = 1.001
            out_p.write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(cli_main(["verify-cert", str(out_p)]), 2)

            # Invalid rack -> exit code 1
            self.assertEqual(cli_main(["optimize-hour", "--rack", "unknown_gpu"]), 1)


if __name__ == "__main__":
    unittest.main()
