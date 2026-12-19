"""Sub-second AI workload burst & subcooled-boiling transient thermal twin.

Models millisecond-to-minute GPU/HBM4 training bursts (e.g. AllReduce barriers,
checkpoint waves, sustained boost) using RK2 integration on the coupled 3-node
silicon-HBM-coolant system with exact trapezoidal First-Law energy conservation,
UCB95 throttle timing, local boiling detection, and bisection power-cap sizing.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from .physics import RackModelSpec, _lateral_conductance_kw_c, coolant_properties, solve_rack_steady_state


@dataclass(frozen=True)
class BurstSegment:
    """One piecewise-constant compute workload segment in a training wave."""

    duration_s: float
    load_frac: float
    label: str = "workload"


@dataclass(frozen=True)
class BurstTransientResult:
    total_duration_s: float
    dt_s: float
    n_steps: int
    peak_t_j_c: float
    peak_t_hbm_c: float
    peak_t_j_ucb95_c: float
    peak_t_hbm_ucb95_c: float
    peak_t_wall_hot_c: float
    min_margin_ucb95_c: float
    time_to_throttle_s: float | None
    time_to_boiling_s: float | None
    boiling_limit_flag: bool
    thermal_runaway_flag: bool
    survived_ucb95: bool
    energy_generated_kj: float
    energy_removed_kj: float
    energy_stored_delta_kj: float
    first_law_rel_err: float
    recommended_power_cap_kw: float | None
    trace: tuple[tuple[float, float, float, float, float], ...]  # (t_s, load_frac, t_j_c, t_hbm_c, t_c)


def preset_burst_profile(name: str = "allreduce_spike") -> tuple[BurstSegment, ...]:
    """Return canonical AI factory workload waveforms grounded in training cluster bursts."""
    key = name.strip().lower()
    if key == "allreduce_spike":
        return (
            BurstSegment(10.0, 0.35, "compute_prep"),
            BurstSegment(30.0, 1.18, "allreduce_peak"),
            BurstSegment(20.0, 0.65, "gradient_sync"),
            BurstSegment(30.0, 1.15, "step2_burst"),
        )
    if key == "checkpoint_wave":
        return (
            BurstSegment(25.0, 1.00, "forward_backward"),
            BurstSegment(12.0, 0.25, "nvme_checkpoint_io"),
            BurstSegment(25.0, 1.05, "resumed_training"),
        )
    if key == "sustained_overclock":
        return (BurstSegment(90.0, 1.28, "sustained_power_boost"),)
    raise ValueError(f"Unknown burst preset: {name}")


def _burst_load_at(segments: Sequence[BurstSegment], t_s: float) -> float:
    acc = 0.0
    for seg in segments:
        acc += seg.duration_s
        if t_s <= acc + 1e-12:
            return seg.load_frac
    return segments[-1].load_frac


def simulate_ai_burst(
    spec: RackModelSpec,
    segments: Sequence[BurstSegment],
    t_sup_c: float,
    flow_frac: float = 1.0,
    fouling: float = 0.0,
    t_amb_c: float = 30.0,
    r_cond_delta_c_kw: float = 0.0,
    ucb_margin_c: float = 1.2,
    dt_s: float = 0.25,
    initial_load_frac: float | None = None,
    compute_safe_cap: bool = True,
    record_stride: int = 4,
) -> BurstTransientResult:
    """Integrate coupled 3-node silicon/HBM4/coolant dynamics across an AI burst profile."""
    if not segments:
        raise ValueError("segments cannot be empty")
    if not (math.isfinite(t_sup_c) and math.isfinite(t_amb_c) and math.isfinite(fouling) and math.isfinite(ucb_margin_c) and math.isfinite(r_cond_delta_c_kw)):
        raise ValueError("Non-finite thermal/boundary parameter in simulate_ai_burst")
    if flow_frac <= 0.0 or not math.isfinite(flow_frac):
        raise ValueError("flow_frac must be finite and strictly positive")
    if ucb_margin_c < 0.0 or fouling < 0.0 or r_cond_delta_c_kw < 0.0:
        raise ValueError("ucb_margin_c, fouling, and r_cond_delta_c_kw must be non-negative")
    if dt_s <= 0.0 or dt_s > 2.0 or not math.isfinite(dt_s):
        raise ValueError("dt_s must be in (0, 2.0] seconds for sub-second transient fidelity")
    for seg in segments:
        if seg.duration_s <= 0.0 or not math.isfinite(seg.duration_s):
            raise ValueError(f"Invalid segment duration: {seg.duration_s}")
        if seg.load_frac < 0.0 or not math.isfinite(seg.load_frac):
            raise ValueError(f"Invalid segment load_frac: {seg.load_frac}")

    init_load = initial_load_frac if initial_load_frac is not None else min(1.0, segments[0].load_frac)
    ss0 = solve_rack_steady_state(
        spec,
        t_sup_c=t_sup_c,
        flow_frac=flow_frac,
        fouling=fouling,
        t_amb_c=t_amb_c,
        load_frac=init_load,
        r_cond_delta_c_kw=r_cond_delta_c_kw,
    )
    if not ss0.converged or ss0.thermal_runaway_flag:
        rec_cap_early: float | None = 0.0
        if compute_safe_cap:
            lo_e, hi_e = 0.10, max(0.20, min(1.0, max(s.load_frac for s in segments)))
            safe_found = False
            for _ in range(12):
                mid_e = 0.5 * (lo_e + hi_e)
                scaled_e = [BurstSegment(s.duration_s, min(s.load_frac, mid_e), s.label) for s in segments]
                res_e = simulate_ai_burst(
                    spec,
                    scaled_e,
                    t_sup_c=t_sup_c,
                    flow_frac=flow_frac,
                    fouling=fouling,
                    t_amb_c=t_amb_c,
                    r_cond_delta_c_kw=r_cond_delta_c_kw,
                    ucb_margin_c=ucb_margin_c,
                    dt_s=dt_s,
                    initial_load_frac=min(init_load, mid_e),
                    compute_safe_cap=False,
                    record_stride=20,
                )
                if res_e.survived_ucb95:
                    lo_e = mid_e
                    safe_found = True
                else:
                    hi_e = mid_e
            rec_cap_early = round((spec.p_dyn_nom_kw + spec.p_leak_base_kw + spec.p_ref_base_kw) * lo_e, 2) if safe_found else 0.0
        return BurstTransientResult(
            total_duration_s=sum(s.duration_s for s in segments),
            dt_s=dt_s,
            n_steps=0,
            peak_t_j_c=math.inf,
            peak_t_hbm_c=math.inf,
            peak_t_j_ucb95_c=math.inf,
            peak_t_hbm_ucb95_c=math.inf,
            peak_t_wall_hot_c=math.inf,
            min_margin_ucb95_c=-math.inf,
            time_to_throttle_s=0.0,
            time_to_boiling_s=0.0,
            boiling_limit_flag=True,
            thermal_runaway_flag=True,
            survived_ucb95=False,
            energy_generated_kj=0.0,
            energy_removed_kj=0.0,
            energy_stored_delta_kj=0.0,
            first_law_rel_err=1.0,
            recommended_power_cap_kw=rec_cap_early,
            trace=(),
        )

    props = coolant_properties(spec.fluid, t_sup_c + 6.0, spec.loop_pressure_bar_abs)
    flow_m3_s = (spec.nom_flow_lpm * flow_frac) / 60000.0
    mcp = (props.rho_kg_m3 * flow_m3_s * props.cp_j_kgk) / 1000.0
    ua_eff = spec.ua_clean_kw_c * (flow_frac ** 0.52) * max(0.12, 1.0 - 0.82 * fouling)
    r_j_to_c = spec.r_cond_gpu_c_kw + r_cond_delta_c_kw + (1.0 / ua_eff)
    r_h_to_c = spec.r_cond_hbm_c_kw + r_cond_delta_c_kw + (1.0 / ua_eff)
    r_conv = 1.0 / ua_eff

    t_j = ss0.t_j_c
    t_hbm = ss0.t_hbm_c
    t_c = 0.5 * (t_sup_c + ss0.t_out_c)
    t_j0, t_h0, t_c0 = t_j, t_hbm, t_c

    g_lat = _lateral_conductance_kw_c(spec)

    def _rates(load_f: float, tj: float, th: float, tc: float) -> tuple[float, float, float, float, float, float]:
        p_dyn = spec.p_dyn_nom_kw * load_f
        p_leak0 = spec.p_leak_base_kw * (0.35 + 0.65 * load_f)
        p_ref0 = spec.p_ref_base_kw * (0.40 + 0.60 * load_f)
        q_leak = p_leak0 * math.exp(max(-20.0, min(12.0, spec.gamma_leak_per_c * (tj - spec.t_ref_leak_c))))
        q_ref = p_ref0 * (2.0 ** max(-10.0, min(10.0, (th - 65.0) / 10.0)))
        q_tot = p_dyn + q_leak + q_ref
        q_lat = (tj - th) * g_lat

        q_j_out = (tj - tc) / r_j_to_c
        q_h_out = (th - tc) / r_h_to_c
        q_cool_adv = 2.0 * mcp * (tc - t_sup_c)
        # Consistent 3-node energy coupling + CoWoS lateral interposer cross-talk
        dtj = (q_tot - q_j_out - q_lat) / spec.c_th_silicon_kj_c
        dth = (q_tot - q_h_out + q_lat) / spec.c_th_hbm_kj_c
        dtc = (0.5 * (q_j_out + q_h_out) - q_cool_adv) / spec.c_th_coolant_kj_c
        return dtj, dth, dtc, q_tot, q_cool_adv, q_tot

    total_dur = sum(s.duration_s for s in segments)
    n_steps = max(1, int(math.ceil(total_dur / dt_s)))
    h = total_dur / n_steps

    peak_tj = t_j
    peak_th = t_hbm
    peak_tw = t_c + 0.5 * ss0.q_total_kw * r_conv
    t_throttle: float | None = None
    t_boiling: float | None = None
    boiling_hit = False
    runaway_hit = False
    q_gen_kj = 0.0
    q_rem_kj = 0.0
    trace: list[tuple[float, float, float, float, float]] = [(0.0, init_load, t_j, t_hbm, t_c)]

    stride = max(1, int(record_stride))
    for i in range(n_steps):
        t_now = i * h
        t_mid = (i + 0.5) * h
        lf_now = _burst_load_at(segments, t_now + 1e-9)
        lf_mid = _burst_load_at(segments, t_mid)

        prev_tj, prev_th = t_j, t_hbm
        k1j, k1h, k1c, _, _, _ = _rates(lf_now, t_j, t_hbm, t_c)
        mj = t_j + 0.5 * h * k1j
        mh = t_hbm + 0.5 * h * k1h
        mc = t_c + 0.5 * h * k1c
        k2j, k2h, k2c, q_in_mid, q_out_mid, q_rack_mid = _rates(lf_mid, mj, mh, mc)

        t_j += h * k2j
        t_hbm += h * k2h
        t_c += h * k2c

        q_gen_kj += h * q_in_mid
        q_rem_kj += h * q_out_mid

        peak_tj = max(peak_tj, t_j)
        peak_th = max(peak_th, t_hbm)
        t_out_inst = 2.0 * t_c - t_sup_c
        t_wall_inst = t_out_inst + q_rack_mid * r_conv
        peak_tw = max(peak_tw, t_wall_inst)

        if (t_wall_inst >= props.t_sat_c - 3.0) or (t_out_inst >= props.t_sat_c - 8.0):
            boiling_hit = True
            if t_boiling is None:
                t_boiling = t_now + h

        if t_throttle is None:
            over_j = (t_j + ucb_margin_c) - spec.t_j_limit_c
            over_h = (t_hbm + ucb_margin_c) - spec.t_hbm_limit_c
            if over_j >= 0.0 or over_h >= 0.0:
                prev_over = max((prev_tj + ucb_margin_c) - spec.t_j_limit_c, (prev_th + ucb_margin_c) - spec.t_hbm_limit_c)
                cur_over = max(over_j, over_h)
                frac = 0.0 if cur_over <= prev_over else max(0.0, min(1.0, -prev_over / (cur_over - prev_over)))
                t_throttle = t_now + frac * h

        if t_j > 125.0 or t_hbm > 125.0 or not (math.isfinite(t_j) and math.isfinite(t_hbm)):
            runaway_hit = True
            break

        if (i + 1) % stride == 0 or (i + 1) == n_steps:
            trace.append((round(t_now + h, 4), lf_now, t_j, t_hbm, t_c))

    e_delta_kj = (
        0.5 * spec.c_th_silicon_kj_c * (t_j - t_j0)
        + 0.5 * spec.c_th_hbm_kj_c * (t_hbm - t_h0)
        + spec.c_th_coolant_kj_c * (t_c - t_c0)
    )
    first_law_err = abs(q_gen_kj - (q_rem_kj + e_delta_kj)) / max(1.0, q_gen_kj)

    peak_tj_ucb = peak_tj + ucb_margin_c
    peak_th_ucb = peak_th + ucb_margin_c
    min_margin_ucb = min(spec.t_j_limit_c - peak_tj_ucb, spec.t_hbm_limit_c - peak_th_ucb)
    survived = (not boiling_hit) and (not runaway_hit) and (min_margin_ucb >= 0.0)

    rec_cap_kw: float | None = None
    if compute_safe_cap:
        peak_lf = max(s.load_frac for s in segments)
        if survived:
            rec_cap_kw = round((spec.p_dyn_nom_kw + spec.p_leak_base_kw + spec.p_ref_base_kw) * peak_lf, 2)
        else:
            lo, hi = 0.2, max(0.2, peak_lf)
            for _ in range(14):
                mid = 0.5 * (lo + hi)
                scaled = [BurstSegment(s.duration_s, min(s.load_frac, mid), s.label) for s in segments]
                res_m = simulate_ai_burst(
                    spec,
                    scaled,
                    t_sup_c=t_sup_c,
                    flow_frac=flow_frac,
                    fouling=fouling,
                    t_amb_c=t_amb_c,
                    r_cond_delta_c_kw=r_cond_delta_c_kw,
                    ucb_margin_c=ucb_margin_c,
                    dt_s=dt_s,
                    initial_load_frac=min(init_load, mid),
                    compute_safe_cap=False,
                    record_stride=max(8, n_steps),
                )
                if res_m.survived_ucb95:
                    lo = mid
                else:
                    hi = mid
            rec_cap_kw = round((spec.p_dyn_nom_kw + spec.p_leak_base_kw + spec.p_ref_base_kw) * lo, 2)

    return BurstTransientResult(
        total_duration_s=total_dur,
        dt_s=h,
        n_steps=n_steps,
        peak_t_j_c=peak_tj,
        peak_t_hbm_c=peak_th,
        peak_t_j_ucb95_c=peak_tj_ucb,
        peak_t_hbm_ucb95_c=peak_th_ucb,
        peak_t_wall_hot_c=peak_tw,
        min_margin_ucb95_c=min_margin_ucb,
        time_to_throttle_s=t_throttle,
        time_to_boiling_s=t_boiling,
        boiling_limit_flag=boiling_hit,
        thermal_runaway_flag=runaway_hit,
        survived_ucb95=survived,
        energy_generated_kj=q_gen_kj,
        energy_removed_kj=q_rem_kj,
        energy_stored_delta_kj=e_delta_kj,
        first_law_rel_err=first_law_err,
        recommended_power_cap_kw=rec_cap_kw,
        trace=tuple(trace),
    )
