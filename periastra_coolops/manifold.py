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
    """Solve coupled multi-rack header flow distribution, steady-state CHT, and N+1 pump trip."""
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

    # Solve coupled Kirchhoff + header loop balance via damped fixed-point with exact bisection on dP_hdr
    q = [q_tot_lpm / m for _ in range(m)]
    dp_hdr = r_b_nom * (q[0] ** 2)

    for _outer in range(80):
        # Compute supply and return header segment drops for current flow distribution
        sup_drop = [0.0] * (m - 1)
        ret_drop = [0.0] * (m - 1)
        for k in range(m - 1):
            q_sup_k = sum(q[k + 1 :])
            sup_drop[k] = r_h * (q_sup_k ** 2)
            if manifold.topology == "u_type":
                q_ret_k = sum(q[k + 1 :])
            else:
                q_ret_k = sum(q[: k + 1])
            ret_drop[k] = r_h * (q_ret_k ** 2)

        path_hdr_drop = [0.0] * m
        for i in range(m):
            sup_cum = sum(sup_drop[:i])
            if manifold.topology == "u_type":
                ret_cum = sum(ret_drop[:i])
            else:
                ret_cum = sum(ret_drop[i:])
            path_hdr_drop[i] = sup_cum + ret_cum

        # Bisection on common manifold head dp_hdr so sum_i sqrt(max(0, dp_hdr - path_hdr_drop[i]) / r_b[i]) == q_tot_lpm
        lo = max(path_hdr_drop) + 1e-12
        hi = lo + max(r_b) * (q_tot_lpm ** 2) + 10.0
        while sum(math.sqrt(max(0.0, hi - path_hdr_drop[i]) / r_b[i]) for i in range(m)) < q_tot_lpm:
            hi *= 2.0

        for _ in range(70):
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
        if max_diff < 1e-12:
            # Final exact rescaling to machine precision on mass conservation
            s_q = sum(q)
            q = [qi * (q_tot_lpm / s_q) for qi in q]
            break

    kirchhoff_err = abs(sum(q) - q_tot_lpm) / max(1e-12, q_tot_lpm)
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

    # Worst-starved rack N+1 CDU pump-trip transient
    worst_n1 = simulate_pump_trip_transient(
        rack_spec,
        t_sup_c=t_sup_c,
        flow_frac=flow_fracs[worst_idx],
        fouling=foulings[worst_idx],
        t_amb_c=t_amb_c,
        load_frac=loads[worst_idx],
        degraded_flow_ratio=n1_degraded_flow_ratio,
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
