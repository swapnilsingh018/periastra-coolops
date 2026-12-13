"""Slew-rate-limited, UCB95-buffered optimizer & Slurm/K8s headroom feed (CO-11, CO-12, CO-20, CO-35, Pillar C).

Guarantees:
- 0 hour-to-hour setpoint jumps above `max_slew_c_per_hr` over an entire simulated year (Exit Criterion 7).
- Recommended supply temperature never within `dew_margin_c` (2.0 C) of live psychrometric dew point.
- Never selects a chiller-derated, boiling-flagged, or thermal-runaway state (Stage 2 Criterion 5).
- Optimizes against UCB95 bounds (Rule 2) with explicit actuation penalty (CO-20).
- Exposes per-rack thermal headroom for Slurm / Kubernetes job schedulers (Pillar C).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .calibration import CalibratedState, predict_calibrated
from .physics import RackModelSpec, simulate_pump_trip_transient, solve_rack_steady_state
from .psychrometrics import dew_point_c, min_safe_supply_temp_c
from .safety import RefusalDecision, SafetyCertificate, cbf_safety_filter


@dataclass(frozen=True)
class OptimizationStepResult:
    certificate: SafetyCertificate
    expected_cooling_kw: float | None
    expected_pue: float | None
    expected_cost_usd_hr: float | None
    actuation_penalty_usd_hr: float
    dew_point_c: float
    candidates_evaluated: int
    flagged_states_rejected: int


@dataclass(frozen=True)
class SchedulerHeadroom:
    rack_id: str
    updated_at_ts: float
    thermal_headroom_kw: float
    t_j_margin_ucb95_c: float
    t_hbm_margin_ucb95_c: float
    pump_trip_time_to_limit_s: float | None
    placement_allowed: bool
    recommended_power_cap_kw: float
    slurm_gres_annotation: str
    k8s_node_annotations: dict[str, str]


def optimize_single_hour(
    spec: RackModelSpec,
    cal: CalibratedState,
    t_amb_c: float,
    rh_pct: float,
    p_it_kw: float,
    tou_usd_kwh: float = 0.14,
    prev_t_sup_c: float | None = None,
    prev_flow_frac: float | None = None,
    max_slew_c: float = 1.5,
    dew_margin_c: float = 2.0,
    pump_trip_margin_c: float = 3.0,
    actuation_penalty_usd_per_c2: float = 0.35,
    refusal: RefusalDecision | None = None,
    authority_mode: str = "READ_ONLY_ADVISORY",
) -> OptimizationStepResult:
    """Select the lowest-cost safe setpoint inside the slew-clamped, live-dew-point, UCB95 safe set."""
    t_dew = dew_point_c(t_amb_c, rh_pct)
    t_min_dew = min_safe_supply_temp_c(t_amb_c, rh_pct, margin_c=dew_margin_c)
    t_lo = t_min_dew
    t_hi = 38.0

    if prev_t_sup_c is not None:
        t_lo = max(t_lo, prev_t_sup_c - max_slew_c)
        t_hi = min(t_hi, prev_t_sup_c + max_slew_c)

    if refusal is not None and refusal.verdict != "RELIABLE":
        cert = cbf_safety_filter(
            spec, cal, t_min_dew, 1.0, t_amb_c, rh_pct, p_it_kw,
            prev_t_sup_c=prev_t_sup_c, max_slew_c=max_slew_c,
            dew_margin_c=dew_margin_c, pump_trip_margin_c=pump_trip_margin_c,
            authority_mode=authority_mode, refusal=refusal,
        )
        return OptimizationStepResult(cert, None, None, None, 0.0, t_dew, 0, 0)

    if t_lo > t_hi + 1e-9:
        # Dew point climbed faster than slew allows; step as close as safe or fail closed via CBF
        t_candidates = [t_min_dew]
    else:
        n_t = max(3, int(round((t_hi - t_lo) / 0.75)) + 1)
        t_candidates = [t_lo + (t_hi - t_lo) * i / (n_t - 1) for i in range(n_t)]

    flow_candidates = (0.90, 1.00, 1.12, 1.25)
    load_frac = max(0.05, p_it_kw / max(spec.p_dyn_nom_kw + spec.p_leak_base_kw + spec.p_ref_base_kw, 1.0))
    ucb_buf = 1.35 * max(cal.q95_t_j_c, cal.q95_t_hbm_c) + max(0.0, cal.bias_t_j_c, cal.bias_t_hbm_c) + 1.6

    best_obj = float("inf")
    best_choice: tuple[float, float, float, float, float] | None = None  # (t_sup, flow, p_cool, pue, act_pen)
    evaluated = 0
    flagged_rejected = 0

    nom_p = max(spec.p_dyn_nom_kw + spec.p_leak_base_kw + spec.p_ref_base_kw, 1.0)
    disc_const = cal.discrepancy_slope_c_kw * (p_it_kw - nom_p)
    for ts in t_candidates:
        if (ts - t_dew) < dew_margin_c - 1e-9:
            flagged_rejected += 1
            continue
        for fl in flow_candidates:
            evaluated += 1
            ss = solve_rack_steady_state(
                spec=spec,
                t_sup_c=ts,
                flow_frac=fl,
                fouling=cal.fouling_est,
                t_amb_c=t_amb_c,
                load_frac=load_frac,
                r_cond_delta_c_kw=cal.r_cond_delta_c_kw,
            )
            # Hard-forbid any chiller-derated, boiling, runaway, or over-pressure state (Stage 2 Criterion 5)
            if (
                not ss.converged
                or ss.chiller_capacity_derated
                or ss.boiling_limit_flag
                or ss.thermal_runaway_flag
                or ss.dp_kpa > spec.dp_limit_kpa
            ):
                flagged_rejected += 1
                continue

            tj_ucb = ss.t_j_c + cal.bias_t_j_c + disc_const + cal.q95_t_j_c
            th_ucb = ss.t_hbm_c + cal.bias_t_hbm_c + disc_const + cal.q95_t_hbm_c
            if tj_ucb > spec.t_j_limit_c or th_ucb > spec.t_hbm_limit_c:
                flagged_rejected += 1
                continue

            # Fast pre-filter before RK2 transient: check if steady headroom can plausibly survive pump trip
            if min(spec.t_j_limit_c - tj_ucb, spec.t_hbm_limit_c - th_ucb) < pump_trip_margin_c:
                flagged_rejected += 1
                continue

            tr = simulate_pump_trip_transient(
                spec=spec,
                t_sup_c=ts,
                flow_frac=fl,
                fouling=cal.fouling_est,
                t_amb_c=t_amb_c,
                load_frac=load_frac,
                r_cond_delta_c_kw=cal.r_cond_delta_c_kw,
                dt_s=15.0,
                recovery_mode="no_recovery",
                margin_req_c=pump_trip_margin_c,
            )
            if tr.boiling_limit_flag or tr.thermal_runaway_flag or (tr.min_margin_c - ucb_buf) < pump_trip_margin_c:
                flagged_rejected += 1
                continue

            # Objective: electricity cost (IT + cooling) + actuation wear penalty (CO-20)
            elec_cost = (ss.q_total_kw + ss.p_cooling_total_kw) * tou_usd_kwh
            dt_prev = 0.0 if prev_t_sup_c is None else (ts - prev_t_sup_c)
            df_prev = 0.0 if prev_flow_frac is None else (fl - prev_flow_frac)
            act_pen = actuation_penalty_usd_per_c2 * (dt_prev * dt_prev) + 1.2 * (df_prev * df_prev)
            obj = elec_cost + act_pen
            if obj < best_obj:
                best_obj = obj
                best_choice = (ts, fl, ss.p_cooling_total_kw, ss.pue, act_pen)

    if best_choice is None:
        cert = cbf_safety_filter(
            spec, cal, t_lo, 1.20, t_amb_c, rh_pct, p_it_kw,
            prev_t_sup_c=prev_t_sup_c, max_slew_c=max_slew_c,
            dew_margin_c=dew_margin_c, pump_trip_margin_c=pump_trip_margin_c,
            authority_mode=authority_mode, refusal=refusal,
        )
        return OptimizationStepResult(cert, None, None, None, 0.0, t_dew, evaluated, flagged_rejected)

    ts_best, fl_best, p_cool, pue, act_pen = best_choice
    cert = cbf_safety_filter(
        spec=spec,
        cal=cal,
        candidate_t_sup_c=ts_best,
        candidate_flow_frac=fl_best,
        t_amb_c=t_amb_c,
        rh_pct=rh_pct,
        p_it_kw=p_it_kw,
        prev_t_sup_c=prev_t_sup_c,
        max_slew_c=max_slew_c,
        dew_margin_c=dew_margin_c,
        pump_trip_margin_c=pump_trip_margin_c,
        authority_mode=authority_mode,
        refusal=refusal,
    )
    if cert.status != "SAFE_ADVISORY_ONLY":
        return OptimizationStepResult(cert, None, None, None, 0.0, t_dew, evaluated, flagged_rejected)

    return OptimizationStepResult(
        certificate=cert,
        expected_cooling_kw=round(p_cool, 3),
        expected_pue=round(pue, 4),
        expected_cost_usd_hr=round(best_obj - act_pen, 3),
        actuation_penalty_usd_hr=round(act_pen, 4),
        dew_point_c=round(t_dew, 3),
        candidates_evaluated=evaluated,
        flagged_states_rejected=flagged_rejected,
    )


def compute_scheduler_headroom(
    spec: RackModelSpec,
    cal: CalibratedState,
    t_sup_c: float,
    flow_lpm: float,
    t_amb_c: float,
    current_p_it_kw: float,
    now_ts: float,
    pump_trip_margin_c: float = 3.0,
) -> SchedulerHeadroom:
    """Compute Pillar C thermal headroom exposed to Slurm / Kubernetes job schedulers.

    Binary-searches maximum additional IT load `delta_kw` keeping UCB95 temperatures and
    no-recovery pump-trip margins strictly inside the formal safe envelope. Never allows
    placement into a rack with negative thermal headroom.
    """
    flow_frac = flow_lpm / max(spec.nom_flow_lpm, 1.0)
    pred_now = predict_calibrated(spec, cal, t_sup_c, flow_lpm, t_amb_c, current_p_it_kw)
    load_now = max(0.05, current_p_it_kw / max(spec.p_dyn_nom_kw + spec.p_leak_base_kw + spec.p_ref_base_kw, 1.0))
    tr_now = simulate_pump_trip_transient(
        spec, t_sup_c, flow_frac, cal.fouling_est, t_amb_c, load_now, cal.r_cond_delta_c_kw,
        dt_s=15.0, recovery_mode="no_recovery", margin_req_c=pump_trip_margin_c,
    )

    if not pred_now.converged:
        return SchedulerHeadroom(
            rack_id=spec.rack_id,
            updated_at_ts=now_ts,
            thermal_headroom_kw=-current_p_it_kw,
            t_j_margin_ucb95_c=-99.0,
            t_hbm_margin_ucb95_c=-99.0,
            pump_trip_time_to_limit_s=0.0,
            placement_allowed=False,
            recommended_power_cap_kw=round(max(20.0, current_p_it_kw * 0.70), 2),
            slurm_gres_annotation=f"coolops_headroom_kw=0,placement=DENY",
            k8s_node_annotations={
                "coolops.periastra.io/headroom-kw": "-1.0",
                "coolops.periastra.io/placement-allowed": "false",
            },
        )

    tj_m = spec.t_j_limit_c - pred_now.t_j_ucb95_c
    th_m = spec.t_hbm_limit_c - pred_now.t_hbm_ucb95_c
    ucb_buf = max(cal.q95_t_j_c, cal.q95_t_hbm_c)

    def _is_power_safe(p_kw: float) -> bool:
        pr = predict_calibrated(spec, cal, t_sup_c, flow_lpm, t_amb_c, p_kw)
        if not pr.converged or pr.boiling_limit_flag or pr.thermal_runaway_flag or pr.chiller_capacity_derated:
            return False
        if pr.t_j_ucb95_c > spec.t_j_limit_c or pr.t_hbm_ucb95_c > spec.t_hbm_limit_c:
            return False
        lf = max(0.05, p_kw / max(spec.p_dyn_nom_kw + spec.p_leak_base_kw + spec.p_ref_base_kw, 1.0))
        tr = simulate_pump_trip_transient(
            spec, t_sup_c, flow_frac, cal.fouling_est, t_amb_c, lf, cal.r_cond_delta_c_kw,
            dt_s=15.0, recovery_mode="no_recovery", margin_req_c=pump_trip_margin_c,
        )
        return (not tr.boiling_limit_flag) and (not tr.thermal_runaway_flag) and ((tr.min_margin_c - 0.5 * ucb_buf) >= pump_trip_margin_c)

    # Binary search maximum safe rack power in [20 kW, 240 kW] (~0.21 kW resolution in 10 steps)
    lo_p, hi_p = 20.0, 240.0
    if not _is_power_safe(lo_p):
        max_safe_kw = 0.0
    else:
        for _ in range(10):
            mid = 0.5 * (lo_p + hi_p)
            if _is_power_safe(mid):
                lo_p = mid
            else:
                hi_p = mid
        max_safe_kw = lo_p

    headroom_kw = max_safe_kw - current_p_it_kw
    allowed = headroom_kw >= 0.5 and tj_m >= 0.0 and th_m >= 0.0
    return SchedulerHeadroom(
        rack_id=spec.rack_id,
        updated_at_ts=now_ts,
        thermal_headroom_kw=round(headroom_kw, 2),
        t_j_margin_ucb95_c=round(tj_m, 2),
        t_hbm_margin_ucb95_c=round(th_m, 2),
        pump_trip_time_to_limit_s=tr_now.time_to_limit_s,
        placement_allowed=allowed,
        recommended_power_cap_kw=round(max_safe_kw, 2),
        slurm_gres_annotation=f"coolops_headroom_kw={max(0.0, headroom_kw):.1f},placement={'ALLOW' if allowed else 'DENY'}",
        k8s_node_annotations={
            "coolops.periastra.io/headroom-kw": f"{headroom_kw:.2f}",
            "coolops.periastra.io/placement-allowed": "true" if allowed else "false",
            "coolops.periastra.io/power-cap-kw": f"{max_safe_kw:.2f}",
            "coolops.periastra.io/tj-margin-ucb95-c": f"{tj_m:.2f}",
        },
    )


def serialize_headroom(h: SchedulerHeadroom) -> dict[str, Any]:
    return {
        "rack_id": h.rack_id,
        "updated_at_ts": h.updated_at_ts,
        "thermal_headroom_kw": h.thermal_headroom_kw,
        "t_j_margin_ucb95_c": h.t_j_margin_ucb95_c,
        "t_hbm_margin_ucb95_c": h.t_hbm_margin_ucb95_c,
        "pump_trip_time_to_limit_s": h.pump_trip_time_to_limit_s,
        "placement_allowed": h.placement_allowed,
        "recommended_power_cap_kw": h.recommended_power_cap_kw,
        "slurm_gres_annotation": h.slurm_gres_annotation,
        "k8s_node_annotations": dict(h.k8s_node_annotations),
    }
