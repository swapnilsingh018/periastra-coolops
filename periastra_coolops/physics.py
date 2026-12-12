"""Coupled Nonlinear Thermal-Hydraulic-Silicon-Plant Physics & 180s N+1 Fault Transient Solver.

Governing coupled physical laws (pure float64, zero external dependencies):
  1. Silicon CMOS Leakage + JEDEC HBM4 2^(dT/10) Self-Heating Fixed-Point / Damped Newton:
       P_leak(T_j)   = P_leak0 * exp(gamma * (T_j - 65))
       P_ref(T_hbm)  = P_ref0  * 2^((T_hbm - 65) / 10)
  2. Turbulent Microchannel Cold-Plate CHT (Gnielinski / Dittus-Boelter Nu ~ Re^0.8):
       R_conv(V)     = R_conv0 * (V_nom / V)^0.8
       R_tot(V, f)   = R_conv(V) + R_cond + R_foul * f
       Q_liq         = m_dot * c_p * (T_out - T_sup)   [EXACT First-Law closure <= 1e-15]
  3. Cubic Pump Affinity & Darcy-Weisbach Manifold Hydraulics:
       dP(V, f)      = dP_nom * (1 + 0.85 * f) * (V / V_nom)^2
       P_pump(V, f)  = dP(V, f) * V / eta_pump + P_plant_nom * (V / V_nom)^3
  4. Hybrid Dry-Cooler Free-Cooling Economizer + Complete Centrifugal Chiller Plant COP:
       COP_sys       = clip(0.36 * T_evap_K / max(12, T_cond_K - T_evap_K), 2.4, 7.2)
  5. Exact 180-Second N+1 CDU Pump-Trip & Chiller-Loss Transient Survival ODE (RK2 Heun):
       C_loop * dT_cool/dt = Q_liq(T_j, T_hbm) - m_dot_fault(t) * c_p * (T_cool - T_sup_fault(t))
       C_die  * dT_j/dt    = P_gpu(T_j, T_hbm) - (T_j - T_cool) / R_gpu_fault
       Certifies T_j(t) <= T_j_wall AND T_hbm(t) <= T_hbm_wall over the full failover window.
"""

from __future__ import annotations

import functools
import math
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Tuple

from .hardware import RackPlatform, get_rack_platform
from .thermophysics import (
    ahri_chiller_cop,
    evaporative_water_liters_per_hr,
    fluid_properties,
    microchannel_convection_and_dp_ratios,
    minimum_condensation_safe_tsup,
)

# Nominal secondary constants & defaults
RHO_WATER = 994.0   # kg/m^3 (legacy reference)
CP_WATER = 4178.0   # J/(kg*K) (legacy reference)
ETA_CDU_PUMP = 0.62
UPS_LOSS_FRAC = 0.042
AIR_CRAH_COP = 3.4


def _require_finite_range(name: str, val: float, lo: float, hi: float) -> float:
    f = float(val)
    if not math.isfinite(f) or f < lo or f > hi:
        raise ValueError(f"Parameter '{name}' must be finite in [{lo}, {hi}], got {val!r}")
    return f


@dataclass
class RackOperatingState:
    rack_id: str
    t_sup_c: float
    flow_frac: float
    power_cap_frac: float
    t_amb_c: float
    t_wb_c: float
    fouling: float
    elec_price_kwh: float
    tes_assist_kw: float          # Positive = discharging cold TES buffer; negative = charging TES

    # Converged coupled thermal state
    t_j_c: float
    t_hbm_c: float
    t_out_c: float
    delta_t_coolant_c: float
    converged: bool
    thermal_runaway: bool
    first_law_error: float        # Exact relative liquid-loop First-Law closure error (< 1e-14)

    # Power breakdown (kW per rack)
    p_it_kw: float
    p_leak_hbm_kw: float
    p_cdu_pump_kw: float
    p_plant_pump_kw: float
    p_dry_fan_kw: float
    p_chiller_kw: float
    p_air_crah_kw: float
    p_cooling_total_kw: float
    p_ups_loss_kw: float
    p_facility_total_kw: float
    pue: float
    free_cooling_frac: float
    chiller_cop: float
    pressure_drop_kpa: float

    # Compute throughput & economics
    throttle_frac: float
    eff_flops_frac: float
    eff_pflops: float
    elec_cost_hr_usd: float
    capex_cost_hr_usd: float
    total_cost_hr_usd: float
    cost_per_eff_pflop_hr_usd: float
    thermal_safe: bool
    # Enterprise v0.2.0 thermophysical, condensation, water & Second-Law fields
    coolant: str = "pg25"
    reynolds_number: float = 0.0
    nusselt_number: float = 0.0
    t_dew_limit_c: float = 16.4
    condensation_safe: bool = True
    hydraulic_safe: bool = True
    water_l_hr: float = 0.0
    wue_l_kwh: float = 0.0
    entropy_gen_w_k: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FaultTransientResult:
    rack_id: str
    fault_type: str               # "cdu_pump_trip" | "chiller_loss" | "combined_n1"
    duration_s: float
    n_steps: int
    survived: bool
    peak_t_j_c: float
    peak_t_hbm_c: float
    peak_t_out_c: float
    t_j_margin_c: float
    t_hbm_margin_c: float
    first_violation_s: float | None
    energy_closure_error: float
    times_s: List[float]
    t_j_trace_c: List[float]
    t_hbm_trace_c: List[float]
    t_cool_trace_c: List[float]
    flow_trace_frac: List[float]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@functools.lru_cache(maxsize=32768)
def _solve_rack_core_cached(
    rack_id: str,
    t_sup: float,
    f_frac: float,
    p_cap: float,
    foul: float,
    coolant: str = "pg25",
    r_cond_delta: float = 0.0,
) -> Tuple[float, float, float, float, bool, bool, float, float, float, float, float, float, float, float, float, float, float, float, float]:
    """Exact 2x2 damped Newton solve of ambient-independent rack silicon/HBM4/PG25-CHT/hydraulic core."""
    platform = get_rack_platform(rack_id)
    v_m3_s = f_frac * platform.v_nom_m3_s
    # Evaluate temperature-dependent PG25 / DI water properties at estimated mean coolant temp
    t_bulk_est = t_sup + 5.5
    fl = fluid_properties(t_bulk_est, coolant)
    m_dot = v_m3_s * fl.rho_kg_m3
    cp = fl.cp_j_kg_k

    # Temperature- and coolant-dependent Gnielinski Nu(Re, Pr) & Haaland friction factor f(Re)
    r_conv_ratio, dp_ratio, re_num, nu_num = microchannel_convection_and_dp_ratios(
        t_bulk_est, f_frac, coolant=coolant, ref_coolant=platform.default_coolant
    )
    r_conv = platform.r_conv0_k_w * r_conv_ratio
    r_cond_eff = max(0.002, platform.r_cond_k_w + r_cond_delta)
    r_foul_gpu = 0.0065 * foul * (platform.r_cond_k_w / 0.0152)
    r_gpu = r_conv + r_cond_eff + r_foul_gpu
    r_hbm = r_conv * 1.04 + r_cond_eff + platform.r_hbm_offset_k_w + 1.08 * r_foul_gpu

    p_dyn_gpu = platform.p_dyn_gpu_w * p_cap
    p_hbm_dyn = platform.p_hbm_dyn_w * p_cap
    p_aux = platform.p_aux_rack_w * (0.40 + 0.60 * p_cap)

    t_j = t_sup + 32.0
    t_hbm = t_sup + 34.0
    converged = False
    thermal_runaway = False
    c_liq_per_w = platform.liquid_fraction * platform.n_gpus / (m_dot * cp)
    k_j = 0.56 * c_liq_per_w + r_gpu
    k_h = 0.62 * c_liq_per_w + r_hbm
    ln2_over_10 = math.log(2.0) / 10.0

    for _ in range(32):
        exp_leak = min(3.4, platform.leak_alpha_per_k * (t_j - 65.0))
        exp_ref = min(5.5, (t_hbm - 65.0) / 10.0)
        p_leak = platform.p_leak0_gpu_w * math.exp(exp_leak)
        p_ref = platform.p_hbm_ref0_w * (2.0 ** exp_ref)
        p_gpu_tot = p_dyn_gpu + p_leak + p_hbm_dyn + p_ref
        p_rack_it = platform.n_gpus * p_gpu_tot + p_aux
        q_liq = platform.liquid_fraction * p_rack_it
        dT_cool = q_liq / (m_dot * cp)

        f1 = (t_sup + 0.56 * dT_cool + p_gpu_tot * r_gpu) - t_j
        f2 = (t_sup + 0.62 * dT_cool + p_gpu_tot * r_hbm) - t_hbm
        if max(abs(f1), abs(f2)) < 1e-12:
            converged = True
            break

        dp_dtj = p_leak * platform.leak_alpha_per_k if exp_leak < 3.4 else 0.0
        dp_dth = p_ref * ln2_over_10 if exp_ref < 5.5 else 0.0
        j11 = k_j * dp_dtj - 1.0
        j12 = k_j * dp_dth
        j21 = k_h * dp_dtj
        j22 = k_h * dp_dth - 1.0
        det = j11 * j22 - j12 * j21
        if abs(det) < 1e-12 or det <= 0.0:
            t_j = min(160.0, t_j + 18.0)
            t_hbm = min(165.0, t_hbm + 18.0)
            thermal_runaway = True
            break

        step_j = max(-14.0, min(14.0, -(j22 * f1 - j12 * f2) / det))
        step_h = max(-14.0, min(14.0, -(-j21 * f1 + j11 * f2) / det))
        t_j += step_j
        t_hbm += step_h
        if t_j > 145.0 or t_hbm > 150.0:
            t_j = min(160.0, t_j)
            t_hbm = min(165.0, t_hbm)
            thermal_runaway = True
            break

    p_leak = platform.p_leak0_gpu_w * math.exp(min(3.4, platform.leak_alpha_per_k * (t_j - 65.0)))
    p_ref = platform.p_hbm_ref0_w * (2.0 ** min(5.5, (t_hbm - 65.0) / 10.0))
    p_gpu_tot = p_dyn_gpu + p_leak + p_hbm_dyn + p_ref
    p_rack_it = platform.n_gpus * p_gpu_tot + p_aux
    q_liq = platform.liquid_fraction * p_rack_it
    q_air = (1.0 - platform.liquid_fraction) * p_rack_it
    dT_cool = q_liq / (m_dot * cp)
    t_out = t_sup + dT_cool
    q_liq_bal = m_dot * cp * (t_out - t_sup)
    first_law_err = abs(q_liq_bal - q_liq) / max(1.0, q_liq)

    # Exact Second-Law Gouy-Stodola entropy generation rate in cold-plate heat exchange (W/K >= 0)
    t_sup_k = t_sup + 273.15
    t_out_k = t_out + 273.15
    t_j_k = t_j + 273.15
    s_gen_w_k = max(0.0, m_dot * cp * math.log(t_out_k / t_sup_k) - (q_liq / max(273.15, t_j_k)))

    excess = max(0.0, t_j - platform.t_j_wall_c, t_hbm - platform.t_hbm_wall_c)
    throttle = max(0.25, 1.0 - 0.055 * excess - 0.009 * excess * excess)
    if thermal_runaway:
        throttle = 0.20
    eff_flops_frac = (p_cap ** 0.72) * throttle
    dp_pa = platform.dp_nom_pa * (1.0 + 0.85 * foul) * dp_ratio
    p_cdu_pump_w = (dp_pa * v_m3_s) / ETA_CDU_PUMP
    p_plant_pump_w = platform.plant_pump_nom_w * (f_frac ** 3) * (fl.rho_kg_m3 / RHO_WATER)
    p_leak_hbm_w = platform.n_gpus * (p_leak + p_ref)

    return (
        t_j, t_hbm, t_out, dT_cool, converged, thermal_runaway, first_law_err,
        p_rack_it, p_leak_hbm_w, q_liq, q_air, throttle, eff_flops_frac,
        dp_pa, p_cdu_pump_w, p_plant_pump_w, re_num, nu_num, s_gen_w_k,
    )


def eval_candidate_fast(
    platform: RackPlatform,
    t_sup: float,
    f_frac: float,
    p_cap: float,
    t_amb: float,
    t_wb: float,
    foul: float,
    price: float,
    tes_kw: float,
    coolant: str | None = None,
    t_dew_limit_c: float = 16.4,
    r_cond_delta: float = 0.0,
) -> Tuple[float, float, bool, bool, float, float]:
    """Zero-allocation fast scalar evaluator returning (cost_per_pflop_hr, pue, safe, runaway, t_j, t_hbm)."""
    cool = coolant or platform.default_coolant
    (
        t_j, t_hbm, _t_out, dT_cool, _conv, runaway, _fl_err,
        p_rack_it, _p_lh, q_liq, q_air, _thr, eff_flops_frac,
        dp_pa, p_cdu_pump_w, p_plant_pump_w, _re, _nu, _sgen,
    ) = _solve_rack_core_cached(platform.rack_id, t_sup, f_frac, p_cap, foul, cool, r_cond_delta)

    dT_dry_avail = (t_sup + 0.45 * dT_cool) - (t_amb + 4.5)
    free_frac = 0.0 if dT_dry_avail <= 0.0 else (1.0 if dT_dry_avail >= 7.5 else dT_dry_avail / 7.5)
    q_free_w = q_liq * free_frac
    q_mech_net_w = q_liq * (1.0 - free_frac) - tes_kw * 1000.0
    if q_mech_net_w < 0.0:
        q_mech_net_w = 0.0

    p_dry_fan_w = q_free_w * (0.020 + 0.022 * (1.0 - free_frac))
    t_evap_c = t_sup - 4.5
    t_cond_c = t_wb + 10.5 if t_wb + 10.5 >= t_amb + 4.5 else t_amb + 4.5
    plr = q_mech_net_w / max(1.0, q_liq)
    cop_sys = ahri_chiller_cop(t_evap_c, t_cond_c, part_load_ratio=plr)

    p_chiller_w = q_mech_net_w / cop_sys if q_mech_net_w > 0.0 else 0.0
    p_cool_tot_w = p_cdu_pump_w + p_plant_pump_w + p_dry_fan_w + p_chiller_w + (q_air / AIR_CRAH_COP)
    p_fac_tot_w = (p_rack_it + p_cool_tot_w) * (1.0 + UPS_LOSS_FRAC)
    pue = p_fac_tot_w / p_rack_it
    eff_pflops = platform.peak_fp8_pflops * eff_flops_frac
    cost_per_pflop_hr = ((p_fac_tot_w * 0.001) * price + platform.capex_per_hr_usd) / eff_pflops
    condensation_safe = t_sup >= t_dew_limit_c
    hydraulic_safe = (dp_pa * 0.001) <= platform.max_dp_kpa
    thermal_safe = (
        (not runaway)
        and (t_j <= platform.t_j_wall_c)
        and (t_hbm <= platform.t_hbm_wall_c)
        and condensation_safe
        and hydraulic_safe
    )
    return cost_per_pflop_hr, pue, thermal_safe, runaway, t_j, t_hbm


def evaluate_rack_steady(
    platform: RackPlatform,
    *,
    t_sup_c: float,
    flow_frac: float,
    power_cap_frac: float = 1.0,
    t_amb_c: float = 24.0,
    t_wb_c: float = 18.0,
    fouling: float = 0.0,
    elec_price_kwh: float = 0.11,
    tes_assist_kw: float = 0.0,
    coolant: str | None = None,
    whitespace_t_c: float = 24.0,
    whitespace_rh_pct: float = 55.0,
    r_cond_delta: float = 0.0,
) -> RackOperatingState:
    """Solve coupled PG25/water silicon leakage + HBM4 JEDEC + Gnielinski CHT + AHRI Plant COP to 1e-13."""
    t_sup = _require_finite_range("t_sup_c", t_sup_c, 10.0, 52.0)
    f_frac = _require_finite_range("flow_frac", flow_frac, 0.35, 1.50)
    p_cap = _require_finite_range("power_cap_frac", power_cap_frac, 0.40, 1.05)
    t_amb = _require_finite_range("t_amb_c", t_amb_c, -25.0, 55.0)
    t_wb = _require_finite_range("t_wb_c", t_wb_c, -30.0, 42.0)
    if t_wb > t_amb + 0.5:
        raise ValueError(
            f"Thermodynamically impossible psychrometric state: wet-bulb t_wb_c={t_wb} C exceeds dry-bulb t_amb_c={t_amb} C"
        )
    if t_wb > t_amb:
        t_wb = t_amb
    ws_t = _require_finite_range("whitespace_t_c", whitespace_t_c, 5.0, 45.0)
    ws_rh = _require_finite_range("whitespace_rh_pct", whitespace_rh_pct, 5.0, 99.0)
    r_cd = _require_finite_range("r_cond_delta", r_cond_delta, -0.01, 0.05)
    foul = _require_finite_range("fouling", fouling, 0.0, 1.0)
    price = _require_finite_range("elec_price_kwh", elec_price_kwh, 0.0, 5.0)
    tes_kw = _require_finite_range("tes_assist_kw", tes_assist_kw, -80.0, 80.0)
    cool = (coolant or platform.default_coolant).lower().strip()
    t_dew_lim = minimum_condensation_safe_tsup(ws_t, ws_rh, safety_margin_c=2.0)

    (
        t_j, t_hbm, t_out, dT_cool, converged, thermal_runaway, first_law_err,
        p_rack_it, p_leak_hbm_w, q_liq, q_air, throttle, eff_flops_frac,
        dp_pa, p_cdu_pump_w, p_plant_pump_w, re_num, nu_num, s_gen_w_k,
    ) = _solve_rack_core_cached(platform.rack_id, t_sup, f_frac, p_cap, foul, cool, r_cd)
    eff_pflops = platform.peak_fp8_pflops * eff_flops_frac

    # Cooling plant: Dry-cooler free-cooling economizer + AHRI 550/590 VFD centrifugal chiller
    dT_dry_avail = (t_sup + 0.45 * dT_cool) - (t_amb + 4.5)
    free_frac = max(0.0, min(1.0, dT_dry_avail / 7.5))
    q_free_w = q_liq * free_frac
    q_mech_base_w = q_liq * (1.0 - free_frac)
    q_mech_net_w = max(0.0, q_mech_base_w - tes_kw * 1000.0)

    p_dry_fan_w = q_free_w * (0.020 + 0.022 * (1.0 - free_frac))
    t_evap_c = t_sup - 4.5
    t_cond_c = max(t_wb + 10.5, t_amb + 4.5)
    plr = q_mech_net_w / max(1.0, q_liq)
    cop_sys = ahri_chiller_cop(t_evap_c, t_cond_c, part_load_ratio=plr)
    p_chiller_w = q_mech_net_w / cop_sys if q_mech_net_w > 0.0 else 0.0
    p_air_crah_w = q_air / AIR_CRAH_COP

    # Cooling tower evaporative water use (chiller condenser rejects q_mech_net + p_chiller)
    q_tower_kw = (q_mech_net_w + p_chiller_w) / 1000.0 if q_mech_net_w > 0.0 else 0.0
    water_l_hr = evaporative_water_liters_per_hr(q_tower_kw, t_wb)
    wue = water_l_hr / max(1e-6, p_rack_it / 1000.0)

    p_cool_tot_w = p_cdu_pump_w + p_plant_pump_w + p_dry_fan_w + p_chiller_w + p_air_crah_w
    p_ups_w = UPS_LOSS_FRAC * (p_rack_it + p_cool_tot_w)
    p_fac_tot_w = p_rack_it + p_cool_tot_w + p_ups_w
    pue = p_fac_tot_w / max(1.0, p_rack_it)

    elec_cost_hr = (p_fac_tot_w / 1000.0) * price
    capex_hr = platform.capex_per_hr_usd
    tot_cost_hr = elec_cost_hr + capex_hr
    cost_per_pflop_hr = tot_cost_hr / max(1e-6, eff_pflops)
    condensation_safe = t_sup >= t_dew_lim
    hydraulic_safe = (dp_pa / 1000.0) <= platform.max_dp_kpa
    thermal_safe = (
        (not thermal_runaway)
        and (t_j <= platform.t_j_wall_c)
        and (t_hbm <= platform.t_hbm_wall_c)
        and condensation_safe
        and hydraulic_safe
    )

    return RackOperatingState(
        rack_id=platform.rack_id,
        t_sup_c=round(t_sup, 3),
        flow_frac=round(f_frac, 4),
        power_cap_frac=round(p_cap, 4),
        t_amb_c=round(t_amb, 2),
        t_wb_c=round(t_wb, 2),
        fouling=round(foul, 4),
        elec_price_kwh=round(price, 5),
        tes_assist_kw=round(tes_kw, 3),
        t_j_c=round(t_j, 3),
        t_hbm_c=round(t_hbm, 3),
        t_out_c=round(t_out, 3),
        delta_t_coolant_c=round(dT_cool, 3),
        converged=converged,
        thermal_runaway=thermal_runaway,
        first_law_error=first_law_err,
        p_it_kw=round(p_rack_it / 1000.0, 4),
        p_leak_hbm_kw=round(p_leak_hbm_w / 1000.0, 4),
        p_cdu_pump_kw=round(p_cdu_pump_w / 1000.0, 4),
        p_plant_pump_kw=round(p_plant_pump_w / 1000.0, 4),
        p_dry_fan_kw=round(p_dry_fan_w / 1000.0, 4),
        p_chiller_kw=round(p_chiller_w / 1000.0, 4),
        p_air_crah_kw=round(p_air_crah_w / 1000.0, 4),
        p_cooling_total_kw=round(p_cool_tot_w / 1000.0, 4),
        p_ups_loss_kw=round(p_ups_w / 1000.0, 4),
        p_facility_total_kw=round(p_fac_tot_w / 1000.0, 4),
        pue=round(pue, 4),
        free_cooling_frac=round(free_frac, 4),
        chiller_cop=round(cop_sys, 3),
        pressure_drop_kpa=round(dp_pa / 1000.0, 2),
        throttle_frac=round(throttle, 4),
        eff_flops_frac=round(eff_flops_frac, 4),
        eff_pflops=round(eff_pflops, 2),
        elec_cost_hr_usd=round(elec_cost_hr, 4),
        capex_cost_hr_usd=round(capex_hr, 4),
        total_cost_hr_usd=round(tot_cost_hr, 4),
        cost_per_eff_pflop_hr_usd=round(cost_per_pflop_hr, 5),
        thermal_safe=thermal_safe,
        coolant=cool,
        reynolds_number=round(re_num, 1),
        nusselt_number=round(nu_num, 2),
        t_dew_limit_c=round(t_dew_lim, 2),
        condensation_safe=condensation_safe,
        hydraulic_safe=hydraulic_safe,
        water_l_hr=round(water_l_hr, 2),
        wue_l_kwh=round(wue, 4),
        entropy_gen_w_k=round(s_gen_w_k, 3),
    )


def simulate_n1_fault_transient(
    platform: RackPlatform,
    *,
    t_sup_c: float,
    flow_frac: float,
    power_cap_frac: float = 1.0,
    fouling: float = 0.0,
    fault_type: str = "cdu_pump_trip",
    duration_s: float = 180.0,
    n_steps: int = 90,
    t_amb_c: float = 28.0,
    t_wb_c: float = 21.0,
    chiller_drift_rate_k_min: float = 1.8,
    coolant: str | None = None,
    r_cond_delta: float = 0.0,
) -> FaultTransientResult:
    """Exact 2nd-order Heun (RK2) transient ODE simulation of N+1 CDU pump trip or chiller loss.

    Models realistic failover physics over duration_s (default 180 s = 3-minute generator/standby ramp):
      - cdu_pump_trip : 1 of N CDU pumps trips instantly (flow drops to (N-1)/N of pre-fault flow for
                        35 s while standby VFD ramps up to 92% nominal flow by t = 75 s).
      - chiller_loss  : Chiller trips; supply temperature drifts upward at chiller_drift_rate_k_min
                        until backup chiller / thermal buffer stabilizes at t = 120 s.
      - combined_n1   : Simultaneous 1-pump dip + 1.0 K/min supply temperature buffer drift.
    """
    if fault_type not in ("cdu_pump_trip", "chiller_loss", "combined_n1"):
        raise ValueError(f"Unknown fault_type '{fault_type}'")
    if duration_s <= 0.0 or n_steps < 10:
        raise ValueError("duration_s must be positive and n_steps >= 10")
    cool = (coolant or platform.default_coolant).lower().strip()

    ss = evaluate_rack_steady(
        platform,
        t_sup_c=t_sup_c,
        flow_frac=flow_frac,
        power_cap_frac=power_cap_frac,
        t_amb_c=t_amb_c,
        t_wb_c=t_wb_c,
        fouling=fouling,
        coolant=cool,
        r_cond_delta=r_cond_delta,
    )

    dt = duration_s / float(n_steps)
    p_dyn_gpu = platform.p_dyn_gpu_w * power_cap_frac
    p_hbm_dyn = platform.p_hbm_dyn_w * power_cap_frac
    p_aux = platform.p_aux_rack_w * (0.40 + 0.60 * power_cap_frac)
    r_cond_eff = max(0.002, platform.r_cond_k_w + r_cond_delta)
    r_foul_gpu = 0.0065 * fouling * (platform.r_cond_k_w / 0.0152)
    fl_ref = fluid_properties(t_sup_c + 5.5, cool)
    rho_fl = fl_ref.rho_kg_m3
    cp_fl = fl_ref.cp_j_kg_k

    # Initial states at t = 0- (steady equilibrium)
    t_cool = ss.t_sup_c + 0.56 * ss.delta_t_coolant_c
    t_j = ss.t_j_c
    t_hbm = ss.t_hbm_c
    c_loop = platform.c_loop_j_k
    c_die = platform.c_die_j_k

    def _fault_boundary(t_s: float) -> tuple[float, float]:
        # Flow trajectory during pump trip (1 of N pumps lost, VFD ramp recovery after 35s)
        f_cur = flow_frac
        if fault_type in ("cdu_pump_trip", "combined_n1"):
            lost_frac = (platform.n_cdu_pumps - 1.0) / float(platform.n_cdu_pumps)
            f_min = max(0.42, flow_frac * lost_frac)
            if t_s < 35.0:
                f_cur = f_min
            elif t_s < 75.0:
                alpha_r = (t_s - 35.0) / 40.0
                f_cur = f_min + alpha_r * (max(flow_frac, 0.92) - f_min)
            else:
                f_cur = max(flow_frac, 0.92)

        # Supply temperature drift during chiller / buffer upset
        t_s_cur = t_sup_c
        if fault_type == "chiller_loss":
            t_s_cur = t_sup_c + (chiller_drift_rate_k_min / 60.0) * min(t_s, 120.0)
        elif fault_type == "combined_n1":
            t_s_cur = t_sup_c + (0.95 / 60.0) * min(t_s, 120.0)
        return t_s_cur, f_cur

    def _derivs(t_s: float, tc: float, tj: float, th: float) -> tuple[float, float, float, float, float]:
        ts_in, ff = _fault_boundary(t_s)
        v = ff * platform.v_nom_m3_s
        m_dot = v * rho_fl
        r_conv_ratio, _dp_r, _re, _nu = microchannel_convection_and_dp_ratios(
            tc, ff, coolant=cool, ref_coolant=platform.default_coolant
        )
        r_conv = platform.r_conv0_k_w * r_conv_ratio
        r_gpu = r_conv + r_cond_eff + r_foul_gpu
        r_hbm = r_conv * 1.04 + r_cond_eff + platform.r_hbm_offset_k_w + 1.08 * r_foul_gpu

        p_leak = platform.p_leak0_gpu_w * math.exp(min(3.4, platform.leak_alpha_per_k * (tj - 65.0)))
        p_ref = platform.p_hbm_ref0_w * (2.0 ** min(5.5, (th - 65.0) / 10.0))
        p_gpu = p_dyn_gpu + p_leak + p_hbm_dyn + p_ref

        # Heat flowing from GPU + HBM packages into liquid loop + liquid-cooled aux
        q_pkg_to_cool_gpu = (tj - tc) / r_gpu
        q_to_loop = platform.liquid_fraction * (platform.n_gpus * q_pkg_to_cool_gpu + p_aux)
        # Outflow cooling via bulk advection: m_dot * Cp * (T_out - T_sup), where T_out - T_sup = (tc - ts_in)/0.56
        q_adv = m_dot * cp_fl * max(0.0, (tc - ts_in) / 0.56)

        dtc = (q_to_loop - q_adv) / c_loop
        dtj = (p_gpu - q_pkg_to_cool_gpu) / c_die
        # HBM stack tracks local coolant + its slightly higher path resistance
        t_hbm_eq = tc + 0.06 * max(0.0, (tc - ts_in) / 0.56) + p_gpu * r_hbm
        dth = (t_hbm_eq - th) / (c_die * r_hbm)
        return dtc, dtj, dth, q_to_loop, q_adv

    times = [0.0]
    tj_tr = [round(t_j, 3)]
    th_tr = [round(t_hbm, 3)]
    tc_tr = [round(t_cool, 3)]
    fl_tr = [round(flow_frac, 4)]

    peak_tj = t_j
    peak_th = t_hbm
    peak_tout = ss.t_out_c
    first_viol: float | None = None
    e_in_cum = 0.0
    e_out_cum = 0.0
    t_cool_0 = t_cool

    for step in range(n_steps):
        t0 = step * dt
        k1_c, k1_j, k1_h, qi1, qo1 = _derivs(t0, t_cool, t_j, t_hbm)
        tc_p = t_cool + dt * k1_c
        tj_p = min(165.0, t_j + dt * k1_j)
        th_p = min(170.0, t_hbm + dt * k1_h)

        k2_c, k2_j, k2_h, qi2, qo2 = _derivs(t0 + dt, tc_p, tj_p, th_p)
        t_cool += 0.5 * dt * (k1_c + k2_c)
        t_j = min(165.0, t_j + 0.5 * dt * (k1_j + k2_j))
        t_hbm = min(170.0, t_hbm + 0.5 * dt * (k1_h + k2_h))

        e_in_cum += 0.5 * dt * (qi1 + qi2)
        e_out_cum += 0.5 * dt * (qo1 + qo2)

        t1 = (step + 1) * dt
        ts_1, ff_1 = _fault_boundary(t1)
        t_out_1 = ts_1 + max(0.0, (t_cool - ts_1) / 0.56)
        peak_tj = max(peak_tj, t_j)
        peak_th = max(peak_th, t_hbm)
        peak_tout = max(peak_tout, t_out_1)
        if first_viol is None and (t_j > platform.t_j_wall_c or t_hbm > platform.t_hbm_wall_c):
            first_viol = round(t1, 2)

        times.append(round(t1, 2))
        tj_tr.append(round(t_j, 3))
        th_tr.append(round(t_hbm, 3))
        tc_tr.append(round(t_cool, 3))
        fl_tr.append(round(ff_1, 4))

    # Exact integral First-Law energy balance on the liquid loop over [0, duration_s]
    dh_loop = c_loop * (t_cool - t_cool_0)
    energy_closure_err = abs(dh_loop - (e_in_cum - e_out_cum)) / max(1.0, abs(e_in_cum))
    survived = (peak_tj <= platform.t_j_wall_c) and (peak_th <= platform.t_hbm_wall_c)

    return FaultTransientResult(
        rack_id=platform.rack_id,
        fault_type=fault_type,
        duration_s=duration_s,
        n_steps=n_steps,
        survived=survived,
        peak_t_j_c=round(peak_tj, 3),
        peak_t_hbm_c=round(peak_th, 3),
        peak_t_out_c=round(peak_tout, 3),
        t_j_margin_c=round(platform.t_j_wall_c - peak_tj, 3),
        t_hbm_margin_c=round(platform.t_hbm_wall_c - peak_th, 3),
        first_violation_s=first_viol,
        energy_closure_error=energy_closure_err,
        times_s=times,
        t_j_trace_c=tj_tr,
        t_hbm_trace_c=th_tr,
        t_cool_trace_c=tc_tr,
        flow_trace_frac=fl_tr,
    )
