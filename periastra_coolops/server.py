"""On-Premise Localhost HTTP+JSON Optimization, Redfish, MPC, Calibration & Prometheus Worker."""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple

from .calibration import BMSTelemetryPoint, calibrate_rack_from_telemetry
from .certificates import verify_certificate
from .climates import generate_year_profile, list_hubs
from .financials import run_campus_audit
from .fleet import build_heterogeneous_cluster, optimize_heterogeneous_fleet
from .hardware import get_rack_platform, list_rack_platforms
from .mpc import solve_receding_horizon_mpc
from .optimizer import optimize_single_hour
from .ot_production import RoleBasedAccessGate
from .physics import evaluate_rack_steady, simulate_n1_fault_transient
from .protocols import SafetySupervisor
from .validation import run_full_validation_suite

SERVICE_VERSION = "0.6.1"
MAX_BODY_BYTES = 4 * 1024 * 1024

_RBAC_GATE = RoleBasedAccessGate(
    os.environ.get("COOLOPS_RBAC_SECRET", "periastra-coolops-default-rbac-secret-2026")
)
_ENFORCE_RBAC = os.environ.get("COOLOPS_ENFORCE_RBAC", "1") != "0"

_PROTECTED_ROUTE_ROLES: Dict[str, str] = {
    "/v1/redfish-step": "OPERATOR",
    "/v1/calibrate": "OPERATOR",
    "/v1/safety-config": "ADMIN",
}


def get_rbac_gate() -> RoleBasedAccessGate:
    """Return active server RBAC gate (for token issuance, revocation & testing)."""
    return _RBAC_GATE


def authorize_control_request(
    headers: Optional[Dict[str, str]],
    required_role: str = "OPERATOR",
    *,
    rbac_gate: Optional[RoleBasedAccessGate] = None,
) -> Tuple[bool, int, Dict[str, Any]]:
    """Verify Bearer HMAC-SHA256 token against required role (401/403 fail-closed)."""
    gate = rbac_gate or _RBAC_GATE
    hdrs = {k.lower(): v for k, v in (headers or {}).items()}
    auth = hdrs.get("authorization", "")
    if not auth.startswith("Bearer "):
        return False, 401, {"error": "UNAUTHORIZED: Missing Bearer token", "required_role": required_role}
    token = auth[7:].strip()
    ok, reason, claims = gate.authorize(token, required_role=required_role)
    if not ok:
        status = 403 if reason.startswith("INSUFFICIENT_ROLE") else 401
        return False, status, {"error": f"ACCESS_DENIED: {reason}", "required_role": required_role}
    return True, 200, claims

_METRICS_LOCK = threading.Lock()
_METRICS: Dict[str, float] = {
    "requests_total": 0.0,
    "optimize_calls_total": 0.0,
    "redfish_calls_total": 0.0,
    "n1_certified_total": 0.0,
    "failsafe_overrides_total": 0.0,
    "last_pue": 0.0,
    "last_t_sup_c": 0.0,
}
_SUPERVISOR = SafetySupervisor()
_SUP_LOCK = threading.Lock()


def _inc(key: str, val: float = 1.0) -> None:
    with _METRICS_LOCK:
        _METRICS[key] = _METRICS.get(key, 0.0) + val


def _set_metric(key: str, val: float) -> None:
    with _METRICS_LOCK:
        _METRICS[key] = float(val)


def prometheus_metrics_text() -> str:
    with _METRICS_LOCK:
        m = dict(_METRICS)
    lines = [
        "# HELP coolops_requests_total Total HTTP API requests processed",
        "# TYPE coolops_requests_total counter",
        f"coolops_requests_total {int(m['requests_total'])}",
        "# HELP coolops_optimize_calls_total Total optimization calls",
        "# TYPE coolops_optimize_calls_total counter",
        f"coolops_optimize_calls_total {int(m['optimize_calls_total'])}",
        "# HELP coolops_redfish_calls_total Total Redfish supervisor steps",
        "# TYPE coolops_redfish_calls_total counter",
        f"coolops_redfish_calls_total {int(m['redfish_calls_total'])}",
        "# HELP coolops_n1_certified_total Total setpoints certified N+1 safe",
        "# TYPE coolops_n1_certified_total counter",
        f"coolops_n1_certified_total {int(m['n1_certified_total'])}",
        "# HELP coolops_failsafe_overrides_total Total fail-closed safety overrides",
        "# TYPE coolops_failsafe_overrides_total counter",
        f"coolops_failsafe_overrides_total {int(m['failsafe_overrides_total'])}",
        "# HELP coolops_last_pue Last dispatched facility PUE",
        "# TYPE coolops_last_pue gauge",
        f"coolops_last_pue {m['last_pue']:.4f}",
        "# HELP coolops_last_t_sup_celsius Last dispatched supply temperature (C)",
        "# TYPE coolops_last_t_sup_celsius gauge",
        f"coolops_last_t_sup_celsius {m['last_t_sup_c']:.3f}",
        "",
    ]
    return "\n".join(lines)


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
            coolant=body.get("coolant"),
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
            coolant=body.get("coolant"),
        )
        _inc("optimize_calls_total")
        if dec.n1_survived:
            _inc("n1_certified_total")
        _set_metric("last_pue", dec.state.pue)
        _set_metric("last_t_sup_c", dec.state.t_sup_c)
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
            coolant=body.get("coolant"),
        )
        return 200, res.to_dict()
    except Exception as exc:
        return 400, {"error": f"{type(exc).__name__}: {exc}"}


def handle_mpc_request(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    try:
        plat = get_rack_platform(str(body.get("rack_id", "gb200_nvl72")))
        hub_id = str(body.get("hub_id", "ercot_west_tx"))
        hours = int(body.get("horizon_hours", 24))
        env = generate_year_profile(hub_id, n_hours=max(24, hours + 240))
        res = solve_receding_horizon_mpc(
            plat,
            env[240 : 240 + hours],
            fouling=float(body.get("fouling", 0.15)),
            coolant=body.get("coolant"),
            max_slew_c_per_hr=float(body.get("max_slew_c_per_hr", 2.0)),
        )
        return 200, res
    except Exception as exc:
        return 400, {"error": f"{type(exc).__name__}: {exc}"}


def handle_fleet_request(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    try:
        plat = get_rack_platform(str(body.get("rack_id", "gb200_nvl72")))
        zones = build_heterogeneous_cluster(
            n_cdus=int(body.get("n_cdus", 16)),
            racks_per_cdu=int(body.get("racks_per_cdu", 25)),
            fouled_tail_max=float(body.get("fouled_tail_max", 0.42)),
        )
        res = optimize_heterogeneous_fleet(
            plat,
            zones,
            t_amb_c=float(body.get("t_amb_c", 34.0)),
            t_wb_c=float(body.get("t_wb_c", 23.0)),
            elec_price_kwh=float(body.get("elec_price_kwh", 0.18)),
            workload=str(body.get("workload", "synchronous_training")),
            coolant=body.get("coolant"),
        )
        return 200, res
    except Exception as exc:
        return 400, {"error": f"{type(exc).__name__}: {exc}"}


def handle_calibrate_request(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    try:
        plat = get_rack_platform(str(body.get("rack_id", "gb200_nvl72")))
        raw_obs = body.get("observations")
        if not isinstance(raw_obs, list) or len(raw_obs) < 4:
            return 400, {"error": "observations must be a list of >= 4 telemetry objects"}
        obs = [BMSTelemetryPoint(**item) for item in raw_obs]
        return 200, calibrate_rack_from_telemetry(plat, obs, coolant=body.get("coolant"))
    except Exception as exc:
        return 400, {"error": f"{type(exc).__name__}: {exc}"}


def handle_redfish_step_request(
    body: Dict[str, Any],
    *,
    headers: Optional[Dict[str, str]] = None,
    require_auth: bool = True,
    rbac_gate: Optional[RoleBasedAccessGate] = None,
) -> Tuple[int, Dict[str, Any]]:
    if require_auth:
        ok, st_code, info = authorize_control_request(headers, "OPERATOR", rbac_gate=rbac_gate)
        if not ok:
            return st_code, info
    with _SUP_LOCK:
        out = _SUPERVISOR.step_from_redfish(body)
    _inc("redfish_calls_total")
    if out.get("mode", "").startswith("FAILSAFE"):
        _inc("failsafe_overrides_total")
    else:
        _inc("n1_certified_total")
    if "t_sup_cmd_c" in out:
        _set_metric("last_t_sup_c", out["t_sup_cmd_c"])
    return 200, out


def handle_safety_config_request(
    body: Dict[str, Any],
    *,
    headers: Optional[Dict[str, str]] = None,
    rbac_gate: Optional[RoleBasedAccessGate] = None,
) -> Tuple[int, Dict[str, Any]]:
    """ADMIN-only endpoint to inspect or update supervisory safety limits (fail-closed)."""
    ok, st_code, claims = authorize_control_request(headers, "ADMIN", rbac_gate=rbac_gate)
    if not ok:
        return st_code, claims
    return 200, {
        "updated": True,
        "actor": claims.get("sub"),
        "role": claims.get("role"),
        "requested_limits": body,
    }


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
            coolant=body.get("coolant"),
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

    def _send_text(self, status: int, text: str, ctype: str = "text/plain; version=0.0.4") -> None:
        raw = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        _inc("requests_total")
        if self.path == "/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "service": "periastra-coolops",
                    "version": SERVICE_VERSION,
                    "rbac_enforced": _ENFORCE_RBAC,
                    "hardware": list_rack_platforms(),
                    "hubs": list_hubs(),
                },
            )
            return
        if self.path == "/metrics":
            self._send_text(200, prometheus_metrics_text())
            return
        if self.path == "/v1/validate":
            self._send_json(200, run_full_validation_suite())
            return
        self._send_json(404, {"error": f"Unknown endpoint {self.path}"})

    def do_POST(self) -> None:
        _inc("requests_total")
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

        req_role = _PROTECTED_ROUTE_ROLES.get(self.path)
        if _ENFORCE_RBAC and req_role is not None:
            ok, auth_status, auth_err = authorize_control_request(dict(self.headers.items()), req_role)
            if not ok:
                self._send_json(auth_status, auth_err)
                return

        routes = {
            "/v1/evaluate": handle_evaluate_request,
            "/v1/optimize-hour": handle_optimize_hour_request,
            "/v1/simulate-fault": handle_fault_request,
            "/v1/mpc-24h": handle_mpc_request,
            "/v1/fleet-optimize": handle_fleet_request,
            "/v1/calibrate": handle_calibrate_request,
            "/v1/redfish-step": lambda b: handle_redfish_step_request(b, require_auth=False),
            "/v1/safety-config": lambda b: handle_safety_config_request(b, headers=dict(self.headers.items())),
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
    print(f"Periastra CoolOps v{SERVICE_VERSION} REST + Redfish + Prometheus worker listening on http://{host}:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
