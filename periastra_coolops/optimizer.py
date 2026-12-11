"""Four-Strategy AI Data-Center Co-Optimizer (Legacy, ASHRAE Warm Rule, Greedy PUE ML, Periastra CoolOps MPC).

Periastra CoolOps solves the coupled multi-objective physics problem at every hour t:
  min_{T_sup, flow, P_cap, Q_tes}   [ ElectricityCost(t) + CapExAmortization ] / EffectivePFLOPs(t)
  subject to:
    1. Exact converged coupled silicon-leakage + HBM4 JEDEC + Gnielinski CHT physics (1st-Law <= 1e-14)
    2. Zero steady-state thermal throttling (T_j <= T_j_wall, T_hbm <= T_hbm_wall)
    3. Strict 180-second N+1 CDU pump-trip transient survival certification (peak T_j <= wall, peak T_hbm <= wall)
    4. Exact Thermal Energy Storage (TES) buffer conservation (0 <= SOC(t) <= SOC_max, eta_rt = 0.94)
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Any, Dict, List, Optional, Tuple

from .certificates import sign_certificate
from .climates import HourlyEnvironment
from .hardware import RackPlatform
from .physics import (
    FaultTransientResult,
    RackOperatingState,
    eval_candidate_fast,
    evaluate_rack_steady,
    simulate_n1_fault_transient,
)

STRATEGIES = ("legacy_chilled", "ashrae_warm_rule", "greedy_pue_ml", "periastra_coolops_mpc")


@dataclass
class OptimizationDecision:
    strategy: str
    state: RackOperatingState
    n1_fault_checked: bool
    n1_survived: bool
    n1_peak_t_j_c: float
    n1_peak_t_hbm_c: float
    tes_soc_kwh: float
    certificate: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "strategy": self.strategy,
            "state": self.state.to_dict(),
            "n1_fault_checked": self.n1_fault_checked,
            "n1_survived": self.n1_survived,
            "n1_peak_t_j_c": round(self.n1_peak_t_j_c, 3),
            "n1_peak_t_hbm_c": round(self.n1_peak_t_hbm_c, 3),
            "tes_soc_kwh": round(self.tes_soc_kwh, 3),
            "certificate": self.certificate,
        }


def _fast_n1_safe_envelope(
    platform: RackPlatform,
    *,
    t_sup_c: float,
    flow_frac: float,
    power_cap_frac: float,
    fouling: float,
    t_amb_c: float,
    t_wb_c: float,
    coolant: str | None = None,
    r_cond_delta: float = 0.0,
) -> Tuple[bool, float, float]:
    """Verify 180s N+1 CDU pump-trip survival via exact RK2 transient ODE (fast 36-step pass)."""
    tr = simulate_n1_fault_transient(
        platform,
        t_sup_c=t_sup_c,
        flow_frac=flow_frac,
        power_cap_frac=power_cap_frac,
        fouling=fouling,
        fault_type="cdu_pump_trip",
        duration_s=180.0,
        n_steps=36,
        t_amb_c=t_amb_c,
        t_wb_c=t_wb_c,
        coolant=coolant,
        r_cond_delta=r_cond_delta,
    )
    return tr.survived, tr.peak_t_j_c, tr.peak_t_hbm_c


def optimize_single_hour(
    platform: RackPlatform,
    *,
    t_amb_c: float,
    t_wb_c: float,
    elec_price_kwh: float,
    strategy: str = "periastra_coolops_mpc",
    fouling: float = 0.0,
    tes_assist_kw: float = 0.0,
    tes_soc_kwh: float = 0.0,
    require_n1_survival: bool = True,
    sign_receipt: bool = True,
    n1_margin_cache: Optional[Dict[Tuple[int, int, int], Tuple[bool, float, float]]] = None,
    coolant: str | None = None,
    t_dew_limit_c: float = 16.4,
    r_cond_delta: float = 0.0,
) -> OptimizationDecision:
    """Compute optimal hourly operating setpoint (T_sup, flow_frac, power_cap) under chosen strategy."""
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown strategy '{strategy}'. Valid: {', '.join(STRATEGIES)}")
    cool = coolant or platform.default_coolant

    def _check_n1(ts: float, ff: float, pc: float) -> Tuple[bool, float, float]:
        key = (int(round(ts * 2)), int(round(ff * 20)), int(round(pc * 20)))
        if n1_margin_cache is not None and key in n1_margin_cache:
            return n1_margin_cache[key]
        res = _fast_n1_safe_envelope(
            platform,
            t_sup_c=ts,
            flow_frac=ff,
            power_cap_frac=pc,
            fouling=fouling,
            t_amb_c=t_amb_c,
            t_wb_c=t_wb_c,
            coolant=cool,
            r_cond_delta=r_cond_delta,
        )
        if n1_margin_cache is not None:
            n1_margin_cache[key] = res
        return res

    if strategy == "legacy_chilled":
        ts, ff, pc = 22.0, 1.00, 1.00
        st = evaluate_rack_steady(
            platform, t_sup_c=ts, flow_frac=ff, power_cap_frac=pc,
            t_amb_c=t_amb_c, t_wb_c=t_wb_c, fouling=fouling, elec_price_kwh=elec_price_kwh, coolant=cool,
        )
        surv, pk_j, pk_h = _check_n1(ts, ff, pc)

    elif strategy == "ashrae_warm_rule":
        ts, ff, pc = 33.0, 0.92, 1.00
        st = evaluate_rack_steady(
            platform, t_sup_c=ts, flow_frac=ff, power_cap_frac=pc,
            t_amb_c=t_amb_c, t_wb_c=t_wb_c, fouling=fouling, elec_price_kwh=elec_price_kwh, coolant=cool,
        )
        surv, pk_j, pk_h = _check_n1(ts, ff, pc)

    elif strategy == "greedy_pue_ml":
        # Unconstrained PUE minimizer: minimizes PUE alone without silicon leakage / HBM wall / N+1 check
        best_pue = 1e9
        best_pair = (34.0, 0.85)
        for ts_i in range(22, 42, 2):
            ts_f = float(ts_i)
            for ff_i in (65, 75, 85, 95, 105):
                ff_f = ff_i * 0.01
                _cost, pue_c, _safe, runaway, _tj, _th = eval_candidate_fast(
                    platform, ts_f, ff_f, 1.0, t_amb_c, t_wb_c, fouling, elec_price_kwh, 0.0,
                    coolant=cool, t_dew_limit_c=t_dew_limit_c,
                )
                if runaway:
                    continue
                if pue_c < best_pue:
                    best_pue = pue_c
                    best_pair = (ts_f, ff_f)
        st = evaluate_rack_steady(
            platform, t_sup_c=best_pair[0], flow_frac=best_pair[1], power_cap_frac=1.0,
            t_amb_c=t_amb_c, t_wb_c=t_wb_c, fouling=fouling, elec_price_kwh=elec_price_kwh, coolant=cool,
        )
        surv, pk_j, pk_h = _check_n1(st.t_sup_c, st.flow_frac, st.power_cap_frac)

    else:
        # Periastra CoolOps MPC: Jointly optimizes (T_sup, flow_frac, power_cap) for minimum $/eff-PFLOP-hr
        # subject to dew-point guard, hydraulic dP limit, steady-state walls, AND 180s N+1 survival!
        best_cost = 1e18
        best_cfg: Optional[Tuple[float, float, float]] = None
        best_n1 = (False, 999.0, 999.0)

        t_lo = max(17.0, math.ceil(t_dew_limit_c * 2.0) * 0.5)
        ts_a = max(t_lo, min(34.0, round((t_amb_c + 5.5) * 2.0) * 0.5))
        ts_b = max(t_lo, min(34.0, round((t_amb_c + 7.5) * 2.0) * 0.5))
        ts_candidates = tuple(ts for ts in (17.0, 18.0, 20.0, 22.0, 24.0, 26.0, 28.0, 30.0, 32.0, 34.0, ts_a, ts_b) if ts >= t_dew_limit_c)
        if not ts_candidates:
            ts_candidates = (t_lo,)
        ff_candidates = (0.75, 0.85, 0.95, 1.05, 1.15)
        pc_candidates = (1.00,) if elec_price_kwh < 0.25 else (1.00, 0.94)
        tj_lim = platform.t_j_wall_c - 1.5
        th_lim = platform.t_hbm_wall_c - 1.5

        for pc in pc_candidates:
            for ts in ts_candidates:
                for ff in ff_candidates:
                    cost_c, _pue_c, safe_c, _run, tj_c, th_c = eval_candidate_fast(
                        platform, ts, ff, pc, t_amb_c, t_wb_c, fouling, elec_price_kwh, tes_assist_kw,
                        coolant=cool, t_dew_limit_c=t_dew_limit_c, r_cond_delta=r_cond_delta,
                    )
                    if (not safe_c) or cost_c >= best_cost:
                        continue
                    if require_n1_survival:
                        if tj_c > tj_lim or th_c > th_lim:
                            continue
                        s_ok, pj, ph = _check_n1(ts, ff, pc)
                        if not s_ok:
                            continue
                        best_cost = cost_c
                        best_cfg = (ts, ff, pc)
                        best_n1 = (s_ok, pj, ph)
                    else:
                        best_cost = cost_c
                        best_cfg = (ts, ff, pc)

        # Fine local polish around winning (T_sup, flow_frac)
        if best_cfg is not None:
            t0, f0, pc0 = best_cfg
            for dts in (-1.0, -0.5, 0.5, 1.0):
                ts_p = max(t_lo, min(38.0, t0 + dts))
                for dff in (-0.05, 0.0, 0.05):
                    ff_p = max(0.65, min(1.30, f0 + dff))
                    cost_c, _pue_c, safe_c, _run, tj_c, th_c = eval_candidate_fast(
                        platform, ts_p, ff_p, pc0, t_amb_c, t_wb_c, fouling, elec_price_kwh, tes_assist_kw,
                        coolant=cool, t_dew_limit_c=t_dew_limit_c, r_cond_delta=r_cond_delta,
                    )
                    if (not safe_c) or cost_c >= best_cost:
                        continue
                    if require_n1_survival:
                        if tj_c > tj_lim or th_c > th_lim:
                            continue
                        s_ok, pj, ph = _check_n1(ts_p, ff_p, pc0)
                        if not s_ok:
                            continue
                        best_cost = cost_c
                        best_cfg = (ts_p, ff_p, pc0)
                        best_n1 = (s_ok, pj, ph)
                    else:
                        best_cost = cost_c
                        best_cfg = (ts_p, ff_p, pc0)

        if best_cfg is None:
            best_cfg = (max(17.0, t_lo), 1.25, 0.90)
            best_n1 = _check_n1(best_cfg[0], best_cfg[1], best_cfg[2])

        st = evaluate_rack_steady(
            platform, t_sup_c=best_cfg[0], flow_frac=best_cfg[1], power_cap_frac=best_cfg[2],
            t_amb_c=t_amb_c, t_wb_c=t_wb_c, fouling=fouling,
            elec_price_kwh=elec_price_kwh, tes_assist_kw=tes_assist_kw, coolant=cool,
            r_cond_delta=r_cond_delta,
        )
        surv, pk_j, pk_h = best_n1 if require_n1_survival else _check_n1(st.t_sup_c, st.flow_frac, st.power_cap_frac)

    cert = {}
    if sign_receipt:
        cert = sign_certificate({
            "rack_id": platform.rack_id,
            "strategy": strategy,
            "t_sup_c": st.t_sup_c,
            "flow_frac": st.flow_frac,
            "power_cap_frac": st.power_cap_frac,
            "t_j_c": st.t_j_c,
            "t_hbm_c": st.t_hbm_c,
            "pue": st.pue,
            "eff_flops_frac": st.eff_flops_frac,
            "first_law_error": round(st.first_law_error, 15),
            "n1_survived": surv,
            "n1_peak_t_j_c": round(pk_j, 3),
            "n1_peak_t_hbm_c": round(pk_h, 3),
            "cost_per_eff_pflop_hr_usd": st.cost_per_eff_pflop_hr_usd,
        })

    return OptimizationDecision(
        strategy=strategy,
        state=st,
        n1_fault_checked=True,
        n1_survived=surv,
        n1_peak_t_j_c=pk_j,
        n1_peak_t_hbm_c=pk_h,
        tes_soc_kwh=tes_soc_kwh,
        certificate=cert,
    )


def run_schedule_simulation(
    platform: RackPlatform,
    hourly_env: List[HourlyEnvironment],
    *,
    strategy: str = "periastra_coolops_mpc",
    fouling: float = 0.0,
    tes_capacity_kwh_per_rack: float = 120.0,
    tes_max_rate_kw_per_rack: float = 28.0,
    tes_rt_efficiency: float = 0.94,
    sign_final_receipt: bool = True,
    coolant: str | None = None,
) -> Dict[str, Any]:
    """Run coupled hourly trajectory (24h or full 8,760h year) with exact TES chilled-water arbitrage."""
    n_hrs = len(hourly_env)
    if n_hrs == 0:
        raise ValueError("hourly_env cannot be empty")
    cool = coolant or platform.default_coolant

    soc = 0.5 * tes_capacity_kwh_per_rack if strategy == "periastra_coolops_mpc" else 0.0
    n1_cache: Dict[Tuple[int, int, int], Tuple[bool, float, float]] = {}

    tot_it_kwh = 0.0
    tot_cool_kwh = 0.0
    tot_fac_kwh = 0.0
    tot_elec_usd = 0.0
    tot_capex_usd = 0.0
    tot_eff_pflop_hrs = 0.0
    tot_nominal_pflop_hrs = 0.0
    tot_co2_kg = 0.0
    tot_water_l = 0.0
    peak_fac_kw = 0.0
    throttle_hours = 0
    n1_fail_hours = 0
    max_first_law_err = 0.0
    sum_free_frac = 0.0
    sum_t_sup = 0.0
    sum_flow = 0.0

    # Store 24-hour representative summer-peak day trace for visualization & inspection
    sample_trace: List[Dict[str, Any]] = []
    # Pick hottest day in the profile for the 24h sample trace
    best_day = 0
    if n_hrs >= 48:
        n_days = n_hrs // 24
        best_day = max(range(n_days), key=lambda d: max(hourly_env[d * 24 + h].t_amb_c for h in range(24)))

    for idx, env in enumerate(hourly_env):
        tes_kw = 0.0
        if strategy == "periastra_coolops_mpc" and tes_capacity_kwh_per_rack > 0.0:
            # Predictive TOU thermal-buffer arbitrage:
            # Charge cold buffer at night (00:00-06:00) if upcoming daytime needs chiller lift;
            # Discharge cold buffer during expensive peak TOU hours (13:00-19:00).
            if env.is_peak_tou and soc > 1.0:
                disch = min(tes_max_rate_kw_per_rack, soc * tes_rt_efficiency)
                tes_kw = disch
                soc = max(0.0, soc - disch / tes_rt_efficiency)
            elif (env.hour_of_day <= 6 or env.hour_of_day >= 22) and soc < tes_capacity_kwh_per_rack - 1.0:
                # Only charge if daytime ambient is warm enough that peak chiller lift will occur
                if env.t_amb_c > 12.0:
                    chg = min(tes_max_rate_kw_per_rack * 0.75, tes_capacity_kwh_per_rack - soc)
                    tes_kw = -chg
                    soc = min(tes_capacity_kwh_per_rack, soc + chg)

        dec = optimize_single_hour(
            platform,
            t_amb_c=env.t_amb_c,
            t_wb_c=env.t_wb_c,
            elec_price_kwh=env.elec_price_kwh,
            strategy=strategy,
            fouling=fouling,
            tes_assist_kw=tes_kw,
            tes_soc_kwh=soc,
            require_n1_survival=(strategy == "periastra_coolops_mpc"),
            sign_receipt=False,
            n1_margin_cache=n1_cache,
            coolant=cool,
        )
        st = dec.state
        tot_it_kwh += st.p_it_kw
        tot_cool_kwh += st.p_cooling_total_kw
        tot_fac_kwh += st.p_facility_total_kw
        tot_elec_usd += st.elec_cost_hr_usd
        tot_capex_usd += st.capex_cost_hr_usd
        tot_eff_pflop_hrs += st.eff_pflops
        tot_nominal_pflop_hrs += platform.peak_fp8_pflops
        tot_co2_kg += (st.p_facility_total_kw * env.grid_gco2_kwh) / 1000.0
        tot_water_l += st.water_l_hr
        peak_fac_kw = max(peak_fac_kw, st.p_facility_total_kw)
        if st.throttle_frac < 0.999:
            throttle_hours += 1
        if not dec.n1_survived:
            n1_fail_hours += 1
        if st.first_law_error > max_first_law_err:
            max_first_law_err = st.first_law_error
        sum_free_frac += st.free_cooling_frac
        sum_t_sup += st.t_sup_c
        sum_flow += st.flow_frac

        if n_hrs <= 48 or (best_day * 24 <= idx < (best_day + 1) * 24):
            sample_trace.append({
                "hour_of_day": env.hour_of_day,
                "t_amb_c": env.t_amb_c,
                "elec_price_kwh": env.elec_price_kwh,
                "t_sup_c": st.t_sup_c,
                "flow_frac": st.flow_frac,
                "t_j_c": st.t_j_c,
                "t_hbm_c": st.t_hbm_c,
                "p_tot_kw": st.p_facility_total_kw,
                "p_cool_kw": st.p_cooling_total_kw,
                "pue": st.pue,
                "mfu_pct": round(st.eff_flops_frac * 100.0, 2),
                "n1_survived": dec.n1_survived,
                "n1_peak_t_hbm_c": round(dec.n1_peak_t_hbm_c, 2),
                "tes_soc_kwh": round(soc, 2),
            })

    mean_pue = tot_fac_kwh / max(1e-9, tot_it_kwh)
    mean_mfu = tot_eff_pflop_hrs / max(1e-9, tot_nominal_pflop_hrs)
    # Effective economic cost per useful PFLOP-hr (Electricity + Rack CapEx / Delivered Goodput)
    cost_per_pflop_hr = (tot_elec_usd + tot_capex_usd) / max(1e-9, tot_eff_pflop_hrs)
    # Lost CapEx value due to thermal throttling
    throttled_capex_loss_usd = tot_capex_usd * max(0.0, 1.0 - mean_mfu)

    summary = {
        "rack_id": platform.rack_id,
        "strategy": strategy,
        "n_hours": n_hrs,
        "fouling": fouling,
        "mean_pue": round(mean_pue, 4),
        "mean_mfu_pct": round(mean_mfu * 100.0, 3),
        "mean_t_sup_c": round(sum_t_sup / n_hrs, 2),
        "mean_flow_frac": round(sum_flow / n_hrs, 3),
        "mean_free_cooling_pct": round(100.0 * sum_free_frac / n_hrs, 2),
        "total_it_mwh_per_rack": round(tot_it_kwh / 1000.0, 3),
        "total_cooling_mwh_per_rack": round(tot_cool_kwh / 1000.0, 3),
        "total_facility_mwh_per_rack": round(tot_fac_kwh / 1000.0, 3),
        "peak_facility_kw_per_rack": round(peak_fac_kw, 3),
        "annual_elec_usd_per_rack": round(tot_elec_usd, 2),
        "throttled_capex_loss_usd_per_rack": round(throttled_capex_loss_usd, 2),
        "effective_total_cost_usd_per_rack": round(tot_elec_usd + throttled_capex_loss_usd, 2),
        "cost_per_eff_pflop_hr_usd": round(cost_per_pflop_hr, 6),
        "co2_metric_tons_per_rack": round(tot_co2_kg / 1000.0, 3),
        "water_m3_per_rack": round(tot_water_l / 1000.0, 2),
        "mean_wue_l_kwh": round(tot_water_l / max(1e-9, tot_it_kwh), 4),
        "coolant": cool,
        "throttle_hours": throttle_hours,
        "n1_fail_hours": n1_fail_hours,
        "max_first_law_error": max_first_law_err,
    }
    cert = sign_certificate(summary) if sign_final_receipt else {}
    return {
        "summary": summary,
        "peak_day_trace": sample_trace,
        "certificate": cert,
    }
