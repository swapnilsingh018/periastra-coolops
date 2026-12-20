"""CLI entrypoint for Periastra CoolOps v1.2.0."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
import tempfile
import time

from .calibration import CalibratedState
from .collectors import ModbusTCPClient, SILModbusTCPServer, render_prometheus_metrics
from .manifold import ManifoldSpec
from .mgx_cad_twin import solve_mgx_rack_3d_digital_twin
from .openfoam_batch import (
    export_openfoam_stage2b_batch,
    export_stage3_shadow_deploy_kit,
    score_stage2b_openfoam_results,
)
from .openfoam_casegen import generate_lhs_30_manifest
from .ot_security import PersistentAuditLedger
from .physics import RackModelSpec
from .pid_baseline import compare_coolops_vs_pi_baseline
from .pod_mpc import PodHorizonStep, optimize_pod_mpc
from .provenance import provenance_export
from .safety_case import generate_safety_case_report
from .server import CoolOpsAPIServer
from .shadow_runtime import ShadowModeDaemon
from .stress_suite import run_all_computational_gates
from .transient_burst import preset_burst_profile, simulate_ai_burst
from .validation import IngestionReport


def _default_cal(spec: RackModelSpec) -> CalibratedState:
    return CalibratedState(
        rack_id=spec.rack_id,
        fouling_est=0.05,
        r_cond_delta_c_kw=0.0,
        bias_t_j_c=0.0,
        bias_t_hbm_c=0.0,
        discrepancy_slope_c_kw=0.0,
        sigma_t_j_c=0.35,
        sigma_t_hbm_c=0.35,
        q95_t_j_c=0.85,
        q95_t_hbm_c=0.85,
        calibrated_at_ts=time.time(),
        ingestion_report=IngestionReport(0, 0, 0, {}, 0),
        tuning_row_count=0,
        conformal_row_count=0,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="periastra-coolops", description="Periastra CoolOps v1.2.0 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("stage1-gate", help="Run consolidated computational Stage 1 & Stage 2 stress suite")
    sub.add_parser("provenance", help="Print hardware & physical constant provenance registry")
    sub.add_parser("openfoam-manifest", help="Print frozen 30-point LHS OpenFOAM held-out validation manifest")
    p_of_exp = sub.add_parser("openfoam-export-batch", help="Export 30 LHS OpenFOAM cases + 3-grid GCI + Docker/sh runner")
    p_of_exp.add_argument("--out-dir", required=True, help="Target directory for Stage 2b OpenFOAM bundle")
    p_of_exp.add_argument("--no-gci", action="store_true", help="Skip 3-grid Roache GCI study cases")
    p_of_score = sub.add_parser("openfoam-score", help="Score external OpenFOAM held-out 30-point CSV (+ optional GCI JSON)")
    p_of_score.add_argument("--csv", required=True, help="Path to openfoam_heldout_30.csv")
    p_of_score.add_argument("--gci-json", default=None, help="Optional path to gci_3grid.json")
    p_of_score.add_argument("--out", default=None, help="Optional output path for JSON validation report")
    p_sh = sub.add_parser("shadow-deploy-kit", help="Generate zero-write Stage 3 Docker/systemd shadow deployment kit")
    p_sh.add_argument("--out-dir", required=True, help="Target directory for Stage 3 shadow deployment kit")
    p_sh.add_argument("--site-id", default="SITE_ALPHA_01", help="Site identifier (3-64 alphanumeric/._-)")
    p_sh.add_argument("--poll-interval", type=float, default=5.0, help="Read-only telemetry poll interval (s)")
    sub.add_parser("stage2-pid-compare", help="Compare CoolOps against safety-compliant closed-loop PI baseline")
    sub.add_parser("safety-case", help="Run 10 SIL failover drills and emit SHA-256 signed safety-case dossier")

    p_mpc = sub.add_parser("pod-mpc", help="Run receding-horizon Multi-Rack Pod MPC with U/Z manifold & N+1 checks")
    p_mpc.add_argument("--racks", type=int, default=8, help="Racks in pod manifold (2..64)")
    p_mpc.add_argument("--topology", choices=("u_type", "z_type"), default="z_type")
    p_mpc.add_argument("--hours", type=int, default=4, help="Horizon steps (1..24)")

    p_burst = sub.add_parser("burst-check", help="Run sub-second AI training burst transient & boiling check")
    p_burst.add_argument("--preset", choices=("allreduce_spike", "checkpoint_wave", "sustained_overclock"), default="allreduce_spike")
    p_burst.add_argument("--t-sup", type=float, default=26.0, help="Supply coolant temperature (C)")
    p_burst.add_argument("--flow-frac", type=float, default=1.0, help="Flow fraction vs nominal")

    p_sil = sub.add_parser("sil-pod-demo", help="Run loopback Modbus-TCP SIL CDU + ShadowModeDaemon + Prometheus snapshot")
    p_sil.add_argument("--polls", type=int, default=5, help="Number of TCP Modbus-TCP polling cycles")

    p_mgx = sub.add_parser("mgx-twin", help="Run NVIDIA MGX V1.2 / VR_NVL144 CAD-grounded rack + tray digital twin")
    p_mgx.add_argument("--t-sup", type=float, default=24.0)
    p_mgx.add_argument("--flow-frac", type=float, default=1.0)
    p_mgx.add_argument("--topology", choices=("u_type", "z_type"), default="z_type")
    p_mgx.add_argument("--fluid", choices=("pg25", "water"), default="pg25")

    p_srv = sub.add_parser("serve", help="Start hardened multi-threaded HTTP API + Prometheus /metrics server")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8091)
    p_srv.add_argument("--token", required=True, help="Bearer API token (>= 12 chars)")

    args = parser.parse_args(argv)
    if args.cmd == "stage1-gate":
        rep = run_all_computational_gates()
        print(json.dumps(rep, indent=2))
        return 0 if rep["all_computational_gates_passed"] else 1
    if args.cmd == "provenance":
        print(json.dumps({"version": "1.2.0", "physical_facility_validated": False, "constants": provenance_export()}, indent=2))
        return 0
    if args.cmd == "openfoam-manifest":
        print(json.dumps(generate_lhs_30_manifest(), indent=2))
        return 0
    if args.cmd == "openfoam-export-batch":
        res = export_openfoam_stage2b_batch(args.out_dir, include_gci=not args.no_gci)
        print(json.dumps(res, indent=2))
        return 0
    if args.cmd == "openfoam-score":
        with open(args.csv, encoding="utf-8") as fh:
            csv_text = fh.read()
        gci_payload = None
        if args.gci_json:
            with open(args.gci_json, encoding="utf-8") as fh:
                gci_payload = json.load(fh)
        rep = score_stage2b_openfoam_results(csv_text, gci_payload=gci_payload)
        out_str = json.dumps(rep, indent=2)
        if args.out:
            with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(out_str + "\n")
        print(out_str)
        return 0 if rep["stage2b_external_cfd_passed"] else 1
    if args.cmd == "shadow-deploy-kit":
        res = export_stage3_shadow_deploy_kit(args.out_dir, site_id=args.site_id, poll_interval_s=args.poll_interval)
        print(json.dumps(res, indent=2))
        return 0
    if args.cmd == "stage2-pid-compare":
        print(json.dumps(compare_coolops_vs_pi_baseline(), indent=2))
        return 0
    if args.cmd == "safety-case":
        sc = generate_safety_case_report()
        print(json.dumps(sc, indent=2))
        return 0 if sc["sil_failover_drills"]["passed"] else 1
    if args.cmd == "pod-mpc":
        spec = RackModelSpec()
        cal = _default_cal(spec)
        mf = ManifoldSpec(n_racks=args.racks, topology=args.topology)
        horizon = [
            PodHorizonStep(
                step_index=i,
                duration_hr=1.0,
                t_amb_c=23.0 + 3.5 * (i % 4),
                rh_pct=48.0,
                pod_load_frac=0.85 if i % 3 == 0 else 1.05,
                tou_usd_kwh=0.11 if i % 3 == 0 else 0.19,
                burst_peak_frac=1.15 if i % 2 == 1 else None,
            )
            for i in range(max(1, min(24, args.hours)))
        ]
        plan = optimize_pod_mpc(spec, mf, cal, horizon, prev_t_sup_c=23.0)
        print(json.dumps({
            "version": "1.2.0",
            "physical_facility_validated": False,
            "authority_mode": plan.authority_mode,
            "topology": plan.topology,
            "n_racks": plan.n_racks,
            "all_steps_safe": plan.all_steps_safe,
            "mean_pue": plan.mean_pue,
            "min_n1_margin_c": plan.min_n1_margin_c,
            "total_net_value_usd": plan.total_net_value_usd,
            "decisions": [asdict(d) for d in plan.decisions],
            "plan_sha256": plan.plan_sha256,
        }, indent=2))
        return 0 if plan.all_steps_safe else 1
    if args.cmd == "burst-check":
        spec = RackModelSpec()
        segs = preset_burst_profile(args.preset)
        res = simulate_ai_burst(spec, segs, t_sup_c=args.t_sup, flow_frac=args.flow_frac)
        print(json.dumps({
            "preset": args.preset,
            "survived_ucb95": res.survived_ucb95,
            "peak_t_j_ucb95_c": round(res.peak_t_j_ucb95_c, 3),
            "peak_t_hbm_ucb95_c": round(res.peak_t_hbm_ucb95_c, 3),
            "time_to_throttle_s": res.time_to_throttle_s,
            "boiling_limit_flag": res.boiling_limit_flag,
            "first_law_rel_err": res.first_law_rel_err,
            "recommended_power_cap_kw": res.recommended_power_cap_kw,
        }, indent=2))
        return 0
    if args.cmd == "sil-pod-demo":
        spec = RackModelSpec()
        cal = _default_cal(spec)
        with tempfile.TemporaryDirectory() as tmp:
            ledger = PersistentAuditLedger(os.path.join(tmp, "sil_demo.sqlite"))
            daemon = ShadowModeDaemon("SIL_LOOPBACK_POD", spec, cal, ledger)
            srv = SILModbusTCPServer(("127.0.0.1", 0), spec=spec)
            port = srv.start_background()
            try:
                client = ModbusTCPClient("127.0.0.1", port=port, unit_id=1, timeout_s=2.0)
                t0 = time.time()
                records = []
                for k in range(max(1, args.polls)):
                    srv.set_operating_point(t_sup_c=23.5 + 0.5 * k, load_frac=0.95 + 0.03 * k)
                    sample = client.poll_sample(timestamp=t0 + k * 5.0)
                    rec = daemon.process_sample(sample)
                    records.append(asdict(rec))
                metrics = render_prometheus_metrics(
                    version="1.2.0",
                    authority_mode=daemon.authority_mode,
                    physical_facility_validated=False,
                    request_counts={"sil_modbus_polls": args.polls},
                    gauges={
                        "coolops_shadow_writes_issued_total": float(daemon.writes_issued),
                        "coolops_last_headroom_kw": float(records[-1]["headroom_kw"] or 0.0),
                    },
                )
                print(json.dumps({
                    "summary": daemon.status_summary(),
                    "last_record": records[-1],
                    "prometheus_preview": metrics.strip().splitlines()[:10],
                }, indent=2))
            finally:
                srv.stop_background()
                ledger.close()
        return 0
    if args.cmd == "mgx-twin":
        twin = solve_mgx_rack_3d_digital_twin(
            t_sup_c=args.t_sup,
            rack_flow_frac=args.flow_frac,
            topology=args.topology,
            fluid=args.fluid,
        )
        print(json.dumps(asdict(twin), indent=2))
        return 0
    if args.cmd == "serve":
        srv = CoolOpsAPIServer((args.host, args.port), api_token=args.token)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
