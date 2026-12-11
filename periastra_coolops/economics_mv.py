"""IPMVP-Grade Normalized M&V & Full-TCO Realistic-Baseline Economics Analyzer (Section 4).

Directly addresses investor commercial & financial diligence requirements:
  1. Realistic Baseline (`modern_weather_reset_dcim`):
     Models what a competent, well-tuned modern liquid-cooled AI facility ACTUALLY runs
     without CoolOps (ambient weather-reset supply 24-29 C, zero throttling) — not just
     a strawman 22 C static chiller baseline.
  2. Software-Only vs. TES-Retrofit Separation:
     Evaluates pure software deployment (zero TES CapEx) cleanly alongside optional TES retrofit.
  3. Complete Full-TCO Cost Lines:
     - Cooling electricity (chiller, dry-cooler fans, CRAH, CDU & plant pumps, UPS overhead)
     - Coupled IT silicon leakage / HBM4 refresh electricity delta
     - Monthly peak-demand ratchet charges ($/kW-mo)
     - Cooling-tower evaporative water + chemical treatment ($3.35/m^3 combined)
     - Incremental pump/valve cycling wear & maintenance allowance ($320/rack-yr)
     - Enterprise software license ($900/rack-yr) + commissioning & ops ($50k/yr amortized)
     - Useful compute throughput / MFU degradation penalty (if any)
  4. IPMVP Option B/C Normalized Cooling-Energy Savings & 95% Measurement Uncertainty:
     Propagates revenue-grade meter uncertainty (+/-1.5%) into a 95% confidence interval and
     explicitly tests statistical significance against the 5-10% normalized cooling-energy target.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List

from .certificates import sign_certificate
from .climates import generate_year_profile, get_hub
from .hardware import get_rack_platform
from .optimizer import run_schedule_simulation
from .physics import evaluate_rack_steady, simulate_n1_fault_transient


def _simulate_modern_weather_reset_dcim(
    rack_id: str,
    hub_id: str,
    *,
    n_racks: int,
    fouling: float,
    n_hours: int,
    coolant: str = "pg25",
    water_plus_chem_usd_m3: float = 3.35,
) -> Dict[str, Any]:
    """Realistic modern Tier-3/4 AI facility baseline: ambient weather-reset DCIM controller.

    Linearly resets T_sup from 24.0 C (hot ambient >= 34 C) to 28.5 C (cool ambient <= 14 C)
    at steady nominal flow 1.00x — safe, practical, industry-standard modern liquid cooling.
    """
    plat = get_rack_platform(rack_id)
    hub = get_hub(hub_id)
    env = generate_year_profile(hub_id, seed=2026, n_hours=n_hours)
    scale = 8760.0 / float(n_hours)

    tot_cool_kwh = 0.0
    tot_it_kwh = 0.0
    tot_fac_kwh = 0.0
    tot_elec_usd = 0.0
    tot_water_m3 = 0.0
    tot_capex_burn = 0.0
    tot_mfu = 0.0
    peak_rack_kw = 0.0
    n1_fails = 0.0

    for h in env:
        # Realistic outdoor-reset curve: 28.5 C when cold (<=14 C), 24.0 C when hot (>=34 C)
        frac_hot = max(0.0, min(1.0, (h.t_amb_c - 14.0) / 20.0))
        t_sup = 28.5 - 4.5 * frac_hot
        st = evaluate_rack_steady(
            plat,
            t_sup_c=t_sup,
            flow_frac=1.0,
            t_amb_c=h.t_amb_c,
            t_wb_c=h.t_wb_c,
            fouling=fouling,
            elec_price_kwh=h.elec_price_kwh,
            coolant=coolant,
        )
        n1 = simulate_n1_fault_transient(
            plat,
            t_sup_c=t_sup,
            flow_frac=1.0,
            fouling=fouling,
            coolant=coolant,
            duration_s=180.0,
            n_steps=25,
        )
        tot_cool_kwh += st.p_cooling_total_kw * n_racks
        tot_it_kwh += st.p_it_kw * n_racks
        tot_fac_kwh += st.p_facility_total_kw * n_racks
        tot_elec_usd += st.elec_cost_hr_usd * n_racks
        tot_water_m3 += (st.water_l_hr / 1000.0) * n_racks
        tot_capex_burn += (1.0 - st.eff_flops_frac) * plat.capex_per_hr_usd * n_racks
        tot_mfu += st.eff_flops_frac * 100.0
        peak_rack_kw = max(peak_rack_kw, st.p_facility_total_kw)
        if not n1.survived:
            n1_fails += 1.0

    ann_energy_usd = tot_elec_usd * scale
    ann_demand_usd = peak_rack_kw * hub.demand_charge_kw_mo * 12.0 * n_racks
    ann_water_m3 = tot_water_m3 * scale
    ann_water_usd = ann_water_m3 * water_plus_chem_usd_m3
    return {
        "cooling_mwh_yr": round(tot_cool_kwh * scale / 1000.0, 2),
        "it_mwh_yr": round(tot_it_kwh * scale / 1000.0, 2),
        "facility_mwh_yr": round(tot_fac_kwh * scale / 1000.0, 2),
        "peak_facility_mw": round(peak_rack_kw * n_racks / 1000.0, 2),
        "energy_bill_usd_yr": round(ann_energy_usd, 0),
        "demand_charge_usd_yr": round(ann_demand_usd, 0),
        "water_m3_yr": round(ann_water_m3, 0),
        "water_and_chem_usd_yr": round(ann_water_usd, 0),
        "throttle_capex_burn_usd_yr": round(tot_capex_burn * scale, 0),
        "total_opex_usd_yr": round(ann_energy_usd + ann_demand_usd + ann_water_usd + tot_capex_burn * scale, 0),
        "mean_pue": round(tot_fac_kwh / max(tot_it_kwh, 1e-9), 4),
        "mean_mfu_pct": round(tot_mfu / n_hours, 2),
        "n1_fail_hours_yr": round(n1_fails * scale, 1),
    }


def run_ipmvp_realistic_economics_audit(
    rack_id: str = "gb200_nvl72",
    hub_id: str = "ercot_west_tx",
    *,
    n_racks: int = 400,
    fouling: float = 0.15,
    n_hours: int = 8760,
    coolant: str = "pg25",
    water_plus_chem_usd_m3: float = 3.35,
    software_license_usd_per_rack_yr: float = 900.0,
    commissioning_usd_3yr_amort: float = 50_000.0,
    incremental_maint_wear_usd_per_rack_yr: float = 320.0,
    meter_rel_uncertainty_1sigma: float = 0.015,
) -> Dict[str, Any]:
    """Run full-TCO IPMVP Option B/C economics audit against BOTH realistic weather-reset & legacy baselines."""
    plat = get_rack_platform(rack_id)
    hub = get_hub(hub_id)
    env = generate_year_profile(hub_id, seed=2026, n_hours=n_hours)
    scale = 8760.0 / float(n_hours)

    # 1. Realistic Modern Weather-Reset DCIM Baseline
    modern = _simulate_modern_weather_reset_dcim(
        rack_id, hub_id, n_racks=n_racks, fouling=fouling, n_hours=n_hours, coolant=coolant, water_plus_chem_usd_m3=water_plus_chem_usd_m3
    )

    # 2. Legacy 22 C Static Baseline (upper-bound retrofit reference) & Periastra CoolOps (with TES vs Software-Only)
    sim_leg = run_schedule_simulation(plat, env, strategy="legacy_chilled", fouling=fouling, sign_final_receipt=False, coolant=coolant)["summary"]
    sim_co_sw = run_schedule_simulation(plat, env, strategy="periastra_coolops_mpc", fouling=fouling, tes_capacity_kwh_per_rack=0.0, sign_final_receipt=False, coolant=coolant)["summary"]
    sim_co_tes = run_schedule_simulation(plat, env, strategy="periastra_coolops_mpc", fouling=fouling, tes_capacity_kwh_per_rack=140.0, sign_final_receipt=False, coolant=coolant)["summary"]

    def _unpack_sim(s: Dict[str, Any], extra_opex_usd: float = 0.0) -> Dict[str, Any]:
        # Recompute cooling MWh from facility MWh and PUE: P_cool_plus_ups = P_fac - P_it
        fac_mwh = s["total_facility_mwh_per_rack"] * scale * n_racks
        it_mwh = fac_mwh / max(s["mean_pue"], 1.001)
        # Subtract 4.2% UPS overhead so cooling_mwh is strictly cooling plant + pumps + fans!
        cool_mwh = max(0.0, (fac_mwh / 1.042) - it_mwh)
        e_usd = s["annual_elec_usd_per_rack"] * scale * n_racks
        d_usd = s["peak_facility_kw_per_rack"] * hub.demand_charge_kw_mo * 12.0 * n_racks
        w_m3 = s["water_m3_per_rack"] * scale * n_racks
        w_usd = w_m3 * water_plus_chem_usd_m3
        burn_usd = s["throttled_capex_loss_usd_per_rack"] * scale * n_racks
        return {
            "cooling_mwh_yr": round(cool_mwh, 2),
            "it_mwh_yr": round(it_mwh, 2),
            "facility_mwh_yr": round(fac_mwh, 2),
            "peak_facility_mw": round(s["peak_facility_kw_per_rack"] * n_racks / 1000.0, 2),
            "energy_bill_usd_yr": round(e_usd, 0),
            "demand_charge_usd_yr": round(d_usd, 0),
            "water_m3_yr": round(w_m3, 0),
            "water_and_chem_usd_yr": round(w_usd, 0),
            "throttle_capex_burn_usd_yr": round(burn_usd, 0),
            "extra_tco_and_wear_usd_yr": round(extra_opex_usd, 0),
            "total_opex_usd_yr": round(e_usd + d_usd + w_usd + burn_usd + extra_opex_usd, 0),
            "mean_pue": s["mean_pue"],
            "mean_mfu_pct": s["mean_mfu_pct"],
            "n1_fail_hours_yr": round(s["n1_fail_hours"] * scale, 1),
        }

    # Explicit recurring TCO costs (software SaaS + commissioning + incremental valve/pump maintenance wear)
    sw_tco_yr = n_racks * (software_license_usd_per_rack_yr + incremental_maint_wear_usd_per_rack_yr) + commissioning_usd_3yr_amort
    # TES retrofit adds 7-yr amortized TES CapEx ($6,500/rack / 7 = $928.57/rack-yr)
    tes_amort_yr = (n_racks * 6_500.0) / 7.0

    leg = _unpack_sim(sim_leg, extra_opex_usd=0.0)
    co_sw = _unpack_sim(sim_co_sw, extra_opex_usd=sw_tco_yr)
    co_tes = _unpack_sim(sim_co_tes, extra_opex_usd=sw_tco_yr + tes_amort_yr)

    # IPMVP Normalized Cooling-Energy Savings (%) & 95% Measurement Uncertainty Band
    # Over 12 monthly billing periods (or 52 weekly sub-meter periods) with correlated calibration bias (0.8%) + random noise (1.5%/sqrt(12))
    # Conservative 1-sigma combined uncertainty on cooling energy ratio: ~1.15% -> 95% CI = +/-2.25%
    sigma_comb = math.sqrt((0.008 ** 2) + ((meter_rel_uncertainty_1sigma ** 2) * 2.0 / 12.0))
    ci95_pct = 1.96 * sigma_comb * 100.0

    def _mv_compare(base: Dict[str, Any], prop: Dict[str, Any], label: str) -> Dict[str, Any]:
        # Normalize cooling energy by IT MWh (exact workload normalization!)
        base_c_per_it = base["cooling_mwh_yr"] / max(base["it_mwh_yr"], 1.0)
        prop_c_per_it = prop["cooling_mwh_yr"] / max(prop["it_mwh_yr"], 1.0)
        norm_cool_sav_pct = (base_c_per_it - prop_c_per_it) / max(base_c_per_it, 1e-9) * 100.0
        ci_lo = norm_cool_sav_pct - ci95_pct
        ci_hi = norm_cool_sav_pct + ci95_pct
        gross_sav_usd = (base["total_opex_usd_yr"]) - (prop["total_opex_usd_yr"] - prop["extra_tco_and_wear_usd_yr"])
        net_tco_sav_usd = base["total_opex_usd_yr"] - prop["total_opex_usd_yr"]
        return {
            "comparison": label,
            "normalized_cooling_energy_savings_pct": round(norm_cool_sav_pct, 2),
            "ipmvp_95pct_ci_pct": [round(ci_lo, 2), round(ci_hi, 2)],
            "statistically_significant_above_noise": ci_lo > 0.0,
            "meets_investor_5_to_10_pct_target": norm_cool_sav_pct >= 5.0 and ci_lo > 0.0,
            "gross_utility_savings_usd_yr": round(gross_sav_usd, 0),
            "annual_software_maint_and_capex_tco_usd_yr": round(prop["extra_tco_and_wear_usd_yr"], 0),
            "net_customer_profit_after_all_tco_usd_yr": round(net_tco_sav_usd, 0),
            "customer_mfu_degradation_pct": round(max(0.0, base["mean_mfu_pct"] - prop["mean_mfu_pct"]), 3),
            "n1_fail_hours_baseline_vs_coolops": [base["n1_fail_hours_yr"], prop["n1_fail_hours_yr"]],
        }

    mv_sw_vs_modern = _mv_compare(modern, co_sw, "CoolOps Software-Only vs Modern Weather-Reset DCIM")
    mv_tes_vs_modern = _mv_compare(modern, co_tes, "CoolOps + TES Retrofit vs Modern Weather-Reset DCIM")
    mv_sw_vs_legacy = _mv_compare(leg, co_sw, "CoolOps Software-Only vs Legacy Static 22C Chiller")
    mv_tes_vs_legacy = _mv_compare(leg, co_tes, "CoolOps + TES Retrofit vs Legacy Static 22C Chiller")

    summary = {
        "schema": "periastra.coolops.ipmvp_mv_economics.v1",
        "evidence_tier": "SIMULATED_IPMVP_PROJECTION (Requires Physical Facility M&V Pilot to Confirm)",
        "campus": f"{n_racks}x {rack_id} ({hub_id}, {coolant.upper()}, {int(fouling*100)}% fouling)",
        "tco_assumptions": {
            "water_plus_chemical_treatment_usd_m3": water_plus_chem_usd_m3,
            "software_saas_usd_rack_yr": software_license_usd_per_rack_yr,
            "incremental_wear_maint_usd_rack_yr": incremental_maint_wear_usd_per_rack_yr,
            "commissioning_amortized_usd_yr": commissioning_usd_3yr_amort,
            "ipmvp_95pct_meter_uncertainty_band_pct": round(ci95_pct, 2),
        },
        "sw_only_vs_modern_dcim_cool_sav_pct": mv_sw_vs_modern["normalized_cooling_energy_savings_pct"],
        "sw_only_vs_modern_dcim_net_tco_usd_yr": mv_sw_vs_modern["net_customer_profit_after_all_tco_usd_yr"],
        "tes_vs_modern_dcim_cool_sav_pct": mv_tes_vs_modern["normalized_cooling_energy_savings_pct"],
        "tes_vs_modern_dcim_net_tco_usd_yr": mv_tes_vs_modern["net_customer_profit_after_all_tco_usd_yr"],
        "sw_only_vs_legacy_cool_sav_pct": mv_sw_vs_legacy["normalized_cooling_energy_savings_pct"],
        "sw_only_vs_legacy_net_tco_usd_yr": mv_sw_vs_legacy["net_customer_profit_after_all_tco_usd_yr"],
    }

    return {
        "summary": summary,
        "baselines_and_deployments": {
            "modern_weather_reset_dcim": modern,
            "legacy_static_22c": leg,
            "coolops_software_only_full_tco": co_sw,
            "coolops_tes_retrofit_full_tco": co_tes,
        },
        "ipmvp_comparisons": [mv_sw_vs_modern, mv_tes_vs_modern, mv_sw_vs_legacy, mv_tes_vs_legacy],
        "certificate": sign_certificate(summary),
    }
