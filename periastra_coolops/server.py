"""On-Premise Localhost HTTP+JSON Optimization & Fault-Certification Worker for Periastra CoolOps."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Tuple

from .certificates import verify_certificate
from .climates import list_hubs
from .financials import run_campus_audit
from .hardware import get_rack_platform, list_rack_platforms
from .optimizer import optimize_single_hour
from .physics import evaluate_rack_steady, simulate_n1_fault_transient

MAX_BODY_BYTES = 2 * 1024 * 1024


def handle_evaluate_request(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    try:
        plat = get_rack_platform(str(body.get("rack_id", "gb200_nvl72")))
        st = evaluate_rack_steady(
            plat,
            t_sup_c=float(body["t_sup_c"]),
            flow_frac=float(body.get("flow_frac", 1.0)),
            power_cap_frac=float(body.get("power_cap_frac", 1.0)),
            t_amb_c=float(body.get("t_amb_c", 25.0)),
            t_wb_c=float(body.get("t_wb_c", 19.0)),
            fouling=float(body.get("fouling", 0.0)),
            elec_price_kwh=float(body.get("elec_price_kwh", 0.12)),
            tes_assist_kw=float(body.get("tes_assist_kw", 0.0)),
        )
        return 200, st.to_dict()
    except Exception as exc:
        return 400, {"error": f"{type(exc).__name__}: {exc}"}


def handle_optimize_hour_request(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    try:
        plat = get_rack_platform(str(body.get("rack_id", "gb200_nvl72")))
        dec = optimize_single_hour(
            plat,
            t_amb_c=float(body["t_amb_c"]),
            t_wb_c=float(body.get("t_wb_c", float(body["t_amb_c"]) - 6.0)),
            elec_price_kwh=float(body.get("elec_price_kwh", 0.12)),
            strategy=str(body.get("strategy", "periastra_coolops_mpc")),
            fouling=float(body.get("fouling", 0.15)),
            require_n1_survival=bool(body.get("require_n1_survival", True)),
        )
        return 200, dec.to_dict()
    except Exception as exc:
        return 400, {"error": f"{type(exc).__name__}: {exc}"}


def handle_fault_request(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    try:
        plat = get_rack_platform(str(body.get("rack_id", "gb200_nvl72")))
        res = simulate_n1_fault_transient(
            plat,
            t_sup_c=float(body["t_sup_c"]),
            flow_frac=float(body.get("flow_frac", 1.0)),
            power_cap_frac=float(body.get("power_cap_frac", 1.0)),
            fouling=float(body.get("fouling", 0.15)),
            fault_type=str(body.get("fault_type", "cdu_pump_trip")),
            duration_s=float(body.get("duration_s", 180.0)),
        )
        return 200, res.to_dict()
    except Exception as exc:
        return 400, {"error": f"{type(exc).__name__}: {exc}"}


def handle_audit_request(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    try:
        hours = int(body.get("n_hours", 720))
        if hours < 24 or hours > 8760:
            return 400, {"error": "n_hours must lie in [24, 8760]"}
        rep = run_campus_audit(
            rack_id=str(body.get("rack_id", "gb200_nvl72")),
            hub_id=str(body.get("hub_id", "ercot_west_tx")),
            n_racks=int(body.get("n_racks", 400)),
            fouling=float(body.get("fouling", 0.15)),
            n_hours=hours,
        )
        return 200, rep
    except Exception as exc:
        return 400, {"error": f"{type(exc).__name__}: {exc}"}


def handle_verify_cert_request(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    cert = body.get("certificate")
    if not isinstance(cert, dict):
        return 400, {"error": "Field 'certificate' must be a JSON object"}
    ok, exp, clm = verify_certificate(cert)
    return 200, {"valid": ok, "expected_sha256": exp, "claimed_sha256": clm}


class _Handler(BaseHTTPRequestHandler):
    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "service": "periastra-coolops",
                    "hardware": list_rack_platforms(),
                    "hubs": list_hubs(),
                },
            )
            return
        self._send_json(404, {"error": f"Unknown endpoint {self.path}"})

    def do_POST(self) -> None:
        cl = int(self.headers.get("Content-Length", "0"))
        if cl <= 0 or cl > MAX_BODY_BYTES:
            self._send_json(413, {"error": "Invalid or oversized payload"})
            return
        try:
            body = json.loads(self.rfile.read(cl).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object")
        except Exception as exc:
            self._send_json(400, {"error": f"Invalid JSON: {exc}"})
            return

        routes = {
            "/v1/evaluate": handle_evaluate_request,
            "/v1/optimize-hour": handle_optimize_hour_request,
            "/v1/simulate-fault": handle_fault_request,
            "/v1/audit-campus": handle_audit_request,
            "/v1/verify-cert": handle_verify_cert_request,
        }
        fn = routes.get(self.path)
        if fn is None:
            self._send_json(404, {"error": f"Unknown endpoint {self.path}"})
            return
        st, out = fn(body)
        self._send_json(st, out)


def serve_http(*, host: str = "127.0.0.1", port: int = 8096) -> None:
    srv = ThreadingHTTPServer((host, port), _Handler)
    print(f"Periastra CoolOps REST worker listening on http://{host}:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
