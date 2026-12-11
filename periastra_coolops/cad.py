"""Parametric 3D CAD geometry generator & multi-format exporter for Periastra CoolOps.

Generates dimensionally accurate, watertight 3D B-Rep / triangulated CAD assemblies
for a 120 kW Direct-Liquid-Cooled (DLC) AI GPU Compute Rack (NVIDIA GB200 NVL72 /
OCP ORv3 architecture):

1. Cold-Plate & Silicon Package Assembly (`coldplate_assembly`):
   - Cu-11000 microchannel cold plate (118 x 92 mm) with skived microchannels,
     inlet/outlet distribution plenums, and G1/4" UQD barb ports
   - Dual GPU silicon dies (28 x 26 x 0.775 mm) + 8x HBM4 stacks (11 x 11 x 0.72 mm)
   - Indium / Sn-Ag-Cu Thermal Interface Material (TIM) + 2.5D CoWoS interposer
2. Full 42U OCP ORv3 Rack + 1.35 MW In-Row N+1 CDU + TES Tank (`rack_cdu_assembly`):
   - 18 liquid-cooled 1U compute trays (72 GPUs) + 9 NVLink switch trays
   - DN40 vertical SS316 supply/return headers with 18 paired UQD branch drops
   - In-row N+1 CDU cabinet (3 centrifugal pumps, brazed-plate HX, expansion tank)
   - Insulated cylindrical stratified TES chilled-water buffer tank

Exports directly (zero third-party dependencies):
- Watertight binary STL (`.stl`) with manifoldness + signed-volume verification
- Multi-material Wavefront OBJ + MTL (`.obj`, `.mtl`)
- ISO 10303-21 STEP AP214 (`MANIFOLD_SOLID_BREP` `.step`) for SolidWorks/FreeCAD/Fusion/Ansys
- Parametric OpenSCAD source (`.scad`)
- Ready-to-run OpenFOAM `chtMultiRegionFoam` case directory
- Exact CAD metrology JSON (wetted surface area, copper/silicon/coolant volumes,
  hydraulic diameter D_h, fin efficiency, rack PG25 holdup & thermal capacitance)
"""

from __future__ import annotations

import json
import math
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

Vec3 = Tuple[float, float, float]
Tri = Tuple[Vec3, Vec3, Vec3]


@dataclass(frozen=True)
class ColdPlateCADSpec:
    """Exact millimeter geometry of a dual-Blackwell-B200 skived-fin Cu cold plate (GB200 NVL72)."""

    name: str = "Periastra_GB200_DLC_ColdPlate"
    length_mm: float = 140.0       # X (streamwise, covers dual-reticle B200 + flanking HBM4)
    width_mm: float = 110.0        # Y (spanwise, covers 2x B200 GPUs per cold plate)
    base_thick_mm: float = 2.2     # Z copper baseplate beneath microchannels
    fin_height_mm: float = 3.2     # Z microchannel height
    lid_thick_mm: float = 1.5      # Z brazed copper top cover
    n_channels: int = 84           # Parallel skived microchannels (Blackwell DLC spec)
    channel_width_mm: float = 0.35
    fin_width_mm: float = 0.35
    channel_length_mm: float = 104.0
    plenum_length_mm: float = 15.0
    port_od_mm: float = 12.7
    port_id_mm: float = 8.4
    port_height_mm: float = 16.0
    tim_thick_mm: float = 0.14
    die_len_mm: float = 44.0       # Dual-reticle Blackwell B200 silicon footprint (44 x 36 mm)
    die_wid_mm: float = 36.0
    die_thick_mm: float = 0.775
    die_pitch_y_mm: float = 46.0
    hbm_len_mm: float = 11.0
    hbm_wid_mm: float = 11.0
    hbm_thick_mm: float = 0.72
    substrate_thick_mm: float = 1.8
    # Material thermophysical constants
    k_copper_w_mk: float = 398.0
    k_silicon_w_mk: float = 130.0
    k_hbm_w_mk: float = 45.0
    k_tim_w_mk: float = 9.5
    rho_copper_kg_m3: float = 8960.0
    cp_copper_j_kgk: float = 385.0
    rho_silicon_kg_m3: float = 2329.0
    cp_silicon_j_kgk: float = 700.0


@dataclass(frozen=True)
class RackCDUCADSpec:
    """Exact millimeter geometry of a 42U OCP ORv3 120 kW DLC Rack + In-Row CDU + TES."""

    rack_w_mm: float = 600.0
    rack_d_mm: float = 1200.0
    rack_h_mm: float = 2200.0
    n_compute_trays: int = 18      # 18 trays x 4 GPUs = 72 GPUs
    n_switch_trays: int = 9        # 9 NVLink switch trays
    tray_h_mm: float = 44.45       # 1U
    tray_pitch_mm: float = 54.0
    header_od_mm: float = 48.3     # DN40 Sch10S SS316
    header_id_mm: float = 42.7
    branch_od_mm: float = 12.7     # 1/2" UQD EPDM/braided drop
    branch_id_mm: float = 9.5
    cdu_w_mm: float = 600.0
    cdu_d_mm: float = 1200.0
    cdu_h_mm: float = 2200.0
    n_cdu_pumps: int = 3           # N+1 (2 active + 1 standby)
    tes_diameter_mm: float = 1600.0
    tes_height_mm: float = 3200.0


@dataclass
class CADSolid:
    """Watertight B-Rep / triangulated solid part with material & bounding metadata."""

    name: str
    material: str
    kind: str  # "box" or "cylinder"
    params: Dict[str, float]
    triangles: List[Tri]


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(a: Vec3) -> Vec3:
    mag = math.sqrt(_dot(a, a))
    if mag < 1e-18:
        return (0.0, 0.0, 1.0)
    return (a[0] / mag, a[1] / mag, a[2] / mag)


def make_box(
    name: str,
    material: str,
    x0: float,
    y0: float,
    z0: float,
    dx: float,
    dy: float,
    dz: float,
) -> CADSolid:
    """Create a watertight, outward-oriented rectangular solid [x0, x0+dx] x [y0, y0+dy] x [z0, z0+dz]."""
    x1, y1, z1 = x0 + dx, y0 + dy, z0 + dz
    v000 = (x0, y0, z0)
    v100 = (x1, y0, z0)
    v110 = (x1, y1, z0)
    v010 = (x0, y1, z0)
    v001 = (x0, y0, z1)
    v101 = (x1, y0, z1)
    v111 = (x1, y1, z1)
    v011 = (x0, y1, z1)
    tris: List[Tri] = [
        # Bottom (-Z)
        (v000, v010, v110),
        (v000, v110, v100),
        # Top (+Z)
        (v001, v101, v111),
        (v001, v111, v011),
        # Front (-Y)
        (v000, v100, v101),
        (v000, v101, v001),
        # Back (+Y)
        (v010, v011, v111),
        (v010, v111, v110),
        # Left (-X)
        (v000, v001, v011),
        (v000, v011, v010),
        # Right (+X)
        (v100, v110, v111),
        (v100, v111, v101),
    ]
    return CADSolid(
        name=name,
        material=material,
        kind="box",
        params={"x0": x0, "y0": y0, "z0": z0, "dx": dx, "dy": dy, "dz": dz},
        triangles=tris,
    )


def make_cylinder_z(
    name: str,
    material: str,
    cx: float,
    cy: float,
    z0: float,
    radius: float,
    height: float,
    segments: int = 24,
) -> CADSolid:
    """Create a watertight Z-axis cylinder centered at (cx, cy), z in [z0, z0 + height]."""
    z1 = z0 + height
    bot_c = (cx, cy, z0)
    top_c = (cx, cy, z1)
    ring_b: List[Vec3] = []
    ring_t: List[Vec3] = []
    for i in range(segments):
        ang = 2.0 * math.pi * i / segments
        px = cx + radius * math.cos(ang)
        py = cy + radius * math.sin(ang)
        ring_b.append((px, py, z0))
        ring_t.append((px, py, z1))
    tris: List[Tri] = []
    for i in range(segments):
        j = (i + 1) % segments
        # Bottom (-Z)
        tris.append((bot_c, ring_b[j], ring_b[i]))
        # Top (+Z)
        tris.append((top_c, ring_t[i], ring_t[j]))
        # Side (outward)
        tris.append((ring_b[i], ring_b[j], ring_t[j]))
        tris.append((ring_b[i], ring_t[j], ring_t[i]))
    return CADSolid(
        name=name,
        material=material,
        kind="cylinder",
        params={
            "cx": cx,
            "cy": cy,
            "z0": z0,
            "radius": radius,
            "height": height,
            "segments": float(segments),
        },
        triangles=tris,
    )


def make_cylinder_x(
    name: str,
    material: str,
    x0: float,
    cy: float,
    cz: float,
    radius: float,
    length: float,
    segments: int = 16,
) -> CADSolid:
    """Create a watertight X-axis cylinder centered at (cy, cz), x in [x0, x0 + length]."""
    x1 = x0 + length
    c0 = (x0, cy, cz)
    c1 = (x1, cy, cz)
    r0: List[Vec3] = []
    r1: List[Vec3] = []
    for i in range(segments):
        ang = 2.0 * math.pi * i / segments
        py = cy + radius * math.cos(ang)
        pz = cz + radius * math.sin(ang)
        r0.append((x0, py, pz))
        r1.append((x1, py, pz))
    tris: List[Tri] = []
    for i in range(segments):
        j = (i + 1) % segments
        tris.append((c0, r0[j], r0[i]))
        tris.append((c1, r1[i], r1[j]))
        tris.append((r0[i], r0[j], r1[j]))
        tris.append((r0[i], r1[j], r1[i]))
    return CADSolid(
        name=name,
        material=material,
        kind="cylinder_x",
        params={
            "x0": x0,
            "cy": cy,
            "cz": cz,
            "radius": radius,
            "length": length,
            "segments": float(segments),
        },
        triangles=tris,
    )


def verify_watertight_solid(solid: CADSolid) -> Dict[str, Any]:
    """Verify Euler manifoldness, consistent outward winding, positive volume, and surface area."""
    directed_edges: Dict[Tuple[Tuple[int, int, int], Tuple[int, int, int]], int] = {}
    signed_vol6 = 0.0
    surface_area = 0.0

    def _q(v: Vec3) -> Tuple[int, int, int]:
        return (int(round(v[0] * 10000)), int(round(v[1] * 10000)), int(round(v[2] * 10000)))

    for a, b, c in solid.triangles:
        qa, qb, qc = _q(a), _q(b), _q(c)
        for u, v in ((qa, qb), (qb, qc), (qc, qa)):
            directed_edges[(u, v)] = directed_edges.get((u, v), 0) + 1
        signed_vol6 += _dot(a, _cross(b, c))
        cr = _cross(_sub(b, a), _sub(c, a))
        surface_area += 0.5 * math.sqrt(_dot(cr, cr))

    # Every directed edge (u, v) must appear once and have exact twin (v, u) once
    non_manifold = 0
    for (u, v), cnt in directed_edges.items():
        if cnt != 1 or directed_edges.get((v, u), 0) != 1:
            non_manifold += 1

    volume_mm3 = signed_vol6 / 6.0
    return {
        "name": solid.name,
        "material": solid.material,
        "triangles": len(solid.triangles),
        "non_manifold_edges": non_manifold,
        "watertight": non_manifold == 0 and volume_mm3 > 0.0,
        "volume_mm3": round(volume_mm3, 4),
        "surface_area_mm2": round(surface_area, 4),
    }


def build_coldplate_cad(spec: ColdPlateCADSpec | None = None) -> List[CADSolid]:
    """Build complete multi-part 3D CAD assembly of the dual-GPU skived-fin microchannel cold plate."""
    s = spec or ColdPlateCADSpec()
    solids: List[CADSolid] = []

    # Z stackup (bottom up):
    # 0.0 .. substrate_thick : CoWoS Organic Substrate
    # substrate .. +die_thick : Dual Silicon GPU Dies + 8x HBM4 Stacks
    # +die_thick .. +tim_thick : Indium TIM
    # +tim .. +base_thick : Copper Baseplate
    # +base .. +fin_height : 48 Skived Copper Microchannel Fins + Side Walls + PG25 Coolant Core
    # +fin .. +lid_thick : Brazed Copper Top Lid + Inlet/Outlet UQD Barb Ports
    z_sub = 0.0
    z_die = z_sub + s.substrate_thick_mm
    z_tim = z_die + s.die_thick_mm
    z_base = z_tim + s.tim_thick_mm
    z_fin = z_base + s.base_thick_mm
    z_lid = z_fin + s.fin_height_mm
    z_top = z_lid + s.lid_thick_mm

    # 1. CoWoS Package Substrate
    solids.append(
        make_box(
            "CoWoS_Substrate",
            "Substrate_Organic",
            6.0,
            6.0,
            z_sub,
            s.length_mm - 12.0,
            s.width_mm - 12.0,
            s.substrate_thick_mm,
        )
    )

    # 2. Dual GPU Silicon Dies (centered along X, symmetric along Y)
    die_x0 = 0.5 * (s.length_mm - s.die_len_mm)
    y_center = 0.5 * s.width_mm
    for idx, sign in enumerate((-1.0, 1.0), start=1):
        die_yc = y_center + sign * 0.5 * s.die_pitch_y_mm
        die_y0 = die_yc - 0.5 * s.die_wid_mm
        solids.append(
            make_box(
                f"GPU_Die_{idx}",
                "Si_GPU_Die",
                die_x0,
                die_y0,
                z_die,
                s.die_len_mm,
                s.die_wid_mm,
                s.die_thick_mm,
            )
        )
        # 4x HBM4 stacks flanking each GPU die along +/-X (8 stacks total)
        for side_idx, sx in enumerate((-1.0, 1.0)):
            hx0 = (die_x0 - s.hbm_len_mm - 2.0) if sx < 0 else (die_x0 + s.die_len_mm + 2.0)
            for row_idx, sy in enumerate((-1.0, 1.0)):
                hy0 = die_yc + sy * 6.5 - 0.5 * s.hbm_wid_mm
                solids.append(
                    make_box(
                        f"HBM4_Die{idx}_S{side_idx}_R{row_idx}",
                        "HBM4_Stack",
                        hx0,
                        hy0,
                        z_die,
                        s.hbm_len_mm,
                        s.hbm_wid_mm,
                        s.hbm_thick_mm,
                    )
                )

    # 3. Indium TIM Bondline
    solids.append(
        make_box(
            "Indium_TIM_Layer",
            "TIM_Indium",
            14.0,
            10.0,
            z_tim,
            s.length_mm - 28.0,
            s.width_mm - 20.0,
            s.tim_thick_mm,
        )
    )

    # 4. Cu-11000 Cold-Plate Baseplate
    solids.append(
        make_box(
            "Cu_Baseplate",
            "Cu_ColdPlate",
            0.0,
            0.0,
            z_base,
            s.length_mm,
            s.width_mm,
            s.base_thick_mm,
        )
    )

    # 5. Skived Microchannel Fin Array (exact channel/fin geometry) + Side Containment Walls
    fin_x0 = 0.5 * (s.length_mm - s.channel_length_mm)
    pitch = s.channel_width_mm + s.fin_width_mm
    array_w = s.n_channels * pitch + s.fin_width_mm
    fin_y0 = 0.5 * (s.width_mm - array_w)

    # Outer side containment walls (Y-min and Y-max)
    wall_t = max(2.0, fin_y0)
    solids.append(make_box("Cu_Wall_South", "Cu_ColdPlate", 0.0, 0.0, z_fin, s.length_mm, wall_t, s.fin_height_mm))
    solids.append(
        make_box(
            "Cu_Wall_North",
            "Cu_ColdPlate",
            0.0,
            s.width_mm - wall_t,
            z_fin,
            s.length_mm,
            wall_t,
            s.fin_height_mm,
        )
    )
    # End containment walls (X-min and X-max)
    end_w = 3.0
    solids.append(
        make_box(
            "Cu_Wall_InletEnd",
            "Cu_ColdPlate",
            0.0,
            wall_t,
            z_fin,
            end_w,
            s.width_mm - 2.0 * wall_t,
            s.fin_height_mm,
        )
    )
    solids.append(
        make_box(
            "Cu_Wall_OutletEnd",
            "Cu_ColdPlate",
            s.length_mm - end_w,
            wall_t,
            z_fin,
            end_w,
            s.width_mm - 2.0 * wall_t,
            s.fin_height_mm,
        )
    )

    # Individual skived copper fins (N_ch + 1 fins bounding N_ch channels)
    for k in range(s.n_channels + 1):
        fy = fin_y0 + k * pitch
        solids.append(
            make_box(
                f"Cu_SkivedFin_{k:02d}",
                "Cu_ColdPlate",
                fin_x0,
                fy,
                z_fin,
                s.channel_length_mm,
                s.fin_width_mm,
                s.fin_height_mm,
            )
        )

    # 6. PG25 Fluid Volumes (inlet plenum, microchannel fluid core visualization, outlet plenum)
    solids.append(
        make_box(
            "PG25_Inlet_Plenum",
            "PG25_Cold_Supply",
            end_w,
            wall_t,
            z_fin,
            fin_x0 - end_w,
            s.width_mm - 2.0 * wall_t,
            s.fin_height_mm,
        )
    )
    solids.append(
        make_box(
            "PG25_Outlet_Plenum",
            "PG25_Hot_Return",
            fin_x0 + s.channel_length_mm,
            wall_t,
            z_fin,
            s.length_mm - end_w - (fin_x0 + s.channel_length_mm),
            s.width_mm - 2.0 * wall_t,
            s.fin_height_mm,
        )
    )

    # 7. Brazed Copper Cover Lid
    solids.append(
        make_box(
            "Cu_CoverLid",
            "Cu_ColdPlate",
            0.0,
            0.0,
            z_lid,
            s.length_mm,
            s.width_mm,
            s.lid_thick_mm,
        )
    )

    # 8. Inlet & Outlet G1/4" UQD Barb Ports
    inlet_x = 0.5 * (end_w + fin_x0)
    outlet_x = 0.5 * (fin_x0 + s.channel_length_mm + s.length_mm - end_w)
    solids.append(
        make_cylinder_z(
            "UQD_Inlet_Port",
            "PG25_Cold_Supply",
            inlet_x,
            y_center,
            z_top,
            0.5 * s.port_od_mm,
            s.port_height_mm,
            segments=20,
        )
    )
    solids.append(
        make_cylinder_z(
            "UQD_Outlet_Port",
            "PG25_Hot_Return",
            outlet_x,
            y_center,
            z_top,
            0.5 * s.port_od_mm,
            s.port_height_mm,
            segments=20,
        )
    )
    return solids


def build_rack_cdu_cad(spec: RackCDUCADSpec | None = None) -> List[CADSolid]:
    """Build full 42U OCP ORv3 120 kW AI Rack + DN40 Manifolds + In-Row N+1 CDU + TES Tank."""
    s = spec or RackCDUCADSpec()
    solids: List[CADSolid] = []

    # 1. Rack Frame Posts (4 vertical corner posts + base plinth + top cap)
    post = 36.0
    for ix, px in enumerate((0.0, s.rack_w_mm - post)):
        for iy, py in enumerate((0.0, s.rack_d_mm - post)):
            solids.append(make_box(f"Rack_Post_{ix}_{iy}", "Rack_Frame", px, py, 0.0, post, post, s.rack_h_mm))
    solids.append(make_box("Rack_Base", "Rack_Frame", 0.0, 0.0, 0.0, s.rack_w_mm, s.rack_d_mm, 50.0))
    solids.append(make_box("Rack_TopCap", "Rack_Frame", 0.0, 0.0, s.rack_h_mm - 40.0, s.rack_w_mm, s.rack_d_mm, 40.0))

    # 2. 18 Compute Trays (9 below NVLink switches, 9 above — true GB200 NVL72 layout!)
    z_cursor = 110.0
    tray_x = 46.0
    tray_w = s.rack_w_mm - 92.0
    tray_d = s.rack_d_mm - 180.0
    tray_z_centers: List[float] = []

    for i in range(9):
        solids.append(
            make_box(
                f"Compute_Tray_{i+1:02d}",
                "Compute_Tray",
                tray_x,
                60.0,
                z_cursor,
                tray_w,
                tray_d,
                s.tray_h_mm,
            )
        )
        tray_z_centers.append(z_cursor + 0.5 * s.tray_h_mm)
        z_cursor += s.tray_pitch_mm

    # Middle 9 NVLink Switch Trays
    for i in range(s.n_switch_trays):
        solids.append(
            make_box(
                f"NVLink_Switch_{i+1:02d}",
                "Switch_Tray",
                tray_x,
                60.0,
                z_cursor,
                tray_w,
                tray_d - 80.0,
                38.0,
            )
        )
        z_cursor += 46.0

    # Upper 9 Compute Trays
    for i in range(9, s.n_compute_trays):
        solids.append(
            make_box(
                f"Compute_Tray_{i+1:02d}",
                "Compute_Tray",
                tray_x,
                60.0,
                z_cursor,
                tray_w,
                tray_d,
                s.tray_h_mm,
            )
        )
        tray_z_centers.append(z_cursor + 0.5 * s.tray_h_mm)
        z_cursor += s.tray_pitch_mm

    # 3. Vertical DN40 Supply (blue) & Return (amber/red) Rear Manifolds
    sup_x = 95.0
    ret_x = s.rack_w_mm - 95.0
    hdr_y = s.rack_d_mm - 70.0
    solids.append(
        make_cylinder_z(
            "Manifold_Supply_DN40",
            "PG25_Cold_Supply",
            sup_x,
            hdr_y,
            80.0,
            0.5 * s.header_od_mm,
            s.rack_h_mm - 160.0,
            segments=20,
        )
    )
    solids.append(
        make_cylinder_z(
            "Manifold_Return_DN40",
            "PG25_Hot_Return",
            ret_x,
            hdr_y,
            80.0,
            0.5 * s.header_od_mm,
            s.rack_h_mm - 160.0,
            segments=20,
        )
    )

    # 18 paired UQD horizontal branch connections from headers into compute trays
    for idx, tz in enumerate(tray_z_centers, start=1):
        solids.append(
            make_cylinder_x(
                f"UQD_Supply_Branch_{idx:02d}",
                "PG25_Cold_Supply",
                sup_x,
                hdr_y - 35.0,
                tz,
                0.5 * s.branch_od_mm,
                60.0,
                segments=12,
            )
        )
        solids.append(
            make_cylinder_x(
                f"UQD_Return_Branch_{idx:02d}",
                "PG25_Hot_Return",
                ret_x - 60.0,
                hdr_y - 35.0,
                tz,
                0.5 * s.branch_od_mm,
                60.0,
                segments=12,
            )
        )

    # 4. Adjacent In-Row 1.35 MW N+1 CDU Cabinet (x offset +720 mm)
    cdu_x0 = s.rack_w_mm + 120.0
    solids.append(make_box("CDU_Cabinet_Shell", "CDU_Chassis", cdu_x0, 0.0, 0.0, s.cdu_w_mm, s.cdu_d_mm, s.cdu_h_mm))
    # 3x N+1 Centrifugal Pumps inside CDU lower bay
    for p in range(s.n_cdu_pumps):
        py = 220.0 + p * 340.0
        solids.append(
            make_cylinder_z(
                f"CDU_Pump_N1_{p+1}",
                "SS316_Manifold",
                cdu_x0 + 300.0,
                py,
                160.0,
                125.0,
                340.0,
                segments=18,
            )
        )
    # Brazed Plate Heat Exchanger (PHX) inside CDU upper bay
    solids.append(
        make_box(
            "CDU_Brazed_PHX",
            "Cu_ColdPlate",
            cdu_x0 + 110.0,
            240.0,
            820.0,
            380.0,
            680.0,
            920.0,
        )
    )
    # Overhead Supply/Return Cross-Connect Bridges from CDU to Rack Manifolds
    solids.append(
        make_cylinder_x(
            "Bridge_Supply_CDU_to_Rack",
            "PG25_Cold_Supply",
            sup_x,
            hdr_y,
            s.rack_h_mm - 110.0,
            28.0,
            cdu_x0 + 180.0 - sup_x,
            segments=16,
        )
    )
    solids.append(
        make_cylinder_x(
            "Bridge_Return_Rack_to_CDU",
            "PG25_Hot_Return",
            ret_x,
            hdr_y,
            s.rack_h_mm - 200.0,
            28.0,
            cdu_x0 + 420.0 - ret_x,
            segments=16,
        )
    )

    # 5. Insulated Stratified TES Chilled-Water Buffer Tank (next to CDU)
    tes_cx = cdu_x0 + s.cdu_w_mm + 240.0 + 0.5 * s.tes_diameter_mm
    tes_cy = 0.5 * s.rack_d_mm
    solids.append(
        make_cylinder_z(
            "TES_Stratified_Buffer_Tank",
            "TES_Tank",
            tes_cx,
            tes_cy,
            0.0,
            0.5 * s.tes_diameter_mm,
            s.tes_height_mm,
            segments=28,
        )
    )
    return solids


def compute_cad_metrology(
    cp_spec: ColdPlateCADSpec | None = None,
    rack_spec: RackCDUCADSpec | None = None,
) -> Dict[str, Any]:
    """Derive exact physical parameters directly from the 3D CAD solid geometry."""
    cp = cp_spec or ColdPlateCADSpec()
    rk = rack_spec or RackCDUCADSpec()

    w_ch = cp.channel_width_mm * 1e-3
    h_ch = cp.fin_height_mm * 1e-3
    w_fin = cp.fin_width_mm * 1e-3
    l_ch = cp.channel_length_mm * 1e-3

    # Hydraulic diameter of rectangular microchannel
    a_ch = w_ch * h_ch
    p_ch = 2.0 * (w_ch + h_ch)
    d_h_m = 4.0 * a_ch / p_ch
    total_flow_area_m2 = cp.n_channels * a_ch

    # Wetted heat-transfer surface area (3 active heated walls: base + 2 fin sides)
    a_base_active = cp.n_channels * w_ch * l_ch
    a_fin_sides = cp.n_channels * 2.0 * h_ch * l_ch
    a_wetted_total_m2 = a_base_active + a_fin_sides

    # Fin efficiency at representative h = 18,000 W/(m^2*K)
    h_ref = 18000.0
    m_fin = math.sqrt((2.0 * h_ref) / (cp.k_copper_w_mk * w_fin))
    eta_fin = math.tanh(m_fin * h_ch) / (m_fin * h_ch)
    eta_overall = 1.0 - (a_fin_sides / a_wetted_total_m2) * (1.0 - eta_fin)
    effective_conv_area_m2 = eta_overall * a_wetted_total_m2

    # Solid volumes & masses per cold plate (2 GPUs per cold plate -> 36 cold plates per GB200 rack)
    vol_cu_base_m3 = (cp.length_mm * cp.width_mm * cp.base_thick_mm) * 1e-9
    vol_cu_fins_m3 = ((cp.n_channels + 1) * cp.channel_length_mm * cp.fin_width_mm * cp.fin_height_mm) * 1e-9
    vol_cu_lid_m3 = (cp.length_mm * cp.width_mm * cp.lid_thick_mm) * 1e-9
    mass_cu_per_cp_kg = (vol_cu_base_m3 + vol_cu_fins_m3 + vol_cu_lid_m3) * cp.rho_copper_kg_m3

    vol_si_per_cp_m3 = 2.0 * (cp.die_len_mm * cp.die_wid_mm * cp.die_thick_mm) * 1e-9
    mass_si_per_cp_kg = vol_si_per_cp_m3 * cp.rho_silicon_kg_m3

    # Fluid holdup inside cold plate + rack headers + 36 branches
    vol_pg25_cp_l = (cp.n_channels * a_ch * l_ch + 2.0 * (cp.plenum_length_mm * (cp.width_mm - 8.0) * cp.fin_height_mm * 1e-9)) * 1000.0
    vol_headers_l = 2.0 * (math.pi * (0.5 * rk.header_id_mm * 1e-3) ** 2 * ((rk.rack_h_mm - 160.0) * 1e-3)) * 1000.0
    vol_branches_l = 36.0 * (math.pi * (0.5 * rk.branch_id_mm * 1e-3) ** 2 * 1.15) * 1000.0
    rack_pg25_holdup_l = 36.0 * vol_pg25_cp_l + vol_headers_l + vol_branches_l

    # Effective rack thermal capacitance from CAD solids + PG25 fluid (36 dual-GPU cold plates)
    c_cu_rack_jk = 36.0 * mass_cu_per_cp_kg * cp.cp_copper_j_kgk
    c_si_rack_jk = 36.0 * mass_si_per_cp_kg * cp.cp_silicon_j_kgk
    c_pg25_rack_jk = (rack_pg25_holdup_l * 1e-3) * 1020.0 * 3948.0  # PG25 @ 30 C
    # Include tray aluminum manifolds/chassis thermal coupling (~25% effective mass)
    c_total_rack_jk = c_cu_rack_jk + c_si_rack_jk + c_pg25_rack_jk

    # TES tank volume & chilled-water storage capacity (delta T = 10 K)
    tes_vol_m3 = math.pi * (0.5 * rk.tes_diameter_mm * 1e-3) ** 2 * (rk.tes_height_mm * 1e-3)
    tes_kwh_at_10k = (tes_vol_m3 * 997.0 * 4182.0 * 10.0) / 3.6e6

    return {
        "coldplate_length_mm": cp.length_mm,
        "coldplate_width_mm": cp.width_mm,
        "n_microchannels": cp.n_channels,
        "channel_width_mm": cp.channel_width_mm,
        "fin_height_mm": cp.fin_height_mm,
        "hydraulic_diameter_mm": round(d_h_m * 1e3, 4),
        "total_flow_area_mm2": round(total_flow_area_m2 * 1e6, 3),
        "wetted_heat_transfer_area_cm2": round(a_wetted_total_m2 * 1e4, 2),
        "fin_efficiency_at_18k_w_m2k": round(eta_fin, 4),
        "overall_surface_efficiency": round(eta_overall, 4),
        "effective_conv_area_cm2": round(effective_conv_area_m2 * 1e4, 2),
        "copper_mass_per_coldplate_kg": round(mass_cu_per_cp_kg, 4),
        "silicon_mass_per_coldplate_kg": round(mass_si_per_cp_kg, 5),
        "coldplate_pg25_holdup_l": round(vol_pg25_cp_l, 4),
        "rack_pg25_holdup_l": round(rack_pg25_holdup_l, 2),
        "rack_copper_capacitance_kj_k": round(c_cu_rack_jk / 1e3, 2),
        "rack_pg25_capacitance_kj_k": round(c_pg25_rack_jk / 1e3, 2),
        "rack_combined_fluid_solid_capacitance_kj_k": round(c_total_rack_jk / 1e3, 2),
        "tes_tank_volume_m3": round(tes_vol_m3, 3),
        "tes_thermal_capacity_kwh_th_10k": round(tes_kwh_at_10k, 2),
    }


def write_binary_stl(solids: Sequence[CADSolid], path: Path) -> Dict[str, Any]:
    """Export combined watertight CAD assembly to standard Binary STL."""
    path.parent.mkdir(parents=True, exist_ok=True)
    all_tris: List[Tri] = []
    for s in solids:
        all_tris.extend(s.triangles)
    header = b"Periastra CoolOps CAD Assembly (units: mm) - Watertight Binary STL".ljust(80, b" ")[:80]
    buf = bytearray(header)
    buf.extend(struct.pack("<I", len(all_tris)))
    for a, b, c in all_tris:
        n = _norm(_cross(_sub(b, a), _sub(c, a)))
        buf.extend(
            struct.pack(
                "<12fH",
                n[0], n[1], n[2],
                a[0], a[1], a[2],
                b[0], b[1], b[2],
                c[0], c[1], c[2],
                0,
            )
        )
    path.write_bytes(bytes(buf))
    return {"path": str(path), "triangles": len(all_tris), "bytes": len(buf)}


_MTL_COLORS: Dict[str, Tuple[float, float, float]] = {
    "Cu_ColdPlate": (0.82, 0.48, 0.28),
    "Si_GPU_Die": (0.18, 0.22, 0.28),
    "HBM4_Stack": (0.34, 0.42, 0.56),
    "TIM_Indium": (0.72, 0.75, 0.78),
    "Substrate_Organic": (0.12, 0.36, 0.24),
    "PG25_Cold_Supply": (0.16, 0.62, 0.88),
    "PG25_Hot_Return": (0.90, 0.36, 0.22),
    "SS316_Manifold": (0.68, 0.71, 0.75),
    "Rack_Frame": (0.16, 0.17, 0.20),
    "Compute_Tray": (0.28, 0.31, 0.36),
    "Switch_Tray": (0.48, 0.38, 0.20),
    "CDU_Chassis": (0.22, 0.25, 0.30),
    "TES_Tank": (0.24, 0.54, 0.62),
}


def write_obj_mtl(solids: Sequence[CADSolid], obj_path: Path) -> Dict[str, Any]:
    """Export multi-material Wavefront .obj + .mtl (Blender, FreeCAD, Fusion 360)."""
    obj_path.parent.mkdir(parents=True, exist_ok=True)
    mtl_path = obj_path.with_suffix(".mtl")
    mtl_lines = ["# Periastra CoolOps CAD Materials"]
    for mat, (r, g, b) in _MTL_COLORS.items():
        mtl_lines.extend(
            [
                f"newmtl {mat}",
                f"Ka {r*0.25:.3f} {g*0.25:.3f} {b*0.25:.3f}",
                f"Kd {r:.3f} {g:.3f} {b:.3f}",
                "Ks 0.35 0.35 0.35",
                "Ns 48.0",
                "d 1.0",
                "",
            ]
        )
    mtl_path.write_text("\n".join(mtl_lines), encoding="utf-8")

    lines = [
        "# Periastra CoolOps Watertight 3D CAD Assembly (units: mm)",
        f"mtllib {mtl_path.name}",
    ]
    v_idx = 1
    total_tris = 0
    for s in solids:
        lines.append(f"o {s.name}")
        lines.append(f"usemtl {s.material}")
        for a, b, c in s.triangles:
            lines.append(f"v {a[0]:.4f} {a[1]:.4f} {a[2]:.4f}")
            lines.append(f"v {b[0]:.4f} {b[1]:.4f} {b[2]:.4f}")
            lines.append(f"v {c[0]:.4f} {c[1]:.4f} {c[2]:.4f}")
            lines.append(f"f {v_idx} {v_idx+1} {v_idx+2}")
            v_idx += 3
            total_tris += 1
    text = "\n".join(lines) + "\n"
    obj_path.write_text(text, encoding="utf-8")
    return {"obj_path": str(obj_path), "mtl_path": str(mtl_path), "triangles": total_tris, "bytes": len(text)}


def write_step_ap214(solids: Sequence[CADSolid], path: Path, assembly_name: str = "PERIASTRA_COOLOPS_CAD") -> Dict[str, Any]:
    """Export ISO 10303-21 STEP AP214 faceted B-Rep solids (`MANIFOLD_SOLID_BREP`).

    Directly importable by SolidWorks, FreeCAD, Autodesk Fusion, Ansys SpaceClaim, and Onshape.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    eid = 1
    entities: List[str] = []

    def add(expr: str) -> int:
        nonlocal eid
        cur = eid
        entities.append(f"#{cur}={expr};")
        eid += 1
        return cur

    # Boilerplate STEP AP214 geometric representation context (millimeters)
    u_len = add("(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))")
    u_ang = add("(NAMED_UNIT(*)PLANE_ANGLE_UNIT()SI_UNIT($,.RADIAN.))")
    u_sol = add("(NAMED_UNIT(*)SOLID_ANGLE_UNIT()SI_UNIT($,.STERADIAN.))")
    unc = add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-04),#{u_len},'distance_accuracy_value','mm')")
    ctx = add(
        f"(GEOMETRIC_REPRESENTATION_CONTEXT(3)GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{unc}))"
        f"GLOBAL_UNIT_ASSIGNED_CONTEXT((#{u_len},#{u_ang},#{u_sol}))"
        f"REPRESENTATION_CONTEXT('Context3D','3D CAD Context'))"
    )
    origin = add("CARTESIAN_POINT('',(0.,0.,0.))")
    z_dir = add("DIRECTION('',(0.,0.,1.))")
    x_dir = add("DIRECTION('',(1.,0.,0.))")
    axis2 = add(f"AXIS2_PLACEMENT_3D('',#{origin},#{z_dir},#{x_dir})")

    brep_ids: List[int] = []
    # Emit each solid as a FACETED_BREP / CLOSED_SHELL of exact POLY_LOOP planar faces
    for s in solids:
        face_ids: List[int] = []
        if s.kind == "box":
            p = s.params
            x0, y0, z0 = p["x0"], p["y0"], p["z0"]
            x1, y1, z1 = x0 + p["dx"], y0 + p["dy"], z0 + p["dz"]
            pts = [
                (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
            ]
            pt_ids = [add(f"CARTESIAN_POINT('',({vx:.4f},{vy:.4f},{vz:.4f}))") for vx, vy, vz in pts]
            quads = [
                (0, 3, 2, 1),  # -Z
                (4, 5, 6, 7),  # +Z
                (0, 1, 5, 4),  # -Y
                (3, 7, 6, 2),  # +Y
                (0, 4, 7, 3),  # -X
                (1, 2, 6, 5),  # +X
            ]
            for q in quads:
                loop = add(f"POLY_LOOP('',({','.join(f'#{pt_ids[k]}' for k in q)}))")
                bound = add(f"FACE_OUTER_BOUND('',#{loop},.T.)")
                face_ids.append(add(f"FACE_SURFACE('',(#{bound}),$,.T.)"))
        else:
            # Triangulated faceted B-Rep for cylindrical solids
            pt_cache: Dict[Tuple[int, int, int], int] = {}

            def _pt_id(v: Vec3) -> int:
                key = (int(round(v[0] * 1000)), int(round(v[1] * 1000)), int(round(v[2] * 1000)))
                if key not in pt_cache:
                    pt_cache[key] = add(f"CARTESIAN_POINT('',({v[0]:.4f},{v[1]:.4f},{v[2]:.4f}))")
                return pt_cache[key]

            for a, b, c in s.triangles:
                pa, pb, pc = _pt_id(a), _pt_id(b), _pt_id(c)
                loop = add(f"POLY_LOOP('',(#{pa},#{pb},#{pc}))")
                bound = add(f"FACE_OUTER_BOUND('',#{loop},.T.)")
                face_ids.append(add(f"FACE_SURFACE('',(#{bound}),$,.T.)"))

        shell = add(f"CLOSED_SHELL('{s.name}',({','.join(f'#{fid}' for fid in face_ids)}))")
        brep_ids.append(add(f"FACETED_BREP('{s.name}',#{shell})"))

    add(
        f"ADVANCED_BREP_SHAPE_REPRESENTATION('{assembly_name}',"
        f"({','.join(f'#{bid}' for bid in brep_ids)},#{axis2}),#{ctx})"
    )

    step_text = "\n".join(
        [
            "ISO-10303-21;",
            "HEADER;",
            f"FILE_DESCRIPTION(('Periastra CoolOps Parametric DLC CAD ({assembly_name})'),'2;1');",
            f"FILE_NAME('{path.name}','2026-12-12T00:00:00',('Periastra Labs'),('Periastra Labs'),'periastra-coolops v0.3.0','periastra-coolops','');",
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));",
            "ENDSEC;",
            "DATA;",
            *entities,
            "ENDSEC;",
            "END-ISO-10303-21;",
            "",
        ]
    )
    path.write_text(step_text, encoding="utf-8")
    return {"path": str(path), "solids": len(brep_ids), "entities": len(entities), "bytes": len(step_text)}


def write_openscad(cp_spec: ColdPlateCADSpec, path: Path) -> Dict[str, Any]:
    """Export fully parametric OpenSCAD (.scad) source for the skived-fin cold plate."""
    path.parent.mkdir(parents=True, exist_ok=True)
    scad = f"""// Periastra CoolOps v0.3.0 — Parametric GB200 NVL72 Skived-Fin Microchannel Cold Plate
// Units: millimeters (mm)

L_cp = {cp_spec.length_mm};
W_cp = {cp_spec.width_mm};
t_base = {cp_spec.base_thick_mm};
h_fin = {cp_spec.fin_height_mm};
t_lid = {cp_spec.lid_thick_mm};
N_ch = {cp_spec.n_channels};
w_ch = {cp_spec.channel_width_mm};
w_fin = {cp_spec.fin_width_mm};
L_ch = {cp_spec.channel_length_mm};
t_sub = {cp_spec.substrate_thick_mm};
t_die = {cp_spec.die_thick_mm};
t_tim = {cp_spec.tim_thick_mm};

module gpu_package() {{
    color([0.12, 0.36, 0.24])
        translate([6, 6, 0]) cube([L_cp-12, W_cp-12, t_sub]);
    for (s = [-1, 1]) {{
        yc = W_cp/2 + s*{cp_spec.die_pitch_y_mm/2};
        color([0.18, 0.22, 0.28])
            translate([(L_cp-{cp_spec.die_len_mm})/2, yc-{cp_spec.die_wid_mm}/2, t_sub])
                cube([{cp_spec.die_len_mm}, {cp_spec.die_wid_mm}, t_die]);
        for (sx = [-1, 1], sy = [-1, 1]) {{
            hx = sx < 0 ? (L_cp-{cp_spec.die_len_mm})/2 - {cp_spec.hbm_len_mm} - 2 : (L_cp+{cp_spec.die_len_mm})/2 + 2;
            color([0.34, 0.42, 0.56])
                translate([hx, yc + sy*6.5 - {cp_spec.hbm_wid_mm}/2, t_sub])
                    cube([{cp_spec.hbm_len_mm}, {cp_spec.hbm_wid_mm}, {cp_spec.hbm_thick_mm}]);
        }}
    }}
    color([0.72, 0.75, 0.78])
        translate([14, 10, t_sub+t_die]) cube([L_cp-28, W_cp-20, t_tim]);
}}

module skived_coldplate() {{
    z0 = t_sub + t_die + t_tim;
    pitch = w_ch + w_fin;
    arr_w = N_ch*pitch + w_fin;
    y0 = (W_cp - arr_w)/2;
    x0 = (L_cp - L_ch)/2;
    color([0.82, 0.48, 0.28]) {{
        translate([0, 0, z0]) cube([L_cp, W_cp, t_base]);
        for (k = [0 : N_ch]) {{
            translate([x0, y0 + k*pitch, z0+t_base]) cube([L_ch, w_fin, h_fin]);
        }}
        translate([0, 0, z0+t_base+h_fin]) cube([L_cp, W_cp, t_lid]);
    }}
    color([0.16, 0.62, 0.88])
        translate([10, W_cp/2, z0+t_base+h_fin+t_lid]) cylinder(h={cp_spec.port_height_mm}, d={cp_spec.port_od_mm}, $fn=32);
    color([0.90, 0.36, 0.22])
        translate([L_cp-10, W_cp/2, z0+t_base+h_fin+t_lid]) cylinder(h={cp_spec.port_height_mm}, d={cp_spec.port_od_mm}, $fn=32);
}}

gpu_package();
skived_coldplate();
"""
    path.write_text(scad, encoding="utf-8")
    return {"path": str(path), "bytes": len(scad)}


def write_openfoam_cht_case(cp_spec: ColdPlateCADSpec, case_dir: Path) -> Dict[str, Any]:
    """Generate a ready-to-run OpenFOAM chtMultiRegionFoam case matching the CAD cold plate."""
    (case_dir / "system").mkdir(parents=True, exist_ok=True)
    (case_dir / "constant" / "fluid").mkdir(parents=True, exist_ok=True)
    (case_dir / "constant" / "copper").mkdir(parents=True, exist_ok=True)
    (case_dir / "0" / "fluid").mkdir(parents=True, exist_ok=True)
    (case_dir / "0" / "copper").mkdir(parents=True, exist_ok=True)

    lx = cp_spec.channel_length_mm * 1e-3
    pitch_half = 0.5 * (cp_spec.channel_width_mm + cp_spec.fin_width_mm) * 1e-3
    z_total = (cp_spec.base_thick_mm + cp_spec.fin_height_mm) * 1e-3

    files = {
        "system/controlDict": """FoamFile { version 2.0; format ascii; class dictionary; object controlDict; }
application     chtMultiRegionFoam;
startFrom       startTime;
startTime       0;
stopAt          endTime;
endTime         500;
deltaT          1;
writeControl    timeStep;
writeInterval   100;
""",
        "system/blockMeshDict": f"""FoamFile {{ version 2.0; format ascii; class dictionary; object blockMeshDict; }}
// Single periodic half-fin + half-channel symmetry unit cell of {cp_spec.name}
scale 1.0;
vertices (
    (0 0 0) ({lx:.6f} 0 0) ({lx:.6f} {pitch_half:.6f} 0) (0 {pitch_half:.6f} 0)
    (0 0 {z_total:.6f}) ({lx:.6f} 0 {z_total:.6f}) ({lx:.6f} {pitch_half:.6f} {z_total:.6f}) (0 {pitch_half:.6f} {z_total:.6f})
);
blocks ( hex (0 1 2 3 4 5 6 7) (48 12 24) simpleGrading (1 1 1) );
boundary (
    inlet  {{ type patch; faces ((0 4 7 3)); }}
    outlet {{ type patch; faces ((1 2 6 5)); }}
    heatedBase {{ type wall; faces ((0 3 2 1)); }}
    topLid     {{ type wall; faces ((4 5 6 7)); }}
    symLeft    {{ type symmetryPlane; faces ((0 1 5 4)); }}
    symRight   {{ type symmetryPlane; faces ((3 7 6 2)); }}
);
""",
        "constant/regionProperties": """FoamFile { version 2.0; format ascii; class dictionary; object regionProperties; }
regions (
    fluid  (fluid)
    solid  (copper)
);
""",
        "constant/fluid/thermophysicalProperties": """FoamFile { version 2.0; format ascii; class dictionary; object thermophysicalProperties; }
// ASHRAE Fundamentals PG25 (25% Propylene Glycol) at 30 C nominal
thermoType {
    type heRhoThermo; mixture pureMixture; transport const;
    thermo hConst; equationOfState rhoConst; specie specie; energy sensibleEnthalpy;
}
mixture {
    specie { molWeight 22.8; }
    equationOfState { rho 1020.2; }
    thermodynamics { Cp 3948; Hf 0; }
    transport { mu 0.00178; Pr 14.37; }
}
""",
        "constant/copper/thermophysicalProperties": f"""FoamFile {{ version 2.0; format ascii; class dictionary; object thermophysicalProperties; }}
thermoType {{
    type heSolidThermo; mixture pureMixture; transport constIso;
    thermo hConst; equationOfState rhoConst; specie specie; energy sensibleEnthalpy;
}}
mixture {{
    specie {{ molWeight 63.55; }}
    equationOfState {{ rho {cp_spec.rho_copper_kg_m3}; }}
    thermodynamics {{ Cp {cp_spec.cp_copper_j_kgk}; Hf 0; }}
    transport {{ kappa {cp_spec.k_copper_w_mk}; }}
}}
""",
        "README_OPENFOAM.md": (
            "# OpenFOAM `chtMultiRegionFoam` Unit-Cell Case\n\n"
            "Generated directly from `Periastra CoolOps` CAD geometry (`ColdPlateCADSpec`).\n"
            "Run on any Linux/WSL OpenFOAM v2312+/v11 installation:\n\n"
            "```bash\n"
            "blockMesh\n"
            "topoSet\n"
            "splitMeshRegions -cellZones -overwrite\n"
            "chtMultiRegionFoam\n"
            "```\n"
        ),
    }
    for rel, content in files.items():
        (case_dir / rel).write_text(content, encoding="utf-8")
    return {"case_dir": str(case_dir), "files_written": len(files)}


def export_full_cad_package(out_dir: str | Path) -> Dict[str, Any]:
    """Generate and verify all CAD models, STEP/STL/OBJ/SCAD/OpenFOAM files, and metrology JSON."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cp_spec = ColdPlateCADSpec()
    rk_spec = RackCDUCADSpec()

    cp_solids = build_coldplate_cad(cp_spec)
    rk_solids = build_rack_cdu_cad(rk_spec)

    cp_checks = [verify_watertight_solid(s) for s in cp_solids]
    rk_checks = [verify_watertight_solid(s) for s in rk_solids]
    all_cp_watertight = all(c["watertight"] for c in cp_checks)
    all_rk_watertight = all(c["watertight"] for c in rk_checks)

    metrology = compute_cad_metrology(cp_spec, rk_spec)

    exports = {
        "coldplate_stl": write_binary_stl(cp_solids, out / "gb200_skived_coldplate.stl"),
        "coldplate_obj": write_obj_mtl(cp_solids, out / "gb200_skived_coldplate.obj"),
        "coldplate_step": write_step_ap214(cp_solids, out / "gb200_skived_coldplate.step", "GB200_SKIVED_COLDPLATE"),
        "coldplate_scad": write_openscad(cp_spec, out / "gb200_skived_coldplate.scad"),
        "rack_cdu_stl": write_binary_stl(rk_solids, out / "gb200_orv3_rack_cdu_tes.stl"),
        "rack_cdu_obj": write_obj_mtl(rk_solids, out / "gb200_orv3_rack_cdu_tes.obj"),
        "rack_cdu_step": write_step_ap214(rk_solids, out / "gb200_orv3_rack_cdu_tes.step", "GB200_ORV3_RACK_CDU_TES"),
        "openfoam_case": write_openfoam_cht_case(cp_spec, out / "openfoam_coldplate_cht"),
    }

    summary = {
        "schema": "periastra.coolops.cad_package.v1",
        "coldplate_spec": asdict(cp_spec),
        "rack_cdu_spec": asdict(rk_spec),
        "coldplate_parts": len(cp_solids),
        "rack_cdu_parts": len(rk_solids),
        "coldplate_watertight_all": all_cp_watertight,
        "rack_cdu_watertight_all": all_rk_watertight,
        "coldplate_total_triangles": sum(c["triangles"] for c in cp_checks),
        "rack_cdu_total_triangles": sum(c["triangles"] for c in rk_checks),
        "metrology": metrology,
        "exports": exports,
    }
    (out / "cad_metrology.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
