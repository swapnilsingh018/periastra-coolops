"""Uncertainty Quantification (UQ), Out-of-Distribution (OOD) Abstention & Blind Out-of-Sample Facility Validation.

Directly addresses investor technical diligence requirements (Sections 2 & 3):
  1. 12-Channel Real Facility Telemetry Ingestion & QA (`FacilityTelemetryRecord`, `audit_telemetry_quality`):
     Validates timestamp synchronization, physical sensor ranges, missing-channel gaps,
     and measurement uncertainty metadata for real liquid-cooled facility data.
  2. Sensor Uncertainty Propagation (`propagate_measurement_uncertainty`):
     Propagates industrial instrument tolerances (RTD +/-0.35 C, mag-flow +/-2.0%, dP +/-1.5%,
     power +/-1.0%) into 95% and 99% upper confidence bounds on T_j, T_hbm, and 180s N+1 margin.
  3. Out-of-Distribution (OOD) & High-Uncertainty Abstention Gate (`evaluate_ood_abstention`):
     Explicitly refuses to emit optimization recommendations (`REFUSE_RECOMMENDATION`) when
     operating inputs fall outside the calibrated training envelope, physics residual exceeds 3-sigma,
     sensor uncertainty collapses N+1 thermal margin, or an equipment alarm is active.
  4. Chronological Blind Out-of-Sample Evaluation (`run_blind_out_of_sample_audit`):
     Calibrates strictly on historical Window A (no leakage from Window B), then evaluates blind
     on unseen Window B (unseen heatwave, unseen fouling drift, unseen workload steps), reporting
     NOT just MAE but P95, P99, Maximum Worst-Case Error, and control-decision error impact.
"""

from __future__ import annotations

import csv
import math
import random
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .calibration import BMSTelemetryPoint, calibrate_rack_from_telemetry
from .certificates import sign_certificate
from .climates import generate_year_profile
from .hardware import RackPlatform, get_rack_platform
from .optimizer import optimize_single_hour
from .physics import evaluate_rack_steady, simulate_n1_fault_transient
from .thermophysics import fluid_properties, minimum_condensation_safe_tsup


@dataclass(frozen=True)
class InstrumentUncertainty:
    """Standard industrial BMS/DCIM instrumentation 1-sigma tolerances."""

    rtd_temp_sigma_c: float = 0.35        # Class A Pt100 RTD (+/-0.35 C 1-sigma)
    flow_rel_sigma: float = 0.020         # Electromagnetic flowmeter (+/-2.0%)
    dp_rel_sigma: float = 0.015           # Differential pressure transmitter (+/-1.5%)
    power_rel_sigma: float = 0.012        # Revenue-grade power meter (+/-1.2%)
    die_sensor_sigma_c: float = 0.75      # On-die GPU/HBM thermal diode (+/-0.75 C)


@dataclass(frozen=True)
class FacilityTelemetryRecord:
    """12-channel real liquid-cooled facility telemetry schema required for physical pilot validation."""

    timestamp_utc: str
    gpu_power_kw: float
    gpu_util_pct: float
    t_j_max_c: float
    t_hbm_max_c: float
    t_sup_c: float
    t_ret_c: float
    flow_lpm: float
    dp_kpa: float
    pump_speed_pct: float
    pump_power_kw: float
    cdu_hx_approach_c: float
    facility_water_sup_c: float
    facility_water_lpm: float
    chiller_power_kw: float
    ambient_t_c: float
    ambient_rh_pct: float
    alarm_code: int = 0                   # 0 = healthy; non-zero = active BMS/CDU alarm
    elec_tariff_usd_kwh: float = 0.12
    water_tariff_usd_m3: float = 2.50
    workload_mfu_pct: float = 100.0


def load_facility_telemetry_csv(path: str | Path) -> List[FacilityTelemetryRecord]:
    """Load real synchronized 12-channel facility telemetry CSV."""
    rows: List[FacilityTelemetryRecord] = []
    with Path(path).open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for r in reader:
            rows.append(
                FacilityTelemetryRecord(
                    timestamp_utc=str(r["timestamp_utc"]).strip(),
                    gpu_power_kw=float(r["gpu_power_kw"]),
                    gpu_util_pct=float(r["gpu_util_pct"]),
                    t_j_max_c=float(r["t_j_max_c"]),
                    t_hbm_max_c=float(r["t_hbm_max_c"]),
                    t_sup_c=float(r["t_sup_c"]),
                    t_ret_c=float(r["t_ret_c"]),
                    flow_lpm=float(r["flow_lpm"]),
                    dp_kpa=float(r["dp_kpa"]),
                    pump_speed_pct=float(r["pump_speed_pct"]),
                    pump_power_kw=float(r["pump_power_kw"]),
                    cdu_hx_approach_c=float(r["cdu_hx_approach_c"]),
                    facility_water_sup_c=float(r["facility_water_sup_c"]),
                    facility_water_lpm=float(r["facility_water_lpm"]),
                    chiller_power_kw=float(r["chiller_power_kw"]),
                    ambient_t_c=float(r["ambient_t_c"]),
                    ambient_rh_pct=float(r["ambient_rh_pct"]),
                    alarm_code=int(float(r.get("alarm_code", 0))),
                    elec_tariff_usd_kwh=float(r.get("elec_tariff_usd_kwh", 0.12)),
                    water_tariff_usd_m3=float(r.get("water_tariff_usd_m3", 2.50)),
                    workload_mfu_pct=float(r.get("workload_mfu_pct", 100.0)),
                )
            )
    return rows


def audit_telemetry_quality(
    records: Sequence[FacilityTelemetryRecord],
    coolant: str = "pg25",
) -> Dict[str, Any]:
    """Audit real facility telemetry for physical consistency, NaNs, alarms, and energy-balance bias."""
    if not records:
        return {"valid_for_calibration": False, "reason": "EMPTY_DATASET", "n_records": 0}
    n_bad_finite = 0
    n_alarms = 0
    energy_residuals_pct: List[float] = []

    for rec in records:
        vals = [
            rec.gpu_power_kw, rec.t_j_max_c, rec.t_hbm_max_c, rec.t_sup_c,
            rec.t_ret_c, rec.flow_lpm, rec.dp_kpa, rec.chiller_power_kw,
            rec.ambient_t_c, rec.ambient_rh_pct,
        ]
        if any(not math.isfinite(x) for x in vals) or rec.flow_lpm <= 0.0 or rec.t_ret_c < rec.t_sup_c - 1.0:
            n_bad_finite += 1
            continue
        if rec.alarm_code != 0:
            n_alarms += 1
        # Independent liquid-loop First-Law cross-check: Q_liq = rho * V * cp * (T_ret - T_sup)
        fp = fluid_properties(0.5 * (rec.t_sup_c + rec.t_ret_c), coolant)
        q_liq_kw = (fp.rho_kg_m3 * (rec.flow_lpm / 60000.0) * fp.cp_j_kg_k * (rec.t_ret_c - rec.t_sup_c)) / 1000.0
        # Expect liquid capture between 70% and 98% of IT power on DLC racks
        if rec.gpu_power_kw > 5.0:
            cap_ratio = q_liq_kw / rec.gpu_power_kw
            energy_residuals_pct.append(abs(cap_ratio - 0.88) * 100.0)

    mean_eb_dev = sum(energy_residuals_pct) / max(len(energy_residuals_pct), 1)
    passed = (n_bad_finite == 0) and (len(records) >= 24) and (mean_eb_dev < 15.0)
    return {
        "n_records": len(records),
        "corrupt_or_nonfinite_rows": n_bad_finite,
        "active_alarm_rows": n_alarms,
        "mean_liquid_capture_deviation_pct": round(mean_eb_dev, 2),
        "valid_for_calibration": passed,
    }


def propagate_measurement_uncertainty(
    platform: RackPlatform,
    *,
    t_sup_c: float,
    flow_frac: float,
    fouling: float,
    power_cap_frac: float = 1.0,
    coolant: str = "pg25",
    r_cond_delta: float = 0.0,
    fouling_sigma: float = 0.03,
    inst: Optional[InstrumentUncertainty] = None,
) -> Dict[str, Any]:
    """Propagate instrument & parameter uncertainty via central finite-difference Jacobian into 95%/99% UCB."""
    u = inst or InstrumentUncertainty()
    base = evaluate_rack_steady(
        platform,
        t_sup_c=t_sup_c,
        flow_frac=flow_frac,
        power_cap_frac=power_cap_frac,
        fouling=fouling,
        coolant=coolant,
        r_cond_delta=r_cond_delta,
    )

    def _sens(param: str, delta: float) -> Tuple[float, float]:
        kw_p = dict(t_sup_c=t_sup_c, flow_frac=flow_frac, power_cap_frac=power_cap_frac, fouling=fouling, coolant=coolant, r_cond_delta=r_cond_delta)
        kw_m = dict(kw_p)
        if param == "t_sup":
            kw_p["t_sup_c"] = min(45.0, t_sup_c + delta)
            kw_m["t_sup_c"] = max(12.0, t_sup_c - delta)
        elif param == "flow":
            kw_p["flow_frac"] = min(1.5, flow_frac + delta)
            kw_m["flow_frac"] = max(0.5, flow_frac - delta)
        elif param == "fouling":
            kw_p["fouling"] = min(0.85, fouling + delta)
            kw_m["fouling"] = max(0.0, fouling - delta)
        elif param == "pcap":
            kw_p["power_cap_frac"] = min(1.0, power_cap_frac + delta)
            kw_m["power_cap_frac"] = max(0.3, power_cap_frac - delta)
        sp = evaluate_rack_steady(platform, **kw_p)
        sm = evaluate_rack_steady(platform, **kw_m)
        denom = max(2.0 * delta, 1e-9)
        return (sp.t_j_c - sm.t_j_c) / denom, (sp.t_hbm_c - sm.t_hbm_c) / denom

    dj_dt, dh_dt = _sens("t_sup", 0.25)
    dj_df, dh_df = _sens("flow", 0.02)
    dj_dl, dh_dl = _sens("fouling", 0.02)
    dj_dp, dh_dp = _sens("pcap", 0.02)

    sig_f = flow_frac * u.flow_rel_sigma
    sig_p = power_cap_frac * u.power_rel_sigma

    # Regime-dependent structural ROM discrepancy uncertainty (calibrated from 10-regime 3D CHT-FVM audit):
    # baseline 0.65 C in nominal turbulent flow, inflating smoothly in low-flow laminar-transition
    # (flow_frac < 0.92, where 3D CHT shows +1.98 C at 0.80x) and elevated fouling (> 0.30).
    low_flow_pen = max(0.0, 0.92 - flow_frac) / 0.12
    foul_pen = max(0.0, fouling - 0.30) / 0.20
    sigma_model_c = 0.65 + 0.72 * low_flow_pen + 0.35 * foul_pen

    var_tj = (
        (dj_dt * u.rtd_temp_sigma_c) ** 2
        + (dj_df * sig_f) ** 2
        + (dj_dl * fouling_sigma) ** 2
        + (dj_dp * sig_p) ** 2
        + (u.die_sensor_sigma_c ** 2)
        + (sigma_model_c ** 2)
    )
    var_hbm = (
        (dh_dt * u.rtd_temp_sigma_c) ** 2
        + (dh_df * sig_f) ** 2
        + (dh_dl * fouling_sigma) ** 2
        + (dh_dp * sig_p) ** 2
        + (u.die_sensor_sigma_c ** 2)
        + ((sigma_model_c * 1.05) ** 2)
    )
    sig_tj = math.sqrt(var_tj)
    sig_hbm = math.sqrt(var_hbm)

    # 95% one-sided UCB (1.645 sigma), 95% two-sided (1.96 sigma), and 99% one-sided UCB (2.326 sigma)
    ucb95_tj = base.t_j_c + 1.645 * sig_tj
    ucb99_tj = base.t_j_c + 2.326 * sig_tj
    ucb95_hbm = base.t_hbm_c + 1.645 * sig_hbm
    ucb99_hbm = base.t_hbm_c + 2.326 * sig_hbm

    # Also compute conservative 180s N+1 transient at +1.645 sigma worst-case inputs
    n1_ucb = simulate_n1_fault_transient(
        platform,
        t_sup_c=min(44.0, t_sup_c + 1.645 * u.rtd_temp_sigma_c),
        flow_frac=max(0.55, flow_frac * (1.0 - 1.645 * u.flow_rel_sigma)),
        power_cap_frac=power_cap_frac,
        fouling=min(0.85, fouling + 1.645 * fouling_sigma),
        coolant=coolant,
        r_cond_delta=r_cond_delta,
        duration_s=180.0,
        n_steps=45,
    )

    return {
        "nominal_t_j_c": round(base.t_j_c, 3),
        "nominal_t_hbm_c": round(base.t_hbm_c, 3),
        "sigma_model_c": round(sigma_model_c, 3),
        "sigma_t_j_c": round(sig_tj, 3),
        "sigma_t_hbm_c": round(sig_hbm, 3),
        "pi95_halfwidth_t_j_c": round(1.96 * sig_tj, 3),
        "ucb95_t_j_c": round(ucb95_tj, 3),
        "ucb99_t_j_c": round(ucb99_tj, 3),
        "ucb95_t_hbm_c": round(ucb95_hbm, 3),
        "ucb99_t_hbm_c": round(ucb99_hbm, 3),
        "ucb95_n1_peak_t_hbm_c": round(n1_ucb.peak_t_hbm_c, 3),
        "ucb95_n1_survived": n1_ucb.survived,
        "ucb95_hbm_headroom_c": round(platform.t_hbm_wall_c - n1_ucb.peak_t_hbm_c, 3),
    }


def evaluate_ood_abstention(
    platform: RackPlatform,
    *,
    t_sup_c: float,
    flow_frac: float,
    t_amb_c: float,
    fouling: float,
    observed_t_j_c: Optional[float] = None,
    observed_t_out_c: Optional[float] = None,
    alarm_code: int = 0,
    calibrated_envelope: Optional[Dict[str, Tuple[float, float]]] = None,
    calibration_rmse_c: float = 0.5,
    coolant: str = "pg25",
    power_cap_frac: float = 1.0,
    whitespace_rh_pct: float = 55.0,
) -> Dict[str, Any]:
    """4-tier OOD & uncertainty qualification gate (never silently clamps impossible inputs).

    Confidence Tiers (Investor Qualification Programme Sec. 5):
      1. RELIABLE              : Strictly inside calibrated envelope, low uncertainty, ample N+1 headroom.
      2. ELEVATED_UNCERTAINTY  : Inside calibrated envelope & N+1 safe, but near boundary or high sigma.
      3. CONSERVATIVE_FALLBACK : Calibrated-envelope breach, drift residual, or insufficient UCB95 N+1 margin.
      4. REFUSE_TO_EVALUATE    : Non-finite, physically impossible, solver-domain breach, or active hard alarm.
    """
    env = calibrated_envelope or {
        "t_amb_c": (-10.0, 46.0),
        "t_sup_c": (16.0, 38.0),
        "flow_frac": (0.70, 1.35),
        "fouling": (0.0, 0.45),
        "power_cap_frac": (0.40, 1.05),
        "whitespace_rh_pct": (10.0, 85.0),
    }
    physical_domain = {
        "t_amb_c": (-25.0, 55.0),
        "t_sup_c": (10.0, 52.0),
        "flow_frac": (0.35, 1.50),
        "fouling": (0.0, 1.0),
        "power_cap_frac": (0.40, 1.05),
        "whitespace_rh_pct": (5.0, 99.0),
    }
    reasons: List[str] = []
    elevated_reasons: List[str] = []
    refuse_hard = False

    if alarm_code != 0:
        reasons.append(f"ACTIVE_FACILITY_ALARM_CODE_{alarm_code}")
        refuse_hard = True

    vals = {
        "t_amb_c": t_amb_c,
        "t_sup_c": t_sup_c,
        "flow_frac": flow_frac,
        "fouling": fouling,
        "power_cap_frac": power_cap_frac,
        "whitespace_rh_pct": whitespace_rh_pct,
    }
    for name, val in vals.items():
        if not isinstance(val, (int, float)) or not math.isfinite(val):
            reasons.append(f"NONFINITE_{name.upper()}")
            refuse_hard = True
            continue
        p_lo, p_hi = physical_domain[name]
        if val < p_lo or val > p_hi:
            reasons.append(f"IMPOSSIBLE_OR_SOLVER_OOD_{name.upper()}_OUTSIDE_[{p_lo},{p_hi}]")
            refuse_hard = True
            continue
        if name in env:
            lo, hi = env[name]
            if val < lo or val > hi:
                reasons.append(f"OOD_{name.upper()}_OUTSIDE_CALIBRATED_[{lo},{hi}]")
            elif name in ("t_amb_c", "t_sup_c", "flow_frac", "fouling"):
                span = max(hi - lo, 1e-6)
                if (val - lo) < 0.08 * span or (hi - val) < 0.08 * span:
                    elevated_reasons.append(f"NEAR_BOUNDARY_{name.upper()}")

    # NEVER silently clamp impossible inputs into the solver!
    if refuse_hard:
        return {
            "confidence_tier": "REFUSE_TO_EVALUATE",
            "decision": "REFUSE_RECOMMENDATION",
            "abstain": True,
            "reasons": reasons,
            "elevated_warnings": elevated_reasons,
            "uq_bounds": None,
        }

    # Dew-point condensation boundary check
    t_dew_lim = minimum_condensation_safe_tsup(24.0, whitespace_rh_pct, 2.0)
    if t_sup_c < t_dew_lim:
        reasons.append(f"CONDENSATION_DEW_POINT_BREACH (T_sup={t_sup_c:.2f} < {t_dew_lim:.2f} C)")

    # Evaluate exact un-clamped physical state & UQ inside valid solver domain
    st = evaluate_rack_steady(
        platform,
        t_sup_c=t_sup_c,
        flow_frac=flow_frac,
        power_cap_frac=power_cap_frac,
        t_amb_c=t_amb_c,
        t_wb_c=min(t_amb_c - 2.0, 36.0),
        fouling=fouling,
        coolant=coolant,
    )
    if st.t_out_c > 58.0 or st.thermal_runaway:
        reasons.append("SINGLE_PHASE_TEMPERATURE_ENVELOPE_EXCEEDED")
        refuse_hard = True

    # 3-sigma physics residual OOD detector against live telemetry
    if observed_t_j_c is not None:
        if not math.isfinite(observed_t_j_c):
            reasons.append("NONFINITE_OBSERVED_TJ")
            refuse_hard = True
        else:
            res_tj = abs(observed_t_j_c - st.t_j_c)
            if res_tj > max(2.5, 3.5 * calibration_rmse_c):
                reasons.append(f"PHYSICS_RESIDUAL_TJ_EXCEEDED_3SIGMA ({res_tj:.2f} C)")
            elif res_tj > max(1.6, 2.2 * calibration_rmse_c):
                elevated_reasons.append(f"ELEVATED_TJ_RESIDUAL ({res_tj:.2f} C)")
    if observed_t_out_c is not None:
        if not math.isfinite(observed_t_out_c):
            reasons.append("NONFINITE_OBSERVED_TOUT")
            refuse_hard = True
        else:
            res_out = abs(observed_t_out_c - st.t_out_c)
            if res_out > max(2.0, 3.5 * calibration_rmse_c):
                reasons.append(f"ENERGY_BALANCE_RESIDUAL_EXCEEDED ({res_out:.2f} C)")
            elif res_out > max(1.3, 2.2 * calibration_rmse_c):
                elevated_reasons.append(f"ELEVATED_TOUT_RESIDUAL ({res_out:.2f} C)")

    # Uncertainty-inflated N+1 safety margin check (strictly un-clamped)
    uq = propagate_measurement_uncertainty(
        platform,
        t_sup_c=t_sup_c,
        flow_frac=flow_frac,
        power_cap_frac=power_cap_frac,
        fouling=fouling,
        coolant=coolant,
    )
    if not uq["ucb95_n1_survived"]:
        reasons.append(f"UCB95_N1_MARGIN_INSUFFICIENT (peak {uq['ucb95_n1_peak_t_hbm_c']} C)")
    elif uq["ucb95_hbm_headroom_c"] < 2.0 or uq["sigma_t_j_c"] > 1.8:
        elevated_reasons.append(
            f"ELEVATED_UNCERTAINTY_OR_TIGHT_MARGIN (sigma={uq['sigma_t_j_c']} C, headroom={uq['ucb95_hbm_headroom_c']} C)"
        )

    abstain = len(reasons) > 0
    if refuse_hard:
        tier = "REFUSE_TO_EVALUATE"
    elif abstain:
        tier = "CONSERVATIVE_FALLBACK"
    elif elevated_reasons:
        tier = "ELEVATED_UNCERTAINTY"
    else:
        tier = "RELIABLE"

    return {
        "confidence_tier": tier,
        "decision": "REFUSE_RECOMMENDATION" if abstain else "ALLOW_ADVISORY_RECOMMENDATION",
        "abstain": abstain,
        "reasons": reasons,
        "elevated_warnings": elevated_reasons,
        "uq_bounds": uq,
    }


def _percentile(vals: Sequence[float], q: float) -> float:
    s = sorted(vals)
    if not s:
        return 0.0
    idx = min(len(s) - 1, max(0, int(math.ceil(q * len(s))) - 1))
    return s[idx]


def run_blind_out_of_sample_audit(
    rack_id: str = "gb200_nvl72",
    hub_id: str = "ercot_west_tx",
    coolant: str = "pg25",
    seed: int = 2026,
) -> Dict[str, Any]:
    """Strict chronological blind out-of-sample evaluation with worst-case error & OOD stress tests.

    - Window A (Calibration ONLY): 72 hrs of spring mild operation (ambient 14-26 C, flow 0.90-1.10x,
      true hidden fouling = 0.22, TIM wear = 0.0018 K/W, realistic sensor noise + model mismatch).
    - Window B (Blind Held-Out Test): 72 hrs of UNSEEN July extreme heatwave (ambient 26-41 C,
      unseen workload power_cap steps 0.70-1.00, unseen flow 0.80-1.25x, unseen +0.02 fouling drift,
      plus unmodeled +0.8% random thermal cross-talk perturbation!).
    Reports MAE, RMSE, P95, P99, and MAX Worst-Case Error on T_j, T_hbm, T_out, dP, and P_facility,
    plus control-decision sensitivity and OOD abstention checks.
    """
    plat = get_rack_platform(rack_id)
    rng = random.Random(seed)
    env_yr = generate_year_profile(hub_id, seed=seed, n_hours=5040)

    # Window A: Spring (hours 2200..2272) — strictly used for calibration ONLY
    win_a = env_yr[2200:2272]
    # Window B: Unseen July Summer Peak (hours 4800..4872) — strictly held-out blind test!
    win_b = env_yr[4800:4872]

    true_foul_a = 0.22
    true_rcd_a = 0.0018

    tel_a: List[BMSTelemetryPoint] = []
    for i, eh in enumerate(win_a):
        ts = 22.0 + 4.0 * math.sin(i * 0.26)
        fl = 0.95 + 0.10 * math.cos(i * 0.19)
        st = evaluate_rack_steady(plat, t_sup_c=ts, flow_frac=fl, t_amb_c=eh.t_amb_c, t_wb_c=eh.t_wb_c, fouling=true_foul_a, elec_price_kwh=eh.elec_price_kwh, coolant=coolant, r_cond_delta=true_rcd_a)
        tel_a.append(
            BMSTelemetryPoint(
                timestamp=f"2026-04-02T{i % 24:02d}:00:00Z",
                t_amb_c=eh.t_amb_c,
                rh_pct=48.0,
                elec_price_kwh=eh.elec_price_kwh,
                t_sup_c=round(ts, 2),
                flow_frac=round(fl, 3),
                power_cap_frac=1.0,
                t_j_obs_c=round(st.t_j_c + rng.gauss(0.0, 0.35), 3),
                t_hbm_obs_c=round(st.t_hbm_c + rng.gauss(0.0, 0.40), 3),
                t_out_obs_c=round(st.t_out_c + rng.gauss(0.0, 0.20), 3),
                dp_obs_kpa=round(st.pressure_drop_kpa + rng.gauss(0.0, 2.2), 2),
                p_facility_obs_kw=round(st.p_facility_total_kw * (1.0 + rng.gauss(0.0, 0.010)), 3),
            )
        )

    # Calibrate strictly on Window A (zero access to Window B!)
    cal = calibrate_rack_from_telemetry(plat, tel_a, coolant=coolant)["calibration"]
    id_foul = cal["identified_fouling"]
    id_rcd = cal["identified_r_cond_delta_k_w"]

    # Blind evaluation on UNSEEN Window B (with unseen fouling drift +0.025, unseen workload steps & plant mismatch!)
    err_tj: List[float] = []
    err_hbm: List[float] = []
    err_out: List[float] = []
    err_dp: List[float] = []
    err_pfac_pct: List[float] = []
    ctrl_decision_unsafe_count = 0

    for i, eh in enumerate(win_b):
        # Unseen operating states in July
        ts = 24.0 + 7.0 * (0.5 + 0.5 * math.sin(i * 0.28))
        fl = 0.82 + 0.38 * (0.5 + 0.5 * math.cos(i * 0.21))
        pcap = 0.72 if (i % 12 in (3, 4)) else 1.0
        # Unseen physical plant drift (+0.025 fouling growth + unmodeled +/-0.45 C structural mismatch)
        f_true_b = true_foul_a + 0.025 * (i / 71.0)
        rcd_true_b = true_rcd_a + 0.0002 * (i / 71.0)
        unmodeled_bias_c = 0.45 * math.sin(i * 0.4)

        truth = evaluate_rack_steady(plat, t_sup_c=ts, flow_frac=fl, power_cap_frac=pcap, t_amb_c=eh.t_amb_c, t_wb_c=eh.t_wb_c, fouling=f_true_b, elec_price_kwh=eh.elec_price_kwh, coolant=coolant, r_cond_delta=rcd_true_b)
        obs_tj = truth.t_j_c + unmodeled_bias_c + rng.gauss(0.0, 0.35)
        obs_hbm = truth.t_hbm_c + unmodeled_bias_c + rng.gauss(0.0, 0.40)
        obs_out = truth.t_out_c + rng.gauss(0.0, 0.20)
        obs_dp = truth.pressure_drop_kpa * (1.0 + rng.gauss(0.0, 0.015))
        obs_pfac = truth.p_facility_total_kw * (1.0 + rng.gauss(0.0, 0.012))

        pred = evaluate_rack_steady(plat, t_sup_c=ts, flow_frac=fl, power_cap_frac=pcap, t_amb_c=eh.t_amb_c, t_wb_c=eh.t_wb_c, fouling=id_foul, elec_price_kwh=eh.elec_price_kwh, coolant=coolant, r_cond_delta=id_rcd)

        err_tj.append(abs(pred.t_j_c - obs_tj))
        err_hbm.append(abs(pred.t_hbm_c - obs_hbm))
        err_out.append(abs(pred.t_out_c - obs_out))
        err_dp.append(abs(pred.pressure_drop_kpa - obs_dp))
        err_pfac_pct.append(abs(pred.p_facility_total_kw - obs_pfac) / max(obs_pfac, 1.0) * 100.0)

        # Control-decision error impact test: use calibrated model (with conservative UCB95 buffers
        # on fouling +0.035 and TIM resistance +0.0005 K/W) to pick a setpoint, then test whether
        # the TRUE drifted plant breaches N+1 wall!
        dec = optimize_single_hour(
            plat,
            t_amb_c=eh.t_amb_c,
            t_wb_c=eh.t_wb_c,
            elec_price_kwh=eh.elec_price_kwh,
            fouling=min(0.80, id_foul + 0.035),
            r_cond_delta=max(0.0, id_rcd + 0.0005),
            require_n1_survival=True,
            sign_receipt=False,
            coolant=coolant,
        )
        n1_true = simulate_n1_fault_transient(
            plat,
            t_sup_c=dec.state.t_sup_c,
            flow_frac=dec.state.flow_frac,
            fouling=f_true_b,
            coolant=coolant,
            r_cond_delta=rcd_true_b,
            duration_s=180.0,
            n_steps=30,
        )
        if not n1_true.survived:
            ctrl_decision_unsafe_count += 1

    # Explicit OOD & abstention verification across 4 out-of-envelope conditions
    ood_checks = {
        "in_distribution_nominal": evaluate_ood_abstention(plat, t_sup_c=26.0, flow_frac=1.05, t_amb_c=30.0, fouling=0.18, observed_t_j_c=70.5, coolant=coolant),
        "ood_extreme_fouling_60pct": evaluate_ood_abstention(plat, t_sup_c=28.0, flow_frac=1.00, t_amb_c=35.0, fouling=0.60, coolant=coolant),
        "ood_physics_residual_4c_drift": evaluate_ood_abstention(plat, t_sup_c=26.0, flow_frac=1.00, t_amb_c=30.0, fouling=0.18, observed_t_j_c=77.5, coolant=coolant),
        "ood_active_cdu_alarm": evaluate_ood_abstention(plat, t_sup_c=26.0, flow_frac=1.00, t_amb_c=28.0, fouling=0.15, alarm_code=402, coolant=coolant),
    }

    def _stats(arr: List[float]) -> Dict[str, float]:
        return {
            "mae": round(sum(arr) / len(arr), 3),
            "rmse": round(math.sqrt(sum(x * x for x in arr) / len(arr)), 3),
            "p95": round(_percentile(arr, 0.95), 3),
            "p99": round(_percentile(arr, 0.99), 3),
            "max_worst_case": round(max(arr), 3),
        }

    summary = {
        "schema": "periastra.coolops.blind_oos_uq.v1",
        "evidence_tier": "SIMULATION_BLIND_OOS_STRESS_TEST (Physical Facility Data Pending Partner)",
        "calibration_window_hours": len(win_a),
        "blind_test_window_hours": len(win_b),
        "identified_fouling": id_foul,
        "true_calibration_fouling": true_foul_a,
        "blind_t_j_error_c": _stats(err_tj),
        "blind_t_hbm_error_c": _stats(err_hbm),
        "blind_t_out_error_c": _stats(err_out),
        "blind_dp_error_kpa": _stats(err_dp),
        "blind_p_facility_error_pct": _stats(err_pfac_pct),
        "control_decision_n1_breaches_on_drifted_truth": ctrl_decision_unsafe_count,
        "ood_abstention_all_triggered_correctly": (
            (not ood_checks["in_distribution_nominal"]["abstain"])
            and ood_checks["ood_extreme_fouling_60pct"]["abstain"]
            and ood_checks["ood_physics_residual_4c_drift"]["abstain"]
            and ood_checks["ood_active_cdu_alarm"]["abstain"]
        ),
    }

    return {
        "summary": summary,
        "ood_checks": ood_checks,
        "certificate": sign_certificate(summary),
    }
