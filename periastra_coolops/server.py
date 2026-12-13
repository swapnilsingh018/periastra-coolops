"""Hardened multi-threaded HTTP API server & testable request router (Stage 1 Criteria 5 & 6; CO-36).

Separates pure request dispatch (`CoolOpsAPIApp.dispatch`) from the `ThreadingHTTPServer`
transport so BOTH live TCP sockets (`serve`) and sandboxed in-process 620-request fuzzing /
20-thread concurrent load tests execute the exact same auth, body-limit, schema, concurrency,
and compute-budget code paths.
"""

from __future__ import annotations

from dataclasses import asdict
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import threading
import time
from typing import Any, Mapping

from .calibration import CalibratedState, calibrate_rack_from_telemetry
from .diagnostics import diagnose_rack
from .optimizer import compute_scheduler_headroom, optimize_single_hour, serialize_headroom
from .physics import RackModelSpec
from .safety import evaluate_refusal_gate
from .validation import IngestionReport, TelemetryValidationError, validate_live_sample


def _default_calibrated_state(spec: RackModelSpec) -> CalibratedState:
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


class CoolOpsAPIApp:
    """Thread-safe HTTP request dispatcher enforcing auth, body caps, budgets, and concurrency limits."""

    def __init__(
        self,
        api_token: str,
        spec: RackModelSpec | None = None,
        max_body_bytes: int = 262_144,
        max_concurrent_requests: int = 32,
        max_calibration_rows: int = 2000,
    ) -> None:
        if not api_token or len(api_token) < 12:
            raise ValueError("api_token must be at least 12 characters")
        self.api_token = api_token
        self.spec = spec or RackModelSpec()
        self.cal_state = _default_calibrated_state(self.spec)
        self.max_body_bytes = int(max_body_bytes)
        self.max_calibration_rows = int(max_calibration_rows)
        self.conc_sem = threading.BoundedSemaphore(max_concurrent_requests)
        self.state_lock = threading.RLock()

    @staticmethod
    def _require_finite_float(data: dict[str, Any], key: str, lo: float, hi: float) -> float:
        if key not in data:
            raise ValueError(f"Missing required field '{key}'")
        v = data[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"Field '{key}' must be numeric")
        fv = float(v)
        if not math.isfinite(fv) or fv < lo or fv > hi:
            raise ValueError(f"Field '{key}' out of range [{lo}, {hi}]: {fv}")
        return fv

    def dispatch(
        self,
        method: str,
        path: str,
        headers: Mapping[str, str],
        raw_body: bytes = b"",
    ) -> tuple[int, dict[str, Any]]:
        """Process one HTTP request end-to-end and return `(status_code, response_dict)`."""
        norm_headers = {k.lower(): v for k, v in headers.items()}

        if method == "GET":
            if path == "/healthz":
                return 200, {
                    "status": "ok",
                    "version": "0.7.0",
                    "physical_facility_validated": False,
                    "authority_mode": "READ_ONLY_ADVISORY",
                }
            return 404, {"error": "not_found"}

        if method != "POST" or path not in ("/v1/diagnose", "/v1/optimize", "/v1/calibrate", "/v1/headroom"):
            return 404, {"error": "not_found"}

        # 1. Mandatory Bearer authentication (401 on every unauthenticated compute call)
        auth = norm_headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            return 401, {"error": "unauthorized", "detail": "Missing Bearer token"}
        if not hmac.compare_digest(auth[7:].strip(), self.api_token):
            return 401, {"error": "unauthorized", "detail": "Invalid Bearer token"}

        # 2. Hard body cap (413 Payload Too Large)
        cl_raw = norm_headers.get("content-length")
        if cl_raw is not None:
            try:
                cl_val = int(cl_raw)
            except ValueError:
                return 400, {"error": "bad_request", "detail": "Invalid Content-Length"}
            if cl_val < 0:
                return 400, {"error": "bad_request", "detail": "Negative Content-Length"}
            if cl_val > self.max_body_bytes:
                return 413, {"error": "payload_too_large", "max_bytes": self.max_body_bytes}
        if len(raw_body) > self.max_body_bytes:
            return 413, {"error": "payload_too_large", "max_bytes": self.max_body_bytes}

        # 3. Concurrency backpressure (429 Too Many Requests under overload)
        if not self.conc_sem.acquire(blocking=False):
            return 429, {"error": "too_many_requests", "detail": "Server concurrency budget saturated"}

        try:
            try:
                body = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                return 400, {"error": "invalid_json", "detail": str(exc)}
            if not isinstance(body, dict):
                return 400, {"error": "invalid_body", "detail": "Expected JSON object"}

            if path == "/v1/diagnose":
                window = body.get("window")
                if not isinstance(window, list) or len(window) == 0 or len(window) > 120:
                    return 400, {"error": "invalid_window", "detail": "window must be a list of 1..120 telemetry objects"}
                if not all(isinstance(row, dict) for row in window):
                    return 400, {"error": "invalid_window", "detail": "every window item must be a JSON object"}
                # Reject malformed / unit-error telemetry bodies loudly with 422 (Stage 1 Criterion 5)
                validate_live_sample(window[-1], check_energy_balance=False)
                now_ts = body.get("now_ts")
                if now_ts is not None and (isinstance(now_ts, bool) or not isinstance(now_ts, (int, float)) or not math.isfinite(now_ts)):
                    return 400, {"error": "invalid_now_ts"}
                with self.state_lock:
                    cal = self.cal_state
                rep = diagnose_rack(self.spec, cal, window, now_ts=float(now_ts) if now_ts is not None else None)
                ref = evaluate_refusal_gate(self.spec, cal, window, now_ts=float(now_ts) if now_ts is not None else None)
                return 200, {
                    "status": rep.status,
                    "refusal_verdict": ref.verdict,
                    "refusal_reason": ref.reason,
                    "faults": [asdict(f) for f in rep.faults],
                    "estimated_flow_loss_pct": round(rep.estimated_flow_loss_pct, 2),
                    "estimated_fouling": round(rep.estimated_fouling, 4),
                }

            if path == "/v1/optimize":
                t_amb = self._require_finite_float(body, "t_amb_c", -35.0, 60.0)
                rh = self._require_finite_float(body, "rh_pct", 1.0, 100.0)
                p_it = self._require_finite_float(body, "p_it_kw", 10.0, 300.0)
                tou = self._require_finite_float(body, "tou_usd_kwh", 0.01, 2.0) if "tou_usd_kwh" in body else 0.14
                prev_t = self._require_finite_float(body, "prev_t_sup_c", 10.0, 50.0) if body.get("prev_t_sup_c") is not None else None
                window = body.get("window")
                if window is not None and (not isinstance(window, list) or len(window) > 120 or not all(isinstance(r, dict) for r in window)):
                    return 400, {"error": "invalid_window"}
                with self.state_lock:
                    cal = self.cal_state
                ref = evaluate_refusal_gate(self.spec, cal, window)
                res = optimize_single_hour(
                    self.spec, cal, t_amb, rh, p_it, tou_usd_kwh=tou, prev_t_sup_c=prev_t, refusal=ref
                )
                return 200, {
                    "certificate": asdict(res.certificate),
                    "expected_pue": res.expected_pue,
                    "expected_cooling_kw": res.expected_cooling_kw,
                    "dew_point_c": res.dew_point_c,
                }

            if path == "/v1/headroom":
                t_sup = self._require_finite_float(body, "t_sup_c", 8.0, 50.0)
                flow_lpm = self._require_finite_float(body, "flow_lpm", 20.0, 400.0)
                t_amb = self._require_finite_float(body, "t_amb_c", -35.0, 60.0)
                p_it = self._require_finite_float(body, "p_it_kw", 5.0, 300.0)
                with self.state_lock:
                    cal = self.cal_state
                hr = compute_scheduler_headroom(self.spec, cal, t_sup, flow_lpm, t_amb, p_it, now_ts=time.time())
                return 200, serialize_headroom(hr)

            if path == "/v1/calibrate":
                rows = body.get("rows")
                if not isinstance(rows, list) or len(rows) == 0 or len(rows) > self.max_calibration_rows:
                    return 400, {
                        "error": "invalid_rows_budget",
                        "detail": f"rows must be a list of 1..{self.max_calibration_rows} objects",
                    }
                cal = calibrate_rack_from_telemetry(self.spec, rows)
                with self.state_lock:
                    self.cal_state = cal
                return 200, {
                    "status": "calibrated",
                    "fouling_est": round(cal.fouling_est, 4),
                    "r_cond_delta_c_kw": round(cal.r_cond_delta_c_kw, 5),
                    "q95_t_j_c": round(cal.q95_t_j_c, 3),
                    "q95_t_hbm_c": round(cal.q95_t_hbm_c, 3),
                    "ingestion_report": asdict(cal.ingestion_report),
                }

            return 404, {"error": "not_found"}

        except (ValueError, TypeError, TelemetryValidationError) as exc:
            return 422, {"error": "validation_error", "detail": str(exc)}
        except Exception:
            return 400, {"error": "malformed_request"}
        finally:
            self.conc_sem.release()


class CoolOpsAPIServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        api_token: str,
        spec: RackModelSpec | None = None,
        max_body_bytes: int = 262_144,
        max_concurrent_requests: int = 32,
        max_calibration_rows: int = 2000,
    ) -> None:
        self.app = CoolOpsAPIApp(
            api_token=api_token,
            spec=spec,
            max_body_bytes=max_body_bytes,
            max_concurrent_requests=max_concurrent_requests,
            max_calibration_rows=max_calibration_rows,
        )
        super().__init__(server_address, CoolOpsRequestHandler)


class CoolOpsRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _finish(self, code: int, obj: dict[str, Any]) -> None:
        raw = json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        srv: CoolOpsAPIServer = self.server  # type: ignore[assignment]
        code, obj = srv.app.dispatch("GET", self.path, dict(self.headers.items()))
        self._finish(code, obj)

    def do_POST(self) -> None:
        srv: CoolOpsAPIServer = self.server  # type: ignore[assignment]
        cl_raw = self.headers.get("Content-Length")
        raw = b""
        if cl_raw is not None:
            try:
                length = int(cl_raw)
            except ValueError:
                self._finish(400, {"error": "bad_request", "detail": "Invalid Content-Length"})
                return
            if length > srv.app.max_body_bytes:
                self._finish(413, {"error": "payload_too_large", "max_bytes": srv.app.max_body_bytes})
                return
            if length > 0:
                raw = self.rfile.read(length)
        code, obj = srv.app.dispatch("POST", self.path, dict(self.headers.items()), raw)
        self._finish(code, obj)
