"""Command-line interface for Periastra CoolOps AI Data-Center Co-Optimizer."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .certificates import verify_certificate
from .climates import list_hubs
from .financials import run_campus_audit, run_global_matrix_benchmark
from .hardware import get_rack_platform, list_rack_platforms
from .optimizer import STRATEGIES, optimize_single_hour
from .physics import simulate_n1_fault_transient
from .server import serve_http


def _write_json(path: Optional[str], data: object) -> None:
    text = json.dumps(data, indent=2)
    if path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    else:
        print(text)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="periastra-coolops",
        description="Periastra CoolOps: Physics-Exact AI Data-Center Cooling, Silicon-Leakage & Grid-TOU Co-Optimizer.",
    )
    parser.add_argument("--version", action="version", version=f"periastra-coolops {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list-hardware", help="List supported liquid-cooled GPU rack platforms")
    sub.add_parser("list-hubs", help="List global AI data-center climate & TOU tariff hubs")

    p_opt = sub.add_parser("optimize-hour", help="Optimize a single hour setpoint with N+1 certification")
    p_opt.add_argument("--rack", default="gb200_nvl72")
    p_opt.add_argument("--t-amb", type=float, default=28.0)
    p_opt.add_argument("--t-wb", type=float, default=21.0)
    p_opt.add_argument("--price", type=float, default=0.14)
    p_opt.add_argument("--fouling", type=float, default=0.15)
    p_opt.add_argument("--strategy", default="periastra_coolops_mpc", choices=STRATEGIES)
    p_opt.add_argument("--out", default=None)

    p_flt = sub.add_parser("simulate-fault", help="Run exact 180s RK2 N+1 CDU pump-trip or chiller-loss ODE")
    p_flt.add_argument("--rack", default="gb200_nvl72")
    p_flt.add_argument("--t-sup", type=float, default=32.0)
    p_flt.add_argument("--flow", type=float, default=1.0)
    p_flt.add_argument("--fouling", type=float, default=0.15)
    p_flt.add_argument("--fault", default="cdu_pump_trip", choices=("cdu_pump_trip", "chiller_loss", "combined_n1"))
    p_flt.add_argument("--duration", type=float, default=180.0)
    p_flt.add_argument("--out", default=None)

    p_aud = sub.add_parser("audit", help="Run full-year (8,760-hr) 4-strategy AI campus physics & financial audit")
    p_aud.add_argument("--rack", default="gb200_nvl72")
    p_aud.add_argument("--hub", default="ercot_west_tx")
    p_aud.add_argument("--racks", type=int, default=400)
    p_aud.add_argument("--fouling", type=float, default=0.15)
    p_aud.add_argument("--hours", type=int, default=8760)
    p_aud.add_argument("--out", default=None)

    p_bm = sub.add_parser("benchmark", help="Run global 4-Hub x 3-Rack 8,760-hr matrix benchmark (105,120 hours)")
    p_bm.add_argument("--racks", type=int, default=400)
    p_bm.add_argument("--fouling", type=float, default=0.15)
    p_bm.add_argument("--hours", type=int, default=8760)
    p_bm.add_argument("--out", default="global_benchmark_report.json")

    p_vc = sub.add_parser("verify-cert", help="Cryptographically verify SHA-256 operational or audit receipt JSON")
    p_vc.add_argument("path")

    p_srv = sub.add_parser("serve", help="Launch on-prem localhost HTTP+JSON optimization & audit worker")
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
        if args.cmd == "optimize-hour":
            plat = get_rack_platform(args.rack)
            dec = optimize_single_hour(
                plat,
                t_amb_c=args.t_amb,
                t_wb_c=args.t_wb,
                elec_price_kwh=args.price,
                strategy=args.strategy,
                fouling=args.fouling,
            )
            _write_json(args.out, dec.to_dict())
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
            )
            _write_json(args.out, rep)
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
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
