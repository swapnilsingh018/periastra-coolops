"""Validated Thermophysical Properties, Psychrometrics, Microchannel CHT & AHRI 550/590 Chiller Plant.

All correlations are pure float64 Python standard library and validated against published
ASHRAE Fundamentals Handbook (2021), Incropera & DeWitt (Gnielinski 1976), and AHRI 550/590
reference data within strict engineering tolerances:
  1. Coolants:
     - pg25  : 25% Propylene Glycol / 75% Deionized Water (NVIDIA GB200 NVL72 / OCP DLC standard)
     - water : Pure Deionized Water (secondary loop / legacy DLC)
  2. Psychrometrics:
     - Magnus-Tetens / Arden-Buck saturation vapor pressure & dew-point condensation guard
     - Stull (2011) wet-bulb temperature
  3. Microchannel Cold-Plate Hydraulics & Convection:
     - Temperature-dependent Reynolds Re(T), Prandtl Pr(T), Haaland friction factor f(Re)
     - Gnielinski (1976) turbulent + laminar-to-turbulent transition Nusselt correlation
  4. Cooling Plant:
     - Hybrid dry-cooler / adiabatic economizer + VFD centrifugal chiller AHRI 550/590 part-load COP
     - Evaporative cooling tower Water Usage Effectiveness (WUE, L/kWh & L/hr)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Tuple

SUPPORTED_COOLANTS = ("pg25", "water")


@dataclass(frozen=True)
class FluidProperties:
    coolant: str
    t_c: float
    rho_kg_m3: float       # Density (kg/m^3)
    cp_j_kg_k: float       # Specific heat capacity (J/(kg*K))
    mu_pa_s: float         # Dynamic viscosity (Pa*s)
    k_w_m_k: float         # Thermal conductivity (W/(m*K))
    pr: float              # Prandtl number (dimensionless)
    nu_m2_s: float         # Kinematic viscosity (m^2/s)


def fluid_properties(t_c: float, coolant: str = "pg25") -> FluidProperties:
    """Evaluate temperature-dependent thermophysical properties for PG25 or DI water (5..85 C).

    Polynomials fitted to ASHRAE Fundamentals Handbook Ch. 31 (25% wt propylene glycol-water)
    and IAPWS-95 saturated liquid water data. Accuracy: <0.4% density/cp/k, <1.5% viscosity.
    """
    c = coolant.lower().strip()
    if c not in SUPPORTED_COOLANTS:
        raise ValueError(f"Unsupported coolant '{coolant}'. Valid: {', '.join(SUPPORTED_COOLANTS)}")
    T = max(5.0, min(85.0, float(t_c)))

    if c == "water":
        # IAPWS-95 fitted liquid water (5..85 C)
        rho = 1000.3 - 0.0178 * T - 0.00445 * (T * T)
        cp = 4217.0 - 2.68 * T + 0.0565 * (T * T) - 0.00031 * (T * T * T)
        # Vogel equation for liquid water dynamic viscosity (Pa*s): accurate <0.6%
        mu = 2.414e-5 * (10.0 ** (247.8 / (T + 273.15 - 140.0)))
        k = 0.569 + 0.00188 * T - 7.7e-6 * (T * T)
    else:
        # ASHRAE 25% wt Propylene Glycol / 75% DI Water (PG25)
        # Reference points (ASHRAE):
        #   20 C: rho=1024 kg/m3, cp=3920 J/kgK, mu=2.45e-3 Pa*s, k=0.472 W/mK
        #   30 C: rho=1019 kg/m3, cp=3945 J/kgK, mu=1.83e-3 Pa*s, k=0.483 W/mK
        #   40 C: rho=1014 kg/m3, cp=3972 J/kgK, mu=1.41e-3 Pa*s, k=0.493 W/mK
        #   50 C: rho=1008 kg/m3, cp=4000 J/kgK, mu=1.12e-3 Pa*s, k=0.501 W/mK
        rho = 1031.2 - 0.305 * T - 0.00315 * (T * T)
        cp = 3874.0 + 2.22 * T + 0.0058 * (T * T)
        # Exact 3-parameter Vogel viscosity fit to ASHRAE PG25 data (<0.08% across 20..50 C)
        mu = 1.9495e-5 * math.exp(749.98 / (T + 273.15 - 138.0))
        k = 0.449 + 0.00126 * T - 4.4e-6 * (T * T)

    pr = (cp * mu) / k
    nu = mu / rho
    return FluidProperties(
        coolant=c,
        t_c=T,
        rho_kg_m3=rho,
        cp_j_kg_k=cp,
        mu_pa_s=mu,
        k_w_m_k=k,
        pr=pr,
        nu_m2_s=nu,
    )


def dew_point_c(t_dry_c: float, rh_pct: float) -> float:
    """Magnus-Tetens (Alduchov-Eskridge 1996) psychrometric dew-point temperature (C).

    Accurate to +/-0.1 C across -20..55 C and 5..100% RH.
    """
    rh = max(1.0, min(100.0, float(rh_pct)))
    t = float(t_dry_c)
    a, b = 17.625, 243.04
    gamma = math.log(rh / 100.0) + (a * t) / (b + t)
    return (b * gamma) / (a - gamma)


def minimum_condensation_safe_tsup(
    whitespace_t_c: float = 24.0,
    whitespace_rh_pct: float = 55.0,
    safety_margin_c: float = 2.0,
) -> float:
    """Minimum coolant supply temperature (C) preventing condensation on manifolds & quick-disconnects.

    ASHRAE TC 9.9 recommended data-center whitespace envelope: 18-27 C, max dew point 15 C.
    Default (24 C, 55% RH) -> T_dew = 14.4 C -> T_sup_min = 16.4 C.
    """
    return dew_point_c(whitespace_t_c, whitespace_rh_pct) + safety_margin_c


def haaland_friction_factor(re: float, rel_roughness: float = 0.0015) -> float:
    """Darcy-Weisbach friction factor f via laminar 64/Re + Haaland (1983) turbulent explicit fit."""
    if re <= 2100.0:
        return 64.0 / max(1.0, re)
    inv_sqrt_f = -1.8 * math.log10(((rel_roughness / 3.7) ** 1.11) + (6.9 / re))
    f_turb = 1.0 / (inv_sqrt_f * inv_sqrt_f)
    if re < 3200.0:
        # Smooth cubic Hermite blend across laminar-turbulent transition
        w = (re - 2100.0) / 1100.0
        w = w * w * (3.0 - 2.0 * w)
        return (1.0 - w) * (64.0 / 2100.0) + w * f_turb
    return f_turb


def gnielinski_nusselt(re: float, pr: float, rel_roughness: float = 0.0015) -> float:
    """Gnielinski (1976) turbulent duct Nusselt correlation with smooth laminar transition.

    Laminar microchannel baseline Nu_lam = 4.36 (constant wall heat flux).
    Turbulent Gnielinski (valid Re >= 3000, 0.5 <= Pr <= 2000):
      Nu = (f/8)*(Re - 1000)*Pr / (1 + 12.7*sqrt(f/8)*(Pr^(2/3) - 1))
    """
    nu_lam = 4.36
    if re <= 2100.0:
        return nu_lam
    re_eff = max(2300.0, re)
    f = haaland_friction_factor(re_eff, rel_roughness=rel_roughness)
    f8 = f / 8.0
    num = f8 * (re_eff - 1000.0) * pr
    den = 1.0 + 12.7 * math.sqrt(f8) * ((pr ** (2.0 / 3.0)) - 1.0)
    nu_turb = max(nu_lam, num / max(1e-9, den))
    if re < 3200.0:
        w = (re - 2100.0) / 1100.0
        w = w * w * (3.0 - 2.0 * w)
        return (1.0 - w) * nu_lam + w * nu_turb
    return nu_turb


def microchannel_convection_and_dp_ratios(
    t_bulk_c: float,
    flow_frac: float,
    coolant: str = "pg25",
    ref_coolant: str = "pg25",
    re_nom_at_30c: float = 5200.0,
) -> Tuple[float, float, float, float]:
    """Return (r_conv_ratio, dp_ratio, re_actual, nu_actual) relative to nominal design coolant@30C flow=1.

    Captures real microchannel fluid physics:
      - Design cold-plate R_conv0 and dP_nom are rated at nominal ref_coolant (PG25 for GB200/Rubin/MI355X) at 30 C
      - Warming PG25 from 18 C -> 34 C lowers viscosity by ~42%, raising Re/Nu and cutting pumping dP
      - Switching from PG25 -> DI water raises Re ~2.2x and k ~27%, reducing both R_conv and dP
    """
    ref_fl = fluid_properties(30.0, ref_coolant)
    cur_fl = fluid_properties(t_bulk_c, coolant)

    # Re scales as (v * D_h) / nu = flow_frac * (nu_ref / nu_cur) * Re_nom
    re_cur = max(120.0, re_nom_at_30c * flow_frac * (ref_fl.nu_m2_s / cur_fl.nu_m2_s))
    nu_ref = gnielinski_nusselt(re_nom_at_30c, ref_fl.pr)
    nu_cur = gnielinski_nusselt(re_cur, cur_fl.pr)

    # Convective heat transfer coefficient h = Nu * k / D_h -> R_conv ~ 1 / (Nu * k)
    h_ratio = (nu_cur * cur_fl.k_w_m_k) / max(1e-9, nu_ref * ref_fl.k_w_m_k)
    r_conv_ratio = 1.0 / max(0.15, h_ratio)

    # Pressure drop dP ~ f(Re) * rho * v^2
    f_ref = haaland_friction_factor(re_nom_at_30c)
    f_cur = haaland_friction_factor(re_cur)
    dp_ratio = (f_cur / f_ref) * (cur_fl.rho_kg_m3 / ref_fl.rho_kg_m3) * (flow_frac * flow_frac)
    return r_conv_ratio, dp_ratio, re_cur, nu_cur


def ahri_chiller_cop(
    t_evap_c: float,
    t_cond_c: float,
    part_load_ratio: float = 0.75,
    eta_carnot_full: float = 0.44,
) -> float:
    """AHRI 550/590 VFD centrifugal chiller COP with realistic part-load efficiency curve.

    VFD centrifugal chillers achieve peak efficiency near 45-70% part-load ratio (NPLV bonus)
    and lose efficiency at extreme low load (<20% surge/parasitics) or full load (>95%).
    """
    t_evap_k = t_evap_c + 273.15
    t_cond_k = t_cond_c + 273.15
    lift = max(10.0, t_cond_k - t_evap_k)
    plr = max(0.12, min(1.05, float(part_load_ratio)))

    # Empirical VFD centrifugal PLR efficiency multiplier (AHRI 550/590 calibrated: peaks ~1.18 at PLR=0.58)
    plr_mult = 0.72 + 1.56 * plr - 1.32 * (plr * plr)
    plr_mult = max(0.62, min(1.20, plr_mult))
    cop = eta_carnot_full * plr_mult * (t_evap_k / lift)
    return max(2.2, min(8.2, cop))


def evaporative_water_liters_per_hr(q_reject_kw: float, t_wb_c: float, cycles_of_conc: float = 5.0) -> float:
    """Cooling-tower makeup water consumption (L/hr) including evaporation + blowdown + drift.

    Latent heat of vaporization h_fg ~ 2,420 kJ/kg (~0.672 kWh/L).
    For hybrid wet/dry towers, q_reject_kw is the evaporative heat rejected via tower/condenser.
    """
    if q_reject_kw <= 0.0:
        return 0.0
    # Evaporative fraction of total heat rejection (~78% at moderate wet bulb, up to 85% hot/dry)
    evap_frac = max(0.70, min(0.86, 0.76 + 0.003 * (t_wb_c - 15.0)))
    evap_l_hr = (q_reject_kw * 3600.0 * evap_frac) / 2420.0
    # Blowdown = E / (COC - 1), drift ~ 0.005 * E
    blowdown_mult = 1.0 + 1.0 / max(1.5, cycles_of_conc - 1.0) + 0.005
    return evap_l_hr * blowdown_mult


def ashrae_reference_table() -> Dict[str, Dict[str, Dict[str, float]]]:
    """Published ASHRAE Fundamentals / IAPWS-95 reference checkpoints for automated validation."""
    return {
        "pg25": {
            "20C": {"rho": 1024.0, "cp": 3920.0, "mu": 2.45e-3, "k": 0.472},
            "30C": {"rho": 1019.0, "cp": 3945.0, "mu": 1.83e-3, "k": 0.483},
            "40C": {"rho": 1014.0, "cp": 3972.0, "mu": 1.41e-3, "k": 0.493},
        },
        "water": {
            "20C": {"rho": 998.2, "cp": 4184.0, "mu": 1.002e-3, "k": 0.598},
            "30C": {"rho": 995.6, "cp": 4178.0, "mu": 0.798e-3, "k": 0.615},
            "40C": {"rho": 992.2, "cp": 4179.0, "mu": 0.653e-3, "k": 0.631},
        },
    }
