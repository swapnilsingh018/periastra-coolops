"""Online Physics-Constrained Telemetry Calibration, CSV/EPW Ingestion & Read-Only Shadow-Mode Replay.

Enterprise sales & deployment workflow:
  1. Ingest real operator BMS / DCIM CSV telemetry (or EnergyPlus .epw weather files).
  2. Run damped Gauss-Newton System Identification (`calibrate_rack_from_telemetry`) to recover
     hidden cold-plate biofouling (f) and TIM degradation (delta_R_cond) directly from noisy
     field sensors — plus a predictive Days-to-Thermal-Wall maintenance forecast.
  3. Run Read-Only Shadow-Mode Replay (`run_shadow_mode_replay`) comparing the facility's actual
     recorded historical operations against Periastra CoolOps MPC without touching a single valve,
     producing a signed SHA-256 pilot savings report.
"""

from __future__ import annotations

import csv
import math
import random
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .certificates import sign_certificate
from .climates import HourlyEnvironment, _stull_wet_bulb
from .hardware import RackPlatform
from .mpc import solve_receding_horizon_mpc
from .physics import evaluate_rack_steady, simulate_n1_fault_transient
from .thermophysics import minimum_condensation_safe_tsup


@dataclass(frozen=True)
class BMSTelemetryPoint:
    timestamp: str
    t_amb_c: float
    rh_pct: float
    elec_price_kwh: float
    t_sup_c: float
    flow_frac: float
    power_cap_frac: float
    t_j_obs_c: float
    t_hbm_obs_c: float
    t_out_obs_c: float
    dp_obs_kpa: float
    p_facility_obs_kw: float
    grid_gco2_kwh: float = 350.0


def load_bms_telemetry_csv(path: str | Path) -> List[BMSTelemetryPoint]:
    """Load real operator BMS/DCIM hourly telemetry CSV into validated BMSTelemetryPoint records."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Telemetry CSV not found: {p}")
    rows: List[BMSTelemetryPoint] = []
    with p.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for idx, r in enumerate(reader):
            rows.append(
                BMSTelemetryPoint(
                    timestamp=str(r.get("timestamp", f"hour_{idx}")),
                    t_amb_c=float(r["t_amb_c"]),
                    rh_pct=float(r.get("rh_pct", 55.0)),
                    elec_price_kwh=float(r.get("elec_price_kwh", 0.14)),
                    t_sup_c=float(r["t_sup_c"]),
                    flow_frac=float(r.get("flow_frac", 1.0)),
                    power_cap_frac=float(r.get("power_cap_frac", 1.0)),
                    t_j_obs_c=float(r["t_j_obs_c"]),
                    t_hbm_obs_c=float(r["t_hbm_obs_c"]),
                    t_out_obs_c=float(r.get("t_out_obs_c", float(r["t_sup_c"]) + 10.0)),
                    dp_obs_kpa=float(r.get("dp_obs_kpa", 180.0)),
                    p_facility_obs_kw=float(r["p_facility_obs_kw"]),
                    grid_gco2_kwh=float(r.get("grid_gco2_kwh", 350.0)),
                )
            )
    if not rows:
        raise ValueError(f"Telemetry CSV {p} contained zero data rows")
    return rows


def load_epw_weather(path: str | Path, *, tou_offpeak: float = 0.07, tou_mid: float = 0.12, tou_peak: float = 0.22) -> List[HourlyEnvironment]:
    """Parse standard EnergyPlus Weather (.epw) TMY3 file (8 header lines + 8,760 hourly CSV rows)."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"EPW file not found: {p}")
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) < 10:
        raise ValueError("EPW file too short (<10 lines)")
    envs: List[HourlyEnvironment] = []
    for h, line in enumerate(lines[8:]):
        cols = line.split(",")
        if len(cols) < 9:
            continue
        t_amb = float(cols[6])
        rh = float(cols[8])
        t_wb = _stull_wet_bulb(t_amb, rh)
        hod = h % 24
        day = h // 24
        is_peak = 13 <= hod <= 19
        price = tou_peak if is_peak else (tou_mid if (7 <= hod <= 12 or 20 <= hod <= 21) else tou_offpeak)
        envs.append(
            HourlyEnvironment(
                hour_of_year=h,
                day_of_year=day,
                hour_of_day=hod,
                t_amb_c=round(t_amb, 2),
                t_wb_c=round(t_wb, 2),
                elec_price_kwh=round(price, 5),
                grid_gco2_kwh=350.0,
                is_peak_tou=is_peak,
            )
        )
    if not envs:
        raise ValueError("No valid hourly rows parsed from EPW file")
    return envs


def generate_realistic_bms_telemetry(
    platform: RackPlatform,
    hourly_env: List[HourlyEnvironment],
    *,
    true_fouling: float = 0.24,
    true_r_cond_delta: float = 0.0018,
    baseline_t_sup_c: float = 22.0,
    baseline_flow_frac: float = 1.0,
    coolant: str | None = None,
    sensor_noise_c: float = 0.22,
    dp_noise_kpa: float = 1.8,
    seed: int = 77,
) -> List[BMSTelemetryPoint]:
    """Synthesize realistic noisy BMS telemetry from a ground-truth degraded facility for validation/demo."""
    rng = random.Random(seed)
    cool = coolant or platform.default_coolant
    out: List[BMSTelemetryPoint] = []
    for i, env in enumerate(hourly_env):
        # Slight realistic rack load variation (0.86..1.00) + diurnal baseline drift
        pcap = max(0.84, min(1.0, 0.94 + 0.05 * math.sin(2.0 * math.pi * i / 17.0)))
        st = evaluate_rack_steady(
            platform,
            t_sup_c=baseline_t_sup_c,
            flow_frac=baseline_flow_frac,
            power_cap_frac=pcap,
            t_amb_c=env.t_amb_c,
            t_wb_c=env.t_wb_c,
            fouling=true_fouling,
            elec_price_kwh=env.elec_price_kwh,
            coolant=cool,
            r_cond_delta=true_r_cond_delta,
        )
        out.append(
            BMSTelemetryPoint(
                timestamp=f"2026-07-{1 + (i // 24):02d}T{env.hour_of_day:02d}:00:00Z",
                t_amb_c=env.t_amb_c,
                rh_pct=55.0,
                elec_price_kwh=env.elec_price_kwh,
                t_sup_c=baseline_t_sup_c,
                flow_frac=baseline_flow_frac,
                power_cap_frac=round(pcap, 4),
                t_j_obs_c=round(st.t_j_c + rng.gauss(0.0, sensor_noise_c), 3),
                t_hbm_obs_c=round(st.t_hbm_c + rng.gauss(0.0, sensor_noise_c), 3),
                t_out_obs_c=round(st.t_out_c + rng.gauss(0.0, sensor_noise_c * 0.6), 3),
                dp_obs_kpa=round(st.pressure_drop_kpa + rng.gauss(0.0, dp_noise_kpa), 2),
                p_facility_obs_kw=round(st.p_facility_total_kw * (1.0 + rng.gauss(0.0, 0.004)), 3),
                grid_gco2_kwh=env.grid_gco2_kwh,
            )
        )
    return out


def calibrate_rack_from_telemetry(
    platform: RackPlatform,
    observations: List[BMSTelemetryPoint],
    *,
    coolant: str | None = None,
    fouling_growth_per_day: float = 0.0015,
) -> Dict[str, Any]:
    """Damped Gauss-Newton (Levenberg-Marquardt) physics-constrained digital-twin identification.

    Jointly identifies hidden cold-plate biofouling `f` in [0, 0.85] and TIM degradation
    `r_cond_delta` in [-0.004, +0.012] K/W using multi-sensor residuals across
    (T_j, T_hbm, manifold dP). Because hydraulic dP depends directly on fouling `f` while T_j/T_hbm
    depend on both `f` and TIM `r_cond_delta`, the 2-parameter inverse problem is cleanly identifiable!
    """
    if len(observations) < 4:
        raise ValueError("Need at least 4 telemetry observations for system identification")
    cool = coolant or platform.default_coolant

    # Subsample cleanly up to 72 diverse points for fast sub-50ms Gauss-Newton convergence
    step = max(1, len(observations) // 72)
    obs = observations[::step]

    # Sensor standard deviations for weighted least squares (Fisher-optimal weighting)
    sig_t = 0.35   # C
    sig_dp = 3.0   # kPa

    def _residuals(f_est: float, dr_est: float) -> List[float]:
        res: List[float] = []
        for o in obs:
            twb = _stull_wet_bulb(o.t_amb_c, o.rh_pct)
            st = evaluate_rack_steady(
                platform,
                t_sup_c=o.t_sup_c,
                flow_frac=o.flow_frac,
                power_cap_frac=o.power_cap_frac,
                t_amb_c=o.t_amb_c,
                t_wb_c=twb,
                fouling=f_est,
                elec_price_kwh=o.elec_price_kwh,
                coolant=cool,
                r_cond_delta=dr_est,
            )
            res.append((st.t_j_c - o.t_j_obs_c) / sig_t)
            res.append((st.t_hbm_c - o.t_hbm_obs_c) / sig_t)
            res.append((st.pressure_drop_kpa - o.dp_obs_kpa) / sig_dp)
        return res

    f_hat = 0.10
    dr_hat = 0.0
    lam = 1e-2

    r_cur = _residuals(f_hat, dr_hat)
    loss_cur = sum(x * x for x in r_cur)

    for _ in range(20):
        eps_f = 1e-4
        eps_dr = 1e-6
        r_f = _residuals(min(0.85, f_hat + eps_f), dr_hat)
        r_dr = _residuals(f_hat, min(0.012, dr_hat + eps_dr))

        # Assemble 2x2 Gauss-Newton normal equations J^T J + lam * diag
        h11 = h12 = h22 = g1 = g2 = 0.0
        for i in range(len(r_cur)):
            j1 = (r_f[i] - r_cur[i]) / eps_f
            j2 = (r_dr[i] - r_cur[i]) / eps_dr
            h11 += j1 * j1
            h12 += j1 * j2
            h22 += j2 * j2
            g1 += j1 * r_cur[i]
            g2 += j2 * r_cur[i]

        a11 = h11 + lam * max(1.0, h11)
        a22 = h22 + lam * max(1.0, h22)
        det = a11 * a22 - h12 * h12
        if abs(det) < 1e-18:
            break
        df = -(a22 * g1 - h12 * g2) / det
        ddr = -(-h12 * g1 + a11 * g2) / det

        f_try = max(0.0, min(0.85, f_hat + max(-0.18, min(0.18, df))))
        dr_try = max(-0.004, min(0.012, dr_hat + max(-0.003, min(0.003, ddr))))
        r_try = _residuals(f_try, dr_try)
        loss_try = sum(x * x for x in r_try)
        if loss_try < loss_cur:
            f_hat, dr_hat = f_try, dr_try
            r_cur, loss_cur = r_try, loss_try
            lam = max(1e-5, lam * 0.4)
            if abs(df) < 1e-5 and abs(ddr) < 1e-7:
                break
        else:
            lam = min(1e4, lam * 4.0)

    # Evaluate calibrated accuracy across ALL observations
    tj_errs: List[float] = []
    th_errs: List[float] = []
    dp_errs: List[float] = []
    for o in observations:
        twb = _stull_wet_bulb(o.t_amb_c, o.rh_pct)
        st = evaluate_rack_steady(
            platform,
            t_sup_c=o.t_sup_c,
            flow_frac=o.flow_frac,
            power_cap_frac=o.power_cap_frac,
            t_amb_c=o.t_amb_c,
            t_wb_c=twb,
            fouling=f_hat,
            elec_price_kwh=o.elec_price_kwh,
            coolant=cool,
            r_cond_delta=dr_hat,
        )
        tj_errs.append(st.t_j_c - o.t_j_obs_c)
        th_errs.append(st.t_hbm_c - o.t_hbm_obs_c)
        dp_errs.append(st.pressure_drop_kpa - o.dp_obs_kpa)

    rmse_tj = math.sqrt(sum(e * e for e in tj_errs) / len(tj_errs))
    rmse_th = math.sqrt(sum(e * e for e in th_errs) / len(th_errs))
    rmse_dp = math.sqrt(sum(e * e for e in dp_errs) / len(dp_errs))

    # Predictive maintenance: estimate fouling level where 30 C supply first hits 85 C HBM4 wall
    f_crit = 0.85
    for k in range(int(f_hat * 100), 86):
        f_test = k / 100.0
        st_c = evaluate_rack_steady(
            platform, t_sup_c=30.0, flow_frac=1.0, fouling=f_test, coolant=cool, r_cond_delta=dr_hat
        )
        if not st_c.thermal_safe:
            f_crit = f_test
            break
    days_to_wall = max(0.0, (f_crit - f_hat) / max(1e-6, fouling_growth_per_day))

    payload = {
        "rack_id": platform.rack_id,
        "coolant": cool,
        "n_observations": len(observations),
        "identified_fouling": round(f_hat, 4),
        "identified_r_cond_delta_k_w": round(dr_hat, 6),
        "rmse_t_j_c": round(rmse_tj, 4),
        "rmse_t_hbm_c": round(rmse_th, 4),
        "rmse_dp_kpa": round(rmse_dp, 3),
        "critical_fouling_at_30c": round(f_crit, 3),
        "predicted_days_to_thermal_wall": round(days_to_wall, 1),
        "maintenance_status": "CLEAN_HEALTHY" if f_hat < 0.20 else ("SCHEDULE_FLUSH" if f_hat < 0.40 else "URGENT_COLDPLATE_CLEAN"),
    }
    return {
        "schema": "periastra.coolops.calibration.v2",
        "calibration": payload,
        "certificate": sign_certificate(payload),
    }


def run_shadow_mode_replay(
    platform: RackPlatform,
    telemetry: List[BMSTelemetryPoint],
    *,
    n_racks: int = 400,
    coolant: str | None = None,
    demand_charge_kw_mo: float = 16.0,
) -> Dict[str, Any]:
    """Read-Only Shadow-Mode Pilot Replay on historical BMS telemetry.

    Step 1: Identifies true hidden rack fouling & TIM degradation from telemetry.
    Step 2: Audits historical baseline power, water, peak demand, and N+1 pump-trip survival.
    Step 3: Runs 24-hour receding-horizon Bellman MPC in read-only shadow mode over the exact
            same weather, load, and tariff timeline, returning a SHA-256 signed ROI proof.
    """
    cool = coolant or platform.default_coolant
    cal = calibrate_rack_from_telemetry(platform, telemetry, coolant=cool)
    f_est = cal["calibration"]["identified_fouling"]
    dr_est = cal["calibration"]["identified_r_cond_delta_k_w"]

    # Convert telemetry rows into HourlyEnvironment sequence
    envs: List[HourlyEnvironment] = []
    base_elec_usd = 0.0
    base_peak_kw = 0.0
    base_water_l = 0.0
    base_co2_kg = 0.0
    base_n1_fails = 0
    base_throttle_hrs = 0

    for i, o in enumerate(telemetry):
        twb = _stull_wet_bulb(o.t_amb_c, o.rh_pct)
        hod = i % 24
        envs.append(
            HourlyEnvironment(
                hour_of_year=i,
                day_of_year=i // 24,
                hour_of_day=hod,
                t_amb_c=o.t_amb_c,
                t_wb_c=round(twb, 2),
                elec_price_kwh=o.elec_price_kwh,
                grid_gco2_kwh=o.grid_gco2_kwh,
                is_peak_tou=(13 <= hod <= 19),
            )
        )
        base_elec_usd += o.p_facility_obs_kw * o.elec_price_kwh
        base_peak_kw = max(base_peak_kw, o.p_facility_obs_kw)
        base_co2_kg += (o.p_facility_obs_kw * o.grid_gco2_kwh) / 1000.0
        st_b = evaluate_rack_steady(
            platform,
            t_sup_c=o.t_sup_c,
            flow_frac=o.flow_frac,
            power_cap_frac=o.power_cap_frac,
            t_amb_c=o.t_amb_c,
            t_wb_c=twb,
            fouling=f_est,
            elec_price_kwh=o.elec_price_kwh,
            coolant=cool,
            r_cond_delta=dr_est,
        )
        base_water_l += st_b.water_l_hr
        if o.t_j_obs_c > platform.t_j_wall_c or o.t_hbm_obs_c > platform.t_hbm_wall_c:
            base_throttle_hrs += 1
        # Sample N+1 check on baseline every 4 hours (extrapolated) for speed
        if i % 4 == 0:
            tr_b = simulate_n1_fault_transient(
                platform,
                t_sup_c=o.t_sup_c,
                flow_frac=o.flow_frac,
                power_cap_frac=o.power_cap_frac,
                fouling=f_est,
                fault_type="cdu_pump_trip",
                duration_s=180.0,
                n_steps=24,
                t_amb_c=o.t_amb_c,
                t_wb_c=twb,
                coolant=cool,
                r_cond_delta=dr_est,
            )
            if not tr_b.survived:
                base_n1_fails += min(4, len(telemetry) - i)

    # Replay Periastra CoolOps Bellman MPC in 24-hour rolling blocks across the telemetry window
    mpc_elec_usd = 0.0
    mpc_peak_kw = 0.0
    mpc_water_l = 0.0
    mpc_co2_kg = 0.0
    mpc_n1_fails = 0
    max_slew = 0.0
    soc = 60.0
    prev_ts: Optional[float] = telemetry[0].t_sup_c

    for start in range(0, len(envs), 24):
        chunk = envs[start : start + 24]
        if len(chunk) < 2:
            break
        pcap_chunk = [o.power_cap_frac for o in telemetry[start : start + len(chunk)]]
        res = solve_receding_horizon_mpc(
            platform,
            chunk,
            fouling=f_est,
            coolant=cool,
            initial_soc_kwh=soc,
            demand_charge_kw_mo=demand_charge_kw_mo,
            prev_t_sup_c=prev_ts,
            require_n1_survival=True,
            power_cap_profile=pcap_chunk,
        )
        s = res["summary"]
        mpc_elec_usd += s["bellman_elec_usd_per_rack"]
        mpc_peak_kw = max(mpc_peak_kw, s["bellman_peak_kw_per_rack"])
        mpc_water_l += s["total_water_liters_per_rack"]
        mpc_co2_kg += s["total_co2_kg_per_rack"]
        mpc_n1_fails += s["n1_fail_hours"]
        max_slew = max(max_slew, s["max_slew_c_per_hr"])
        last_pt = res["trajectory"][-1]
        soc = last_pt["tes_soc_kwh"]
        prev_ts = last_pt["t_sup_c"]

    n_hrs = len(telemetry)
    scale_yr = 8760.0 / max(1, n_hrs)
    ann_energy_save = (base_elec_usd - mpc_elec_usd) * scale_yr * n_racks
    ann_demand_save = (base_peak_kw - mpc_peak_kw) * demand_charge_kw_mo * 12.0 * n_racks
    ann_total_save = ann_energy_save + ann_demand_save
    ann_water_save_m3 = ((base_water_l - mpc_water_l) / 1000.0) * scale_yr * n_racks
    ann_co2_save_tons = ((base_co2_kg - mpc_co2_kg) / 1000.0) * scale_yr * n_racks

    summary = {
        "rack_id": platform.rack_id,
        "coolant": cool,
        "n_racks": n_racks,
        "replayed_hours": n_hrs,
        "identified_fouling": f_est,
        "identified_r_cond_delta_k_w": dr_est,
        "calibration_rmse_t_j_c": cal["calibration"]["rmse_t_j_c"],
        "annualized_energy_savings_usd": round(ann_energy_save, 0),
        "annualized_demand_savings_usd": round(ann_demand_save, 0),
        "annualized_total_power_savings_usd": round(ann_total_save, 0),
        "annualized_water_saved_m3": round(ann_water_save_m3, 1),
        "annualized_co2_avoided_tons": round(ann_co2_save_tons, 1),
        "baseline_peak_campus_mw": round((base_peak_kw * n_racks) / 1000.0, 2),
        "coolops_peak_campus_mw": round((mpc_peak_kw * n_racks) / 1000.0, 2),
        "baseline_n1_fail_hours": base_n1_fails,
        "coolops_n1_fail_hours": mpc_n1_fails,
        "max_slew_c_per_hr": round(max_slew, 3),
    }
    return {
        "schema": "periastra.coolops.shadow_replay.v2",
        "calibration": cal["calibration"],
        "shadow_roi": summary,
        "certificate": sign_certificate(summary),
    }
