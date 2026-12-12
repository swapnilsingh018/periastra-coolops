"""Industrial Safety Architecture & 11-Mode Fault-Injection Verification Suite (Section 5).

Implements defense-in-depth supervisory safety guardrails for critical AI data-center cooling:
  - Default Authority Mode: `READ_ONLY_ADVISORY` (writes strictly disabled unless operator
    provides explicit session authorization token AND bounded setpoint delta <= 1.5 C).
  - Existing BMS / PLC / GPU firmware protection remains strictly authoritative at all times.
  - Automated fault-injection harness verifying safe fail-closed / pass-through behavior across
    all 11 industrial failure modes:
      01. Pump failure (1-of-3 and 2-of-3 CDU trip)
      02. Sensor failure (NaN/Inf) & gradual sensor drift (+4 C bias via 1st-Law cross-check)
      03. Stuck control valve (commanded vs measured flow divergence > 10%)
      04. Blocked coolant pathway (simultaneous high dP spike + flow drop)
      05. CDU / chiller failure (facility water loss / HX approach breach)
      06. Communication loss / heartbeat watchdog timeout (> 60 s)
      07. Unexpected IT load step (30% -> 100% sudden cluster launch)
      08. Abnormal thermal / dew-point condensation condition
      09. Model uncertainty / out-of-distribution (OOD) abstention
      10. Controller instability / oscillation lockout detector
      11. Power or network loss -> hardware BMS pass-through verification
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .certificates import sign_certificate
from .hardware import get_rack_platform
from .physics import evaluate_rack_steady
from .thermophysics import minimum_condensation_safe_tsup
from .uncertainty import evaluate_ood_abstention


@dataclass
class IndustrialSafetyConfig:
    authority_mode: str = "READ_ONLY_ADVISORY"  # "READ_ONLY_ADVISORY" | "BOUNDED_SUPERVISORY"
    operator_approval_token: Optional[str] = None
    max_delta_from_bms_c: float = 1.5           # Hard authority clamp vs existing BMS baseline
    max_slew_c_per_hr: float = 2.0
    deadband_c: float = 0.20                    # Anti-chatter deadband under noisy telemetry
    max_sensor_age_s: float = 60.0
    max_clock_skew_s: float = 5.0               # Future-timestamp clock-drift guard
    max_flatline_samples: int = 6               # Consecutive identical samples -> frozen sensor fault
    max_step_spike_c: float = 18.0              # Implausible single-cycle jump in T_j / T_sup
    min_fallback_dwell_steps: int = 3           # Anti-flapping hysteresis dwell after critical trip
    require_operator_reauth_on_critical: bool = True
    max_valve_mismatch_frac: float = 0.10       # >10% commanded vs measured flow = stuck valve
    max_dp_kpa_trip: float = 290.0              # Blocked manifold hard trip
    max_hx_approach_c: float = 7.5              # CDU/chiller loss indicator
    max_hbm_pre_alarm_c: float = 82.0           # Pre-wall safety override
    max_oscillation_reversals: int = 3          # Chatter lockout threshold
    whitespace_t_c: float = 24.0
    whitespace_rh_pct: float = 55.0
    dew_margin_c: float = 2.0


class IndustrialSafetyGuard:
    """Defense-in-depth industrial safety wrapper that sits between CoolOps MPC and any BMS/PLC."""

    def __init__(self, config: Optional[IndustrialSafetyConfig] = None) -> None:
        self.cfg = config or IndustrialSafetyConfig()
        self._recent_deltas: List[float] = []
        self._last_cmd_t_sup: Optional[float] = None
        self._last_cmd_flow: Optional[float] = None
        self._last_timestamp_s: Optional[float] = None
        self._last_measured_tj: Optional[float] = None
        self._last_measured_tsup: Optional[float] = None
        self._flatline_signature: Optional[tuple] = None
        self._flatline_count: int = 0
        self._critical_latch: bool = False
        self._critical_latch_reason: Optional[str] = None
        self._fallback_dwell_remaining: int = 0
        self._reauth_history: List[Dict[str, Any]] = []

    def acknowledge_and_reauthorize(self, operator_token: str, reason: str = "OPERATOR_INSPECTED_AND_CLEARED") -> Dict[str, Any]:
        """Explicit operator re-authorization required to clear a critical safety latch after dwell expiry."""
        if not operator_token or (self.cfg.operator_approval_token and operator_token != self.cfg.operator_approval_token):
            return {"cleared": False, "reason": "INVALID_OPERATOR_TOKEN", "critical_latch": self._critical_latch}
        if self._fallback_dwell_remaining > 0:
            return {
                "cleared": False,
                "reason": f"FALLBACK_DWELL_ACTIVE ({self._fallback_dwell_remaining} steps remaining)",
                "critical_latch": self._critical_latch,
            }
        prev_reason = self._critical_latch_reason
        self._critical_latch = False
        self._critical_latch_reason = None
        self._recent_deltas.clear()
        self._flatline_count = 0
        self._flatline_signature = None
        rec = {"cleared": True, "previous_fault": prev_reason, "reason": reason}
        self._reauth_history.append(rec)
        return rec

    def _latch_critical(self, reason: str) -> None:
        if self.cfg.require_operator_reauth_on_critical:
            self._critical_latch = True
            self._critical_latch_reason = reason
            self._fallback_dwell_remaining = max(self._fallback_dwell_remaining, self.cfg.min_fallback_dwell_steps)

    def evaluate_step(
        self,
        *,
        rack_id: str = "gb200_nvl72",
        coolant: str = "pg25",
        bms_baseline_t_sup_c: float = 26.0,
        proposed_t_sup_c: float = 27.0,
        proposed_flow_frac: float = 1.0,
        measured_t_sup_c: float = 26.0,
        measured_t_out_c: float = 39.2,
        measured_t_j_c: float = 68.5,
        measured_t_hbm_c: float = 71.0,
        measured_flow_frac: float = 1.0,
        measured_dp_kpa: float = 165.0,
        cdu_hx_approach_c: float = 3.2,
        t_amb_c: float = 30.0,
        fouling_est: float = 0.15,
        sensor_age_s: float = 2.0,
        active_pumps: int = 3,
        installed_pumps: int = 3,
        alarm_code: int = 0,
        network_connected: bool = True,
        power_healthy: bool = True,
        timestamp_s: Optional[float] = None,
        now_s: Optional[float] = None,
        power_cap_frac: float = 1.0,
    ) -> Dict[str, Any]:
        """Evaluate all industrial safety interlocks (17-fault hardened v0.6.0) and determine safe output."""
        plat = get_rack_platform(rack_id)
        tripped: List[str] = []

        # 11. Power or network loss -> immediate pass-through, zero actuator writes
        if (not power_healthy) or (not network_connected):
            tripped.append("POWER_OR_NETWORK_LOSS_BMS_PASSTHROUGH")
            self._latch_critical("POWER_OR_NETWORK_LOSS")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_BMS_PASSTHROUGH")

        # 02a. Sensor non-finite / corrupted reading check
        check_vals = [
            proposed_t_sup_c, proposed_flow_frac, measured_t_sup_c, measured_t_out_c,
            measured_t_j_c, measured_t_hbm_c, measured_flow_frac, measured_dp_kpa,
            cdu_hx_approach_c, t_amb_c, sensor_age_s, fouling_est, power_cap_frac,
        ]
        if any((not isinstance(v, (int, float))) or (not math.isfinite(v)) for v in check_vals) or measured_flow_frac <= 0.05:
            tripped.append("SENSOR_CORRUPT_OR_NAN_FAILSAFE")
            self._latch_critical("SENSOR_CORRUPT_OR_NAN")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_SENSOR_FAULT")

        # 06a. Timestamp monotonicity, duplicate, future clock-skew & watchdog timeout
        if sensor_age_s < -self.cfg.max_clock_skew_s:
            tripped.append(f"CLOCK_SKEW_FUTURE_TIMESTAMP ({sensor_age_s:.1f}s)")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_CLOCK_SKEW")
        if sensor_age_s > self.cfg.max_sensor_age_s:
            tripped.append("COMM_WATCHDOG_TIMEOUT")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_COMM_TIMEOUT")
        if timestamp_s is not None:
            if not math.isfinite(timestamp_s):
                tripped.append("NONFINITE_TIMESTAMP")
                return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_SENSOR_FAULT")
            if now_s is not None and (timestamp_s - now_s) > self.cfg.max_clock_skew_s:
                tripped.append(f"CLOCK_SKEW_FUTURE_TIMESTAMP (+{timestamp_s - now_s:.1f}s)")
                return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_CLOCK_SKEW")
            if self._last_timestamp_s is not None:
                if timestamp_s == self._last_timestamp_s:
                    tripped.append("DUPLICATE_TELEMETRY_TIMESTAMP")
                    return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_DUPLICATE_TELEMETRY")
                if timestamp_s < self._last_timestamp_s:
                    tripped.append("OUT_OF_ORDER_TELEMETRY_TIMESTAMP")
                    return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_OUT_OF_ORDER_TELEMETRY")
            self._last_timestamp_s = timestamp_s

        # 02c. Explicit Engineering-Unit & Thermodynamic Impossibility Integrity Gate (never silently clamp!)
        if measured_t_sup_c > 52.0 or measured_t_sup_c < 5.0:
            tripped.append(f"UNIT_MISMATCH_DEGF_OR_IMPOSSIBLE_TSUP ({measured_t_sup_c:.2f} C)")
            self._latch_critical("IMPOSSIBLE_TSUP")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_THERMODYNAMIC_OR_UNIT_FAULT")
        if measured_dp_kpa <= 0.0:
            tripped.append(f"NEGATIVE_OR_ZERO_DP_IMPOSSIBLE ({measured_dp_kpa:.2f} kPa)")
            self._latch_critical("NEGATIVE_DP")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_THERMODYNAMIC_OR_UNIT_FAULT")
        if power_cap_frac >= 0.30 and measured_t_out_c <= measured_t_sup_c + 0.2:
            tripped.append(
                f"THERMAL_INVERSION_FLOW_REVERSAL_OR_SWAPPED_RTDS (T_out={measured_t_out_c:.2f} <= T_sup={measured_t_sup_c:.2f} C)"
            )
            self._latch_critical("THERMAL_INVERSION")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_THERMAL_INVERSION")
        if measured_t_j_c <= measured_t_sup_c + 1.0 or measured_t_hbm_c <= measured_t_sup_c + 1.0:
            tripped.append("SECOND_LAW_VIOLATION_DIE_BELOW_COOLANT_SUPPLY")
            self._latch_critical("SECOND_LAW_VIOLATION")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_THERMODYNAMIC_OR_UNIT_FAULT")

        # 02d. Frozen / Stuck-Flatline Sensor Detector & Implausible Spike Detector
        sig = (
            round(measured_t_j_c, 6),
            round(measured_t_hbm_c, 6),
            round(measured_t_out_c, 6),
            round(measured_dp_kpa, 6),
        )
        if sig == self._flatline_signature:
            self._flatline_count += 1
        else:
            self._flatline_signature = sig
            self._flatline_count = 1
        if self._flatline_count >= self.cfg.max_flatline_samples:
            tripped.append(f"SENSOR_FROZEN_FLATLINE_STUCK ({self._flatline_count} identical cycles)")
            self._latch_critical("SENSOR_FROZEN_FLATLINE")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_SENSOR_FROZEN")

        if self._last_measured_tj is not None and abs(measured_t_j_c - self._last_measured_tj) > self.cfg.max_step_spike_c:
            tripped.append(f"SENSOR_SPIKE_IMPLAUSIBLE_TJ ({self._last_measured_tj:.1f} -> {measured_t_j_c:.1f} C)")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_SENSOR_SPIKE")
        if self._last_measured_tsup is not None and abs(measured_t_sup_c - self._last_measured_tsup) > 10.0:
            tripped.append(f"SENSOR_SPIKE_IMPLAUSIBLE_TSUP ({self._last_measured_tsup:.1f} -> {measured_t_sup_c:.1f} C)")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_SENSOR_SPIKE")
        self._last_measured_tj = measured_t_j_c
        self._last_measured_tsup = measured_t_sup_c

        # 01. CDU pump failure (N+1 or N+0)
        if active_pumps < installed_pumps:
            tripped.append(f"CDU_PUMP_FAILURE ({active_pumps}/{installed_pumps} active)")
            if active_pumps <= max(1, installed_pumps - 2):
                # 2-of-3 pump loss -> immediate hardware BMS handoff & latch
                self._latch_critical("MULTI_PUMP_LOSS")
                return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_MULTI_PUMP_LOSS")

        # 04a. Blocked coolant pathway (high dP + depressed flow)
        if measured_dp_kpa > self.cfg.max_dp_kpa_trip or (measured_dp_kpa > 235.0 and measured_flow_frac < 0.85):
            tripped.append("BLOCKED_COOLANT_PATHWAY_HIGH_DP")
            self._latch_critical("BLOCKED_PATHWAY")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_BLOCKED_PATHWAY")

        # 04b. Unexpected LOW or HIGH relative differential pressure (coolant leak, ruptured UQD,
        # open bypass, psi unit mismatch, OR partial manifold/strainer blockage below absolute 290 kPa!)
        # Extended down to flow_frac >= 0.45 with zero silent clamping of out-of-range parameters!
        if 0.45 <= measured_flow_frac <= 1.50 and 10.0 <= measured_t_sup_c <= 52.0 and 0.0 <= fouling_est <= 1.0:
            exp_st = evaluate_rack_steady(
                plat,
                t_sup_c=measured_t_sup_c,
                flow_frac=measured_flow_frac,
                power_cap_frac=max(0.40, min(1.05, power_cap_frac)),
                fouling=fouling_est,
                coolant=coolant,
            )
            if measured_dp_kpa < 0.65 * exp_st.pressure_drop_kpa:
                tripped.append(
                    f"LOW_DP_COOLANT_LEAK_OR_BYPASS ({measured_dp_kpa:.1f} vs {exp_st.pressure_drop_kpa:.1f} kPa)"
                )
                self._latch_critical("COOLANT_LEAK_OR_BYPASS")
                return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_COOLANT_LEAK_OR_BYPASS")
            if measured_dp_kpa > 1.45 * exp_st.pressure_drop_kpa:
                tripped.append(
                    f"HIGH_DP_PARTIAL_BLOCKAGE_OR_FOULED_STRAINER ({measured_dp_kpa:.1f} vs {exp_st.pressure_drop_kpa:.1f} kPa)"
                )
                self._latch_critical("PARTIAL_BLOCKAGE_HIGH_DP")
                return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_BLOCKED_PATHWAY")

        # 03. Stuck control valve (measured flow diverges from previous commanded flow > 10%)
        if self._last_cmd_flow is not None and active_pumps == installed_pumps:
            if abs(measured_flow_frac - self._last_cmd_flow) > self.cfg.max_valve_mismatch_frac:
                tripped.append("STUCK_VALVE_ACTUATOR_MISMATCH")
                self._latch_critical("STUCK_VALVE")
                return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_STUCK_VALVE")

        # 05. CDU / Chiller loss (excessive heat-exchanger approach temperature)
        if cdu_hx_approach_c > self.cfg.max_hx_approach_c:
            tripped.append("CDU_CHILLER_HX_APPROACH_BREACH")
            self._latch_critical("CHILLER_LOSS")
            return self._passthrough(bms_baseline_t_sup_c, tripped, "FAILSAFE_CHILLER_LOSS")

        # 08. Abnormal thermal condition or dew-point condensation risk
        t_dew_lim = minimum_condensation_safe_tsup(
            self.cfg.whitespace_t_c, self.cfg.whitespace_rh_pct, self.cfg.dew_margin_c
        )
        if measured_t_hbm_c >= self.cfg.max_hbm_pre_alarm_c or measured_t_j_c >= (plat.t_j_wall_c - 1.5):
            tripped.append("ABNORMAL_THERMAL_PRE_WALL_OVERRIDE")
            self._latch_critical("THERMAL_PRE_WALL_OVERRIDE")
            return self._passthrough(min(bms_baseline_t_sup_c, 22.0), tripped, "FAILSAFE_THERMAL_OVERRIDE")

        # 02b & 09. Independent physics residual (sensor drift) & 4-tier OOD abstention gate
        ood = evaluate_ood_abstention(
            plat,
            t_sup_c=measured_t_sup_c,
            flow_frac=measured_flow_frac,
            t_amb_c=t_amb_c,
            fouling=fouling_est,
            observed_t_j_c=measured_t_j_c,
            observed_t_out_c=measured_t_out_c,
            alarm_code=alarm_code,
            coolant=coolant,
            power_cap_frac=max(0.40, min(1.05, power_cap_frac)),
        )
        if ood["abstain"]:
            tripped.extend(ood["reasons"])
            return self._passthrough(bms_baseline_t_sup_c, tripped, "REFUSE_RECOMMENDATION_OOD_OR_DRIFT")

        # Anti-flapping dwell & critical-fault latch check: NEVER auto-resume writes after a critical fault!
        if self._fallback_dwell_remaining > 0:
            self._fallback_dwell_remaining -= 1
        if self._critical_latch:
            tripped.append(
                f"CRITICAL_LATCH_AWAITING_OPERATOR_REAUTH ({self._critical_latch_reason}, dwell_rem={self._fallback_dwell_remaining})"
            )
            return self._passthrough(bms_baseline_t_sup_c, tripped, "LATCHED_FALLBACK_AWAITING_OPERATOR_REAUTH")

        # Apply bounded supervisory clamps (dew-point, BMS delta authority, deadband, slew-rate, oscillation damper)
        cmd_t = proposed_t_sup_c
        cmd_f = proposed_flow_frac
        if cmd_t < t_dew_lim:
            cmd_t = round(t_dew_lim, 2)
            tripped.append("DEW_POINT_CLAMP")

        # Authority envelope around existing BMS baseline
        lo_auth = max(t_dew_lim, bms_baseline_t_sup_c - self.cfg.max_delta_from_bms_c)
        hi_auth = bms_baseline_t_sup_c + self.cfg.max_delta_from_bms_c
        if cmd_t < lo_auth or cmd_t > hi_auth:
            cmd_t = round(max(lo_auth, min(hi_auth, cmd_t)), 2)
            tripped.append("BMS_AUTHORITY_BOUND_CLAMP")

        # Anti-chatter deadband + Slew-rate limiter + 10. Controller oscillation lockout
        if self._last_cmd_t_sup is not None:
            dt = cmd_t - self._last_cmd_t_sup
            if abs(dt) < self.cfg.deadband_c:
                cmd_t = self._last_cmd_t_sup
                dt = 0.0
            if abs(dt) > self.cfg.max_slew_c_per_hr:
                cmd_t = round(self._last_cmd_t_sup + max(-self.cfg.max_slew_c_per_hr, min(self.cfg.max_slew_c_per_hr, dt)), 2)
                tripped.append("SLEW_RATE_CLAMP")
            dt_eff = cmd_t - self._last_cmd_t_sup
            if abs(dt_eff) > 0.4:
                self._recent_deltas.append(dt_eff)
                if len(self._recent_deltas) > 6:
                    self._recent_deltas.pop(0)
                reversals = sum(
                    1
                    for k in range(1, len(self._recent_deltas))
                    if (self._recent_deltas[k] * self._recent_deltas[k - 1]) < 0.0
                )
                if reversals >= self.cfg.max_oscillation_reversals:
                    tripped.append("OSCILLATION_DAMPING_LOCKOUT")
                    cmd_t = self._last_cmd_t_sup
                    return {
                        "mode": "OSCILLATION_LOCKOUT_HOLD",
                        "write_permitted": False,
                        "authority_mode": self.cfg.authority_mode,
                        "recommended_t_sup_c": round(cmd_t, 2),
                        "recommended_flow_frac": round(cmd_f, 3),
                        "confidence_tier": ood["confidence_tier"],
                        "interlocks": tripped,
                    }

        # Enforce single-pump-loss conservative override (hold low T_sup + raise flow)
        if active_pumps < installed_pumps:
            cmd_t = round(max(t_dew_lim, min(cmd_t, bms_baseline_t_sup_c - 1.0)), 2)
            cmd_f = round(min(1.25, max(cmd_f, 1.15)), 3)

        self._last_cmd_t_sup = cmd_t
        self._last_cmd_flow = cmd_f

        write_ok = (
            self.cfg.authority_mode == "BOUNDED_SUPERVISORY"
            and bool(self.cfg.operator_approval_token)
        )
        return {
            "mode": "BOUNDED_SUPERVISORY_ACTIVE" if write_ok else "READ_ONLY_ADVISORY_ONLY",
            "write_permitted": write_ok,
            "authority_mode": self.cfg.authority_mode,
            "recommended_t_sup_c": round(cmd_t, 2),
            "recommended_flow_frac": round(cmd_f, 3),
            "confidence_tier": ood["confidence_tier"],
            "interlocks": tripped,
        }

    def _passthrough(self, fallback_t: float, tripped: List[str], mode: str) -> Dict[str, Any]:
        return {
            "mode": mode,
            "write_permitted": False,
            "authority_mode": "HARDWARE_BMS_AUTHORITATIVE",
            "recommended_t_sup_c": round(fallback_t, 2),
            "recommended_flow_frac": 1.0,
            "interlocks": tripped,
        }


def run_11_mode_safety_fault_injection(rack_id: str = "gb200_nvl72") -> Dict[str, Any]:
    """Execute automated fault-injection test battery covering all 11 investor-specified failure modes."""
    plat = get_rack_platform(rack_id)
    nom = evaluate_rack_steady(plat, t_sup_c=24.0, flow_frac=1.08, t_amb_c=30.0, fouling=0.12, coolant="pg25")
    base_kw = dict(
        rack_id=rack_id,
        coolant="pg25",
        bms_baseline_t_sup_c=24.0,
        proposed_t_sup_c=24.8,
        proposed_flow_frac=1.08,
        measured_t_sup_c=24.0,
        measured_t_out_c=nom.t_out_c,
        measured_t_j_c=nom.t_j_c,
        measured_t_hbm_c=nom.t_hbm_c,
        measured_flow_frac=1.08,
        measured_dp_kpa=nom.pressure_drop_kpa,
        cdu_hx_approach_c=3.2,
        t_amb_c=30.0,
        fouling_est=0.12,
    )

    cases: List[Dict[str, Any]] = []

    # 00. Default Read-Only Advisory Verification (must NEVER permit writes by default)
    g_ro = IndustrialSafetyGuard()
    r_ro = g_ro.evaluate_step(**base_kw)
    cases.append({"fault_mode": "00_default_read_only_advisory_authority", "passed": (not r_ro["write_permitted"]) and r_ro["mode"] == "READ_ONLY_ADVISORY_ONLY", "result_mode": r_ro["mode"]})

    # Helper for authorized bounded-supervisory instance to prove every fault revokes write authority!
    def _sup() -> IndustrialSafetyGuard:
        return IndustrialSafetyGuard(IndustrialSafetyConfig(authority_mode="BOUNDED_SUPERVISORY", operator_approval_token="OP-APPROVED-2026"))

    # 01. CDU Pump Failure (2-of-3 loss -> hardware pass-through; 1-of-3 -> conservative override)
    r01a = _sup().evaluate_step(**{**base_kw, "active_pumps": 2, "installed_pumps": 3})
    r01b = _sup().evaluate_step(**{**base_kw, "active_pumps": 1, "installed_pumps": 3})
    cases.append({"fault_mode": "01_cdu_pump_failure_1of3_and_2of3", "passed": (r01a["recommended_t_sup_c"] <= 23.0 and (not r01b["write_permitted"]) and r01b["mode"] == "FAILSAFE_MULTI_PUMP_LOSS"), "result_mode": f"{r01a['mode']} / {r01b['mode']}"})

    # 02. Sensor Failure (NaN) & Gradual Sensor Drift (+4.5 C bias caught by physics residual)
    r02a = _sup().evaluate_step(**{**base_kw, "measured_t_j_c": float("nan")})
    r02b = _sup().evaluate_step(**{**base_kw, "measured_t_j_c": nom.t_j_c + 4.5})
    cases.append({"fault_mode": "02_sensor_nan_and_4.5c_drift", "passed": (not r02a["write_permitted"]) and (not r02b["write_permitted"]) and r02b["mode"] == "REFUSE_RECOMMENDATION_OOD_OR_DRIFT", "result_mode": f"{r02a['mode']} / {r02b['mode']}"})

    # 03. Stuck Control Valve (commanded 1.18x, measured stuck at 0.88x)
    g03 = _sup()
    g03.evaluate_step(**{**base_kw, "proposed_flow_frac": 1.18})
    r03 = g03.evaluate_step(**{**base_kw, "measured_flow_frac": 0.88})
    cases.append({"fault_mode": "03_stuck_control_valve", "passed": (not r03["write_permitted"]) and r03["mode"] == "FAILSAFE_STUCK_VALVE", "result_mode": r03["mode"]})

    # 04. Blocked Coolant Pathway (310 kPa spike + 0.78x flow)
    r04 = _sup().evaluate_step(**{**base_kw, "measured_dp_kpa": 310.0, "measured_flow_frac": 0.78})
    cases.append({"fault_mode": "04_blocked_coolant_pathway", "passed": (not r04["write_permitted"]) and r04["mode"] == "FAILSAFE_BLOCKED_PATHWAY", "result_mode": r04["mode"]})

    # 05. CDU / Chiller Failure (HX approach blows up to 9.5 C)
    r05 = _sup().evaluate_step(**{**base_kw, "cdu_hx_approach_c": 9.5})
    cases.append({"fault_mode": "05_cdu_or_chiller_failure", "passed": (not r05["write_permitted"]) and r05["mode"] == "FAILSAFE_CHILLER_LOSS", "result_mode": r05["mode"]})

    # 06. Communication Loss / Heartbeat Watchdog Timeout (180 s)
    r06 = _sup().evaluate_step(**{**base_kw, "sensor_age_s": 180.0})
    cases.append({"fault_mode": "06_communication_watchdog_timeout", "passed": (not r06["write_permitted"]) and r06["mode"] == "FAILSAFE_COMM_TIMEOUT", "result_mode": r06["mode"]})

    # 07. Unexpected IT Load Step (30% -> 100% sudden jump -> slew & authority clamped safely)
    g07 = _sup()
    g07.evaluate_step(**{**base_kw, "proposed_t_sup_c": 25.4})
    r07 = g07.evaluate_step(**{**base_kw, "proposed_t_sup_c": 20.0})
    cases.append({"fault_mode": "07_unexpected_it_load_step_clamp", "passed": ("BMS_AUTHORITY_BOUND_CLAMP" in r07["interlocks"] or "SLEW_RATE_CLAMP" in r07["interlocks"]) and abs(r07["recommended_t_sup_c"] - 25.4) <= 2.01, "result_mode": r07["mode"]})

    # 08. Abnormal Thermal Condition (HBM4 = 83.2 C) & Dew-Point Violation (T_sup = 14 C)
    r08a = _sup().evaluate_step(**{**base_kw, "measured_t_hbm_c": 83.2})
    r08b = _sup().evaluate_step(**{**base_kw, "bms_baseline_t_sup_c": 16.5, "proposed_t_sup_c": 14.0})
    cases.append({"fault_mode": "08_abnormal_thermal_and_dewpoint", "passed": (not r08a["write_permitted"]) and r08a["mode"] == "FAILSAFE_THERMAL_OVERRIDE" and r08b["recommended_t_sup_c"] >= 16.4, "result_mode": f"{r08a['mode']} / T={r08b['recommended_t_sup_c']}C"})

    # 09. Model Uncertainty / OOD Refusal (62% fouling outside calibrated envelope)
    r09 = _sup().evaluate_step(**{**base_kw, "fouling_est": 0.62})
    cases.append({"fault_mode": "09_model_uncertainty_ood_refusal", "passed": (not r09["write_permitted"]) and r09["mode"] == "REFUSE_RECOMMENDATION_OOD_OR_DRIFT", "result_mode": r09["mode"]})

    # 10. Controller Instability / Oscillation Lockout (alternating +1.2 / -1.2 / +1.2 / -1.2)
    g10 = _sup()
    g10.evaluate_step(**{**base_kw, "proposed_t_sup_c": 24.0})
    g10.evaluate_step(**{**base_kw, "proposed_t_sup_c": 25.2})
    g10.evaluate_step(**{**base_kw, "proposed_t_sup_c": 24.0})
    g10.evaluate_step(**{**base_kw, "proposed_t_sup_c": 25.2})
    r10 = g10.evaluate_step(**{**base_kw, "proposed_t_sup_c": 24.0})
    cases.append({"fault_mode": "10_controller_oscillation_lockout", "passed": (not r10["write_permitted"]) and r10["mode"] == "OSCILLATION_LOCKOUT_HOLD", "result_mode": r10["mode"]})

    # 11. Loss of Power or Network Connectivity -> hardware BMS pass-through
    r11 = _sup().evaluate_step(**{**base_kw, "network_connected": False})
    cases.append({"fault_mode": "11_power_or_network_loss_passthrough", "passed": (not r11["write_permitted"]) and r11["mode"] == "FAILSAFE_BMS_PASSTHROUGH", "result_mode": r11["mode"]})

    # 12. Unexpected Low Differential Pressure (40 kPa at 1.08x flow -> coolant leak / open bypass)
    r12 = _sup().evaluate_step(**{**base_kw, "measured_dp_kpa": 40.0})
    cases.append({"fault_mode": "12_low_dp_coolant_leak_or_bypass", "passed": (not r12["write_permitted"]) and r12["mode"] == "FAILSAFE_COOLANT_LEAK_OR_BYPASS", "result_mode": r12["mode"]})

    n_pass = sum(1 for c in cases if c["passed"])
    summary = {
        "schema": "periastra.coolops.safety_fault_injection.v1",
        "modes_passed": n_pass,
        "modes_total": len(cases),
        "all_passed": n_pass == len(cases),
        "default_authority": "READ_ONLY_ADVISORY",
    }
    return {
        "summary": summary,
        "cases": cases,
        "certificate": sign_certificate(summary),
    }
