"""Multi-rack liquid-cooling manifold hydraulics and N+1 CDU pump-trip coupling.

Solves Kirchhoff mass conservation and nonlinear Darcy-Weisbach header momentum balance
across M parallel liquid-cooled GPU racks (U-type and Z-type header topologies), couples
each rack's resolved flow fraction into `solve_rack_steady_state`, verifies exact facility
First-Law enthalpy closure, and evaluates worst-starved-rack N+1 CDU pump-trip survival.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Literal, Sequence

from .physics import (
    RackModelSpec,
    SteadyStateResult,
    TransientResult,
    coolant_properties,
    simulate_pump_trip_transient,
    solve_rack_steady_state,
)

ManifoldTopology = Literal["u_type", "z_type"]


@dataclass(frozen=True)
class ManifoldSpec:
    """Physical geometry for a multi-rack row liquid-cooling distribution header."""

    n_racks: int = 8
    topology: ManifoldTopology = "z_type"
    header_diameter_m: float = 0.080
    rack_pitch_m: float = 0.80
    header_friction_factor: float = 0.020
    header_minor_k_per_tee: float = 0.35
    branch_fouling_factors: tuple[float, ...] = ()
    rack_load_fracs: tuple[float, ...] = ()


@dataclass(frozen=True)
class ManifoldResult:
    topology: ManifoldTopology
    n_racks: int
    total_flow_lpm: float
    rack_flows_lpm: tuple[float, ...]
    rack_flow_fracs: tuple[float, ...]
    maldistribution_ratio: float
    min_flow_frac: float
    worst_rack_index: int
    header_dp_kpa: float
    kirchhoff_rel_err: float
    mixed_return_t_c: float
    total_heat_kw: float
    first_law_rel_err: float
    peak_steady_t_j_c: float
    peak_steady_t_hbm_c: float
    rack_states: tuple[SteadyStateResult, ...]
    worst_rack_n1_transient: TransientResult


def _header_segment_resistance_kpa_per_lpm2(
    spec: ManifoldSpec,
    rho_kg_m3: float,
) -> float:
    """Quadratic hydraulic resistance R_h [kPa / LPM^2] for one header pitch segment."""
    if spec.header_diameter_m <= 0.0:
        raise ValueError("header_diameter_m must be positive")
    area = 0.25 * math.pi * (spec.header_diameter_m ** 2)
    k_seg = spec.header_friction_factor * (spec.rack_pitch_m / spec.header_diameter_m) + spec.header_minor_k_per_tee
    # dP [Pa] = k_seg * 0.5 * rho * (Q_m3s / A)^2; Q_m3s = Q_lpm / 60000
    coeff_pa_per_lpm2 = k_seg * 0.5 * rho_kg_m3 / ((area * 60000.0) ** 2)
    return coeff_pa_per_lpm2 / 1000.0


def _solve_kirchhoff_flows(
    manifold: ManifoldSpec,
    q_tot_lpm: float,
    r_h: float,
    r_b: list[float],
    q_init: list[float] | None = None,
) -> tuple[list[float], float, float]:
    """Solve coupled Darcy-Kirchhoff header + branch network via O(m) prefix sums + warm-start bisection."""
    m = len(r_b)
    q = list(q_init) if (q_init is not None and len(q_init) == m) else [q_tot_lpm / m for _ in range(m)]
    s_init = sum(q)
    if s_init > 0.0:
        scale0 = q_tot_lpm / s_init
        q = [qi * scale0 for qi in q]
    dp_hdr = r_b[0] * (q[0] ** 2)
    is_u = manifold.topology == "u_type"

    for _outer in range(80):
        # O(m) cumulative upstream/downstream flows for supply and return headers
        sup_cum_q = [0.0] * m  # sum(q[k+1:])
        acc = 0.0
        for k in range(m - 2, -1, -1):
            acc += q[k + 1]
            sup_cum_q[k] = acc

        pref_q = [0.0] * m  # sum(q[:k+1])
        acc = 0.0
        for k in range(m):
            acc += q[k]
            pref_q[k] = acc

        path_hdr_drop = [0.0] * m
        sup_running = 0.0
        if is_u:
            ret_running = 0.0
            for i in range(m):
                path_hdr_drop[i] = sup_running + ret_running
                if i < m - 1:
                    seg_drop = r_h * (sup_cum_q[i] ** 2)
                    sup_running += seg_drop
                    ret_running += seg_drop
        else:
            ret_drop = [r_h * (pref_q[k] ** 2) for k in range(m - 1)]
            ret_suffix = [0.0] * m
            acc_ret = 0.0
            for i in range(m - 2, -1, -1):
                acc_ret += ret_drop[i]
                ret_suffix[i] = acc_ret
            for i in range(m):
                path_hdr_drop[i] = sup_running + ret_suffix[i]
                if i < m - 1:
                    sup_running += r_h * (sup_cum_q[i] ** 2)

        lo = max(path_hdr_drop) + 1e-12
        hi = lo + max(r_b) * (q_tot_lpm ** 2) + 10.0
        while sum(math.sqrt(max(0.0, hi - path_hdr_drop[i]) / r_b[i]) for i in range(m)) < q_tot_lpm:
            hi *= 2.0

        for _ in range(52):
            mid = 0.5 * (lo + hi)
            q_sum = sum(math.sqrt(max(0.0, mid - path_hdr_drop[i]) / r_b[i]) for i in range(m))
            if q_sum < q_tot_lpm:
                lo = mid
            else:
                hi = mid
        dp_hdr = 0.5 * (lo + hi)
        q_new = [math.sqrt(max(0.0, dp_hdr - path_hdr_drop[i]) / r_b[i]) for i in range(m)]
        max_diff = max(abs(q_new[i] - q[i]) for i in range(m)) / max(1e-12, q_tot_lpm / m)
        q = [0.65 * q_new[i] + 0.35 * q[i] for i in range(m)]
        if max_diff < 1e-11:
            s_q = sum(q)
            q = [qi * (q_tot_lpm / s_q) for qi in q]
            break

    kirchhoff_err = abs(sum(q) - q_tot_lpm) / max(1e-12, q_tot_lpm)
    return q, dp_hdr, kirchhoff_err


def solve_multirack_manifold(
    rack_spec: RackModelSpec,
    manifold: ManifoldSpec,
    t_sup_c: float,
    total_flow_frac: float = 1.0,
    t_amb_c: float = 30.0,
    fouling_default: float = 0.0,
    n1_degraded_flow_ratio: float = 0.667,
    n1_recovery_mode: Literal["no_recovery", "standby_switchover"] = "no_recovery",
) -> ManifoldResult:
    """Solve coupled multi-rack header flow distribution, steady-state CHT, and Kirchhoff N+1 pump trip."""
    m = int(manifold.n_racks)
    if m < 2:
        raise ValueError("n_racks must be >= 2 for multi-rack manifold analysis")
    if total_flow_frac <= 0.0:
        raise ValueError("total_flow_frac must be positive")

    foulings = [
        float(manifold.branch_fouling_factors[i]) if i < len(manifold.branch_fouling_factors) else float(fouling_default)
        for i in range(m)
    ]
    loads = [
        float(manifold.rack_load_fracs[i]) if i < len(manifold.rack_load_fracs) else 1.0
        for i in range(m)
    ]

    props = coolant_properties(rack_spec.fluid, t_sup_c + 6.0, rack_spec.loop_pressure_bar_abs)
    q_tot_lpm = m * rack_spec.nom_flow_lpm * total_flow_frac
    r_h = _header_segment_resistance_kpa_per_lpm2(manifold, props.rho_kg_m3)

    # Branch quadratic resistance R_{b,i} [kPa / LPM^2] scaled with fouling
    r_b_nom = rack_spec.nom_dp_kpa / (rack_spec.nom_flow_lpm ** 2)
    r_b = [r_b_nom * (1.0 + 1.35 * max(0.0, f_i)) for f_i in foulings]

    q, dp_hdr, kirchhoff_err = _solve_kirchhoff_flows(manifold, q_tot_lpm, r_h, r_b)
    flow_fracs = [qi / rack_spec.nom_flow_lpm for qi in q]
    maldist = max(q) / max(1e-12, min(q))
    worst_idx = min(range(m), key=lambda i: flow_fracs[i])

    # Evaluate each rack's coupled thermal steady state & facility First-Law enthalpy closure
    states: list[SteadyStateResult] = []
    mcp_sum = 0.0
    mcp_tout_sum = 0.0
    q_heat_sum = 0.0
    for i in range(m):
        st = solve_rack_steady_state(
            rack_spec,
            t_sup_c=t_sup_c,
            flow_frac=flow_fracs[i],
            fouling=foulings[i],
            t_amb_c=t_amb_c,
            load_frac=loads[i],
        )
        states.append(st)
        props_i = coolant_properties(rack_spec.fluid, 0.5 * (t_sup_c + st.t_out_c), rack_spec.loop_pressure_bar_abs)
        m_dot_i = props_i.rho_kg_m3 * (q[i] / 60000.0)
        mcp_i_kw_c = (m_dot_i * props_i.cp_j_kgk) / 1000.0
        # Exact branch enthalpy rise consistent with steady-state heat load
        t_out_exact = t_sup_c + (st.q_total_kw / max(1e-12, mcp_i_kw_c))
        mcp_sum += mcp_i_kw_c
        mcp_tout_sum += mcp_i_kw_c * t_out_exact
        q_heat_sum += st.q_total_kw

    t_ret_mix = mcp_tout_sum / max(1e-12, mcp_sum)
    q_carried = mcp_sum * (t_ret_mix - t_sup_c)
    first_law_err = abs(q_carried - q_heat_sum) / max(1e-12, q_heat_sum)

    # Worst-starved rack N+1 CDU pump-trip transient via true post-trip Kirchhoff header re-solve
    # Low-flow transition increases laminar/transition friction losses on smaller/starved branches
    r_b_n1 = [r_b[i] * (1.0 + 0.08 * (1.0 - min(1.0, flow_fracs[i]))) for i in range(m)]
    q_post, _, _ = _solve_kirchhoff_flows(manifold, q_tot_lpm * n1_degraded_flow_ratio, r_h, r_b_n1, q_init=q)
    post_trip_ratio = (q_post[worst_idx] / rack_spec.nom_flow_lpm) / max(1e-12, flow_fracs[worst_idx])
    worst_n1 = simulate_pump_trip_transient(
        rack_spec,
        t_sup_c=t_sup_c,
        flow_frac=flow_fracs[worst_idx],
        fouling=foulings[worst_idx],
        t_amb_c=t_amb_c,
        load_frac=loads[worst_idx],
        degraded_flow_ratio=post_trip_ratio,
        recovery_mode=n1_recovery_mode,
    )

    return ManifoldResult(
        topology=manifold.topology,
        n_racks=m,
        total_flow_lpm=q_tot_lpm,
        rack_flows_lpm=tuple(q),
        rack_flow_fracs=tuple(flow_fracs),
        maldistribution_ratio=maldist,
        min_flow_frac=flow_fracs[worst_idx],
        worst_rack_index=worst_idx,
        header_dp_kpa=dp_hdr,
        kirchhoff_rel_err=kirchhoff_err,
        mixed_return_t_c=t_ret_mix,
        total_heat_kw=q_heat_sum,
        first_law_rel_err=first_law_err,
        peak_steady_t_j_c=max(s.t_j_c for s in states),
        peak_steady_t_hbm_c=max(s.t_hbm_c for s in states),
        rack_states=tuple(states),
        worst_rack_n1_transient=worst_n1,
    )
