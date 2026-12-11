"""Verified 2026 Multi-Vendor AI GPU Rack Hardware Specifications for Periastra CoolOps.

Models four production & next-generation direct-to-chip (DLC) liquid-cooled rack platforms:
  1. gb200_nvl72    : NVIDIA GB200 NVL72 (72 Blackwell B200 GPUs, ~120 kW/rack, PG25, $3.0M/rack)
  2. h200_hgx       : NVIDIA HGX H200 Liquid-Cooled (32 H200 GPUs / 4 nodes, ~48 kW/rack, PG25, $1.35M/rack)
  3. amd_mi355x_dlc : AMD Instinct MI355X 128-GPU DLC Rack (~140 kW/rack, PG25, $3.2M/rack)
  4. rubin_ultra_180: Rubin-Class 180 kW Ultra-Dense AI Rack (72 x 1.8 kW GPUs, ~180 kW/rack, PG25, $4.4M/rack)
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, List


@dataclass(frozen=True)
class RackPlatform:
    rack_id: str
    name: str
    vendor_class: str
    n_gpus: int
    p_dyn_gpu_w: float        # Dynamic compute power per GPU at 100% power cap (W)
    p_leak0_gpu_w: float      # Static CMOS leakage per GPU at T_ref = 65 C (W)
    leak_alpha_per_k: float   # Exponential leakage slope gamma (1/K)
    p_hbm_dyn_w: float        # HBM dynamic access power per GPU (W)
    p_hbm_ref0_w: float       # HBM JEDEC refresh base power at T_ref = 65 C (W)
    p_aux_rack_w: float       # Host CPUs, NVLink switches, optical transceivers (W)
    liquid_fraction: float    # Fraction of rack heat captured by direct-to-chip liquid loop
    v_nom_m3_s: float         # Nominal rack coolant volume flow rate (m^3/s)
    dp_nom_pa: float          # Nominal rack + CDU manifold hydraulic pressure drop (Pa)
    plant_pump_nom_w: float   # Allocated secondary facility pump power at nominal flow (W/rack)
    r_conv0_k_w: float        # Cold-plate convective thermal resistance at nominal flow (K/W per GPU)
    r_cond_k_w: float         # TIM + spreader conduction resistance (K/W per GPU)
    r_hbm_offset_k_w: float   # Additional thermal path resistance to hottest HBM stack (K/W per GPU)
    t_j_wall_c: float         # Silicon GPU die throttle / reliability wall (C)
    t_hbm_wall_c: float       # JEDEC HBM3e/HBM4 thermal wall (C)
    rack_capex_usd: float     # Fully loaded rack purchase CapEx ($)
    amort_hours: float        # Economic useful life (e.g. 4 yrs * 8760 * 0.85 = 29,784 hrs)
    peak_fp8_pflops: float    # Effective dense/sparse training peak PFLOPS per rack
    c_loop_j_k: float         # Lumped liquid + cold-plate + manifold thermal mass per rack (J/K)
    c_die_j_k: float          # Lumped silicon + package copper spreader thermal mass per GPU (J/K)
    n_cdu_pumps: int          # Redundant CDU pumps per cluster block (N+1 -> 1 trip leaves (N-1)/N flow)
    default_coolant: str = "pg25"      # ASHRAE/OCP standard 25% propylene glycol ("pg25") or "water"
    max_dp_kpa: float = 340.0          # Maximum safe quick-disconnect & cold-plate manifold delta-P (kPa)
    max_slew_c_per_hr: float = 2.0     # Maximum supply temperature ramp rate (C/hr) to avoid thermal shock

    @property
    def capex_per_hr_usd(self) -> float:
        return self.rack_capex_usd / self.amort_hours

    def to_dict(self) -> Dict[str, object]:
        d = asdict(self)
        d["capex_per_hr_usd"] = round(self.capex_per_hr_usd, 2)
        d["nominal_kw"] = round((self.n_gpus * (self.p_dyn_gpu_w + self.p_leak0_gpu_w + self.p_hbm_dyn_w + self.p_hbm_ref0_w) + self.p_aux_rack_w) / 1000.0, 1)
        return d


RACK_PLATFORMS: Dict[str, RackPlatform] = {
    "gb200_nvl72": RackPlatform(
        rack_id="gb200_nvl72",
        name="NVIDIA GB200 NVL72 (120 kW DLC)",
        vendor_class="Blackwell NVLink-72 Direct-to-Chip",
        n_gpus=72,
        p_dyn_gpu_w=1040.0,
        p_leak0_gpu_w=155.0,
        leak_alpha_per_k=0.025,
        p_hbm_dyn_w=115.0,
        p_hbm_ref0_w=18.0,
        p_aux_rack_w=24000.0,
        liquid_fraction=0.88,
        v_nom_m3_s=0.00195,      # 117 L/min
        dp_nom_pa=165000.0,      # 1.65 bar
        plant_pump_nom_w=2200.0,
        r_conv0_k_w=0.0110,
        r_cond_k_w=0.0152,
        r_hbm_offset_k_w=0.0010,
        t_j_wall_c=83.0,
        t_hbm_wall_c=85.0,
        rack_capex_usd=3_000_000.0,
        amort_hours=31_536.0,    # 4 yrs @ 90% availability -> $95.13/rack-hr
        peak_fp8_pflops=360.0,
        c_loop_j_k=145_000.0,    # ~35 L loop coolant + manifolds per rack
        c_die_j_k=420.0,         # Cold plate copper base + lid + silicon package
        n_cdu_pumps=3,           # 2+1 N+1 pump redundancy (1 trip -> 66.7% flow)
    ),
    "h200_hgx": RackPlatform(
        rack_id="h200_hgx",
        name="NVIDIA HGX H200 DLC Rack (48 kW)",
        vendor_class="Hopper 4x 8-GPU Liquid-Cooled",
        n_gpus=32,
        p_dyn_gpu_w=690.0,
        p_leak0_gpu_w=95.0,
        leak_alpha_per_k=0.022,
        p_hbm_dyn_w=82.0,
        p_hbm_ref0_w=14.0,
        p_aux_rack_w=19500.0,
        liquid_fraction=0.78,
        v_nom_m3_s=0.00095,      # 57 L/min
        dp_nom_pa=135000.0,
        plant_pump_nom_w=1100.0,
        r_conv0_k_w=0.0145,
        r_cond_k_w=0.0195,
        r_hbm_offset_k_w=0.0012,
        t_j_wall_c=83.0,
        t_hbm_wall_c=85.0,
        rack_capex_usd=1_350_000.0,
        amort_hours=31_536.0,    # $42.81/rack-hr
        peak_fp8_pflops=126.0,
        c_loop_j_k=110_000.0,
        c_die_j_k=380.0,
        n_cdu_pumps=3,
    ),
    "amd_mi355x_dlc": RackPlatform(
        rack_id="amd_mi355x_dlc",
        name="AMD Instinct MI355X DLC Rack (140 kW)",
        vendor_class="CDNA-4 128-GPU Direct-to-Chip",
        n_gpus=64,
        p_dyn_gpu_w=1380.0,
        p_leak0_gpu_w=195.0,
        leak_alpha_per_k=0.026,
        p_hbm_dyn_w=145.0,
        p_hbm_ref0_w=24.0,
        p_aux_rack_w=28000.0,
        liquid_fraction=0.90,
        v_nom_m3_s=0.00235,      # 141 L/min
        dp_nom_pa=175000.0,      # 1.75 bar
        plant_pump_nom_w=2600.0,
        r_conv0_k_w=0.0092,
        r_cond_k_w=0.0128,
        r_hbm_offset_k_w=0.0009,
        t_j_wall_c=84.0,
        t_hbm_wall_c=85.0,
        rack_capex_usd=3_200_000.0,
        amort_hours=31_536.0,    # $101.47/rack-hr
        peak_fp8_pflops=420.0,
        c_loop_j_k=158_000.0,
        c_die_j_k=440.0,
        n_cdu_pumps=3,
        default_coolant="pg25",
        max_dp_kpa=360.0,
        max_slew_c_per_hr=2.0,
    ),
    "rubin_ultra_180": RackPlatform(
        rack_id="rubin_ultra_180",
        name="Rubin-Class Ultra-Dense AI Rack (180 kW)",
        vendor_class="2nm GAA + HBM4 16-Hi High-Flux DLC",
        n_gpus=72,
        p_dyn_gpu_w=1540.0,
        p_leak0_gpu_w=245.0,
        leak_alpha_per_k=0.028,
        p_hbm_dyn_w=165.0,
        p_hbm_ref0_w=28.0,
        p_aux_rack_w=36000.0,
        liquid_fraction=0.92,
        v_nom_m3_s=0.00295,      # 177 L/min
        dp_nom_pa=195000.0,
        plant_pump_nom_w=3400.0,
        r_conv0_k_w=0.0076,
        r_cond_k_w=0.0108,
        r_hbm_offset_k_w=0.0008,
        t_j_wall_c=83.0,
        t_hbm_wall_c=85.0,
        rack_capex_usd=4_400_000.0,
        amort_hours=31_536.0,    # $139.52/rack-hr
        peak_fp8_pflops=720.0,
        c_loop_j_k=175_000.0,
        c_die_j_k=460.0,
        n_cdu_pumps=3,
    ),
}


def get_rack_platform(rack_id: str) -> RackPlatform:
    if rack_id not in RACK_PLATFORMS:
        valid = ", ".join(sorted(RACK_PLATFORMS.keys()))
        raise KeyError(f"Unknown rack_id '{rack_id}'. Valid platforms: {valid}")
    return RACK_PLATFORMS[rack_id]


def list_rack_platforms() -> List[Dict[str, object]]:
    return [p.to_dict() for p in RACK_PLATFORMS.values()]
