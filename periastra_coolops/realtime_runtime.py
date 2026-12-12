"""Production Telemetry Firewall & Fail-Closed Real-Time Control Runtime (Sections 9, 10 & 13).

Implements industrial OT reliability guarantees with zero external dependencies:
  1. ProductionTelemetryValidator : Complete 17-attack ingestion firewall detecting corrupt JSON,
     missing fields, invalid types, unregistered sensor IDs, duplicate/out-of-order/stale/future
     timestamps, engineering-unit mismatches (degF/psi/GPM), impossible ranges, thermal inversion,
     spikes, 1st-Law bias, frozen/flatline sensors, disconnections, and post-outage reconnects.
  2. ActuatorCommandEnvelope & ActuatorCommandGateway : Monotonic command IDs + strict TTL
     freshness enforcement guaranteeing a missed deadline or stale command can NEVER be replayed
     as a fresh actuator write, coupled to authoritative Modbus-TCP PLC hardware interlocks.
  3. RealTimeControlRuntime : Full 8-stage instrumented pipeline (acquire -> validate -> estimate ->
     uq -> optimize -> safety_verify -> command_issue -> audit_log) with hard per-cycle wall-clock
     deadline enforcement and fail-closed exception traps around EVERY subsystem (a crashed safety
     validator, solver, estimator, UQ engine, or SQLite audit logger NEVER permits actuation).
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .certificates import sign_certificate
from .hardware import get_rack_platform
from .optimizer import optimize_single_hour
from .ot_production import ModbusTCPClient, PersistentSQLiteAuditLedger
from .physics import evaluate_rack_steady
from .safety_suite import IndustrialSafetyConfig, IndustrialSafetyGuard
from .uncertainty import evaluate_ood_abstention


# ============================================================================
# 1. Complete 17-Attack Telemetry Ingestion Firewall
# ============================================================================

@dataclass
class TelemetryValidationResult:
    valid: bool
    fault_codes: List[str]
    sanitized_packet: Optional[Dict[str, Any]]
    reconnected_stabilizing: bool = False


class ProductionTelemetryValidator:
    """Strict industrial telemetry ingestion validator (never silently sanitizes impossible inputs)."""

    REQUIRED_NUMERIC_FIELDS = (
        "timestamp_s",
        "t_sup_c",
        "t_out_c",
        "t_j_c",
        "t_hbm_c",
        "flow_frac",
        "dp_kpa",
        "t_amb_c",
    )

    def __init__(
        self,
        *,
        allowed_sensor_ids: Optional[Set[str]] = None,
        rack_id: str = "gb200_nvl72",
        coolant: str = "pg25",
        max_age_s: float = 60.0,
        max_clock_skew_s: float = 5.0,
        max_flatline_samples: int = 6,
        reconnect_stabilization_samples: int = 2,
    ) -> None:
        self.allowed_sensor_ids = set(allowed_sensor_ids or {"CDU-01-RACK-01", "RACK-01", "GB200-CDU-1"})
        self.rack_id = rack_id
        self.coolant = coolant
        self.max_age_s = float(max_age_s)
        self.max_clock_skew_s = float(max_clock_skew_s)
        self.max_flatline_samples = int(max_flatline_samples)
        self.reconnect_stabilization_samples = int(reconnect_stabilization_samples)

        self._last_ts: Optional[float] = None
        self._last_tj: Optional[float] = None
        self._last_tsup: Optional[float] = None
        self._flatline_sig: Optional[Tuple[float, ...]] = None
        self._flatline_count: int = 0
        self._disconnected: bool = False
        self._post_reconnect_ok_count: int = 0

    def validate(self, raw_payload: Any, *, now_s: Optional[float] = None) -> TelemetryValidationResult:
        """Validate a raw telemetry dict or JSON string; reject all 17 corruption/anomaly classes."""
        faults: List[str] = []
        now = time.time() if now_s is None else float(now_s)

        if raw_payload is None:
            self._disconnected = True
            return TelemetryValidationResult(False, ["TELEMETRY_MISSING_OR_NETWORK_OUTAGE"], None)

        if isinstance(raw_payload, (bytes, bytearray, str)):
            try:
                pkt = json.loads(raw_payload.decode("utf-8") if isinstance(raw_payload, (bytes, bytearray)) else raw_payload)
            except Exception:
                return TelemetryValidationResult(False, ["CORRUPTED_JSON_MESSAGE"], None)
        elif isinstance(raw_payload, dict):
            pkt = raw_payload
        else:
            return TelemetryValidationResult(False, ["INVALID_PAYLOAD_TYPE"], None)

        if not isinstance(pkt, dict):
            return TelemetryValidationResult(False, ["INVALID_PAYLOAD_NOT_OBJECT"], None)

        # Explicit sensor disconnection / network status
        if pkt.get("connected") is False or str(pkt.get("status", "ONLINE")).upper() in ("OFFLINE", "DISCONNECTED", "FAULT"):
            self._disconnected = True
            return TelemetryValidationResult(False, ["SENSOR_OR_NETWORK_DISCONNECTED"], None)

        # Sensor ID allowlist check
        sid = pkt.get("sensor_id")
        if not isinstance(sid, str) or sid not in self.allowed_sensor_ids:
            faults.append(f"WRONG_OR_UNREGISTERED_SENSOR_ID ({sid!r})")

        # Required fields & numeric type checks (reject bools, strings, None, NaN, Inf)
        parsed: Dict[str, float] = {}
        for k in self.REQUIRED_NUMERIC_FIELDS:
            if k not in pkt:
                faults.append(f"MISSING_REQUIRED_FIELD_{k.upper()}")
                continue
            val = pkt[k]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                faults.append(f"INVALID_DATA_TYPE_{k.upper()}")
                continue
            fv = float(val)
            if not math.isfinite(fv):
                faults.append(f"NONFINITE_VALUE_{k.upper()}")
                continue
            parsed[k] = fv

        if faults:
            return TelemetryValidationResult(False, faults, None)

        # Timestamp checks: duplicate, out-of-order, stale, future clock drift
        ts = parsed["timestamp_s"]
        if (ts - now) > self.max_clock_skew_s:
            faults.append(f"CLOCK_DRIFT_FUTURE_TIMESTAMP (+{ts - now:.2f}s)")
        if (now - ts) > self.max_age_s:
            faults.append(f"DELAYED_STALE_TELEMETRY ({now - ts:.2f}s old)")
        if self._last_ts is not None:
            if ts == self._last_ts:
                faults.append("DUPLICATE_TELEMETRY_TIMESTAMP")
            elif ts < self._last_ts:
                faults.append("OUT_OF_ORDER_TELEMETRY_TIMESTAMP")

        # Engineering-unit mismatch detection (degF vs degC, GPM/LPM vs frac, psi vs kPa)
        t_sup = parsed["t_sup_c"]
        t_out = parsed["t_out_c"]
        t_j = parsed["t_j_c"]
        t_hbm = parsed["t_hbm_c"]
        flow = parsed["flow_frac"]
        dp = parsed["dp_kpa"]
        t_amb = parsed["t_amb_c"]
        pcap = float(pkt.get("power_cap_frac", 1.0)) if isinstance(pkt.get("power_cap_frac", 1.0), (int, float)) else 1.0
        foul = float(pkt.get("fouling_est", 0.12)) if isinstance(pkt.get("fouling_est", 0.12), (int, float)) else 0.12
        unit_hint = str(pkt.get("units", "SI")).upper()

        if unit_hint not in ("SI", "METRIC", "C_KPA_FRAC"):
            faults.append(f"WRONG_ENGINEERING_UNITS_DECLARED ({unit_hint})")
        if t_sup > 52.0 or t_out > 75.0 or t_j > 135.0:
            faults.append(f"WRONG_UNITS_FAHRENHEIT_OR_EXTREME_TEMP (T_sup={t_sup:.1f}, T_j={t_j:.1f})")
        if flow > 3.0:
            faults.append(f"WRONG_UNITS_FLOW_GPM_OR_LPM_INSTEAD_OF_FRAC ({flow:.2f})")
        if flow <= 0.05 or flow > 1.50:
            faults.append(f"UNEXPECTED_FLOW_RANGE ({flow:.3f})")
        if dp <= 0.0 or dp > 500.0:
            faults.append(f"UNEXPECTED_DP_RANGE ({dp:.2f} kPa)")
        if t_amb < -25.0 or t_amb > 55.0:
            faults.append(f"UNEXPECTED_AMBIENT_RANGE ({t_amb:.1f} C)")
        if "rh_pct" in pkt:
            rh = pkt["rh_pct"]
            if isinstance(rh, bool) or not isinstance(rh, (int, float)) or not math.isfinite(float(rh)) or not (5.0 <= float(rh) <= 99.0):
                faults.append(f"UNEXPECTED_RH_RANGE ({rh!r})")

        # Thermodynamic laws (flow reversal / swapped RTDs / 2nd Law)
        if pcap >= 0.30 and t_out <= t_sup + 0.2:
            faults.append(f"THERMAL_INVERSION_OR_SWAPPED_RTDS (T_out={t_out:.2f} <= T_sup={t_sup:.2f})")
        if t_j <= t_sup + 1.0 or t_hbm <= t_sup + 1.0:
            faults.append("SECOND_LAW_VIOLATION_DIE_BELOW_SUPPLY")

        # PSI unit mismatch vs kPa / coolant leak cross-check via physics
        if not faults and 10.0 <= t_sup <= 52.0 and 0.40 <= flow <= 1.50 and 0.0 <= foul <= 1.0:
            plat = get_rack_platform(self.rack_id)
            exp = evaluate_rack_steady(
                plat,
                t_sup_c=t_sup,
                flow_frac=flow,
                power_cap_frac=max(0.40, min(1.05, pcap)),
                fouling=foul,
                coolant=self.coolant,
            )
            if dp < 0.45 * exp.pressure_drop_kpa:
                faults.append(f"WRONG_UNITS_PSI_OR_SEVERE_LEAK_DP ({dp:.1f} vs {exp.pressure_drop_kpa:.1f} kPa)")
            if dp > 1.45 * exp.pressure_drop_kpa:
                faults.append(f"HIGH_DP_PARTIAL_BLOCKAGE ({dp:.1f} vs {exp.pressure_drop_kpa:.1f} kPa)")
            if abs(t_j - exp.t_j_c) > 3.5:
                faults.append(f"SENSOR_BIAS_TJ_PHYSICS_MISMATCH ({t_j:.2f} vs {exp.t_j_c:.2f} C)")
            if abs(t_out - exp.t_out_c) > 3.0:
                faults.append(f"SENSOR_BIAS_TOUT_ENERGY_MISMATCH ({t_out:.2f} vs {exp.t_out_c:.2f} C)")

        # Frozen / flatline sensor check
        sig = (round(t_j, 6), round(t_hbm, 6), round(t_out, 6), round(dp, 6))
        if sig == self._flatline_sig:
            self._flatline_count += 1
        else:
            self._flatline_sig = sig
            self._flatline_count = 1
        if self._flatline_count >= self.max_flatline_samples:
            faults.append(f"SENSOR_FROZEN_FLATLINE ({self._flatline_count} identical samples)")

        # Rate-of-change spike check (only if not recovering from outage)
        if not self._disconnected:
            if self._last_tj is not None and abs(t_j - self._last_tj) > 18.0:
                faults.append(f"SENSOR_SPIKE_TJ ({self._last_tj:.1f} -> {t_j:.1f} C)")
            if self._last_tsup is not None and abs(t_sup - self._last_tsup) > 10.0:
                faults.append(f"SENSOR_SPIKE_TSUP ({self._last_tsup:.1f} -> {t_sup:.1f} C)")

        if faults:
            return TelemetryValidationResult(False, faults, None)

        # Clean valid packet: update state & handle post-outage reconnect stabilization
        self._last_ts = ts
        self._last_tj = t_j
        self._last_tsup = t_sup

        stabilizing = False
        if self._disconnected:
            self._post_reconnect_ok_count += 1
            if self._post_reconnect_ok_count < self.reconnect_stabilization_samples:
                stabilizing = True
            else:
                self._disconnected = False
                self._post_reconnect_ok_count = 0

        clean = dict(pkt)
        clean.update(parsed)
        return TelemetryValidationResult(True, [], clean, reconnected_stabilizing=stabilizing)


# ============================================================================
# 2. Monotonic Freshness Command Envelope & Authoritative Actuator Gateway
# ============================================================================

@dataclass(frozen=True)
class ActuatorCommandEnvelope:
    command_id: int
    issued_monotonic_s: float
    expires_monotonic_s: float
    mode: str
    write_permitted: bool
    recommended_t_sup_c: float
    recommended_flow_frac: float
    confidence_tier: str
    fault_codes: List[str] = field(default_factory=list)
    stage_timings_ms: Dict[str, float] = field(default_factory=dict)
    total_latency_ms: float = 0.0
    deadline_ms: float = 250.0
    certificate: Dict[str, Any] = field(default_factory=dict)

    def is_fresh(self, now_monotonic_s: Optional[float] = None) -> bool:
        now = time.monotonic() if now_monotonic_s is None else float(now_monotonic_s)
        return now <= self.expires_monotonic_s

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ActuatorCommandGateway:
    """Enforces monotonic command IDs, freshness TTL, and authoritative Modbus-TCP PLC dispatch."""

    def __init__(self, modbus_client: Optional[ModbusTCPClient] = None) -> None:
        self.modbus_client = modbus_client
        self._last_dispatched_id: int = 0
        self._seen_ids: Set[int] = set()
        self.dispatch_log: List[Dict[str, Any]] = []

    def dispatch(
        self,
        cmd: ActuatorCommandEnvelope,
        *,
        now_monotonic_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Dispatch command to PLC ONLY if write_permitted, fresh, non-duplicate, monotonic & PLC-accepted."""
        now = time.monotonic() if now_monotonic_s is None else float(now_monotonic_s)

        if not cmd.write_permitted:
            rec = {"dispatched": False, "command_id": cmd.command_id, "reason": f"WRITE_NOT_PERMITTED ({cmd.mode})"}
            self.dispatch_log.append(rec)
            return rec
        if cmd.command_id in self._seen_ids:
            rec = {"dispatched": False, "command_id": cmd.command_id, "reason": "DUPLICATE_COMMAND_REPLAY_BLOCKED"}
            self.dispatch_log.append(rec)
            return rec
        if cmd.command_id <= self._last_dispatched_id:
            rec = {"dispatched": False, "command_id": cmd.command_id, "reason": "OUT_OF_ORDER_STALE_COMMAND_ID_BLOCKED"}
            self.dispatch_log.append(rec)
            return rec
        if not cmd.is_fresh(now):
            rec = {"dispatched": False, "command_id": cmd.command_id, "reason": "EXPIRED_STALE_COMMAND_TTL_BLOCKED"}
            self.dispatch_log.append(rec)
            return rec

        self._seen_ids.add(cmd.command_id)
        self._last_dispatched_id = cmd.command_id

        if self.modbus_client is None:
            rec = {
                "dispatched": True,
                "command_id": cmd.command_id,
                "t_sup_c": cmd.recommended_t_sup_c,
                "flow_frac": cmd.recommended_flow_frac,
                "transport": "DRY_RUN_LOGGED",
            }
            self.dispatch_log.append(rec)
            return rec

        try:
            reg_t = int(round(cmd.recommended_t_sup_c * 10.0))
            reg_f = int(round(cmd.recommended_flow_frac * 1000.0))
            ack_t = self.modbus_client.write_single_register(40001, reg_t)
            ack_f = self.modbus_client.write_single_register(40002, reg_f)
            stuck = (ack_t[1] != reg_t) or (ack_f[1] != reg_f)
            rec = {
                "dispatched": not stuck,
                "command_id": cmd.command_id,
                "t_sup_reg_cmd": reg_t,
                "t_sup_reg_ack": ack_t[1],
                "flow_reg_cmd": reg_f,
                "flow_reg_ack": ack_f[1],
                "actuator_stuck_detected": stuck,
                "reason": "STUCK_ACTUATOR_MISMATCH" if stuck else "PLC_ACCEPTED",
            }
            self.dispatch_log.append(rec)
            return rec
        except Exception as exc:
            rec = {
                "dispatched": False,
                "command_id": cmd.command_id,
                "reason": f"PLC_OR_TRANSPORT_REJECTED: {type(exc).__name__}: {exc}",
            }
            self.dispatch_log.append(rec)
            return rec


# ============================================================================
# 3. Fail-Closed 8-Stage Real-Time Control Runtime (Sec. 10)
# ============================================================================

class RealTimeControlRuntime:
    """8-stage real-time industrial control supervisor with hard deadline & fail-closed traps.

    Physical deadline justification:
      GB200 NVL72 liquid loop thermal time constant tau_loop ~ 38 s; die thermal constant
      tau_die ~ 6 s; CDU VFD ramp latency ~ 1.5 s. Control cycle runs at 1 Hz (1000 ms)
      with a hard computational deadline of 250 ms (25% duty budget) and command TTL of 1.5 s.
    """

    def __init__(
        self,
        *,
        rack_id: str = "gb200_nvl72",
        coolant: str = "pg25",
        safety_config: Optional[IndustrialSafetyConfig] = None,
        telemetry_validator: Optional[ProductionTelemetryValidator] = None,
        audit_ledger: Optional[PersistentSQLiteAuditLedger] = None,
        cycle_deadline_ms: float = 250.0,
        command_ttl_s: float = 1.5,
        estimator_fn: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        uq_fn: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        optimizer_fn: Optional[Callable[[Dict[str, Any]], Tuple[float, float]]] = None,
        safety_fn: Optional[Callable[[Dict[str, Any], float, float], Dict[str, Any]]] = None,
    ) -> None:
        self.rack_id = rack_id
        self.coolant = coolant
        self.platform = get_rack_platform(rack_id)
        self.safety_guard = IndustrialSafetyGuard(safety_config or IndustrialSafetyConfig())
        self.validator = telemetry_validator or ProductionTelemetryValidator(rack_id=rack_id, coolant=coolant)
        self.audit_ledger = audit_ledger
        self.cycle_deadline_ms = float(cycle_deadline_ms)
        self.command_ttl_s = float(command_ttl_s)

        self._estimator_fn = estimator_fn
        self._uq_fn = uq_fn
        self._optimizer_fn = optimizer_fn
        self._safety_fn = safety_fn

        self._command_seq: int = 0
        self._restarted_safe_latch: bool = False
        self._n1_cache: Dict[Tuple[int, int, int], Tuple[bool, float, float]] = {}
        self.latency_history_ms: List[float] = []

    def simulate_unexpected_restart(self) -> None:
        """Simulate process crash & cold restart: forces safe READ_ONLY latch until operator re-auth."""
        self.safety_guard.cfg.authority_mode = "READ_ONLY_ADVISORY"
        self.safety_guard._latch_critical("UNEXPECTED_CONTROLLER_RESTART")
        self._restarted_safe_latch = True

    def _next_cmd_id(self) -> int:
        self._command_seq += 1
        return self._command_seq

    def _emit_failsafe(
        self,
        *,
        t_start: float,
        stages: Dict[str, float],
        mode: str,
        fault_codes: List[str],
        bms_baseline_t: float,
        confidence_tier: str = "REFUSE_TO_EVALUATE",
        skip_audit: bool = False,
    ) -> ActuatorCommandEnvelope:
        t_log0 = time.perf_counter()
        if self.audit_ledger is not None and not skip_audit:
            try:
                self.audit_ledger.append(
                    {
                        "mode": mode,
                        "write_permitted": False,
                        "fault_codes": fault_codes,
                        "recommended_t_sup_c": round(bms_baseline_t, 2),
                    },
                    actor_role="RUNTIME_FAILSAFE",
                    event_type=mode,
                )
            except Exception as exc:
                fault_codes = list(fault_codes) + [f"AUDIT_LOGGER_FAILURE: {type(exc).__name__}"]
        stages["audit_log_ms"] = round((time.perf_counter() - t_log0) * 1000.0, 4)
        total_ms = round((time.perf_counter() - t_start) * 1000.0, 4)
        self.latency_history_ms.append(total_ms)
        now_m = time.monotonic()
        cert = sign_certificate({
            "command_id": self._command_seq + 1,
            "mode": mode,
            "write_permitted": False,
            "recommended_t_sup_c": round(bms_baseline_t, 2),
            "fault_codes": fault_codes,
        })
        return ActuatorCommandEnvelope(
            command_id=self._next_cmd_id(),
            issued_monotonic_s=now_m,
            expires_monotonic_s=now_m + self.command_ttl_s,
            mode=mode,
            write_permitted=False,
            recommended_t_sup_c=round(bms_baseline_t, 2),
            recommended_flow_frac=1.0,
            confidence_tier=confidence_tier,
            fault_codes=fault_codes,
            stage_timings_ms=stages,
            total_latency_ms=total_ms,
            deadline_ms=self.cycle_deadline_ms,
            certificate=cert,
        )

    def _deadline_exceeded(self, t_start: float) -> bool:
        return ((time.perf_counter() - t_start) * 1000.0) > self.cycle_deadline_ms

    def run_cycle(
        self,
        raw_telemetry: Any,
        *,
        bms_baseline_t_sup_c: float = 24.0,
        network_connected: bool = True,
        now_s: Optional[float] = None,
    ) -> ActuatorCommandEnvelope:
        """Execute one deterministic 8-stage control cycle; ANY fault, crash, or deadline miss fails closed."""
        t_start = time.perf_counter()
        stages: Dict[str, float] = {}

        # Stage 1: Data Acquisition & Connectivity Check
        t0 = time.perf_counter()
        if not network_connected:
            stages["acquire_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_NETWORK_LOSS",
                fault_codes=["NETWORK_CONNECTIVITY_LOST"],
                bms_baseline_t=bms_baseline_t_sup_c,
            )
        if raw_telemetry is None:
            stages["acquire_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_TELEMETRY_DROPOUT",
                fault_codes=["TELEMETRY_STOPPED_ARRIVING"],
                bms_baseline_t=bms_baseline_t_sup_c,
            )
        stages["acquire_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)

        # Stage 2: Telemetry Validation Firewall
        t0 = time.perf_counter()
        try:
            vres = self.validator.validate(raw_telemetry, now_s=now_s)
        except Exception as exc:
            stages["validate_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_VALIDATOR_EXCEPTION",
                fault_codes=[f"TELEMETRY_VALIDATOR_CRASH: {type(exc).__name__}"],
                bms_baseline_t=bms_baseline_t_sup_c,
            )
        stages["validate_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
        if not vres.valid or vres.sanitized_packet is None:
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_BAD_TELEMETRY",
                fault_codes=vres.fault_codes,
                bms_baseline_t=bms_baseline_t_sup_c,
            )
        pkt = vres.sanitized_packet
        if vres.reconnected_stabilizing:
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_RECONNECT_STABILIZING",
                fault_codes=["POST_OUTAGE_STABILIZATION_HOLD"],
                bms_baseline_t=bms_baseline_t_sup_c,
                confidence_tier="CONSERVATIVE_FALLBACK",
            )

        # Stage 3: State Estimation (fail-closed)
        t0 = time.perf_counter()
        try:
            if self._estimator_fn is not None:
                est = self._estimator_fn(pkt)
                if not isinstance(est, dict):
                    raise RuntimeError("Estimator returned non-dict state")
            else:
                st_est = evaluate_rack_steady(
                    self.platform,
                    t_sup_c=pkt["t_sup_c"],
                    flow_frac=pkt["flow_frac"],
                    power_cap_frac=float(pkt.get("power_cap_frac", 1.0)),
                    t_amb_c=pkt["t_amb_c"],
                    t_wb_c=min(pkt["t_amb_c"] - 3.0, 36.0),
                    fouling=float(pkt.get("fouling_est", 0.12)),
                    coolant=self.coolant,
                )
                est = {"t_j_est_c": st_est.t_j_c, "t_out_est_c": st_est.t_out_c, "dp_est_kpa": st_est.pressure_drop_kpa}
        except Exception as exc:
            stages["estimate_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_ESTIMATOR_UNAVAILABLE",
                fault_codes=[f"STATE_ESTIMATOR_FAILURE: {type(exc).__name__}: {exc}"],
                bms_baseline_t=bms_baseline_t_sup_c,
            )
        stages["estimate_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
        if self._deadline_exceeded(t_start):
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_DEADLINE_OVERRUN",
                fault_codes=["DEADLINE_EXCEEDED_AFTER_ESTIMATE"],
                bms_baseline_t=bms_baseline_t_sup_c,
            )

        # Stage 4: Uncertainty & 4-Tier OOD Qualification (fail-closed)
        t0 = time.perf_counter()
        try:
            if self._uq_fn is not None:
                ood = self._uq_fn(pkt)
                if not isinstance(ood, dict) or "abstain" not in ood:
                    raise RuntimeError("Malformed UQ/OOD output")
            else:
                ood = evaluate_ood_abstention(
                    self.platform,
                    t_sup_c=pkt["t_sup_c"],
                    flow_frac=pkt["flow_frac"],
                    t_amb_c=pkt["t_amb_c"],
                    fouling=float(pkt.get("fouling_est", 0.12)),
                    observed_t_j_c=pkt["t_j_c"],
                    observed_t_out_c=pkt["t_out_c"],
                    alarm_code=int(pkt.get("alarm_code", 0)),
                    coolant=self.coolant,
                    power_cap_frac=float(pkt.get("power_cap_frac", 1.0)),
                )
        except Exception as exc:
            stages["uq_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_UQ_FAILURE",
                fault_codes=[f"UQ_ENGINE_FAILURE: {type(exc).__name__}: {exc}"],
                bms_baseline_t=bms_baseline_t_sup_c,
            )
        stages["uq_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
        if ood.get("abstain", True):
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_OOD_ABSTENTION",
                fault_codes=list(ood.get("reasons", ["OOD_ABSTENTION"])),
                bms_baseline_t=bms_baseline_t_sup_c,
                confidence_tier=str(ood.get("confidence_tier", "CONSERVATIVE_FALLBACK")),
            )

        # Stage 5: Optimization (fail-closed + hard deadline check)
        t0 = time.perf_counter()
        try:
            if self._optimizer_fn is not None:
                prop_t, prop_f = self._optimizer_fn(pkt)
            else:
                dec = optimize_single_hour(
                    self.platform,
                    t_amb_c=pkt["t_amb_c"],
                    t_wb_c=min(pkt["t_amb_c"] - 3.0, 36.0),
                    elec_price_kwh=float(pkt.get("elec_price_kwh", 0.14)),
                    fouling=float(pkt.get("fouling_est", 0.12)),
                    require_n1_survival=True,
                    sign_receipt=False,
                    n1_margin_cache=self._n1_cache,
                    coolant=self.coolant,
                )
                prop_t, prop_f = dec.state.t_sup_c, dec.state.flow_frac
            if not (math.isfinite(prop_t) and math.isfinite(prop_f)):
                raise ValueError("Non-finite optimizer setpoint")
        except Exception as exc:
            stages["optimize_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_SOLVER_FAILURE",
                fault_codes=[f"OPTIMIZER_OR_SOLVER_FAILURE: {type(exc).__name__}: {exc}"],
                bms_baseline_t=bms_baseline_t_sup_c,
            )
        stages["optimize_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
        if self._deadline_exceeded(t_start):
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_DEADLINE_OVERRUN",
                fault_codes=["OPTIMIZER_EXCEEDED_CYCLE_DEADLINE"],
                bms_baseline_t=bms_baseline_t_sup_c,
            )

        # Stage 6: Safety Verification (STRICTLY FAIL-CLOSED — exception NEVER approves!)
        t0 = time.perf_counter()
        try:
            if self._safety_fn is not None:
                s_out = self._safety_fn(pkt, prop_t, prop_f)
            else:
                s_out = self.safety_guard.evaluate_step(
                    rack_id=self.rack_id,
                    coolant=self.coolant,
                    bms_baseline_t_sup_c=bms_baseline_t_sup_c,
                    proposed_t_sup_c=prop_t,
                    proposed_flow_frac=prop_f,
                    measured_t_sup_c=pkt["t_sup_c"],
                    measured_t_out_c=pkt["t_out_c"],
                    measured_t_j_c=pkt["t_j_c"],
                    measured_t_hbm_c=pkt["t_hbm_c"],
                    measured_flow_frac=pkt["flow_frac"],
                    measured_dp_kpa=pkt["dp_kpa"],
                    cdu_hx_approach_c=float(pkt.get("cdu_hx_approach_c", 3.2)),
                    t_amb_c=pkt["t_amb_c"],
                    fouling_est=float(pkt.get("fouling_est", 0.12)),
                    sensor_age_s=max(0.0, (time.time() if now_s is None else now_s) - pkt["timestamp_s"]),
                    active_pumps=int(pkt.get("active_pumps", 3)),
                    installed_pumps=int(pkt.get("installed_pumps", 3)),
                    alarm_code=int(pkt.get("alarm_code", 0)),
                    network_connected=network_connected,
                    power_healthy=bool(pkt.get("power_healthy", True)),
                    timestamp_s=pkt["timestamp_s"],
                    now_s=now_s,
                    power_cap_frac=float(pkt.get("power_cap_frac", 1.0)),
                )
            if not isinstance(s_out, dict) or "write_permitted" not in s_out or "recommended_t_sup_c" not in s_out:
                raise RuntimeError("Malformed safety validator response")
        except Exception as exc:
            stages["safety_verify_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_SAFETY_VALIDATOR_FAILURE",
                fault_codes=[f"SAFETY_VALIDATOR_UNAVAILABLE: {type(exc).__name__}: {exc}"],
                bms_baseline_t=bms_baseline_t_sup_c,
            )
        stages["safety_verify_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
        if self._deadline_exceeded(t_start):
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_DEADLINE_OVERRUN",
                fault_codes=["DEADLINE_EXCEEDED_AFTER_SAFETY_VERIFY"],
                bms_baseline_t=bms_baseline_t_sup_c,
            )

        # Stage 7 & 8: Command Generation + Mandatory Audit Logging (logger failure -> fail-closed!)
        t0 = time.perf_counter()
        cmd_id = self._next_cmd_id()
        write_ok = bool(s_out["write_permitted"])
        cmd_t = float(s_out["recommended_t_sup_c"])
        cmd_f = float(s_out["recommended_flow_frac"])
        mode = str(s_out["mode"])
        interlocks = list(s_out.get("interlocks", []))
        conf_tier = str(s_out.get("confidence_tier", ood.get("confidence_tier", "RELIABLE")))
        cert = sign_certificate({
            "command_id": cmd_id,
            "mode": mode,
            "write_permitted": write_ok,
            "recommended_t_sup_c": round(cmd_t, 2),
            "recommended_flow_frac": round(cmd_f, 3),
            "confidence_tier": conf_tier,
            "interlocks": interlocks,
        })
        stages["command_gen_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)

        t_log = time.perf_counter()
        if self.audit_ledger is not None:
            try:
                self.audit_ledger.append(
                    {
                        "command_id": cmd_id,
                        "mode": mode,
                        "write_permitted": write_ok,
                        "recommended_t_sup_c": round(cmd_t, 2),
                        "recommended_flow_frac": round(cmd_f, 3),
                        "confidence_tier": conf_tier,
                    },
                    actor_role="REALTIME_CONTROL_RUNTIME",
                    event_type=mode,
                )
            except Exception as exc:
                stages["audit_log_ms"] = round((time.perf_counter() - t_log) * 1000.0, 4)
                return self._emit_failsafe(
                    t_start=t_start,
                    stages=stages,
                    mode="FAILSAFE_AUDIT_LOGGER_FAILURE",
                    fault_codes=[f"AUDIT_LOG_WRITE_FAILED: {type(exc).__name__}: {exc}"],
                    bms_baseline_t=bms_baseline_t_sup_c,
                    skip_audit=True,
                )
        stages["audit_log_ms"] = round((time.perf_counter() - t_log) * 1000.0, 4)

        if self._deadline_exceeded(t_start):
            return self._emit_failsafe(
                t_start=t_start,
                stages=stages,
                mode="FAILSAFE_DEADLINE_OVERRUN",
                fault_codes=["DEADLINE_EXCEEDED_AT_AUDIT_STAGE"],
                bms_baseline_t=bms_baseline_t_sup_c,
                skip_audit=True,
            )

        total_ms = round((time.perf_counter() - t_start) * 1000.0, 4)
        self.latency_history_ms.append(total_ms)
        now_m = time.monotonic()
        return ActuatorCommandEnvelope(
            command_id=cmd_id,
            issued_monotonic_s=now_m,
            expires_monotonic_s=now_m + self.command_ttl_s,
            mode=mode,
            write_permitted=write_ok,
            recommended_t_sup_c=round(cmd_t, 2),
            recommended_flow_frac=round(cmd_f, 3),
            confidence_tier=conf_tier,
            fault_codes=interlocks,
            stage_timings_ms=stages,
            total_latency_ms=total_ms,
            deadline_ms=self.cycle_deadline_ms,
            certificate=cert,
        )
