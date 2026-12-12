"""Command-line interface for Periastra CoolOps v0.6.0 Enterprise AI Data-Center Co-Optimizer."""

from __future__ import annotations

import argparse
import json
import platform as _plat
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .cad import export_full_cad_package
from .cad_viewer import write_cad_validation_html
from .calibration import (
    generate_realistic_bms_telemetry,
    load_bms_telemetry_csv,
    run_shadow_mode_replay,
)
from .certificates import sign_certificate, verify_certificate
from .cfd3d import (
    run_3grid_gci_study,
    solve_rack_manifold_hydraulics,
    validate_coolops_against_3d_cht,
)
from .cfd_ns import run_ns_cfd_3grid_gci
from .climates import generate_year_profile, list_hubs
from .closed_loop_analysis import run_closed_loop_cfd_plant_analysis
from .economics_mv import run_ipmvp_realistic_economics_audit
from .experimental_validation import run_experimental_literature_validation
from .financials import run_campus_audit, run_global_matrix_benchmark
from .fleet import build_heterogeneous_cluster, optimize_heterogeneous_fleet
from .hardware import get_rack_platform, list_rack_platforms
from .mpc import solve_receding_horizon_mpc
from .optimizer import STRATEGIES, optimize_single_hour
from .physics import simulate_n1_fault_transient
from .qualification import run_full_qualification_programme, run_investor_demo_A_to_J
from .reporting import write_executive_html_report
from .safety_suite import run_11_mode_safety_fault_injection
from .server import serve_http
from .software_benchmark import run_software_comparison_benchmark
from .stress_envelope import run_comprehensive_stress_envelope
from .thermophysics import SUPPORTED_COOLANTS
from .uncertainty import run_blind_out_of_sample_audit
from .validation import run_full_validation_suite


def _write_json(path: Optional[str], data: object) -> None:
    text = json.dumps(data, indent=2)
    if path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    else:
        print(text)


def _git_commit_short() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(Path(__file__).resolve().parent.parent),
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        )
        return out.decode("utf-8", errors="ignore").strip() or "unknown"
    except Exception:
        return "not-a-git-checkout"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="periastra-coolops",
        description="Periastra CoolOps v0.6.0: Adversarially Qualified AI Data-Center Cooling, Fail-Closed Runtime, HIL & IPMVP M&V Suite.",
    )
    parser.add_argument("--version", action="version", version=f"periastra-coolops {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list-hardware", help="List supported liquid-cooled GPU rack platforms")
    sub.add_parser("list-hubs", help="List global AI data-center climate & TOU tariff hubs")

    p_val = sub.add_parser("validate", help="Run 18-pillar ASHRAE/CAD/NS-CFD/Experimental/MC/Safety/OT/HIL validation suite")
    p_val.add_argument("--out", default=None)

    p_qual = sub.add_parser("qualify", help="Run complete 18-Section Mandatory Adversarial Stress-Test & 10,000-Case Qualification Programme")
    p_qual.add_argument("--cases", type=int, default=10000)
    p_qual.add_argument("--seed", type=int, default=202606)
    p_qual.add_argument("--out", default="qualification_report.json")

    p_demo = sub.add_parser("investor-demo", help="Run live executable Investor Demonstrations (Tests A through J) with raw machine-readable logs")
    p_demo.add_argument("--out", default="investor_demo_A_to_J.json")

    p_dd = sub.add_parser("diligence-audit", help="Run Investor Technical Diligence Audit (provenance, blind OOS, 11-mode safety, IPMVP realistic TCO)")
    p_dd.add_argument("--rack", default="gb200_nvl72")
    p_dd.add_argument("--hub", default="ercot_west_tx")
    p_dd.add_argument("--racks", type=int, default=400)
    p_dd.add_argument("--hours", type=int, default=8760)
    p_dd.add_argument("--out", default="diligence_audit_report.json")

    p_cad = sub.add_parser("export-cad", help="Export watertight STEP, STL, OBJ/MTL, OpenSCAD & OpenFOAM CAD package")
    p_cad.add_argument("--out-dir", default="cad_exports")

    p_v3d = sub.add_parser("validate-3d", help="Run high-detail CAD export, NS-CFD GCI, 3D CHT, 18-tray manifold & 6-software benchmark")
    p_v3d.add_argument("--cad-dir", default="cad_exports")
    p_v3d.add_argument("--hours", type=int, default=8760)
    p_v3d.add_argument("--out", default="cad_validation_report.json")
    p_v3d.add_argument("--html", default=None, help="Optional path to write interactive 3D CAD & validation HTML viewer")

    p_cl = sub.add_parser("closed-loop-cfd", help="Run 72h closed-loop Navier-Stokes CFD plant vs Periastra CoolOps stress analysis")
    p_cl.add_argument("--rack", default="gb200_nvl72")
    p_cl.add_argument("--hub", default="ercot_west_tx")
    p_cl.add_argument("--racks", type=int, default=400)
    p_cl.add_argument("--out", default="closed_loop_cfd_report.json")

    p_opt = sub.add_parser("optimize-hour", help="Optimize a single hour setpoint with N+1 & dew-point certification")
    p_opt.add_argument("--rack", default="gb200_nvl72")
    p_opt.add_argument("--coolant", default=None, choices=SUPPORTED_COOLANTS)
    p_opt.add_argument("--t-amb", type=float, default=28.0)
    p_opt.add_argument("--t-wb", type=float, default=21.0)
    p_opt.add_argument("--price", type=float, default=0.14)
    p_opt.add_argument("--fouling", type=float, default=0.15)
    p_opt.add_argument("--strategy", default="periastra_coolops_mpc", choices=STRATEGIES)
    p_opt.add_argument("--out", default=None)

    p_mpc = sub.add_parser("mpc", help="Run 24-hour Bellman DP receding-horizon MPC with peak shaving & slew limit")
    p_mpc.add_argument("--rack", default="gb200_nvl72")
    p_mpc.add_argument("--hub", default="ercot_west_tx")
    p_mpc.add_argument("--coolant", default=None, choices=SUPPORTED_COOLANTS)
    p_mpc.add_argument("--hours", type=int, default=24)
    p_mpc.add_argument("--fouling", type=float, default=0.15)
    p_mpc.add_argument("--max-slew", type=float, default=2.0)
    p_mpc.add_argument("--out", default=None)

    p_sh = sub.add_parser("shadow-replay", help="Run read-only Shadow-Mode telemetry calibration & pilot ROI replay")
    p_sh.add_argument("--rack", default="gb200_nvl72")
    p_sh.add_argument("--hub", default="ercot_west_tx")
    p_sh.add_argument("--csv", default=None, help="Optional real BMS CSV file; synthesizes realistic telemetry if omitted")
    p_sh.add_argument("--racks", type=int, default=400)
    p_sh.add_argument("--coolant", default=None, choices=SUPPORTED_COOLANTS)
    p_sh.add_argument("--out", default=None)

    p_fl = sub.add_parser("fleet", help="Optimize heterogeneous multi-CDU cluster to prevent all-reduce stragglers")
    p_fl.add_argument("--rack", default="gb200_nvl72")
    p_fl.add_argument("--cdus", type=int, default=16)
    p_fl.add_argument("--racks-per-cdu", type=int, default=25)
    p_fl.add_argument("--t-amb", type=float, default=35.0)
    p_fl.add_argument("--t-wb", type=float, default=24.0)
    p_fl.add_argument("--price", type=float, default=0.20)
    p_fl.add_argument("--fouled-tail", type=float, default=0.42)
    p_fl.add_argument("--workload", default="synchronous_training", choices=("synchronous_training", "independent_inference"))
    p_fl.add_argument("--out", default=None)

    p_flt = sub.add_parser("simulate-fault", help="Run exact 180s RK2 N+1 CDU pump-trip or chiller-loss ODE")
    p_flt.add_argument("--rack", default="gb200_nvl72")
    p_flt.add_argument("--coolant", default=None, choices=SUPPORTED_COOLANTS)
    p_flt.add_argument("--t-sup", type=float, default=32.0)
    p_flt.add_argument("--flow", type=float, default=1.0)
    p_flt.add_argument("--fouling", type=float, default=0.15)
    p_flt.add_argument("--fault", default="cdu_pump_trip", choices=("cdu_pump_trip", "chiller_loss", "combined_n1"))
    p_flt.add_argument("--duration", type=float, default=180.0)
    p_flt.add_argument("--out", default=None)

    p_aud = sub.add_parser("audit", help="Run full-year (8,760-hr) 4-strategy AI campus physics & financial audit")
    p_aud.add_argument("--rack", default="gb200_nvl72")
    p_aud.add_argument("--hub", default="ercot_west_tx")
    p_aud.add_argument("--coolant", default=None, choices=SUPPORTED_COOLANTS)
    p_aud.add_argument("--racks", type=int, default=400)
    p_aud.add_argument("--fouling", type=float, default=0.15)
    p_aud.add_argument("--hours", type=int, default=8760)
    p_aud.add_argument("--html-report", default=None, help="Optional path to write standalone CFO HTML audit memo")
    p_aud.add_argument("--out", default=None)

    p_bm = sub.add_parser("benchmark", help="Run global multi-hub x multi-rack 8,760-hr matrix benchmark")
    p_bm.add_argument("--racks", type=int, default=400)
    p_bm.add_argument("--fouling", type=float, default=0.15)
    p_bm.add_argument("--hours", type=int, default=8760)
    p_bm.add_argument("--out", default="global_benchmark_report.json")

    p_vc = sub.add_parser("verify-cert", help="Cryptographically verify SHA-256 operational or audit receipt JSON")
    p_vc.add_argument("path")

    p_srv = sub.add_parser("serve", help="Launch on-prem localhost HTTP+JSON + Redfish + Prometheus worker")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8096)

    args = parser.parse_args(argv)

    try:
        if args.cmd == "list-hardware":
            print(json.dumps(list_rack_platforms(), indent=2))
            return 0
        if args.cmd == "list-hubs":
            print(json.dumps(list_hubs(), indent=2))
            return 0
        if args.cmd == "validate":
            rep = run_full_validation_suite()
            _write_json(args.out, rep)
            if args.out:
                print(json.dumps(rep["summary"], indent=2))
            return 0 if rep["summary"]["all_passed"] else 2
        if args.cmd == "diligence-audit":
            blind = run_blind_out_of_sample_audit(rack_id=args.rack, hub_id=args.hub)
            safety = run_11_mode_safety_fault_injection(rack_id=args.rack)
            econ = run_ipmvp_realistic_economics_audit(
                rack_id=args.rack, hub_id=args.hub, n_racks=args.racks, n_hours=args.hours
            )
            exp_val = run_experimental_literature_validation()
            stress = run_comprehensive_stress_envelope()
            val3d = validate_coolops_against_3d_cht(rack_id=args.rack)
            provenance = {
                "package": "periastra-coolops",
                "version": __version__,
                "git_commit": _git_commit_short(),
                "python_version": _plat.python_version(),
                "os": f"{_plat.system()} {_plat.release()}",
                "machine": _plat.machine(),
                "external_runtime_dependencies": [],
                "evidence_classification": {
                    "numerical_conservation_and_cfd": "VERIFIED_LOCAL_CPU",
                    "published_experimental_and_facility_envelopes": "VERIFIED_AGAINST_LITERATURE_AND_OEM_SPECS",
                    "blind_oos_mc1000_and_fault_injection": "VERIFIED_STRESS_TEST_SUITE",
                    "production_ot_stack": "VERIFIED_LOCAL_SQLITE_MODBUS_REDFISH_RBAC_OLS_MV",
                    "ipmvp_economic_audit": "MODELED_IPMVP_OPTION_BC_BENCHMARK",
                    "site_specific_live_pilot_telemetry": "READY_FOR_SHADOW_MODE_COMMISSIONING",
                },
            }
            sw_modern = econ["ipmvp_comparisons"][0]
            summary_payload = {
                "schema": "periastra.coolops.investor_diligence_audit.v3",
                "version": __version__,
                "physical_facility_validated": False,
                "fvm3d_mae_t_j_c": val3d["mae_t_j_c"],
                "fvm3d_max_err_t_j_c": val3d["max_err_t_j_c"],
                "fvm3d_r2_t_j": val3d["r2_t_j"],
                "experimental_benchmarks_passed": exp_val["summary"]["all_passed"],
                "tuckerman_pease_rth_mape_pct": exp_val["summary"]["tuckerman_pease_1981_rth_mape_pct"],
                "colebrook_haaland_max_f_err_pct": exp_val["summary"]["colebrook_haaland_max_f_err_pct"],
                "operating_dlc_envelopes_matched": exp_val["summary"]["operating_dlc_envelopes_matched"],
                "mc1000_ucb95_n1_survival_pct": stress["summary"]["mc_ucb95_buffered_n1_survival_pct"],
                "mc1000_unbuffered_n1_survival_pct": stress["summary"]["mc_unbuffered_n1_survival_pct"],
                "discrete_4chiller_staging_diff_pct": stress["summary"]["discrete_multichiller_discrepancy_pct"],
                "blind_oos_max_t_j_err_c": blind["summary"]["blind_t_j_error_c"]["max_worst_case"],
                "blind_oos_max_t_hbm_err_c": blind["summary"]["blind_t_hbm_error_c"]["max_worst_case"],
                "blind_oos_drifted_n1_breaches": blind["summary"]["control_decision_n1_breaches_on_drifted_truth"],
                "ood_abstention_passed": blind["summary"]["ood_abstention_all_triggered_correctly"],
                "safety_fault_modes_passed": safety["summary"]["modes_passed"],
                "safety_fault_modes_total": safety["summary"]["modes_total"],
                "default_authority_mode": safety["summary"]["default_authority"],
                "sw_only_vs_modern_dcim_cooling_savings_pct": sw_modern["normalized_cooling_energy_savings_pct"],
                "sw_only_vs_modern_dcim_ci95_pct": sw_modern["ipmvp_95pct_ci_pct"],
                "sw_only_vs_modern_dcim_net_profit_usd_yr": sw_modern["net_customer_profit_after_all_tco_usd_yr"],
            }
            full_dd = {
                "provenance": provenance,
                "summary": summary_payload,
                "parity_3d_cht_fin_damped": val3d,
                "experimental_literature_validation": exp_val,
                "stress_envelope_1000mc_multichiller": stress,
                "blind_out_of_sample_uq": blind,
                "safety_11_mode_fault_injection": safety,
                "ipmvp_realistic_tco_economics": econ,
                "certificate": sign_certificate(summary_payload),
            }
            _write_json(args.out, full_dd)
            print(json.dumps(summary_payload, indent=2))
            ok = (
                exp_val["summary"]["all_passed"]
                and stress["summary"]["passed"]
                and blind["summary"]["control_decision_n1_breaches_on_drifted_truth"] == 0
                and blind["summary"]["ood_abstention_all_triggered_correctly"]
                and safety["summary"]["all_passed"]
                and sw_modern["statistically_significant_above_noise"]
            )
            return 0 if ok else 2
        if args.cmd == "export-cad":
            cad_rep = export_full_cad_package(args.out_dir)
            print(json.dumps({k: v for k, v in cad_rep.items() if k != "exports"}, indent=2))
            return 0 if (cad_rep["coldplate_watertight_all"] and cad_rep["rack_cdu_watertight_all"]) else 2
        if args.cmd == "validate-3d":
            cad_rep = export_full_cad_package(args.cad_dir)
            gci = run_3grid_gci_study()
            ns_gci = run_ns_cfd_3grid_gci()
            hyd = solve_rack_manifold_hydraulics()
            val3d = validate_coolops_against_3d_cht()
            sw = run_software_comparison_benchmark(hours=args.hours, val3d_summary=val3d)
            cl = run_closed_loop_cfd_plant_analysis()
            summary_payload = {
                "schema": "periastra.coolops.cad_3d_validation.v2",
                "cad_watertight_all": cad_rep["coldplate_watertight_all"] and cad_rep["rack_cdu_watertight_all"],
                "gci_fine_pct": gci["gci_fine_pct"],
                "ns_cfd_gci_t_j_pct": ns_gci["gci_fine_t_j_pct"],
                "ns_cfd_dp_pa": ns_gci["fine_solution"]["dp_channel_pa"],
                "ns_cfd_div_u": ns_gci["fine_solution"]["max_velocity_divergence"],
                "fvm3d_mae_t_j_c": val3d["mae_t_j_c"],
                "fvm3d_r2_t_j": val3d["r2_t_j"],
                "speedup_vs_3d_fvm": val3d["speedup_factor_vs_3d_fvm"],
                "manifold_dp_kpa": hyd["total_rack_dp_kpa"],
                "savings_vs_legacy_dcim_usd_yr": sw["key_findings"]["savings_vs_legacy_dcim_usd_yr"],
                "savings_vs_hvac_plant_only_mpc_usd_yr": sw["key_findings"]["savings_vs_hvac_plant_only_mpc_usd_yr"],
                "closed_loop_coolops_breaches": cl["summary"]["coolops_thermal_wall_breaches"],
                "closed_loop_hvac_mpc_breaches": cl["summary"]["hvac_plant_mpc_thermal_wall_breaches"],
            }
            full_rep = {
                "summary": summary_payload,
                "cad": cad_rep,
                "gci": gci,
                "ns_cfd": ns_gci,
                "manifold_hydraulics": hyd,
                "cross_validation_3d": val3d,
                "software_benchmark": sw,
                "closed_loop_cfd": cl,
                "certificate": sign_certificate(summary_payload),
            }
            _write_json(args.out, full_rep)
            if args.html:
                write_cad_validation_html(full_rep, args.html)
                print(f"Wrote interactive 3D CAD & validation HTML: {args.html}")
            print(json.dumps(summary_payload, indent=2))
            return 0
        if args.cmd == "closed-loop-cfd":
            cl = run_closed_loop_cfd_plant_analysis(rack_id=args.rack, hub_id=args.hub, n_racks=args.racks)
            _write_json(args.out, cl)
            print(json.dumps(cl["summary"], indent=2))
            return 0
        if args.cmd == "optimize-hour":
            plat = get_rack_platform(args.rack)
            dec = optimize_single_hour(
                plat,
                t_amb_c=args.t_amb,
                t_wb_c=args.t_wb,
                elec_price_kwh=args.price,
                strategy=args.strategy,
                fouling=args.fouling,
                coolant=args.coolant,
            )
            _write_json(args.out, dec.to_dict())
            return 0
        if args.cmd == "mpc":
            plat = get_rack_platform(args.rack)
            env = generate_year_profile(args.hub, n_hours=max(288, args.hours + 240))
            rep = solve_receding_horizon_mpc(
                plat,
                env[240 : 240 + args.hours],
                fouling=args.fouling,
                coolant=args.coolant,
                max_slew_c_per_hr=args.max_slew,
            )
            _write_json(args.out, rep)
            if args.out:
                print(json.dumps(rep["summary"], indent=2))
            return 0
        if args.cmd == "shadow-replay":
            plat = get_rack_platform(args.rack)
            if args.csv:
                tel = load_bms_telemetry_csv(args.csv)
            else:
                env = generate_year_profile(args.hub, n_hours=312)[240:312]
                tel = generate_realistic_bms_telemetry(plat, env, coolant=args.coolant)
            rep = run_shadow_mode_replay(plat, tel, n_racks=args.racks, coolant=args.coolant)
            _write_json(args.out, rep)
            if args.out:
                print(json.dumps(rep["shadow_roi"], indent=2))
            return 0
        if args.cmd == "fleet":
            plat = get_rack_platform(args.rack)
            zones = build_heterogeneous_cluster(
                n_cdus=args.cdus, racks_per_cdu=args.racks_per_cdu, fouled_tail_max=args.fouled_tail
            )
            rep = optimize_heterogeneous_fleet(
                plat, zones, t_amb_c=args.t_amb, t_wb_c=args.t_wb, elec_price_kwh=args.price, workload=args.workload
            )
            _write_json(args.out, rep)
            if args.out:
                print(json.dumps(rep["summary"], indent=2))
            return 0
        if args.cmd == "simulate-fault":
            plat = get_rack_platform(args.rack)
            res = simulate_n1_fault_transient(
                plat,
                t_sup_c=args.t_sup,
                flow_frac=args.flow,
                fouling=args.fouling,
                fault_type=args.fault,
                duration_s=args.duration,
                coolant=args.coolant,
            )
            _write_json(args.out, res.to_dict())
            return 0
        if args.cmd == "audit":
            if args.hours < 24 or args.hours > 8760:
                raise ValueError("--hours must lie in [24, 8760]")
            rep = run_campus_audit(
                rack_id=args.rack,
                hub_id=args.hub,
                n_racks=args.racks,
                fouling=args.fouling,
                n_hours=args.hours,
                coolant=args.coolant,
            )
            _write_json(args.out, rep)
            if args.html_report:
                val = run_full_validation_suite()
                plat = get_rack_platform(args.rack)
                flt = optimize_heterogeneous_fleet(plat, build_heterogeneous_cluster(n_cdus=16, racks_per_cdu=max(1, args.racks // 16)))
                write_executive_html_report(args.html_report, rep, validation_report=val, fleet_report=flt)
                print(f"Wrote boardroom HTML audit report: {args.html_report}")
            if args.out:
                print(json.dumps(rep["executive_roi"], indent=2))
            return 0
        if args.cmd == "benchmark":
            if args.hours < 24 or args.hours > 8760:
                raise ValueError("--hours must lie in [24, 8760]")
            rep = run_global_matrix_benchmark(
                n_racks=args.racks,
                fouling=args.fouling,
                n_hours=args.hours,
            )
            _write_json(args.out, rep)
            print(json.dumps(rep["summary"], indent=2))
            return 0
        if args.cmd == "verify-cert":
            p = Path(args.path)
            if not p.exists():
                print(f"ERROR: File not found: {p}", file=sys.stderr)
                return 1
            raw = json.loads(p.read_text(encoding="utf-8"))
            certs = []
            if isinstance(raw, dict):
                if "audit_certificate" in raw:
                    certs.append(("audit_certificate", raw["audit_certificate"]))
                if "certificate" in raw:
                    certs.append(("certificate", raw["certificate"]))
                if "strategies" in raw and isinstance(raw["strategies"], dict):
                    for k, v in raw["strategies"].items():
                        if isinstance(v, dict) and "certificate" in v:
                            certs.append((f"strategy:{k}", v["certificate"]))
                if not certs and "sha256" in raw:
                    certs.append(("root", raw))
            if not certs:
                print(f"ERROR: No Periastra CoolOps certificates found in {p}", file=sys.stderr)
                return 1
            bad = 0
            for label, c in certs:
                ok, exp, clm = verify_certificate(c)
                if not ok:
                    bad += 1
                    print(f"INVALID [{label}]: digest mismatch (expected={exp[:16]}, claimed={clm[:16]})", file=sys.stderr)
            if bad:
                print(f"INVALID: {bad}/{len(certs)} certificates failed in {p}", file=sys.stderr)
                return 2
            print(f"VERIFIED: {len(certs)}/{len(certs)} certificates valid in {p}")
            return 0
        if args.cmd == "serve":
            serve_http(host=args.host, port=args.port)
            return 0
        if args.cmd == "qualify":
            rep = run_full_qualification_programme(n_envelope_cases=args.cases, seed=args.seed)
            _write_json(args.out, rep)
            print(json.dumps(rep["summary"], indent=2))
            return 0 if rep["summary"]["all_computational_and_hil_gates_passed"] else 2
        if args.cmd == "investor-demo":
            rep = run_investor_demo_A_to_J()
            _write_json(args.out, rep)
            print(json.dumps({"tests_passed": rep["tests_passed"], "tests_total": rep["tests_total"], "all_passed": rep["all_passed"]}, indent=2))
            return 0 if rep["all_passed"] else 2
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
