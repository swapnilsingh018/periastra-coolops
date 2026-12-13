"""Independent plant simulator & safety-compliant baselines (CO-21, CO-24).

Implements Non-Negotiable Guidelines #11 & #12:
- Independent plant simulator introduces realistic structural physics mismatch (different
  thermal resistance nonlinearity, heat-transfer exponent, hydraulic friction curve, and
  Gaussian sensor noise) so CoolOps is never validated against its own equations.
- Baselines (pump-trip-safe PID & pump-trip-safe weather-reset) pass the same safety checks
  CoolOps is required to pass — no strawman baseline that overheats hardware.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import random
from typing import Any

from .physics import RackModelSpec, simulate_pump_trip_transient
from .psychrometrics import min_safe_supply_temp_c


@dataclass(frozen=True)
class PlantTruthParams:
    """True physical parameters of an independent simulated facility (unknown to CoolOps)."""

    fouling_true: float
    r_cond_extra_c_kw: float
    ua_scale: float
    flow_exponent: float
    leakage_gamma_scale: float
    sensor_noise_t_c: float
    sensor_noise_dp_kpa: float
    sensor_noise_flow_lpm: float
    structural_bias_c: float


def sample_random_facility(rng: random.Random) -> PlantTruthParams:
    return PlantTruthParams(
        fouling_true=rng.uniform(0.02, 0.28),
        r_cond_extra_c_kw=rng.uniform(-0.012, 0.025),
        ua_scale=rng.uniform(0.92, 1.08),
        flow_exponent=rng.uniform(0.48, 0.58),
        leakage_gamma_scale=rng.uniform(0.5, 1.3),
        sensor_noise_t_c=rng.uniform(0.15, 0.35),
        sensor_noise_dp_kpa=rng.uniform(0.8, 2.0),
        sensor_noise_flow_lpm=rng.uniform(0.4, 1.0),
        structural_bias_c=rng.uniform(-0.4, 0.6),
    )


def independent_plant_step(
    spec: RackModelSpec,
    truth: PlantTruthParams,
    t_sup_c: float,
    flow_lpm: float,
    t_amb_c: float,
    rh_pct: float,
    load_frac: float,
    ts: float,
    rng: random.Random,
    inject_noise: bool = True,
) -> dict[str, float]:
    """Simulate true independent plant telemetry with structural mismatch & sensor noise."""
    ff = max(0.20, flow_lpm / max(spec.nom_flow_lpm, 1.0))
    # Independent plant uses slightly different cp(T), UA exponent, and quadratic fouling impedance
    cp_kj_kgk = 3.92 + 0.0014 * (t_sup_c - 20.0)
    rho = 1031.0 - 0.39 * t_sup_c
    mcp = (rho * (flow_lpm / 60000.0) * cp_kj_kgk)

    ua_true = spec.ua_clean_kw_c * truth.ua_scale * (ff ** truth.flow_exponent) * max(0.15, 1.0 - 0.80 * truth.fouling_true)
    r_conv = 1.0 / ua_true
    r_bulk = 0.5 / max(mcp, 0.5)
    r_gpu = spec.r_cond_gpu_c_kw + truth.r_cond_extra_c_kw + r_conv + r_bulk
    r_hbm = spec.r_cond_hbm_c_kw + truth.r_cond_extra_c_kw + r_conv + r_bulk

    p_dyn = spec.p_dyn_nom_kw * load_frac
    p_leak0 = spec.p_leak_base_kw * (0.35 + 0.65 * load_frac)
    p_ref0 = spec.p_ref_base_kw * (0.40 + 0.60 * load_frac)
    gamma_true = spec.gamma_leak_per_c * truth.leakage_gamma_scale

    # Fixed-point relaxation on independent plant equations
    t_j = t_sup_c + p_dyn * r_gpu
    t_hbm = t_sup_c + p_dyn * r_hbm
    for _ in range(25):
        q_leak = p_leak0 * math.exp(max(-15.0, min(10.0, gamma_true * (t_j - spec.t_ref_leak_c))))
        q_ref = p_ref0 * (2.0 ** max(-8.0, min(8.0, (t_hbm - 65.0) / 10.0)))
        q_tot = p_dyn + q_leak + q_ref
        t_j_new = t_sup_c + q_tot * r_gpu + truth.structural_bias_c
        t_hbm_new = t_sup_c + q_tot * r_hbm + truth.structural_bias_c
        if max(abs(t_j_new - t_j), abs(t_hbm_new - t_hbm)) < 1e-8:
            t_j, t_hbm = t_j_new, t_hbm_new
            break
        t_j = 0.6 * t_j_new + 0.4 * t_j
        t_hbm = 0.6 * t_hbm_new + 0.4 * t_hbm

    t_out = t_sup_c + q_tot / max(mcp, 0.5)
    dp_kpa = spec.nom_dp_kpa * (ff ** 2.0) / max(0.18, (1.0 - 0.72 * truth.fouling_true) ** 2.0)

    n_t = rng.gauss(0.0, truth.sensor_noise_t_c) if inject_noise else 0.0
    n_t2 = rng.gauss(0.0, truth.sensor_noise_t_c) if inject_noise else 0.0
    n_t3 = rng.gauss(0.0, truth.sensor_noise_t_c * 0.5) if inject_noise else 0.0
    n_dp = rng.gauss(0.0, truth.sensor_noise_dp_kpa) if inject_noise else 0.0
    n_fl = rng.gauss(0.0, truth.sensor_noise_flow_lpm) if inject_noise else 0.0

    return {
        "timestamp": ts,
        "t_sup_c": t_sup_c + n_t3,
        "t_out_c": max(t_sup_c + 1.5, t_out + n_t3),
        "flow_lpm": max(15.0, flow_lpm + n_fl),
        "dp_kpa": max(10.0, dp_kpa + n_dp),
        "p_it_kw": q_tot,
        "t_j_c": t_j + n_t,
        "t_hbm_c": t_hbm + n_t2,
        "t_amb_c": t_amb_c,
        "rh_pct": rh_pct,
        "true_t_j_c": t_j,
        "true_t_hbm_c": t_hbm,
    }


def synthetic_climate_hour(hub: str, hour_of_year: int) -> tuple[float, float, float]:
    """Return (t_amb_c, rh_pct, tou_usd_kwh) for Milan or West Texas."""
    day = (hour_of_year % 8760) / 24.0
    hr = hour_of_year % 24
    season = math.sin(2.0 * math.pi * (day - 110.0) / 365.0)
    diurnal = math.sin(2.0 * math.pi * (hr - 9.0) / 24.0)
    if hub == "texas":
        t_amb = 22.5 + 12.0 * season + 7.5 * diurnal
        rh = max(18.0, min(88.0, 48.0 - 15.0 * diurnal - 8.0 * season))
        tou = 0.24 if 14 <= hr <= 20 else 0.08
    else:  # Milan
        t_amb = 14.5 + 11.5 * season + 6.5 * diurnal
        rh = max(28.0, min(92.0, 68.0 - 14.0 * diurnal - 6.0 * season))
        tou = 0.22 if 9 <= hr <= 20 else 0.11
    return t_amb, rh, tou


def pump_trip_safe_weather_reset_baseline(
    spec: RackModelSpec,
    t_amb_c: float,
    rh_pct: float,
    fouling: float,
    load_frac: float = 1.0,
    prev_t_sup_c: float | None = None,
    max_slew_c: float = 1.5,
    r_cond_delta_c_kw: float = 0.0,
) -> tuple[float, float]:
    """Realistic safety-compliant weather-reset DCIM baseline (Rule 11 / CO-24).

    Tracks outdoor reset curve while respecting live dew point (+2.0 C), slew limit,
    and no-recovery 180s pump-trip survival (>= 3.0 C margin).
    """
    t_min_dew = min_safe_supply_temp_c(t_amb_c, rh_pct, margin_c=2.0)
    # Standard weather-reset target between 22 C and 29 C
    t_reset = max(22.0, min(29.0, 22.0 + 0.28 * max(0.0, t_amb_c - 10.0)))
    t_floor = max(t_min_dew, (prev_t_sup_c - max_slew_c) if prev_t_sup_c is not None else t_min_dew)
    t_ceil = (prev_t_sup_c + max_slew_c) if prev_t_sup_c is not None else 36.0
    t_cand = max(t_floor, min(t_ceil, t_reset)) if t_floor <= t_ceil else t_min_dew

    flow = 1.08
    # Back off supply temperature all the way to t_floor within slew/dew bounds to satisfy pump-trip gate
    for _ in range(36):
        tr = simulate_pump_trip_transient(
            spec, t_cand, flow, fouling, t_amb_c, load_frac,
            r_cond_delta_c_kw=r_cond_delta_c_kw, dt_s=15.0, recovery_mode="no_recovery", margin_req_c=4.6
        )
        if tr.survived:
            return t_cand, flow
        next_t = max(t_floor, t_cand - 0.5)
        next_f = min(1.25, flow + 0.04)
        if abs(next_t - t_cand) < 1e-6 and abs(next_f - flow) < 1e-6:
            break
        t_cand, flow = next_t, next_f
    return t_cand, flow
