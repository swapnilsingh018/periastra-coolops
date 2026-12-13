"""CLI entrypoint for Periastra CoolOps v0.9.0."""

from __future__ import annotations

import argparse
import json
import sys

from .openfoam_batch import (
    export_openfoam_stage2b_batch,
    export_stage3_shadow_deploy_kit,
    score_stage2b_openfoam_results,
)
from .openfoam_casegen import generate_lhs_30_manifest
from .pid_baseline import compare_coolops_vs_pi_baseline
from .provenance import provenance_export
from .safety_case import generate_safety_case_report
from .server import CoolOpsAPIServer
from .stress_suite import run_all_computational_gates


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="periastra-coolops", description="Periastra CoolOps v0.9.0 CLI")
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
    p_srv = sub.add_parser("serve", help="Start hardened multi-threaded HTTP API server")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8091)
    p_srv.add_argument("--token", required=True, help="Bearer API token (>= 12 chars)")

    args = parser.parse_args(argv)
    if args.cmd == "stage1-gate":
        rep = run_all_computational_gates()
        print(json.dumps(rep, indent=2))
        return 0 if rep["all_computational_gates_passed"] else 1
    if args.cmd == "provenance":
        print(json.dumps({"version": "0.9.0", "physical_facility_validated": False, "constants": provenance_export()}, indent=2))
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
