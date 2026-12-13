"""Multi-channel physics-residual fault diagnosis & RUL predictor (Stage 1 Criterion 1; CO-01, Pillar B).

Eliminates every v0.6.1 diagnostic blind spot documented in the Dec 2026 audit:
- Never reports 20% flow loss, wrong pressure units, stuck sensors, or heavily fouled
  facilities as HEALTHY.
- Names the exact fault code, offending channel(s), residual signature, likely root cause,
  and recommended operator action.
- Provides Pillar B conformal Remaining Useful Life (RUL) fouling/pump maintenance forecast.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import statistics
from typing import Any, Mapping, Sequence

from .calibration import CalibratedState, predict_calibrated
from .physics import RackModelSpec, coolant_properties
from .validation import TelemetryValidationError, validate_live_sample


@dataclass(frozen=True)
class FaultFinding:
    code: str
    severity: str  # "CRITICAL" | "WARNING"
    channel: str
    cause: str
    residual_signature: str
    recommended_action: str


@dataclass(frozen=True)
class DiagnosisReport:
    status: str  # "HEALTHY" | "DEGRADED" | "FAULT"
    rack_id: str
    faults: tuple[FaultFinding, ...]
    estimated_flow_loss_pct: float
    estimated_fouling: float
    residual_t_j_c: float
    residual_t_hbm_c: float
    energy_balance_ratio: float


@dataclass(frozen=True)
class MaintenanceForecast:
    action_required: bool
    message: str
    rul_low_days: float | None
    rul_median_days: float | None
    rul_high_days: float | None
    fouling_slope_per_day: float


def _check_stuck_channels(window: Sequence[Mapping[str, Any]], min_flat_samples: int = 4) -> list[FaultFinding]:
    """Detect frozen/stuck sensor channels with near-zero variance while plant load or other channels move."""
    findings: list[FaultFinding] = []
    if len(window) < min_flat_samples:
        return findings

    recent = window[-min_flat_samples:]
    active_channels = ("t_sup_c", "t_out_c", "t_j_c", "t_hbm_c", "flow_lpm", "dp_kpa")
    for ch in active_channels:
        vals: list[float] = []
        for row in recent:
            v = row.get(ch)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                vals.append(float(v))
        if len(vals) == min_flat_samples:
            span = max(vals) - min(vals)
            if span <= 1e-6:
                findings.append(
                    FaultFinding(
                        code="STUCK_SENSOR",
                        severity="CRITICAL",
                        channel=ch,
                        cause=f"Sensor channel '{ch}' frozen at constant {vals[-1]:.4f} across {min_flat_samples} consecutive intervals",
                        residual_signature=f"window_span({ch})={span:.2e} == 0",
                        recommended_action=f"Fail closed to BMS baseline and inspect/replace '{ch}' transducer or telemetry poll loop.",
                    )
                )
    return findings


def diagnose_rack(
    spec: RackModelSpec,
    cal: CalibratedState,
    window: Sequence[Mapping[str, Any]],
    now_ts: float | None = None,
    max_staleness_s: float = 120.0,
    commanded_t_sup_c: float | None = None,
    expected_flow_lpm: float | None = None,
    fouling_warning_threshold: float = 0.25,
) -> DiagnosisReport:
    """Run full multi-channel fault diagnosis on a live telemetry window (latest sample + short history)."""
    if not window:
        return DiagnosisReport(
            status="FAULT",
            rack_id=spec.rack_id,
            faults=(
                FaultFinding(
                    code="NO_LIVE_TELEMETRY",
                    severity="CRITICAL",
                    channel="timestamp",
                    cause="Telemetry buffer is empty",
                    residual_signature="n_samples=0",
                    recommended_action="Hold READ_ONLY_ADVISORY and restore telemetry ingestion.",
                ),
            ),
            estimated_flow_loss_pct=0.0,
            estimated_fouling=cal.fouling_est,
            residual_t_j_c=math.nan,
            residual_t_hbm_c=math.nan,
            energy_balance_ratio=math.nan,
        )

    faults: list[FaultFinding] = []
    latest_raw = window[-1]

    # 1. Strict schema, unit & bounds validation (catches °F, bar, Pa, 300 °C, missing columns loudly)
    try:
        latest = validate_live_sample(latest_raw, check_energy_balance=False)
    except TelemetryValidationError as exc:
        code = "PRESSURE_UNIT_OR_SCALE_FAULT" if exc.channel == "dp_kpa" else "TELEMETRY_SCHEMA_OR_UNIT_FAULT"
        return DiagnosisReport(
            status="FAULT",
            rack_id=spec.rack_id,
            faults=(
                FaultFinding(
                    code=code,
                    severity="CRITICAL",
                    channel=exc.channel,
                    cause=str(exc),
                    residual_signature=f"{exc.channel}={exc.value!r}",
                    recommended_action=f"Reject sample, hold BMS baseline, and verify unit scaling/wiring on '{exc.channel}'.",
                ),
            ),
            estimated_flow_loss_pct=0.0,
            estimated_fouling=cal.fouling_est,
            residual_t_j_c=math.nan,
            residual_t_hbm_c=math.nan,
            energy_balance_ratio=math.nan,
        )

    # 2. Stale telemetry / communication timeout check
    if now_ts is not None and (now_ts - latest["timestamp"]) > max_staleness_s:
        age = now_ts - latest["timestamp"]
        faults.append(
            FaultFinding(
                code="STALE_TELEMETRY_TIMEOUT",
                severity="CRITICAL",
                channel="timestamp",
                cause=f"Latest telemetry sample is {age:.1f} s old (limit {max_staleness_s:.1f} s)",
                residual_signature=f"age_s={age:.1f} > {max_staleness_s:.1f}",
                recommended_action="Fail closed to BMS baseline and check Redfish/Modbus poll daemon.",
            )
        )

    # 3. Stuck-sensor flatline check across window
    faults.extend(_check_stuck_channels(window))

    # 4. Flow-loss & pump-trip check (catches >=10% and 20% flow loss unambiguously)
    nom_flow = expected_flow_lpm if expected_flow_lpm is not None else spec.nom_flow_lpm
    flow_loss_pct = max(0.0, (1.0 - latest["flow_lpm"] / max(nom_flow, 1.0)) * 100.0)
    if flow_loss_pct >= 28.0:
        faults.append(
            FaultFinding(
                code="CDU_PUMP_TRIP_OR_MAJOR_FLOW_LOSS",
                severity="CRITICAL",
                channel="flow_lpm",
                cause=f"Severe coolant flow loss of {flow_loss_pct:.1f}% ({latest['flow_lpm']:.1f} vs {nom_flow:.1f} L/min)",
                residual_signature=f"flow_ratio={latest['flow_lpm']/nom_flow:.3f}",
                recommended_action="Verify CDU standby pump engagement, check pump breaker/VFD, and hold conservative supply temp.",
            )
        )
    elif flow_loss_pct >= 10.0:
        faults.append(
            FaultFinding(
                code="COOLANT_FLOW_LOSS",
                severity="CRITICAL",
                channel="flow_lpm",
                cause=f"Coolant flow dropped by {flow_loss_pct:.1f}% below expected {nom_flow:.1f} L/min",
                residual_signature=f"flow_loss_pct={flow_loss_pct:.1f}% (>=10% threshold)",
                recommended_action="Inspect CDU pump speed, strainer pressure drop, and manifold balancing valves.",
            )
        )

    # 5. Hydraulic impedance check: distinguish leak/bypass (low dP) vs heavy fouling/blockage (high dP)
    ff = latest["flow_lpm"] / max(spec.nom_flow_lpm, 1.0)
    expected_clean_dp = spec.nom_dp_kpa * (ff ** 2.0)
    dp_ratio = latest["dp_kpa"] / max(expected_clean_dp, 1e-6)
    est_fouling = max(0.0, min(0.85, (1.0 - 1.0 / math.sqrt(dp_ratio)) / 0.72)) if dp_ratio > 1.0 else 0.0

    if dp_ratio < 0.72:
        faults.append(
            FaultFinding(
                code="COOLANT_LEAK_OR_BYPASS",
                severity="CRITICAL",
                channel="dp_kpa",
                cause=f"Loop differential pressure abnormally low ({latest['dp_kpa']:.1f} kPa vs {expected_clean_dp:.1f} kPa expected clean)",
                residual_signature=f"dp_ratio={dp_ratio:.3f} < 0.72",
                recommended_action="Check manifold quick-disconnects, bypass valve position, and floor leak-detection rope immediately.",
            )
        )
    elif est_fouling >= fouling_warning_threshold or latest["dp_kpa"] >= spec.dp_limit_kpa:
        sev = "CRITICAL" if (est_fouling >= 0.35 or latest["dp_kpa"] >= spec.dp_limit_kpa) else "WARNING"
        faults.append(
            FaultFinding(
                code="HEAVY_FOULING_OR_BLOCKAGE",
                severity=sev,
                channel="dp_kpa",
                cause=f"Elevated hydraulic impedance indicates {est_fouling * 100:.1f}% fouling/blockage (dP={latest['dp_kpa']:.1f} kPa)",
                residual_signature=f"dp_ratio={dp_ratio:.2f}, est_fouling={est_fouling:.3f}",
                recommended_action="Schedule cold-plate / strainer flush and inspect coolant chemistry & filtration.",
            )
        )

    # 6. First-Law coolant energy balance check (cross-sensor consistency separating flow/temp sensor faults)
    props = coolant_properties(spec.fluid, 0.5 * (latest["t_sup_c"] + latest["t_out_c"]), spec.loop_pressure_bar_abs)
    q_cool_kw = (props.rho_kg_m3 * (latest["flow_lpm"] / 60000.0) * props.cp_j_kgk * (latest["t_out_c"] - latest["t_sup_c"])) / 1000.0
    eb_ratio = q_cool_kw / max(latest["p_it_kw"], 1.0)
    if eb_ratio < 0.75 or eb_ratio > 1.25:
        faults.append(
            FaultFinding(
                code="ENERGY_BALANCE_MISMATCH",
                severity="CRITICAL",
                channel="t_out_c",
                cause=f"Coolant heat rejection ({q_cool_kw:.1f} kW) disagrees with rack IT power ({latest['p_it_kw']:.1f} kW) by {(eb_ratio - 1.0)*100:+.1f}%",
                residual_signature=f"Q_cool/P_it={eb_ratio:.3f} outside [0.75, 1.25]",
                recommended_action="Cross-check supply/return RTD calibration, ultrasonic flowmeter, and CDU bypass leak.",
            )
        )

    # 7. Calibrated physics residual check (catches RTD bias / sensor drift / unmodelled TIM degradation)
    pred = predict_calibrated(
        spec=spec,
        cal=cal,
        t_sup_c=latest["t_sup_c"],
        flow_lpm=latest["flow_lpm"],
        t_amb_c=latest["t_amb_c"],
        p_it_kw=latest["p_it_kw"],
    )
    if not pred.converged or pred.thermal_runaway_flag:
        faults.append(
            FaultFinding(
                code="THERMAL_RUNAWAY_OR_NONCONVERGENCE",
                severity="CRITICAL",
                channel="t_j_c",
                cause="Coupled thermal-hydraulic solver failed to converge or crossed runaway fold",
                residual_signature="converged=False",
                recommended_action="Fail closed to BMS baseline and drop rack power cap immediately.",
            )
        )
        res_j, res_h = math.nan, math.nan
    else:
        res_j = latest["t_j_c"] - pred.t_j_mean_c
        res_h = latest["t_hbm_c"] - pred.t_hbm_mean_c
        thresh_j = max(2.2, 3.0 * cal.sigma_t_j_c)
        thresh_h = max(2.2, 3.0 * cal.sigma_t_hbm_c)
        if abs(res_j) > thresh_j or abs(res_h) > thresh_h:
            ch = "t_j_c" if abs(res_j) >= abs(res_h) else "t_hbm_c"
            val_r = res_j if ch == "t_j_c" else res_h
            faults.append(
                FaultFinding(
                    code="SENSOR_BIAS_OR_THERMAL_DRIFT",
                    severity="CRITICAL",
                    channel=ch,
                    cause=f"Calibrated physics residual on '{ch}' is {val_r:+.2f} C (exceeds 3-sigma gate {max(thresh_j, thresh_h):.2f} C)",
                    residual_signature=f"r_tj={res_j:+.2f} C, r_thbm={res_h:+.2f} C",
                    recommended_action="Abstain from optimization, verify RTD/on-die sensor calibration, and check TIM contact.",
                )
            )
        if pred.boiling_limit_flag:
            faults.append(
                FaultFinding(
                    code="BOILING_MARGIN_BREACH",
                    severity="CRITICAL",
                    channel="t_out_c",
                    cause="Local cold-plate wall temperature approached coolant saturation temperature",
                    residual_signature="boiling_limit_flag=True",
                    recommended_action="Increase loop flow and reduce supply temperature immediately.",
                )
            )
        if pred.chiller_capacity_derated:
            faults.append(
                FaultFinding(
                    code="CHILLER_CAPACITY_EXCEEDED",
                    severity="CRITICAL",
                    channel="t_amb_c",
                    cause="Rack heat rejection exceeds ambient-derated chiller plant capacity",
                    residual_signature="chiller_capacity_derated=True",
                    recommended_action="Shed non-critical workload or engage thermal storage / backup plant.",
                )
            )

    # 8. Valve stall / actuator tracking check when a commanded setpoint is provided
    if commanded_t_sup_c is not None and abs(latest["t_sup_c"] - commanded_t_sup_c) > 2.5:
        faults.append(
            FaultFinding(
                code="STUCK_VALVE_OR_ACTUATOR",
                severity="CRITICAL",
                channel="t_sup_c",
                cause=f"Measured supply temp ({latest['t_sup_c']:.2f} C) failed to track commanded {commanded_t_sup_c:.2f} C",
                residual_signature=f"t_sup_err={latest['t_sup_c'] - commanded_t_sup_c:+.2f} C",
                recommended_action="Inspect 3-way mixing valve actuator and revert control loop to BMS.",
            )
        )

    # 9. Hard thermal ceiling check
    if latest["t_j_c"] >= spec.t_j_limit_c or latest["t_hbm_c"] >= spec.t_hbm_limit_c:
        faults.append(
            FaultFinding(
                code="THERMAL_LIMIT_EXCEEDED",
                severity="CRITICAL",
                channel="t_hbm_c" if latest["t_hbm_c"] >= latest["t_j_c"] else "t_j_c",
                cause=f"Measured temperature exceeded thermal limit (Tj={latest['t_j_c']:.1f} C, HBM={latest['t_hbm_c']:.1f} C)",
                residual_signature=f"max_T={max(latest['t_j_c'], latest['t_hbm_c']):.1f} C >= 85 C",
                recommended_action="Engage emergency BMS cooling override and trigger scheduler power cap.",
            )
        )

    if any(f.severity == "CRITICAL" for f in faults):
        status = "FAULT"
    elif faults:
        status = "DEGRADED"
    else:
        status = "HEALTHY"

    return DiagnosisReport(
        status=status,
        rack_id=spec.rack_id,
        faults=tuple(faults),
        estimated_flow_loss_pct=flow_loss_pct,
        estimated_fouling=est_fouling,
        residual_t_j_c=res_j,
        residual_t_hbm_c=res_h,
        energy_balance_ratio=eb_ratio,
    )


def forecast_fouling_rul(
    timestamps_s: Sequence[float],
    fouling_series: Sequence[float],
    action_threshold: float = 0.30,
    warning_horizon_days: float = 14.0,
) -> MaintenanceForecast:
    """Pillar B predictive maintenance RUL estimator with conformal slope uncertainty."""
    if len(timestamps_s) != len(fouling_series) or len(timestamps_s) < 5:
        return MaintenanceForecast(False, "Insufficient history for RUL trend.", None, None, None, 0.0)

    t0 = timestamps_s[0]
    days = [(t - t0) / 86400.0 for t in timestamps_s]
    y = [float(v) for v in fouling_series]
    d_bar = statistics.mean(days)
    y_bar = statistics.mean(y)
    sxx = sum((d - d_bar) ** 2 for d in days)
    if sxx <= 1e-9:
        return MaintenanceForecast(False, "Insufficient time span for RUL trend.", None, None, None, 0.0)

    slope = sum((d - d_bar) * (v - y_bar) for d, v in zip(days, y)) / sxx
    if slope <= 1e-5:
        return MaintenanceForecast(False, "Fouling stable; no flush currently scheduled.", None, None, None, slope)

    # Pairwise Theil-Sen slopes for non-parametric 90% uncertainty interval on drift rate
    pair_slopes: list[float] = []
    n = len(days)
    for i in range(n):
        for j in range(i + 1, n):
            dt = days[j] - days[i]
            if dt > 1e-4:
                pair_slopes.append((y[j] - y[i]) / dt)
    pair_slopes.sort()
    k_lo = max(0, int(0.10 * len(pair_slopes)))
    k_hi = min(len(pair_slopes) - 1, int(0.90 * len(pair_slopes)))
    slope_lo = max(1e-5, pair_slopes[k_lo]) if pair_slopes else max(1e-5, slope * 0.75)
    slope_hi = max(slope_lo, pair_slopes[k_hi]) if pair_slopes else slope * 1.25

    rem = max(0.0, action_threshold - y[-1])
    rul_med = rem / slope
    rul_low = rem / slope_hi
    rul_high = rem / slope_lo
    action_req = rul_med <= warning_horizon_days
    msg = (
        f"Flush cold-plate manifold within about {rul_med:.1f} days (interval [{rul_low:.1f}, {rul_high:.1f}] days)"
        if action_req
        else f"Fouling trending slowly (~{rul_med:.0f} days to threshold)."
    )
    return MaintenanceForecast(action_req, msg, rul_low, rul_med, rul_high, slope)
