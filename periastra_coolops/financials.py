"""Enterprise AI Campus 8,760-Hour Financial, Carbon, NPV & Multi-Hub Comparative Audit Engine."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from .certificates import sign_certificate
from .climates import generate_year_profile, get_hub, list_hubs
from .hardware import get_rack_platform, list_rack_platforms
from .optimizer import STRATEGIES, run_schedule_simulation


def run_campus_audit(
    *,
    rack_id: str = "gb200_nvl72",
    hub_id: str = "ercot_west_tx",
    n_racks: int = 400,
    fouling: float = 0.15,
    n_hours: int = 8760,
    seed: int = 2026,
    tes_capex_usd_per_rack: float = 6_500.0,
    discount_rate: float = 0.08,
    coolant: str | None = None,
    water_price_usd_per_m3: float = 2.50,
) -> Dict[str, Any]:
    """Run full 4-strategy coupled physics + financial P&L + WUE water audit for an AI Data Center campus."""
    if n_racks < 1 or n_racks > 50_000:
        raise ValueError("n_racks must lie in [1, 50000]")
    t0 = time.perf_counter()
    platform = get_rack_platform(rack_id)
    cool = coolant or platform.default_coolant
    hub = get_hub(hub_id)
    env = generate_year_profile(hub_id, seed=seed, n_hours=n_hours)
    scale_year = 8760.0 / float(n_hours)

    results_by_strategy: Dict[str, Dict[str, Any]] = {}
    for strat in STRATEGIES:
        sim = run_schedule_simulation(
            platform,
            env,
            strategy=strat,
            fouling=fouling,
            sign_final_receipt=True,
            coolant=cool,
        )
        s = sim["summary"]
        # Annualized campus metrics (including monthly peak demand charges + tower water!)
        ann_elec_usd = s["annual_elec_usd_per_rack"] * scale_year * n_racks
        ann_demand_usd = s["peak_facility_kw_per_rack"] * hub.demand_charge_kw_mo * 12.0 * n_racks
        ann_power_bill_usd = ann_elec_usd + ann_demand_usd
        ann_water_m3 = s["water_m3_per_rack"] * scale_year * n_racks
        ann_water_usd = ann_water_m3 * water_price_usd_per_m3
        ann_throttle_loss_usd = s["throttled_capex_loss_usd_per_rack"] * scale_year * n_racks
        ann_effective_cost_usd = ann_power_bill_usd + ann_water_usd + ann_throttle_loss_usd
        ann_co2_tons = s["co2_metric_tons_per_rack"] * scale_year * n_racks
        ann_fac_gwh = (s["total_facility_mwh_per_rack"] * scale_year * n_racks) / 1000.0

        results_by_strategy[strat] = {
            "per_rack": s,
            "campus_annual": {
                "n_racks": n_racks,
                "coolant": cool,
                "campus_it_mw": round((platform.to_dict()["nominal_kw"] * n_racks) / 1000.0, 2),
                "facility_gwh_yr": round(ann_fac_gwh, 3),
                "peak_facility_mw": round((s["peak_facility_kw_per_rack"] * n_racks) / 1000.0, 2),
                "energy_bill_usd_yr": round(ann_elec_usd, 0),
                "demand_charge_usd_yr": round(ann_demand_usd, 0),
                "total_power_bill_usd_yr": round(ann_power_bill_usd, 0),
                "water_m3_yr": round(ann_water_m3, 0),
                "water_cost_usd_yr": round(ann_water_usd, 0),
                "mean_wue_l_kwh": s["mean_wue_l_kwh"],
                "throttled_gpu_capex_loss_usd_yr": round(ann_throttle_loss_usd, 0),
                "total_economic_cost_usd_yr": round(ann_effective_cost_usd, 0),
                "co2_metric_tons_yr": round(ann_co2_tons, 1),
                "mean_pue": s["mean_pue"],
                "mean_mfu_pct": s["mean_mfu_pct"],
                "throttle_hours_yr": round(s["throttle_hours"] * scale_year, 1),
                "n1_fail_hours_yr": round(s["n1_fail_hours"] * scale_year, 1),
                "max_first_law_error": s["max_first_law_error"],
            },
            "peak_day_trace": sim["peak_day_trace"],
            "certificate": sim["certificate"],
        }

    leg = results_by_strategy["legacy_chilled"]["campus_annual"]
    warm = results_by_strategy["ashrae_warm_rule"]["campus_annual"]
    pue_ml = results_by_strategy["greedy_pue_ml"]["campus_annual"]
    peri = results_by_strategy["periastra_coolops_mpc"]["campus_annual"]

    power_savings_vs_legacy = leg["total_power_bill_usd_yr"] - peri["total_power_bill_usd_yr"]
    water_saved_m3_yr = leg["water_m3_yr"] - peri["water_m3_yr"]
    econ_savings_vs_legacy = leg["total_economic_cost_usd_yr"] - peri["total_economic_cost_usd_yr"]
    econ_savings_vs_warm = warm["total_economic_cost_usd_yr"] - peri["total_economic_cost_usd_yr"]
    econ_savings_vs_greedy_pue = pue_ml["total_economic_cost_usd_yr"] - peri["total_economic_cost_usd_yr"]
    co2_saved_vs_legacy = leg["co2_metric_tons_yr"] - peri["co2_metric_tons_yr"]

    # 5-Year NPV & IRR of Periastra CoolOps + TES buffer retrofit
    capex_retrofit = tes_capex_usd_per_rack * n_racks
    npv_5yr = -capex_retrofit + sum(
        econ_savings_vs_legacy / ((1.0 + discount_rate) ** yr) for yr in range(1, 6)
    )
    payback_months = (
        round((capex_retrofit / econ_savings_vs_legacy) * 12.0, 1)
        if econ_savings_vs_legacy > 0.0
        else None
    )
    # Bisection solve for 5-year project IRR (%)
    irr_pct = None
    if econ_savings_vs_legacy > 0.0 and capex_retrofit > 0.0 and (econ_savings_vs_legacy * 5.0 > capex_retrofit):
        lo_r, hi_r = 0.0, 5.0
        for _ in range(40):
            mid_r = 0.5 * (lo_r + hi_r)
            v_mid = -capex_retrofit + sum(econ_savings_vs_legacy / ((1.0 + mid_r) ** yr) for yr in range(1, 6))
            if v_mid > 0.0:
                lo_r = mid_r
            else:
                hi_r = mid_r
        irr_pct = round(lo_r * 100.0, 1)

    executive_roi = {
        "coolant": cool,
        "power_bill_savings_vs_legacy_usd_yr": round(power_savings_vs_legacy, 0),
        "water_saved_vs_legacy_m3_yr": round(water_saved_m3_yr, 0),
        "total_economic_savings_vs_legacy_usd_yr": round(econ_savings_vs_legacy, 0),
        "total_economic_savings_vs_ashrae_warm_usd_yr": round(econ_savings_vs_warm, 0),
        "total_economic_savings_vs_greedy_pue_ml_usd_yr": round(econ_savings_vs_greedy_pue, 0),
        "co2_avoided_vs_legacy_tons_yr": round(co2_saved_vs_legacy, 1),
        "tes_retrofit_capex_usd": round(capex_retrofit, 0),
        "five_year_npv_usd": round(npv_5yr, 0),
        "five_year_irr_pct": irr_pct,
        "simple_payback_months": payback_months,
        "periastra_n1_fail_hours_yr": peri["n1_fail_hours_yr"],
        "ashrae_warm_n1_fail_hours_yr": warm["n1_fail_hours_yr"],
        "greedy_pue_ml_n1_fail_hours_yr": pue_ml["n1_fail_hours_yr"],
    }

    audit_cert = sign_certificate({
        "rack_id": rack_id,
        "hub_id": hub_id,
        "n_racks": n_racks,
        "n_hours": n_hours,
        "fouling": fouling,
        "periastra_pue": peri["mean_pue"],
        "periastra_mfu_pct": peri["mean_mfu_pct"],
        "periastra_n1_fail_hours_yr": peri["n1_fail_hours_yr"],
        "total_economic_savings_vs_legacy_usd_yr": executive_roi["total_economic_savings_vs_legacy_usd_yr"],
        "max_first_law_error": round(peri["max_first_law_error"], 15),
    })

    return {
        "schema": "periastra.coolops.audit.v1",
        "wall_seconds": round(time.perf_counter() - t0, 3),
        "config": {
            "rack": platform.to_dict(),
            "hub": hub.to_dict(),
            "n_racks": n_racks,
            "fouling": fouling,
            "n_hours": n_hours,
        },
        "executive_roi": executive_roi,
        "strategies": results_by_strategy,
        "audit_certificate": audit_cert,
    }


def run_global_matrix_benchmark(
    *,
    n_racks: int = 400,
    fouling: float = 0.15,
    n_hours: int = 8760,
    seed: int = 2026,
) -> Dict[str, Any]:
    """Run full global 4-Hub x 3-Platform matrix benchmark (12 x 8,760 = 105,120 coupled hours)."""
    t0 = time.perf_counter()
    hubs = [h["hub_id"] for h in list_hubs()]
    racks = [r["rack_id"] for r in list_rack_platforms()]
    matrix: List[Dict[str, Any]] = []

    tot_n1_fail_warm = 0.0
    tot_n1_fail_pue = 0.0
    tot_n1_fail_peri = 0.0
    max_cons = 0.0
    savings_list: List[float] = []

    for rid in racks:
        for hid in hubs:
            aud = run_campus_audit(
                rack_id=rid,
                hub_id=hid,
                n_racks=n_racks,
                fouling=fouling,
                n_hours=n_hours,
                seed=seed,
            )
            roi = aud["executive_roi"]
            peri = aud["strategies"]["periastra_coolops_mpc"]["campus_annual"]
            leg = aud["strategies"]["legacy_chilled"]["campus_annual"]
            warm = aud["strategies"]["ashrae_warm_rule"]["campus_annual"]
            pue = aud["strategies"]["greedy_pue_ml"]["campus_annual"]

            tot_n1_fail_warm += warm["n1_fail_hours_yr"]
            tot_n1_fail_pue += pue["n1_fail_hours_yr"]
            tot_n1_fail_peri += peri["n1_fail_hours_yr"]
            max_cons = max(max_cons, peri["max_first_law_error"])
            savings_list.append(roi["total_economic_savings_vs_legacy_usd_yr"])

            matrix.append({
                "rack_id": rid,
                "hub_id": hid,
                "campus_it_mw": peri["campus_it_mw"],
                "legacy_pue": leg["mean_pue"],
                "warm_pue": warm["mean_pue"],
                "greedy_pue": pue["mean_pue"],
                "periastra_pue": peri["mean_pue"],
                "warm_mfu_pct": warm["mean_mfu_pct"],
                "greedy_mfu_pct": pue["mean_mfu_pct"],
                "periastra_mfu_pct": peri["mean_mfu_pct"],
                "warm_n1_fail_hrs": warm["n1_fail_hours_yr"],
                "greedy_n1_fail_hrs": pue["n1_fail_hours_yr"],
                "periastra_n1_fail_hrs": peri["n1_fail_hours_yr"],
                "power_savings_vs_legacy_usd_yr": roi["power_bill_savings_vs_legacy_usd_yr"],
                "econ_savings_vs_legacy_usd_yr": roi["total_economic_savings_vs_legacy_usd_yr"],
                "econ_savings_vs_greedy_usd_yr": roi["total_economic_savings_vs_greedy_pue_ml_usd_yr"],
                "co2_avoided_tons_yr": roi["co2_avoided_vs_legacy_tons_yr"],
                "five_year_npv_usd": roi["five_year_npv_usd"],
                "payback_months": roi["simple_payback_months"],
            })

    return {
        "schema": "periastra.coolops.global_benchmark.v1",
        "wall_seconds": round(time.perf_counter() - t0, 3),
        "total_simulated_physics_hours": len(racks) * len(hubs) * n_hours,
        "summary": {
            "combinations": len(matrix),
            "n_racks_per_campus": n_racks,
            "mean_annual_savings_vs_legacy_usd": round(sum(savings_list) / len(savings_list), 0),
            "max_annual_savings_vs_legacy_usd": round(max(savings_list), 0),
            "total_n1_fail_hours_ashrae_warm": round(tot_n1_fail_warm, 1),
            "total_n1_fail_hours_greedy_pue_ml": round(tot_n1_fail_pue, 1),
            "total_n1_fail_hours_periastra": round(tot_n1_fail_peri, 1),
            "max_first_law_conservation_err": max_cons,
        },
        "matrix": matrix,
    }
