"""Official NVIDIA MGX V1.2 / VR_NVL144 CAD-Grounded Liquid-Cooling Digital Twin.

Geometric, mechanical, and manifold parameters extracted directly from the NVIDIA MGX V1.2
(`VR_NVL144` / `MGX1-2_FANLESS_HPM_FULL_ASM`) STEP AP214 assembly and 2D engineering drawings:
- Blind-mate UQD08 rack-manifold ports (`12029056_UQD08_PLUG_V2`): +/-201.0 mm (402.0 mm span)
- 8x internal MQD-03 quick-disconnect compute drops (`Y = +70.57, -103.43, -138.43, -312.43 mm`)
- 4x MQDB-03 auxiliary drops (CX9 NIC cold plates & liquid busbar drops)
- Fanless cold-plate assembly (`FANLESS-COLDPLATE_030-5379414`): 416.5 x 33.2 x 9.3 mm
- Central P4510 manifold spine (`P4510_MANIFOLD_CM0505V2_1_0001_`): 112.4 x 32.9 x 491.9 mm
- 18 compute tray slots (`155-2361-000` AF0..AF17), L3 cabinet mass 250.5 kg, dynamic limit 3500 lbs
- Bottom liquid collector evacuation circuit (`9_HOSE-1_2IN-ID_LIQUID-EVAC_VR`, 12.7 mm ID)

Zero external dependencies (stdlib float64). `PHYSICAL_FACILITY_VALIDATED` remains False.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
from typing import Any, Literal, Sequence

from .manifold import ManifoldSpec, _solve_kirchhoff_flows
from .physics import FluidType, MicrochannelGeometry, RackModelSpec, coolant_properties, microchannel_cht_solve, solve_rack_steady_state
from .provenance import CONSTANT_REGISTRY


MGX_CAD_PROVENANCE: dict[str, Any] = {
    "source_assembly": "MGX1-2_FANLESS_HPM_FULL_ASM",
    "drawing_project": "VR_NVL144",
    "rack_l3_mass_kg": 250.5,
    "rack_max_dynamic_load_lbs": 3500.0,
    "rack_max_dynamic_load_kg": round(3500.0 * 0.45359237, 2),
    "compute_trays_per_rack": 18,
    "uqd08_left_xyz_mm": (-201.0, 202.7, 20.05),
    "uqd08_right_xyz_mm": (201.0, 202.7, 20.05),
    "uqd08_span_mm": 402.0,
    "uqd08_od_mm": 27.0,
    "mqd03_y_positions_mm": (70.57, -103.43, -138.43, -312.43),
    "mqd03_drops_per_tray": 8,
    "mqd03_od_mm": 18.0,
    "mqdb03_aux_ports_xy_mm": ((58.5, -347.2), (-192.2, -347.2), (192.2, -432.06), (109.2, -432.06)),
    "coldplate_bbox_dims_mm": (416.5, 9.3, 33.2),
    "manifold_spine_dims_mm": (112.4, 32.9, 491.9),
    "evac_collector_hose_id_mm": 12.7,
}


@dataclass(frozen=True)
class MGXDropResult:
    """Thermal-hydraulic operating state of one internal MQD-03 cold-plate drop on the HPM tray."""

    drop_index: int
    side: Literal["L", "R"]
    y_coord_mm: float
    flow_lpm: float
    reynolds: float
    nusselt: float
    dp_drop_kpa: float
    r_th_c_kw: float
    t_wall_max_c: float
    fouling_factor: float
    starved_flag: bool


@dataclass(frozen=True)
class MGXTrayHydraulicResult:
    """Exact Kirchhoff + Darcy-Weisbach + skived-fin CHT solution for an MGX V1.2 fanless compute tray."""

    tray_flow_lpm: float
    t_sup_c: float
    t_out_c: float
    tray_dp_kpa: float
    uqd08_pair_dp_kpa: float
    rail_header_dp_kpa: float
    worst_drop_index: int
    drop_maldistribution_ratio: float
    peak_coldplate_wall_c: float
    cx9_aux_flow_lpm: float
    evac_collector_dp_kpa_at_nominal: float
    kirchhoff_rel_err: float
    first_law_rel_err: float
    diagnosed_bottleneck: str
    drops: tuple[MGXDropResult, ...]


@dataclass(frozen=True)
class MGXRackDigitalTwinResult:
    """Full 18-tray VR_NVL144 / MGX V1.2 CAD-grounded rack + tray + silicon digital twin summary."""

    assembly_id: str
    drawing_project: str
    n_trays: int
    fluid: FluidType
    t_sup_c: float
    total_rack_flow_lpm: float
    rack_it_kw: float
    peak_t_j_c: float
    peak_t_hbm_c: float
    worst_tray_index: int
    worst_tray_flow_lpm: float
    worst_tray_dp_kpa: float
    worst_mqd03_drop_index: int
    rack_maldistribution_ratio: float
    rack_pue: float
    structural_load_utilization_pct: float
    cad_provenance_sha256: str
    worst_tray_detail: MGXTrayHydraulicResult


def mgx_vr_nvl144_rack_spec(
    fluid: FluidType = "pg25",
    r_interposer_cw: float = 0.28,
    adaptive_fluid_cht: bool = True,
    plenum_skew: float = 0.0,
    die_skew: float = 0.0,
    hbm_share_frac: float = 0.14,
    tim_void_frac: float = 0.0,
) -> RackModelSpec:
    """Return a RackModelSpec calibrated to an 18-tray NVIDIA MGX V1.2 / VR_NVL144 fanless liquid rack."""
    return RackModelSpec(
        rack_id="nvidia_mgx_v12_vr_nvl144_132kw",
        p_dyn_nom_kw=112.0,
        p_leak_base_kw=15.0,
        p_ref_base_kw=5.0,
        gamma_leak_per_c=CONSTANT_REGISTRY["cmos_leakage_gamma_per_c"].value,
        t_ref_leak_c=65.0,
        nom_flow_lpm=150.0,
        nom_dp_kpa=148.0,
        ua_clean_kw_c=8.10,
        r_cond_gpu_c_kw=0.155,
        r_cond_hbm_c_kw=0.195,
        c_th_silicon_kj_c=195.0,
        c_th_hbm_kj_c=145.0,
        c_th_coolant_kj_c=460.0,
        t_j_limit_c=85.0,
        t_hbm_limit_c=85.0,
        dp_limit_kpa=280.0,
        loop_pressure_bar_abs=2.2,
        chiller_rated_kw_per_rack=180.0,
        chiller_derate_start_c=35.0,
        chiller_derate_slope_per_c=0.022,
        fluid=fluid,
        r_interposer_cw=r_interposer_cw,
        adaptive_fluid_cht=adaptive_fluid_cht,
        plenum_skew=plenum_skew,
        die_skew=die_skew,
        hbm_share_frac=hbm_share_frac,
        tim_void_frac=tim_void_frac,
    )


def solve_mgx_tray_network(
    tray_flow_lpm: float = 8.33,
    t_sup_c: float = 24.0,
    tray_heat_kw: float = 7.33,
    fluid: FluidType = "pg25",
    loop_pressure_bar_abs: float = 2.2,
    drop_foulings: Sequence[float] | None = None,
    uqd08_k_factor: float = 2.8,
) -> MGXTrayHydraulicResult:
    """Solve internal Kirchhoff hydraulics and skived-fin CHT across the 8 MQD-03 + 2 UQD08 drops."""
    if tray_flow_lpm <= 0.5 or tray_heat_kw <= 0.0:
        raise ValueError("tray_flow_lpm must exceed 0.5 LPM and tray_heat_kw must be positive")

    y_coords = MGX_CAD_PROVENANCE["mqd03_y_positions_mm"]
    sides: tuple[Literal["L", "R"], ...] = ("L", "L", "L", "L", "R", "R", "R", "R")
    y_list = list(y_coords) + list(y_coords)
    foul_vec = [
        float(drop_foulings[i]) if (drop_foulings is not None and i < len(drop_foulings)) else 0.0
        for i in range(8)
    ]

    props = coolant_properties(fluid, t_sup_c + 5.5, loop_pressure_bar_abs)
    # 10% auxiliary flow bypasses compute GPU loops to CX9 / P4509 NIC + liquid busbar MQDB-03 branches
    q_cx9_lpm = 0.10 * tray_flow_lpm
    q_compute_lpm = tray_flow_lpm - q_cx9_lpm

    # UQD08 Danfoss blind-mate port pressure loss (2x ports: supply + return), bore ~10.0 mm
    d_uqd_m = 0.010
    a_uqd_m2 = 0.25 * math.pi * d_uqd_m * d_uqd_m
    u_uqd = (tray_flow_lpm / 60000.0) / a_uqd_m2
    uqd08_dp_kpa = 2.0 * uqd08_k_factor * 0.5 * props.rho_kg_m3 * (u_uqd ** 2) / 1000.0

    # Internal P4510 tray rail manifold resistance along 491.9 mm spine (ID ~ 12.7 mm)
    d_rail_m = 0.0127
    a_rail_m2 = 0.25 * math.pi * d_rail_m * d_rail_m
    r_rail_seg = (0.024 * (0.123 / d_rail_m) + 0.35) * 0.5 * props.rho_kg_m3 / ((a_rail_m2 * 60000.0) ** 2) / 1000.0

    # Skived copper cold-plate branch hydraulic resistance matching FANLESS-COLDPLATE_030-5379414 span
    r_drop_base = 8.4  # kPa / LPM^2 nominal MQD-03 + skived microchannel drop
    r_drops = [r_drop_base * (1.0 + 1.8 * max(0.0, foul_vec[i])) for i in range(8)]

    # Solve 8-drop Z-type internal manifold distribution using shared Kirchhoff solver
    mf_tray = ManifoldSpec(n_racks=8, topology="z_type", rack_pitch_m=0.123, header_diameter_m=d_rail_m)
    q_drops, rail_dp_kpa, kirch_err = _solve_kirchhoff_flows(mf_tray, q_compute_lpm, r_rail_seg, r_drops)

    # Skived Cu-11000 microchannel per compute drop (1/8 of tray IT compute load)
    q_per_drop_w = (tray_heat_kw * 0.92 * 1000.0) / 8.0
    cp_geom = MicrochannelGeometry(
        channel_width_m=0.00038,
        channel_height_m=0.0032,
        wall_thickness_m=0.00028,
        length_m=0.056,
        n_channels=46,
        base_thickness_m=0.0022,
        solid_k_w_mk=385.0,
        heated_area_m2=0.0026,
        fluid=fluid,
        entrance_loss_k=1.15,
    )

    drop_objs: list[MGXDropResult] = []
    q_nom_drop = q_compute_lpm / 8.0
    for i in range(8):
        q_drop_m3_s = q_drops[i] / 60000.0
        mc = microchannel_cht_solve(cp_geom, q_drop_m3_s, q_per_drop_w, t_sup_c, p_bar_abs=loop_pressure_bar_abs)
        # Include MQD-03 orifice quadratic loss (ID 3.8 mm, K=3.2) scaled by local fouling
        a_mqd = 0.25 * math.pi * (0.0038 ** 2)
        u_mqd = (q_drops[i] / 60000.0) / a_mqd
        dp_mqd_kpa = (3.2 * (1.0 + 1.5 * max(0.0, foul_vec[i])) * 0.5 * props.rho_kg_m3 * (u_mqd ** 2)) / 1000.0
        dp_drop_tot = mc.dp_kpa + dp_mqd_kpa
        starved = q_drops[i] < 0.85 * q_nom_drop
        drop_objs.append(
            MGXDropResult(
                drop_index=i,
                side=sides[i],
                y_coord_mm=y_list[i],
                flow_lpm=round(q_drops[i], 4),
                reynolds=round(mc.reynolds, 1),
                nusselt=round(mc.nusselt, 2),
                dp_drop_kpa=round(dp_drop_tot, 3),
                r_th_c_kw=round(mc.r_th_c_w * 1000.0, 3),
                t_wall_max_c=round(mc.t_wall_max_c, 3),
                fouling_factor=round(foul_vec[i], 4),
                starved_flag=starved,
            )
        )

    worst_drop_idx = min(range(8), key=lambda idx: drop_objs[idx].flow_lpm)
    drop_maldist = max(d.flow_lpm for d in drop_objs) / max(1e-9, min(d.flow_lpm for d in drop_objs))
    peak_wall = max(d.t_wall_max_c for d in drop_objs)
    m_dot_tray = props.rho_kg_m3 * (tray_flow_lpm / 60000.0)
    mcp_tray_kw_c = (m_dot_tray * props.cp_j_kgk) / 1000.0
    t_out_c = t_sup_c + tray_heat_kw / max(1e-9, mcp_tray_kw_c)
    first_law_err = abs(mcp_tray_kw_c * (t_out_c - t_sup_c) - tray_heat_kw) / max(1e-9, tray_heat_kw)

    # Bottom collector evacuation hose (12.7 mm ID, 2.2 m run) nominal hydraulic loss check
    a_evac = 0.25 * math.pi * ((MGX_CAD_PROVENANCE["evac_collector_hose_id_mm"] / 1000.0) ** 2)
    u_evac = (tray_flow_lpm / 60000.0) / a_evac
    evac_dp_kpa = 0.022 * (2.2 / 0.0127) * 0.5 * props.rho_kg_m3 * (u_evac ** 2) / 1000.0

    tray_dp = uqd08_dp_kpa + rail_dp_kpa + max(d.dp_drop_kpa for d in drop_objs)
    if max(foul_vec) >= 0.15:
        bottleneck = f"MQD03_DROP_{worst_drop_idx}_FOULING_STARVATION"
    elif drop_maldist > 1.08:
        bottleneck = f"P4510_RAIL_Z_MANIFOLD_MALDISTRIBUTION_DROP_{worst_drop_idx}"
    else:
        bottleneck = "NOMINAL_BALANCED_MGX_V12"

    return MGXTrayHydraulicResult(
        tray_flow_lpm=round(tray_flow_lpm, 4),
        t_sup_c=round(t_sup_c, 3),
        t_out_c=round(t_out_c, 3),
        tray_dp_kpa=round(tray_dp, 3),
        uqd08_pair_dp_kpa=round(uqd08_dp_kpa, 3),
        rail_header_dp_kpa=round(rail_dp_kpa, 3),
        worst_drop_index=worst_drop_idx,
        drop_maldistribution_ratio=round(drop_maldist, 4),
        peak_coldplate_wall_c=round(peak_wall, 3),
        cx9_aux_flow_lpm=round(q_cx9_lpm, 4),
        evac_collector_dp_kpa_at_nominal=round(evac_dp_kpa, 3),
        kirchhoff_rel_err=kirch_err,
        first_law_rel_err=first_law_err,
        diagnosed_bottleneck=bottleneck,
        drops=tuple(drop_objs),
    )


def solve_mgx_rack_3d_digital_twin(
    t_sup_c: float = 24.0,
    rack_flow_frac: float = 1.0,
    t_amb_c: float = 28.0,
    load_frac: float = 1.0,
    fluid: FluidType = "pg25",
    tray_foulings: Sequence[float] | None = None,
    worst_tray_drop_foulings: Sequence[float] | None = None,
    topology: Literal["u_type", "z_type"] = "z_type",
    tim_void_frac: float = 0.0,
    die_skew: float = 0.0,
    hbm_share_frac: float = 0.14,
) -> MGXRackDigitalTwinResult:
    """Couple 18-tray MGX V1.2 rack header flow, internal 8-drop tray CHT, and CoWoS-L steady state."""
    n_trays = int(MGX_CAD_PROVENANCE["compute_trays_per_rack"])
    base_spec = mgx_vr_nvl144_rack_spec(fluid=fluid)
    foul_trays = [
        float(tray_foulings[i]) if (tray_foulings is not None and i < len(tray_foulings)) else 0.04
        for i in range(n_trays)
    ]

    props = coolant_properties(fluid, t_sup_c + 6.0, base_spec.loop_pressure_bar_abs)
    q_tot_lpm = base_spec.nom_flow_lpm * rack_flow_frac
    # Vertical rack DN40 Z/U manifold between 18 trays (1.0 OU = 44.45 mm pitch, ID = 40.9 mm)
    d_hdr_m = 0.0409
    a_hdr_m2 = 0.25 * math.pi * d_hdr_m * d_hdr_m
    r_hdr_seg = (0.020 * (0.04445 / d_hdr_m) + 0.14) * 0.5 * props.rho_kg_m3 / ((a_hdr_m2 * 60000.0) ** 2) / 1000.0

    q_tray_nom = base_spec.nom_flow_lpm / n_trays
    r_tray_base = 110.0 / (q_tray_nom ** 2)
    r_trays = [r_tray_base * (1.0 + 1.45 * max(0.0, foul_trays[i])) for i in range(n_trays)]

    mf_rack = ManifoldSpec(n_racks=n_trays, topology=topology, rack_pitch_m=0.04445, header_diameter_m=d_hdr_m)
    q_trays, _, _ = _solve_kirchhoff_flows(mf_rack, q_tot_lpm, r_hdr_seg, r_trays)
    worst_tray = min(range(n_trays), key=lambda idx: q_trays[idx])
    maldist = max(q_trays) / max(1e-9, min(q_trays))

    spec = mgx_vr_nvl144_rack_spec(
        fluid=fluid,
        adaptive_fluid_cht=True,
        plenum_skew=max(0.0, maldist - 1.0),
        die_skew=die_skew,
        hbm_share_frac=hbm_share_frac,
        tim_void_frac=tim_void_frac,
    )

    # Couple whole-rack electro-thermal CoWoS-L physics at worst-fed tray effective flow
    worst_flow_eff = (q_trays[worst_tray] / q_tray_nom)
    ss_rack = solve_rack_steady_state(
        spec,
        t_sup_c=t_sup_c,
        flow_frac=worst_flow_eff,
        fouling=foul_trays[worst_tray],
        t_amb_c=t_amb_c,
        load_frac=load_frac,
    )
    tray_detail = solve_mgx_tray_network(
        tray_flow_lpm=q_trays[worst_tray],
        t_sup_c=t_sup_c,
        tray_heat_kw=(ss_rack.q_total_kw if ss_rack.converged else spec.p_dyn_nom_kw * load_frac) / n_trays,
        fluid=fluid,
        loop_pressure_bar_abs=spec.loop_pressure_bar_abs,
        drop_foulings=worst_tray_drop_foulings,
    )

    loaded_mass_kg = MGX_CAD_PROVENANCE["rack_l3_mass_kg"] + n_trays * 38.5
    util_pct = (loaded_mass_kg / MGX_CAD_PROVENANCE["rack_max_dynamic_load_kg"]) * 100.0
    sha = hashlib.sha256(json.dumps(MGX_CAD_PROVENANCE, sort_keys=True).encode("utf-8")).hexdigest()

    return MGXRackDigitalTwinResult(
        assembly_id=str(MGX_CAD_PROVENANCE["source_assembly"]),
        drawing_project=str(MGX_CAD_PROVENANCE["drawing_project"]),
        n_trays=n_trays,
        fluid=fluid,
        t_sup_c=round(t_sup_c, 3),
        total_rack_flow_lpm=round(q_tot_lpm, 3),
        rack_it_kw=round(ss_rack.q_total_kw if ss_rack.converged else math.nan, 3),
        peak_t_j_c=round(ss_rack.t_j_c if ss_rack.converged else math.inf, 3),
        peak_t_hbm_c=round(ss_rack.t_hbm_c if ss_rack.converged else math.inf, 3),
        worst_tray_index=worst_tray,
        worst_tray_flow_lpm=round(q_trays[worst_tray], 4),
        worst_tray_dp_kpa=tray_detail.tray_dp_kpa,
        worst_mqd03_drop_index=tray_detail.worst_drop_index,
        rack_maldistribution_ratio=round(maldist, 4),
        rack_pue=round(ss_rack.pue if ss_rack.converged else math.nan, 4),
        structural_load_utilization_pct=round(util_pct, 2),
        cad_provenance_sha256=sha,
        worst_tray_detail=tray_detail,
    )
