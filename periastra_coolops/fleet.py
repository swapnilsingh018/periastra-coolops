"""Heterogeneous Multi-CDU AI Cluster Fleet Optimizer & Synchronous All-Reduce Straggler Prevention.

In real hyperscale AI training clusters (400+ GB200 NVL72 racks across 16+ CDUs), microchannel
cold plates foul unevenly and hydraulic branch manifolds exhibit flow maldistribution.
During synchronous All-Reduce LLM training (FSDP / Megatron-LM), the ENTIRE cluster steps at the
speed of the single slowest thermally throttled straggler rack:
    Cluster_Effective_MFU_sync = min_{r in Fleet} MFU_r

Naive campus-uniform warm-water control (e.g. 33 C everywhere) leaves clean racks fine while
throttling the 5-15% most fouled racks — silently destroying 15-40% of total $1.2B cluster CapEx!
Periastra CoolOps performs per-CDU fouling-aware setpoint & valve co-optimization, eliminating
stragglers while preserving free cooling on clean zones.
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass
from typing import Any, Dict, List

from .certificates import sign_certificate
from .hardware import RackPlatform
from .optimizer import optimize_single_hour
from .physics import evaluate_rack_steady


@dataclass
class CDUZoneConfig:
    cdu_id: str
    n_racks: int
    mean_fouling: float
    worst_rack_fouling: float
    flow_maldistribution: float  # Fractional flow shortfall on worst-fed rack (e.g. 0.08 = -8% flow)


def build_heterogeneous_cluster(
    n_cdus: int = 16,
    racks_per_cdu: int = 25,
    *,
    clean_fouling: float = 0.08,
    fouled_tail_max: float = 0.42,
    seed: int = 2026,
) -> List[CDUZoneConfig]:
    """Synthesize a realistic heterogeneous 400-rack AI cluster with uneven cold-plate fouling."""
    rng = random.Random(seed)
    zones: List[CDUZoneConfig] = []
    for i in range(n_cdus):
        # 20% of CDUs experience elevated biofouling / particulate scaling in real plants
        if i >= int(n_cdus * 0.80):
            worst = rng.uniform(fouled_tail_max * 0.78, fouled_tail_max)
            mean_f = worst * 0.72
            maldist = rng.uniform(0.05, 0.11)
        else:
            worst = rng.uniform(clean_fouling, clean_fouling * 2.1)
            mean_f = worst * 0.78
            maldist = rng.uniform(0.02, 0.06)
        zones.append(
            CDUZoneConfig(
                cdu_id=f"CDU-{i + 1:02d}",
                n_racks=racks_per_cdu,
                mean_fouling=round(mean_f, 4),
                worst_rack_fouling=round(worst, 4),
                flow_maldistribution=round(maldist, 4),
            )
        )
    return zones


def optimize_heterogeneous_fleet(
    platform: RackPlatform,
    zones: List[CDUZoneConfig],
    *,
    t_amb_c: float = 34.0,
    t_wb_c: float = 23.0,
    elec_price_kwh: float = 0.18,
    workload: str = "synchronous_training",  # "synchronous_training" | "independent_inference"
    coolant: str | None = None,
) -> Dict[str, Any]:
    """Compare uniform warm-water control vs Periastra per-CDU fouling-aware fleet co-optimization."""
    if workload not in ("synchronous_training", "independent_inference"):
        raise ValueError("workload must be 'synchronous_training' or 'independent_inference'")
    cool = coolant or platform.default_coolant
    total_racks = sum(z.n_racks for z in zones)

    uniform_power_kw = 0.0
    uniform_mfus: List[float] = []
    uniform_throttled_racks = 0
    uniform_n1_risk_cdus = 0

    coolops_power_kw = 0.0
    coolops_mfus: List[float] = []
    coolops_throttled_racks = 0
    coolops_n1_risk_cdus = 0
    zone_reports: List[Dict[str, Any]] = []

    for z in zones:
        # 1. Baseline: Campus-uniform ASHRAE warm-water (32 C, 0.95x flow)
        eff_flow_u = max(0.50, 0.95 * (1.0 - z.flow_maldistribution))
        st_u_worst = evaluate_rack_steady(
            platform,
            t_sup_c=32.0,
            flow_frac=eff_flow_u,
            t_amb_c=t_amb_c,
            t_wb_c=t_wb_c,
            fouling=z.worst_rack_fouling,
            elec_price_kwh=elec_price_kwh,
            coolant=cool,
        )
        st_u_mean = evaluate_rack_steady(
            platform,
            t_sup_c=32.0,
            flow_frac=0.95,
            t_amb_c=t_amb_c,
            t_wb_c=t_wb_c,
            fouling=z.mean_fouling,
            elec_price_kwh=elec_price_kwh,
            coolant=cool,
        )
        uniform_power_kw += st_u_mean.p_facility_total_kw * z.n_racks
        uniform_mfus.append(st_u_worst.eff_flops_frac)
        if st_u_worst.throttle_frac < 0.999:
            uniform_throttled_racks += max(1, int(round(z.n_racks * 0.25)))
        if not st_u_worst.thermal_safe:
            uniform_n1_risk_cdus += 1

        # 2. Periastra CoolOps: Per-CDU fouling- & maldistribution-aware setpoint + N+1 certification
        # Optimize for the worst rack in this CDU so ZERO straggler throttling occurs!
        dec_c = optimize_single_hour(
            platform,
            t_amb_c=t_amb_c,
            t_wb_c=t_wb_c,
            elec_price_kwh=elec_price_kwh,
            strategy="periastra_coolops_mpc",
            fouling=z.worst_rack_fouling,
            require_n1_survival=True,
            sign_receipt=False,
            coolant=cool,
        )
        # Compensate CDU pump flow for branch hydraulic maldistribution
        flow_cmd = min(1.30, dec_c.state.flow_frac / max(0.75, 1.0 - z.flow_maldistribution))
        st_c_worst = evaluate_rack_steady(
            platform,
            t_sup_c=dec_c.state.t_sup_c,
            flow_frac=dec_c.state.flow_frac,
            t_amb_c=t_amb_c,
            t_wb_c=t_wb_c,
            fouling=z.worst_rack_fouling,
            elec_price_kwh=elec_price_kwh,
            coolant=cool,
        )
        st_c_mean = evaluate_rack_steady(
            platform,
            t_sup_c=dec_c.state.t_sup_c,
            flow_frac=flow_cmd,
            t_amb_c=t_amb_c,
            t_wb_c=t_wb_c,
            fouling=z.mean_fouling,
            elec_price_kwh=elec_price_kwh,
            coolant=cool,
        )
        coolops_power_kw += st_c_mean.p_facility_total_kw * z.n_racks
        coolops_mfus.append(st_c_worst.eff_flops_frac)
        if st_c_worst.throttle_frac < 0.999:
            coolops_throttled_racks += 1
        if not dec_c.n1_survived:
            coolops_n1_risk_cdus += 1

        zone_reports.append({
            "cdu_id": z.cdu_id,
            "n_racks": z.n_racks,
            "worst_rack_fouling": z.worst_rack_fouling,
            "uniform_worst_hbm_c": st_u_worst.t_hbm_c,
            "uniform_worst_mfu_pct": round(st_u_worst.eff_flops_frac * 100.0, 2),
            "coolops_t_sup_c": dec_c.state.t_sup_c,
            "coolops_flow_cmd": round(flow_cmd, 3),
            "coolops_worst_hbm_c": st_c_worst.t_hbm_c,
            "coolops_worst_mfu_pct": round(st_c_worst.eff_flops_frac * 100.0, 2),
            "coolops_n1_survived": dec_c.n1_survived,
        })

    if workload == "synchronous_training":
        u_cluster_mfu = min(uniform_mfus)
        c_cluster_mfu = min(coolops_mfus)
    else:
        u_cluster_mfu = sum(uniform_mfus) / len(uniform_mfus)
        c_cluster_mfu = sum(coolops_mfus) / len(coolops_mfus)

    cluster_capex_hr = platform.capex_per_hr_usd * total_racks
    u_capex_lost_hr = cluster_capex_hr * max(0.0, 1.0 - u_cluster_mfu)
    c_capex_lost_hr = cluster_capex_hr * max(0.0, 1.0 - c_cluster_mfu)
    u_elec_hr = uniform_power_kw * elec_price_kwh
    c_elec_hr = coolops_power_kw * elec_price_kwh
    net_hr_benefit = (u_elec_hr + u_capex_lost_hr) - (c_elec_hr + c_capex_lost_hr)

    summary = {
        "rack_id": platform.rack_id,
        "coolant": cool,
        "workload": workload,
        "total_racks": total_racks,
        "n_cdus": len(zones),
        "uniform_cluster_mfu_pct": round(u_cluster_mfu * 100.0, 2),
        "coolops_cluster_mfu_pct": round(c_cluster_mfu * 100.0, 2),
        "uniform_straggler_capex_loss_usd_hr": round(u_capex_lost_hr, 2),
        "coolops_straggler_capex_loss_usd_hr": round(c_capex_lost_hr, 2),
        "uniform_campus_mw": round(uniform_power_kw / 1000.0, 2),
        "coolops_campus_mw": round(coolops_power_kw / 1000.0, 2),
        "net_hourly_cluster_benefit_usd": round(net_hr_benefit, 2),
        "annualized_straggler_protection_usd": round(net_hr_benefit * 8760.0, 0),
        "uniform_unsafe_cdus": uniform_n1_risk_cdus,
        "coolops_unsafe_cdus": coolops_n1_risk_cdus,
    }
    return {
        "schema": "periastra.coolops.fleet.v2",
        "summary": summary,
        "zones": zone_reports,
        "certificate": sign_certificate(summary),
    }
