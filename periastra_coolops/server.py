"""Hardened multi-threaded HTTP API server & testable request router (Stage 1 Criteria 5 & 6; CO-36 + v1.0 Pod MPC & Metrics).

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
from .collectors import render_prometheus_metrics
from .diagnostics import diagnose_rack
from .manifold import ManifoldSpec
from .mgx_cad_twin import solve_mgx_rack_3d_digital_twin
from .optimizer import compute_scheduler_headroom, optimize_single_hour, serialize_headroom
from .physics import RackModelSpec
from .pod_mpc import PodHorizonStep, optimize_pod_mpc
from .safety import evaluate_refusal_gate
from .transient_burst import BurstSegment, simulate_ai_burst
from .validation import IngestionReport, TelemetryValidationError, validate_live_sample

COOLOPS_API_VERSION = "1.2.0"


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
        self._route_counts: dict[str, int] = {}
        self._gauges: dict[str, float] = {
            "coolops_shadow_writes_issued_total": 0.0,
        }

    def _bump_route(self, route: str, gauges: Mapping[str, float] | None = None) -> None:
        with self.state_lock:
            self._route_counts[route] = self._route_counts.get(route, 0) + 1
            if gauges:
                for k, v in gauges.items():
                    fv = float(v)
                    if math.isfinite(fv):
                        self._gauges[k] = fv

    def metrics_text(self) -> str:
        with self.state_lock:
            counts = dict(self._route_counts)
            gauges = dict(self._gauges)
        return render_prometheus_metrics(
            version=COOLOPS_API_VERSION,
            authority_mode="READ_ONLY_ADVISORY",
            physical_facility_validated=False,
            request_counts=counts,
            gauges=gauges,
        )

    @staticmethod
    def _require_finite_float(data: Mapping[str, Any], key: str, lo: float, hi: float) -> float:
        if key not in data:
            raise ValueError(f"Missing required field '{key}'")
        v = data[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"Field '{key}' must be numeric")
        fv = float(v)
        if not math.isfinite(fv) or fv < lo or fv > hi:
            raise ValueError(f"Field '{key}' out of range [{lo}, {hi}]: {fv}")
        return fv

    def _check_bearer(self, norm_headers: Mapping[str, str]) -> tuple[int, dict[str, Any]] | None:
        auth = norm_headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            return 401, {"error": "unauthorized", "detail": "Missing Bearer token"}
        if not hmac.compare_digest(auth[7:].strip(), self.api_token):
            return 401, {"error": "unauthorized", "detail": "Invalid Bearer token"}
        return None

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
                self._bump_route("/healthz")
                return 200, {
                    "status": "ok",
                    "version": COOLOPS_API_VERSION,
                    "physical_facility_validated": False,
                    "authority_mode": "READ_ONLY_ADVISORY",
                }
            if path == "/metrics":
                denied = self._check_bearer(norm_headers)
                if denied is not None:
                    return denied
                self._bump_route("/metrics")
                return 200, {
                    "content_type": "text/plain; version=0.0.4; charset=utf-8",
                    "metrics_text": self.metrics_text(),
                }
            return 404, {"error": "not_found"}

        allowed_posts = (
            "/v1/diagnose",
            "/v1/optimize",
            "/v1/calibrate",
            "/v1/headroom",
            "/v1/pod/optimize",
            "/v1/burst/simulate",
            "/v1/mgx/twin",
        )
        if method != "POST" or path not in allowed_posts:
            return 404, {"error": "not_found"}

        # 1. Mandatory Bearer authentication (401 on every unauthenticated compute call)
        denied = self._check_bearer(norm_headers)
        if denied is not None:
            return denied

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
                validate_live_sample(window[-1], check_energy_balance=False)
                now_ts = body.get("now_ts")
                if now_ts is not None and (isinstance(now_ts, bool) or not isinstance(now_ts, (int, float)) or not math.isfinite(now_ts)):
                    return 400, {"error": "invalid_now_ts"}
                with self.state_lock:
                    cal = self.cal_state
                rep = diagnose_rack(self.spec, cal, window, now_ts=float(now_ts) if now_ts is not None else None)
                ref = evaluate_refusal_gate(self.spec, cal, window, now_ts=float(now_ts) if now_ts is not None else None)
                self._bump_route("/v1/diagnose", {"coolops_estimated_fouling": rep.estimated_fouling})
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
                gauges = {"coolops_dew_point_c": res.dew_point_c}
                if res.expected_pue is not None:
                    gauges["coolops_last_pue"] = res.expected_pue
                if res.expected_cooling_kw is not None:
                    gauges["coolops_last_cooling_kw"] = res.expected_cooling_kw
                self._bump_route("/v1/optimize", gauges)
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
                self._bump_route("/v1/headroom", {"coolops_last_headroom_kw": hr.thermal_headroom_kw})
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
                self._bump_route("/v1/calibrate", {"coolops_estimated_fouling": cal.fouling_est})
                return 200, {
                    "status": "calibrated",
                    "fouling_est": round(cal.fouling_est, 4),
                    "r_cond_delta_c_kw": round(cal.r_cond_delta_c_kw, 5),
                    "q95_t_j_c": round(cal.q95_t_j_c, 3),
                    "q95_t_hbm_c": round(cal.q95_t_hbm_c, 3),
                    "ingestion_report": asdict(cal.ingestion_report),
                }

            if path == "/v1/pod/optimize":
                n_racks_raw = body.get("n_racks", 8)
                if isinstance(n_racks_raw, bool) or not isinstance(n_racks_raw, int) or n_racks_raw < 2 or n_racks_raw > 64:
                    return 400, {"error": "invalid_n_racks", "detail": "n_racks must be integer in [2, 64]"}
                topo = str(body.get("topology", "z_type"))
                if topo not in ("u_type", "z_type"):
                    return 400, {"error": "invalid_topology", "detail": "topology must be 'u_type' or 'z_type'"}
                hor_raw = body.get("horizon")
                if not isinstance(hor_raw, list) or len(hor_raw) == 0 or len(hor_raw) > 24:
                    return 400, {"error": "invalid_horizon", "detail": "horizon must be a list of 1..24 step objects"}
                hor_steps: list[PodHorizonStep] = []
                for idx, item in enumerate(hor_raw):
                    if not isinstance(item, dict):
                        return 400, {"error": "invalid_horizon_item"}
                    dur = self._require_finite_float(item, "duration_hr", 0.05, 4.0) if "duration_hr" in item else 1.0
                    tamb = self._require_finite_float(item, "t_amb_c", -35.0, 55.0)
                    rhp = self._require_finite_float(item, "rh_pct", 5.0, 99.0)
                    lf = self._require_finite_float(item, "pod_load_frac", 0.1, 1.5)
                    tou_v = self._require_finite_float(item, "tou_usd_kwh", 0.01, 2.0) if "tou_usd_kwh" in item else 0.14
                    bp = self._require_finite_float(item, "burst_peak_frac", 0.1, 1.6) if item.get("burst_peak_frac") is not None else None
                    hor_steps.append(PodHorizonStep(idx, dur, tamb, rhp, lf, tou_v, bp))
                prev_t = self._require_finite_float(body, "prev_t_sup_c", 10.0, 45.0) if body.get("prev_t_sup_c") is not None else None
                window = body.get("window")
                if window is not None and (not isinstance(window, list) or len(window) > 120 or not all(isinstance(r, dict) for r in window)):
                    return 400, {"error": "invalid_window"}
                mf_spec = ManifoldSpec(n_racks=n_racks_raw, topology=topo)  # type: ignore[arg-type]
                with self.state_lock:
                    cal = self.cal_state
                ref = evaluate_refusal_gate(self.spec, cal, window) if window else None
                plan = optimize_pod_mpc(self.spec, mf_spec, cal, hor_steps, prev_t_sup_c=prev_t, refusal=ref)
                d0 = plan.decisions[0]
                self._bump_route(
                    "/v1/pod/optimize",
                    {
                        "coolops_last_pue": plan.mean_pue,
                        "coolops_pod_maldistribution_ratio": d0.maldistribution_ratio,
                        "coolops_pod_n1_margin_c": plan.min_n1_margin_c,
                    },
                )
                return 200, {
                    "authority_mode": plan.authority_mode,
                    "physical_facility_validated": plan.physical_facility_validated,
                    "topology": plan.topology,
                    "n_racks": plan.n_racks,
                    "all_steps_safe": plan.all_steps_safe,
                    "fail_closed_triggered": plan.fail_closed_triggered,
                    "mean_pue": plan.mean_pue,
                    "min_n1_margin_c": plan.min_n1_margin_c,
                    "total_net_value_usd": plan.total_net_value_usd,
                    "decisions": [asdict(d) for d in plan.decisions],
                    "scheduler_headrooms": list(plan.scheduler_headrooms),
                    "plan_sha256": plan.plan_sha256,
                }

            if path == "/v1/burst/simulate":
                segs_raw = body.get("segments")
                if not isinstance(segs_raw, list) or len(segs_raw) == 0 or len(segs_raw) > 20:
                    return 400, {"error": "invalid_segments", "detail": "segments must be 1..20 segment objects"}
                segs: list[BurstSegment] = []
                tot_s = 0.0
                for s in segs_raw:
                    if not isinstance(s, dict):
                        return 400, {"error": "invalid_segment_item"}
                    dur = self._require_finite_float(s, "duration_s", 0.25, 300.0)
                    lf = self._require_finite_float(s, "load_frac", 0.0, 2.5)
                    tot_s += dur
                    if tot_s > 600.0:
                        return 400, {"error": "burst_budget_exceeded", "detail": "total burst duration <= 600 s"}
                    segs.append(BurstSegment(dur, lf, str(s.get("label", "step"))[:32]))
                t_sup = self._require_finite_float(body, "t_sup_c", 10.0, 45.0)
                flow_f = self._require_finite_float(body, "flow_frac", 0.3, 2.0) if "flow_frac" in body else 1.0
                t_amb = self._require_finite_float(body, "t_amb_c", -35.0, 55.0) if "t_amb_c" in body else 28.0
                dt_s = self._require_finite_float(body, "dt_s", 0.1, 2.0) if "dt_s" in body else 0.5
                with self.state_lock:
                    cal = self.cal_state
                res = simulate_ai_burst(
                    self.spec,
                    segs,
                    t_sup_c=t_sup,
                    flow_frac=flow_f,
                    fouling=cal.fouling_est,
                    t_amb_c=t_amb,
                    r_cond_delta_c_kw=cal.r_cond_delta_c_kw,
                    dt_s=dt_s,
                )
                self._bump_route(
                    "/v1/burst/simulate",
                    {
                        "coolops_last_t_j_ucb95_c": res.peak_t_j_ucb95_c,
                        "coolops_last_t_hbm_ucb95_c": res.peak_t_hbm_ucb95_c,
                    },
                )
                return 200, {
                    "survived_ucb95": res.survived_ucb95,
                    "peak_t_j_c": round(res.peak_t_j_c, 3),
                    "peak_t_hbm_c": round(res.peak_t_hbm_c, 3),
                    "peak_t_j_ucb95_c": round(res.peak_t_j_ucb95_c, 3),
                    "peak_t_hbm_ucb95_c": round(res.peak_t_hbm_ucb95_c, 3),
                    "time_to_throttle_s": round(res.time_to_throttle_s, 3) if res.time_to_throttle_s is not None else None,
                    "boiling_limit_flag": res.boiling_limit_flag,
                    "thermal_runaway_flag": res.thermal_runaway_flag,
                    "first_law_rel_err": res.first_law_rel_err,
                    "recommended_power_cap_kw": res.recommended_power_cap_kw,
                }

            if path == "/v1/mgx/twin":
                t_sup = self._require_finite_float(body, "t_sup_c", 10.0, 45.0) if "t_sup_c" in body else 24.0
                flow_f = self._require_finite_float(body, "flow_frac", 0.3, 2.0) if "flow_frac" in body else 1.0
                t_amb = self._require_finite_float(body, "t_amb_c", -35.0, 55.0) if "t_amb_c" in body else 28.0
                lf = self._require_finite_float(body, "load_frac", 0.1, 1.5) if "load_frac" in body else 1.0
                fluid = str(body.get("fluid", "pg25"))
                if fluid not in ("pg25", "water"):
                    return 400, {"error": "invalid_fluid", "detail": "fluid must be 'pg25' or 'water'"}
                topo = str(body.get("topology", "z_type"))
                if topo not in ("u_type", "z_type"):
                    return 400, {"error": "invalid_topology", "detail": "topology must be 'u_type' or 'z_type'"}
                drop_foul = body.get("drop_foulings")
                if drop_foul is not None and (not isinstance(drop_foul, list) or len(drop_foul) > 8):
                    return 400, {"error": "invalid_drop_foulings"}
                twin = solve_mgx_rack_3d_digital_twin(
                    t_sup_c=t_sup,
                    rack_flow_frac=flow_f,
                    t_amb_c=t_amb,
                    load_frac=lf,
                    fluid=fluid,  # type: ignore[arg-type]
                    worst_tray_drop_foulings=drop_foul,
                    topology=topo,  # type: ignore[arg-type]
                )
                self._bump_route(
                    "/v1/mgx/twin",
                    {
                        "coolops_mgx_peak_t_j_c": twin.peak_t_j_c,
                        "coolops_mgx_maldistribution_ratio": twin.rack_maldistribution_ratio,
                    },
                )
                return 200, asdict(twin)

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
        if code == 200 and "metrics_text" in obj and "content_type" in obj:
            raw = str(obj["metrics_text"]).encode("utf-8")
            ctype = str(obj["content_type"])
        else:
            raw = json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
            ctype = "application/json; charset=utf-8"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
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
