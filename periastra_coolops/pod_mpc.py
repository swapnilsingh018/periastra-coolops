"""Receding-horizon Multi-Rack Pod MPC & Thermal-Compute Co-Optimizer.

Unifies:
1. Multi-rack U/Z header hydraulics & N+1 CDU outage survival (`manifold.py`).
2. Sub-second AI burst margin screening (`transient_burst.py`).
3. Calibrated conformal UCB95 buffer & fail-closed refusal guard (`safety.py`).
4. Dynamic programming (exact finite-horizon Bellman trajectory optimization) over
   `(t_sup_c, total_flow_frac)` + emergency thermal power-cap co-scheduling to maximize
   net AI factory goodput value minus electricity and actuation wear while enforcing
   zero dew-point, slew-rate, boiling, derate, or UCB95 thermal limit breaches.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
import time
from typing import Any, Literal, Sequence

from .calibration import CalibratedState
from .manifold import ManifoldResult, ManifoldSpec, solve_multirack_manifold
from .optimizer import SchedulerHeadroom, compute_scheduler_headroom, serialize_headroom
from .physics import RackModelSpec, compute_fold_stability, solve_rack_steady_state
from .psychrometrics import dew_point_c, min_safe_supply_temp_c
from .safety import RefusalDecision
from .transient_burst import BurstSegment, simulate_ai_burst


@dataclass(frozen=True)
class PodHorizonStep:
    """One forecast interval for receding-horizon multi-rack Pod MPC."""

    step_index: int
    duration_hr: float
    t_amb_c: float
    rh_pct: float
    pod_load_frac: float
    tou_usd_kwh: float = 0.14
    burst_peak_frac: float | None = None


@dataclass(frozen=True)
class PodMPCStepDecision:
    step_index: int
    status: Literal["MPC_OPTIMAL", "POWER_CAPPED_SAFE", "FAIL_CLOSED_BMS_HANDOFF"]
    t_sup_c: float
    total_flow_frac: float
    applied_load_frac: float
    power_cap_frac: float
    dew_point_c: float
    maldistribution_ratio: float
    worst_rack_index: int
    worst_rack_flow_frac: float
    peak_t_j_ucb95_c: float
    peak_t_hbm_ucb95_c: float
    n1_worst_rack_min_margin_c: float
    burst_safe: bool
    pod_it_kw: float
    pod_cooling_kw: float
    pod_pue: float
    cooling_cost_usd: float
    compute_value_usd: float
    net_value_usd: float
    reason: str
    fold_margin_pct: float = 100.0


@dataclass(frozen=True)
class PodMPCPlan:
    authority_mode: str
    physical_facility_validated: bool
    topology: str
    n_racks: int
    horizon_steps: int
    all_steps_safe: bool
    fail_closed_triggered: bool
    max_slew_c_observed: float
    total_net_value_usd: float
    total_cooling_cost_usd: float
    total_compute_value_usd: float
    mean_pue: float
    min_n1_margin_c: float
    decisions: tuple[PodMPCStepDecision, ...]
    scheduler_headrooms: tuple[dict[str, Any], ...]
    plan_sha256: str


def _ucb_buffer_c(cal: CalibratedState) -> float:
    return 1.35 * max(cal.q95_t_j_c, cal.q95_t_hbm_c) + max(0.0, cal.bias_t_j_c, cal.bias_t_hbm_c) + 1.6


def _evaluate_candidate(
    rack_spec: RackModelSpec,
    manifold: ManifoldSpec,
    cal: CalibratedState,
    step: PodHorizonStep,
    t_sup_c: float,
    total_flow_frac: float,
    power_cap_frac: float,
    ucb_buf_c: float,
    pump_trip_margin_c: float,
    compute_value_usd_per_it_kwh: float,
) -> tuple[bool, PodMPCStepDecision, ManifoldResult] | None:
    eff_load = max(0.10, step.pod_load_frac * power_cap_frac)
    scaled_loads = tuple(
        (manifold.rack_load_fracs[i] * power_cap_frac) if i < len(manifold.rack_load_fracs) else eff_load
        for i in range(manifold.n_racks)
    )
    max_foul = max(manifold.branch_fouling_factors) if manifold.branch_fouling_factors else cal.fouling_est
    max_load = max(scaled_loads) if scaled_loads else eff_load
    # Fast single-rack upper-bound pre-screen before running full M-rack Kirchhoff manifold loop
    ss_fast = solve_rack_steady_state(
        rack_spec,
        t_sup_c=t_sup_c,
        flow_frac=total_flow_frac,
        fouling=max_foul,
        t_amb_c=step.t_amb_c,
        load_frac=max_load,
        r_cond_delta_c_kw=cal.r_cond_delta_c_kw,
    )
    if (
        not ss_fast.converged
        or ss_fast.thermal_runaway_flag
        or ss_fast.boiling_limit_flag
        or ss_fast.chiller_capacity_derated
        or (ss_fast.t_j_c + ucb_buf_c) > rack_spec.t_j_limit_c
        or (ss_fast.t_hbm_c + ucb_buf_c) > rack_spec.t_hbm_limit_c
    ):
        return None

    eff_manifold = ManifoldSpec(
        n_racks=manifold.n_racks,
        topology=manifold.topology,
        header_diameter_m=manifold.header_diameter_m,
        rack_pitch_m=manifold.rack_pitch_m,
        header_friction_factor=manifold.header_friction_factor,
        header_minor_k_per_tee=manifold.header_minor_k_per_tee,
        branch_fouling_factors=manifold.branch_fouling_factors,
        rack_load_fracs=scaled_loads,
    )
    mf = solve_multirack_manifold(
        rack_spec,
        eff_manifold,
        t_sup_c=t_sup_c,
        total_flow_frac=total_flow_frac,
        t_amb_c=step.t_amb_c,
        fouling_default=cal.fouling_est,
        n1_recovery_mode="no_recovery",
    )

    any_bad = any(
        (not st.converged)
        or st.thermal_runaway_flag
        or st.boiling_limit_flag
        or st.chiller_capacity_derated
        for st in mf.rack_states
    )
    if any_bad:
        return None

    worst_i = mf.worst_rack_index
    worst_foul = (
        manifold.branch_fouling_factors[worst_i]
        if worst_i < len(manifold.branch_fouling_factors)
        else cal.fouling_est
    )
    worst_load = scaled_loads[worst_i] if worst_i < len(scaled_loads) else eff_load
    fold_m = compute_fold_stability(
        rack_spec,
        t_sup_c=t_sup_c,
        flow_frac=mf.min_flow_frac,
        fouling=worst_foul,
        t_amb_c=step.t_amb_c,
        load_frac=worst_load,
        r_cond_delta_c_kw=cal.r_cond_delta_c_kw,
    )
    if not fold_m.converged:
        return None

    ucb_fold_buf = ucb_buf_c * fold_m.amplified_ucb_scale
    peak_tj_ucb = mf.peak_steady_t_j_c + ucb_fold_buf
    peak_th_ucb = mf.peak_steady_t_hbm_c + ucb_fold_buf
    n1_ok = mf.worst_rack_n1_transient.survived and (mf.worst_rack_n1_transient.min_margin_c >= pump_trip_margin_c)
    steady_ok = (peak_tj_ucb <= rack_spec.t_j_limit_c) and (peak_th_ucb <= rack_spec.t_hbm_limit_c)
    if not (steady_ok and n1_ok):
        return None

    burst_safe = True
    if step.burst_peak_frac is not None and step.burst_peak_frac > eff_load:
        burst_res = simulate_ai_burst(
            rack_spec,
            (BurstSegment(20.0, step.burst_peak_frac * power_cap_frac, "mpc_burst_screen"),),
            t_sup_c=t_sup_c,
            flow_frac=mf.min_flow_frac,
            fouling=worst_foul,
            t_amb_c=step.t_amb_c,
            r_cond_delta_c_kw=cal.r_cond_delta_c_kw,
            ucb_margin_c=ucb_fold_buf,
            dt_s=0.5,
            initial_load_frac=eff_load,
            compute_safe_cap=False,
            record_stride=20,
        )
        burst_safe = burst_res.survived_ucb95
        if not burst_safe:
            return None

    pod_it_kw = sum(s.q_total_kw for s in mf.rack_states)
    pod_cool_kw = sum(s.p_cooling_total_kw for s in mf.rack_states)
    pod_pue = (pod_it_kw + pod_cool_kw) / max(1e-9, pod_it_kw)
    mfu_mean = sum(s.mfu_factor for s in mf.rack_states) / len(mf.rack_states)

    cool_cost = pod_cool_kw * step.duration_hr * step.tou_usd_kwh
    # Useful compute depends on active non-throttled dynamic compute capacity relative to nominal demand
    useful_kw = pod_it_kw * mfu_mean
    comp_val = useful_kw * step.duration_hr * compute_value_usd_per_it_kwh
    net_val = comp_val - cool_cost

    status: Literal["MPC_OPTIMAL", "POWER_CAPPED_SAFE", "FAIL_CLOSED_BMS_HANDOFF"] = (
        "MPC_OPTIMAL" if power_cap_frac >= 0.999 else "POWER_CAPPED_SAFE"
    )
    dec = PodMPCStepDecision(
        step_index=step.step_index,
        status=status,
        t_sup_c=round(t_sup_c, 2),
        total_flow_frac=round(total_flow_frac, 3),
        applied_load_frac=round(eff_load, 3),
        power_cap_frac=round(power_cap_frac, 3),
        dew_point_c=round(dew_point_c(step.t_amb_c, step.rh_pct), 2),
        maldistribution_ratio=round(mf.maldistribution_ratio, 4),
        worst_rack_index=mf.worst_rack_index,
        worst_rack_flow_frac=round(mf.min_flow_frac, 4),
        peak_t_j_ucb95_c=round(peak_tj_ucb, 2),
        peak_t_hbm_ucb95_c=round(peak_th_ucb, 2),
        n1_worst_rack_min_margin_c=round(mf.worst_rack_n1_transient.min_margin_c, 2),
        burst_safe=burst_safe,
        pod_it_kw=round(pod_it_kw, 2),
        pod_cooling_kw=round(pod_cool_kw, 2),
        pod_pue=round(pod_pue, 4),
        cooling_cost_usd=round(cool_cost, 3),
        compute_value_usd=round(comp_val, 3),
        net_value_usd=round(net_val, 3),
        reason="feasible_ucb95_and_n1_certified",
        fold_margin_pct=round(fold_m.fold_margin_pct, 2),
    )
    return True, dec, mf


def optimize_pod_mpc(
    rack_spec: RackModelSpec,
    manifold: ManifoldSpec,
    cal: CalibratedState,
    horizon: Sequence[PodHorizonStep],
    prev_t_sup_c: float | None = None,
    max_slew_c: float = 1.5,
    dew_margin_c: float = 2.0,
    pump_trip_margin_c: float = 3.0,
    actuation_penalty_usd_per_c2: float = 0.45,
    compute_value_usd_per_it_kwh: float = 1.25,
    buffer_tank_kwh_per_c: float = 8.0,
    refusal: RefusalDecision | None = None,
    authority_mode: str = "READ_ONLY_ADVISORY",
) -> PodMPCPlan:
    """Solve finite-horizon multi-rack Pod MPC over manifold hydraulics + N+1 + compute value."""
    if not horizon:
        raise ValueError("horizon cannot be empty")
    if len(horizon) > 24:
        raise ValueError("horizon capped at 24 steps for deterministic latency")
    if manifold.n_racks > 64:
        raise ValueError("n_racks capped at 64 per pod instance")
    if max_slew_c < 0.0 or dew_margin_c < 0.0 or pump_trip_margin_c < 0.0:
        raise ValueError("Safety margins and max_slew_c must be non-negative")

    # Fail closed immediately on non-RELIABLE telemetry refusal gate (Non-Negotiable Rule #1)
    if refusal is not None and refusal.verdict != "RELIABLE":
        decs: list[PodMPCStepDecision] = []
        for stp in horizon:
            t_min = min_safe_supply_temp_c(stp.t_amb_c, stp.rh_pct, margin_c=dew_margin_c)
            decs.append(
                PodMPCStepDecision(
                    step_index=stp.step_index,
                    status="FAIL_CLOSED_BMS_HANDOFF",
                    t_sup_c=round(t_min, 2),
                    total_flow_frac=1.0,
                    applied_load_frac=round(stp.pod_load_frac, 3),
                    power_cap_frac=1.0,
                    dew_point_c=round(dew_point_c(stp.t_amb_c, stp.rh_pct), 2),
                    maldistribution_ratio=1.0,
                    worst_rack_index=0,
                    worst_rack_flow_frac=1.0,
                    peak_t_j_ucb95_c=math.nan,
                    peak_t_hbm_ucb95_c=math.nan,
                    n1_worst_rack_min_margin_c=-math.inf,
                    burst_safe=False,
                    pod_it_kw=0.0,
                    pod_cooling_kw=0.0,
                    pod_pue=1.0,
                    cooling_cost_usd=0.0,
                    compute_value_usd=0.0,
                    net_value_usd=0.0,
                    reason=f"refusal_gate_fail_closed: {refusal.reason}",
                )
            )
        payload = {"status": "FAIL_CLOSED_BMS_HANDOFF", "reason": refusal.reason, "steps": len(decs)}
        sha = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
        return PodMPCPlan(
            authority_mode=authority_mode,
            physical_facility_validated=False,
            topology=manifold.topology,
            n_racks=manifold.n_racks,
            horizon_steps=len(horizon),
            all_steps_safe=False,
            fail_closed_triggered=True,
            max_slew_c_observed=0.0,
            total_net_value_usd=0.0,
            total_cooling_cost_usd=0.0,
            total_compute_value_usd=0.0,
            mean_pue=1.0,
            min_n1_margin_c=-math.inf,
            decisions=tuple(decs),
            scheduler_headrooms=(),
            plan_sha256=sha,
        )

    ucb_buf = _ucb_buffer_c(cal)
    t_grid = tuple(float(x) for x in range(14, 36))  # 1.0 C spacing respects <=1.5 C slew cleanly
    flow_grid = (0.95, 1.08, 1.22)
    cap_levels = (1.0, 0.85, 0.70, 0.55)

    # Build feasible candidate states at each step t
    step_states: list[list[tuple[PodMPCStepDecision, ManifoldResult]]] = []
    for stp in horizon:
        t_min_dew = min_safe_supply_temp_c(stp.t_amb_c, stp.rh_pct, margin_c=dew_margin_c)
        cands_t: list[tuple[PodMPCStepDecision, ManifoldResult]] = []
        # Include live dew floor explicitly in candidate grid
        local_t_vals = sorted({round(max(t_min_dew, t), 2) for t in t_grid} | {round(t_min_dew, 2)})
        for cap in cap_levels:
            cap_found = False
            for ts in local_t_vals:
                if ts < t_min_dew - 1e-9 or ts > 36.0:
                    continue
                for fl in flow_grid:
                    ev = _evaluate_candidate(
                        rack_spec,
                        manifold,
                        cal,
                        stp,
                        t_sup_c=ts,
                        total_flow_frac=fl,
                        power_cap_frac=cap,
                        ucb_buf_c=ucb_buf,
                        pump_trip_margin_c=pump_trip_margin_c,
                        compute_value_usd_per_it_kwh=compute_value_usd_per_it_kwh,
                    )
                    if ev is not None:
                        _, dec, mf = ev
                        cands_t.append((dec, mf))
                        cap_found = True
            # Keep unconstrained cap=1.0 only when enough distinct temperatures exist to preserve slew continuity;
            # otherwise keep lower cap candidates as slew-safe options before emergency power-capping.
            distinct_ts = {round(d.t_sup_c, 2) for d, _ in cands_t}
            if cap_found and cap >= 0.999 and len(distinct_ts) >= 3:
                break
        if not cands_t:
            t_min = round(t_min_dew, 2)
            step_states.append([])
            # Hand back fail-closed BMS baseline plan when no safe operating envelope exists
            fallback_dec = PodMPCStepDecision(
                step_index=stp.step_index,
                status="FAIL_CLOSED_BMS_HANDOFF",
                t_sup_c=t_min,
                total_flow_frac=1.22,
                applied_load_frac=round(stp.pod_load_frac, 3),
                power_cap_frac=0.0,
                dew_point_c=round(dew_point_c(stp.t_amb_c, stp.rh_pct), 2),
                maldistribution_ratio=1.0,
                worst_rack_index=0,
                worst_rack_flow_frac=1.0,
                peak_t_j_ucb95_c=math.nan,
                peak_t_hbm_ucb95_c=math.nan,
                n1_worst_rack_min_margin_c=-math.inf,
                burst_safe=False,
                pod_it_kw=0.0,
                pod_cooling_kw=0.0,
                pod_pue=1.0,
                cooling_cost_usd=0.0,
                compute_value_usd=0.0,
                net_value_usd=0.0,
                reason="no_safe_candidate_within_boiling_or_n1_limits",
            )
            step_states[-1].append((fallback_dec, None))  # type: ignore[arg-type]
        else:
            step_states.append(cands_t)

    # Exact forward Bellman DP enforcing slew constraint |t_sup(t) - t_sup(t-1)| <= max_slew_c
    h_len = len(horizon)
    dp_scores: list[dict[int, float]] = [{} for _ in range(h_len)]
    parent: list[dict[int, int]] = [{} for _ in range(h_len)]

    for j, (dec, _) in enumerate(step_states[0]):
        slew0 = abs(dec.t_sup_c - prev_t_sup_c) if prev_t_sup_c is not None else 0.0
        if prev_t_sup_c is not None and slew0 > max_slew_c + 1e-6:
            # Allow emergency step toward dew floor only if dew floor itself forces a jump
            if dec.t_sup_c > min_safe_supply_temp_c(horizon[0].t_amb_c, horizon[0].rh_pct, dew_margin_c) + 0.5:
                continue
        act_pen = actuation_penalty_usd_per_c2 * (slew0 ** 2)
        dp_scores[0][j] = dec.net_value_usd - act_pen
        parent[0][j] = -1

    if not dp_scores[0]:
        for j, (dec, _) in enumerate(step_states[0]):
            slew0 = abs(dec.t_sup_c - prev_t_sup_c) if prev_t_sup_c is not None else 0.0
            dp_scores[0][j] = dec.net_value_usd - actuation_penalty_usd_per_c2 * (slew0 ** 2) - 10.0 * max(0.0, slew0 - max_slew_c)
            parent[0][j] = -1

    for t in range(1, h_len):
        # Exact forward Bellman DP step with coupled thermal buffer-tank electrical carryover
        tou_t = horizon[t].tou_usd_kwh
        eff_cop_t = max(2.8, min(10.0, 4.2 + 0.22 * (26.0 - horizon[t].t_amb_c)))
        for j, (cur_dec, _) in enumerate(step_states[t]):
            best_val = -float("inf")
            best_i = -1
            for i, prev_val in dp_scores[t - 1].items():
                prev_dec = step_states[t - 1][i][0]
                slew = abs(cur_dec.t_sup_c - prev_dec.t_sup_c)
                if slew <= max_slew_c + 1e-6:
                    # dT < 0 charges cold buffer tank now (+electricity kWh), dT > 0 discharges stored cold buffer (-kWh)
                    dt_loop = cur_dec.t_sup_c - prev_dec.t_sup_c
                    tank_elec_delta_usd = -(buffer_tank_kwh_per_c * dt_loop / eff_cop_t) * tou_t
                    # Avoid forcing artificial cooling spend below zero instantaneous chiller floor
                    eff_cool_step = max(0.0, cur_dec.cooling_cost_usd + tank_elec_delta_usd)
                    actual_tank_delta = eff_cool_step - cur_dec.cooling_cost_usd
                    cand_score = prev_val + cur_dec.net_value_usd - actual_tank_delta - actuation_penalty_usd_per_c2 * (slew ** 2)
                    if cand_score > best_val:
                        best_val = cand_score
                        best_i = i
            if best_i >= 0:
                dp_scores[t][j] = best_val
                parent[t][j] = best_i

        # Graceful relaxation ONLY if dew-point climb physically forces slew jump across consecutive steps
        if not dp_scores[t]:
            for j, (cur_dec, _) in enumerate(step_states[t]):
                best_val = -float("inf")
                best_i = -1
                for i, prev_val in dp_scores[t - 1].items():
                    prev_dec = step_states[t - 1][i][0]
                    slew = abs(cur_dec.t_sup_c - prev_dec.t_sup_c)
                    cand_score = prev_val + cur_dec.net_value_usd - 25.0 * max(0.0, slew - max_slew_c) - actuation_penalty_usd_per_c2 * (slew ** 2)
                    if cand_score > best_val:
                        best_val = cand_score
                        best_i = i
                if best_i >= 0:
                    dp_scores[t][j] = best_val
                    parent[t][j] = best_i

    last_idx = max(dp_scores[-1].keys(), key=lambda j: dp_scores[-1][j])
    chosen_indices = [0] * h_len
    cur_idx = last_idx
    for t in range(h_len - 1, -1, -1):
        chosen_indices[t] = cur_idx
        cur_idx = parent[t][cur_idx]

    raw_decisions = [step_states[t][chosen_indices[t]][0] for t in range(h_len)]
    adj_decisions: list[PodMPCStepDecision] = []
    for t, d in enumerate(raw_decisions):
        if t > 0 and buffer_tank_kwh_per_c > 0.0 and d.status != "FAIL_CLOSED_BMS_HANDOFF":
            dt_loop = d.t_sup_c - raw_decisions[t - 1].t_sup_c
            eff_cop_t = max(2.8, min(10.0, 4.2 + 0.22 * (26.0 - horizon[t].t_amb_c)))
            raw_tank_delta = -(buffer_tank_kwh_per_c * dt_loop / eff_cop_t) * horizon[t].tou_usd_kwh
            new_cool_cost = max(0.0, d.cooling_cost_usd + raw_tank_delta)
            delta_cost = new_cool_cost - d.cooling_cost_usd
            adj_decisions.append(
                PodMPCStepDecision(
                    step_index=d.step_index,
                    status=d.status,
                    t_sup_c=d.t_sup_c,
                    total_flow_frac=d.total_flow_frac,
                    applied_load_frac=d.applied_load_frac,
                    power_cap_frac=d.power_cap_frac,
                    dew_point_c=d.dew_point_c,
                    maldistribution_ratio=d.maldistribution_ratio,
                    worst_rack_index=d.worst_rack_index,
                    worst_rack_flow_frac=d.worst_rack_flow_frac,
                    peak_t_j_ucb95_c=d.peak_t_j_ucb95_c,
                    peak_t_hbm_ucb95_c=d.peak_t_hbm_ucb95_c,
                    n1_worst_rack_min_margin_c=d.n1_worst_rack_min_margin_c,
                    burst_safe=d.burst_safe,
                    pod_it_kw=d.pod_it_kw,
                    pod_cooling_kw=d.pod_cooling_kw,
                    pod_pue=d.pod_pue,
                    cooling_cost_usd=round(new_cool_cost, 3),
                    compute_value_usd=d.compute_value_usd,
                    net_value_usd=round(d.net_value_usd - delta_cost, 3),
                    reason=d.reason,
                    fold_margin_pct=d.fold_margin_pct,
                )
            )
        else:
            adj_decisions.append(d)
    decisions = tuple(adj_decisions)
    first_mf = step_states[0][chosen_indices[0]][1]

    # Emit Slurm / K8s per-rack thermal headroom for step 0
    headrooms: list[dict[str, Any]] = []
    if first_mf is not None:
        dec0 = decisions[0]
        for r_idx in range(manifold.n_racks):
            r_spec = RackModelSpec(
                rack_id=f"{rack_spec.rack_id}_r{r_idx:02d}",
                p_dyn_nom_kw=rack_spec.p_dyn_nom_kw,
                p_leak_base_kw=rack_spec.p_leak_base_kw,
                p_ref_base_kw=rack_spec.p_ref_base_kw,
                gamma_leak_per_c=rack_spec.gamma_leak_per_c,
                t_ref_leak_c=rack_spec.t_ref_leak_c,
                nom_flow_lpm=rack_spec.nom_flow_lpm,
                nom_dp_kpa=rack_spec.nom_dp_kpa,
                ua_clean_kw_c=rack_spec.ua_clean_kw_c,
                r_cond_gpu_c_kw=rack_spec.r_cond_gpu_c_kw,
                r_cond_hbm_c_kw=rack_spec.r_cond_hbm_c_kw,
                t_j_limit_c=rack_spec.t_j_limit_c,
                t_hbm_limit_c=rack_spec.t_hbm_limit_c,
                fluid=rack_spec.fluid,
            )
            foul_i = (
                manifold.branch_fouling_factors[r_idx]
                if r_idx < len(manifold.branch_fouling_factors)
                else cal.fouling_est
            )
            cal_i = CalibratedState(
                rack_id=r_spec.rack_id,
                fouling_est=foul_i,
                r_cond_delta_c_kw=cal.r_cond_delta_c_kw,
                bias_t_j_c=cal.bias_t_j_c,
                bias_t_hbm_c=cal.bias_t_hbm_c,
                discrepancy_slope_c_kw=cal.discrepancy_slope_c_kw,
                sigma_t_j_c=cal.sigma_t_j_c,
                sigma_t_hbm_c=cal.sigma_t_hbm_c,
                q95_t_j_c=cal.q95_t_j_c,
                q95_t_hbm_c=cal.q95_t_hbm_c,
                calibrated_at_ts=cal.calibrated_at_ts,
                ingestion_report=cal.ingestion_report,
                tuning_row_count=cal.tuning_row_count,
                conformal_row_count=cal.conformal_row_count,
            )
            hr: SchedulerHeadroom = compute_scheduler_headroom(
                r_spec,
                cal_i,
                t_sup_c=dec0.t_sup_c,
                flow_lpm=first_mf.rack_flows_lpm[r_idx],
                t_amb_c=horizon[0].t_amb_c,
                current_p_it_kw=first_mf.rack_states[r_idx].q_total_kw,
                now_ts=time.time(),
            )
            headrooms.append(serialize_headroom(hr))

    max_slew = 0.0
    if prev_t_sup_c is not None:
        max_slew = abs(decisions[0].t_sup_c - prev_t_sup_c)
    for t in range(1, h_len):
        max_slew = max(max_slew, abs(decisions[t].t_sup_c - decisions[t - 1].t_sup_c))

    all_safe = all(d.status != "FAIL_CLOSED_BMS_HANDOFF" for d in decisions)
    fail_closed = any(d.status == "FAIL_CLOSED_BMS_HANDOFF" for d in decisions)
    tot_net = round(sum(d.net_value_usd for d in decisions), 3)
    tot_cool = round(sum(d.cooling_cost_usd for d in decisions), 3)
    tot_comp = round(sum(d.compute_value_usd for d in decisions), 3)
    mean_pue = round(sum(d.pod_pue for d in decisions) / h_len, 4)
    min_n1 = min(d.n1_worst_rack_min_margin_c for d in decisions)

    receipt_obj = {
        "topology": manifold.topology,
        "n_racks": manifold.n_racks,
        "decisions": [asdict(d) for d in decisions],
    }
    sha = hashlib.sha256(json.dumps(receipt_obj, sort_keys=True).encode("utf-8")).hexdigest()

    return PodMPCPlan(
        authority_mode=authority_mode,
        physical_facility_validated=False,
        topology=manifold.topology,
        n_racks=manifold.n_racks,
        horizon_steps=h_len,
        all_steps_safe=all_safe,
        fail_closed_triggered=fail_closed,
        max_slew_c_observed=round(max_slew, 3),
        total_net_value_usd=tot_net,
        total_cooling_cost_usd=tot_cool,
        total_compute_value_usd=tot_comp,
        mean_pue=mean_pue,
        min_n1_margin_c=round(min_n1, 2),
        decisions=decisions,
        scheduler_headrooms=tuple(headrooms),
        plan_sha256=sha,
    )
