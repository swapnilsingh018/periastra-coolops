"""Calibrated-drift refusal gate & formal CBF safety filter (Stage 1 Criterion 4; CO-33, Pillar D).

Enforces Non-Negotiable Guidelines #1, #2, #3, #5:
- Refusal gate incorporates calibrated drift (`r_cond_delta`, `bias_t_j_c`, `bias_t_hbm_c`,
  `discrepancy_slope`) so normal calibrated operation passes >=90% of hours within 3-sigma,
  refuses 100% after a 5 C bias, and NEVER returns `RELIABLE` without a live fresh sample.
- Formal safe-set filter verifies every candidate setpoint against UCB95 thermal limits,
  live psychrometric dew point (>= 2.0 C), hydraulic pressure, boiling/runaway/chiller flags,
  slew-rate limits, and no-recovery 180s pump-trip survival (>= 3.0 C margin).
- Every certificate states covered and uncovered scenarios explicitly with canonical SHA-256.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from .calibration import CalibratedState, predict_calibrated
from .diagnostics import DiagnosisReport, diagnose_rack
from .physics import RackModelSpec, compute_fold_stability, simulate_pump_trip_transient
from .psychrometrics import dew_point_c, min_safe_supply_temp_c


@dataclass(frozen=True)
class RefusalDecision:
    verdict: str  # "RELIABLE" | "REFUSE_TO_BMS_BASELINE"
    reason: str
    has_live_reading: bool
    z_score_t_j: float | None
    z_score_t_hbm: float | None
    residual_t_j_c: float | None
    residual_t_hbm_c: float | None
    diagnosis_status: str


@dataclass(frozen=True)
class SafetyCertificate:
    status: str  # "SAFE_ADVISORY_ONLY" | "FAIL_CLOSED_BMS_BASELINE"
    authority_mode: str
    physical_facility_validated: bool
    rack_id: str
    recommended_t_sup_c: float | None
    recommended_flow_frac: float | None
    t_j_ucb95_c: float | None
    t_hbm_ucb95_c: float | None
    dew_point_margin_c: float | None
    pump_trip_min_margin_c: float | None
    slew_delta_c: float | None
    reason: str
    covered_scenarios: tuple[str, ...]
    uncovered_scenarios: tuple[str, ...]
    sha256: str


COVERED_SCENARIOS: tuple[str, ...] = (
    "Steady-state silicon Tj and HBM4 temperatures bounded by 95% split-conformal UCB",
    "Live psychrometric condensation guard (T_sup >= T_dew(T_amb, RH) + 2.0 C)",
    "No-recovery 180-second 1-of-3 CDU pump-trip transient with >= 3.0 C thermal margin",
    "Hour-to-hour supply-temperature slew-rate clamp",
    "Ambient-derated chiller capacity, local subcooled boiling, and Jacobian runaway fold checks",
    "Live telemetry freshness, schema/unit validation, and 10-fault multi-channel diagnosis",
)

UNCOVERED_SCENARIOS: tuple[str, ...] = (
    "Physical hardware validation (physical_facility_validated=False until Stage 3 rig/site sign-off)",
    "Simultaneous loss of >= 2 of 3 CDU pumps or total facility power outage (UPS/chiller trip)",
    "Catastrophic pipe rupture / rapid total coolant loss (handled by site hardware PLC interlock)",
    "Unmeasured target-GPU silicon leakage curve variation outside stated Stage-3 provenance range",
)


def evaluate_refusal_gate(
    spec: RackModelSpec,
    cal: CalibratedState,
    window: Sequence[Mapping[str, Any]] | None,
    now_ts: float | None = None,
    max_staleness_s: float = 120.0,
    max_z_sigma: float = 3.0,
    expected_flow_lpm: float | None = None,
) -> RefusalDecision:
    """Evaluate calibrated-drift refusal gate (Stage 1 Exit Criterion 4).

    Guarantees:
    - Never returns `RELIABLE` if `window` is empty/None or sample is stale.
    - Uses calibrated residual `(y_live - y_pred_calibrated) / sigma` so calibrated drift
      is NOT falsely refused (>=90% allowed within 3-sigma), while a +5 C bias is refused 100%.
    """
    if not window:
        return RefusalDecision(
            verdict="REFUSE_TO_BMS_BASELINE",
            reason="no_live_telemetry_reading",
            has_live_reading=False,
            z_score_t_j=None,
            z_score_t_hbm=None,
            residual_t_j_c=None,
            residual_t_hbm_c=None,
            diagnosis_status="FAULT",
        )

    diag: DiagnosisReport = diagnose_rack(
        spec=spec,
        cal=cal,
        window=window,
        now_ts=now_ts,
        max_staleness_s=max_staleness_s,
        expected_flow_lpm=expected_flow_lpm,
    )

    if diag.status == "FAULT":
        codes = ", ".join(f.code for f in diag.faults)
        return RefusalDecision(
            verdict="REFUSE_TO_BMS_BASELINE",
            reason=f"active_critical_faults: {codes}",
            has_live_reading=True,
            z_score_t_j=None if math.isnan(diag.residual_t_j_c) else abs(diag.residual_t_j_c) / max(cal.sigma_t_j_c, 0.15),
            z_score_t_hbm=None if math.isnan(diag.residual_t_hbm_c) else abs(diag.residual_t_hbm_c) / max(cal.sigma_t_hbm_c, 0.15),
            residual_t_j_c=None if math.isnan(diag.residual_t_j_c) else diag.residual_t_j_c,
            residual_t_hbm_c=None if math.isnan(diag.residual_t_hbm_c) else diag.residual_t_hbm_c,
            diagnosis_status=diag.status,
        )

    zj = abs(diag.residual_t_j_c) / max(cal.sigma_t_j_c, 0.15)
    zh = abs(diag.residual_t_hbm_c) / max(cal.sigma_t_hbm_c, 0.15)
    if zj > max_z_sigma or zh > max_z_sigma or abs(diag.residual_t_j_c) >= 4.0 or abs(diag.residual_t_hbm_c) >= 4.0:
        return RefusalDecision(
            verdict="REFUSE_TO_BMS_BASELINE",
            reason=f"calibrated_residual_exceeded_gate (z_j={zj:.2f}, z_hbm={zh:.2f}, r_j={diag.residual_t_j_c:+.2f} C)",
            has_live_reading=True,
            z_score_t_j=zj,
            z_score_t_hbm=zh,
            residual_t_j_c=diag.residual_t_j_c,
            residual_t_hbm_c=diag.residual_t_hbm_c,
            diagnosis_status=diag.status,
        )

    return RefusalDecision(
        verdict="RELIABLE",
        reason="calibrated_residuals_within_3sigma_and_live_checks_passed",
        has_live_reading=True,
        z_score_t_j=zj,
        z_score_t_hbm=zh,
        residual_t_j_c=diag.residual_t_j_c,
        residual_t_hbm_c=diag.residual_t_hbm_c,
        diagnosis_status=diag.status,
    )


def _sign_cert_payload(payload: dict[str, Any]) -> str:
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(canon).hexdigest()


def verify_certificate(cert: SafetyCertificate) -> bool:
    """Recompute canonical SHA-256 digest and reject any single-bit mutation."""
    d = asdict(cert)
    claimed = d.pop("sha256", "")
    return hashlib.sha256(
        json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    ).hexdigest() == claimed


def cbf_safety_filter(
    spec: RackModelSpec,
    cal: CalibratedState,
    candidate_t_sup_c: float,
    candidate_flow_frac: float,
    t_amb_c: float,
    rh_pct: float,
    p_it_kw: float,
    prev_t_sup_c: float | None = None,
    max_slew_c: float = 1.5,
    dew_margin_c: float = 2.0,
    pump_trip_margin_c: float = 3.0,
    authority_mode: str = "READ_ONLY_ADVISORY",
    refusal: RefusalDecision | None = None,
) -> SafetyCertificate:
    """Formal Control Barrier Function / safe-set filter (Pillar D + Rules 1, 2, 5).

    If `refusal` failed or candidate violates ANY barrier and cannot be projected into the
    safe set, fails closed to `FAIL_CLOSED_BMS_BASELINE` recommending `None`.
    """
    def _fail_closed(reason: str) -> SafetyCertificate:
        raw = {
            "status": "FAIL_CLOSED_BMS_BASELINE",
            "authority_mode": authority_mode,
            "physical_facility_validated": False,
            "rack_id": spec.rack_id,
            "recommended_t_sup_c": None,
            "recommended_flow_frac": None,
            "t_j_ucb95_c": None,
            "t_hbm_ucb95_c": None,
            "dew_point_margin_c": None,
            "pump_trip_min_margin_c": None,
            "slew_delta_c": None,
            "reason": reason,
            "covered_scenarios": list(COVERED_SCENARIOS),
            "uncovered_scenarios": list(UNCOVERED_SCENARIOS),
        }
        return SafetyCertificate(**{**raw, "covered_scenarios": COVERED_SCENARIOS, "uncovered_scenarios": UNCOVERED_SCENARIOS, "sha256": _sign_cert_payload(raw)})

    if refusal is not None and refusal.verdict != "RELIABLE":
        return _fail_closed(f"refusal_gate_blocked: {refusal.reason}")

    t_dew = dew_point_c(t_amb_c, rh_pct)
    # Quantize upward to 0.001 C so 3-decimal certificate rounding never dips below live dew margin
    t_min_dew = math.ceil(min_safe_supply_temp_c(t_amb_c, rh_pct, margin_c=dew_margin_c) * 1000.0) / 1000.0
    t_slew_lo = math.ceil((prev_t_sup_c - max_slew_c) * 1000.0 - 1e-9) / 1000.0 if prev_t_sup_c is not None else t_min_dew
    t_slew_hi = math.floor((prev_t_sup_c + max_slew_c) * 1000.0 + 1e-9) / 1000.0 if prev_t_sup_c is not None else 45.0
    t_sup = round(max(t_min_dew, candidate_t_sup_c), 3)
    if t_sup < t_min_dew:
        t_sup = t_min_dew
    flow_frac = max(0.65, min(1.30, candidate_flow_frac))

    # Enforce hard slew-rate barrier against previous setpoint
    if prev_t_sup_c is not None:
        t_sup = max(t_slew_lo, min(t_slew_hi, t_sup))
        if t_sup < t_min_dew - 1e-9:
            # Dew-point condensation barrier supersedes downward slew clamp; fail closed if conflict cannot resolve
            if t_slew_hi >= t_min_dew:
                t_sup = t_min_dew
            else:
                return _fail_closed("dew_point_vs_slew_conflict_fail_closed")

    # Verify candidate inside formal safe set; if thermal/pump-trip barrier tight, step cooler within slew/dew bounds
    load_frac = max(0.05, p_it_kw / max(spec.p_dyn_nom_kw + spec.p_leak_base_kw + spec.p_ref_base_kw, 1.0))
    for _ in range(16):
        pred = predict_calibrated(spec, cal, t_sup, spec.nom_flow_lpm * flow_frac, t_amb_c, p_it_kw)
        tr = simulate_pump_trip_transient(
            spec=spec,
            t_sup_c=t_sup,
            flow_frac=flow_frac,
            fouling=cal.fouling_est,
            t_amb_c=t_amb_c,
            load_frac=load_frac,
            r_cond_delta_c_kw=cal.r_cond_delta_c_kw,
            dt_s=6.0,
            recovery_mode="no_recovery",
            margin_req_c=pump_trip_margin_c,
        )
        # Apply fold-conditioned conformal UCB95 + positive calibrated bias + low-flow extrapolation buffer (Rule 2)
        fold_m = compute_fold_stability(
            spec,
            t_sup_c=t_sup,
            flow_frac=flow_frac,
            fouling=cal.fouling_est,
            t_amb_c=t_amb_c,
            load_frac=load_frac,
            r_cond_delta_c_kw=cal.r_cond_delta_c_kw,
        )
        fold_scale = fold_m.amplified_ucb_scale
        tj_ucb_fold = pred.t_j_mean_c + cal.q95_t_j_c * fold_scale
        th_ucb_fold = pred.t_hbm_mean_c + cal.q95_t_hbm_c * fold_scale
        ucb_buf = 1.35 * max(cal.q95_t_j_c, cal.q95_t_hbm_c) * fold_scale + max(0.0, cal.bias_t_j_c, cal.bias_t_hbm_c) + 1.6
        eff_trip_margin = tr.min_margin_c - ucb_buf
        safe_now = (
            pred.converged
            and fold_m.converged
            and not pred.boiling_limit_flag
            and not pred.thermal_runaway_flag
            and not pred.chiller_capacity_derated
            and pred.dp_pred_kpa <= spec.dp_limit_kpa
            and max(pred.t_j_ucb95_c, tj_ucb_fold) <= spec.t_j_limit_c
            and max(pred.t_hbm_ucb95_c, th_ucb_fold) <= spec.t_hbm_limit_c
            and (t_sup - t_dew) >= dew_margin_c - 1e-9
            and (not tr.boiling_limit_flag)
            and (not tr.thermal_runaway_flag)
            and eff_trip_margin >= pump_trip_margin_c
        )
        if safe_now:
            slew_d = 0.0 if prev_t_sup_c is None else abs(t_sup - prev_t_sup_c)
            raw = {
                "status": "SAFE_ADVISORY_ONLY",
                "authority_mode": authority_mode,
                "physical_facility_validated": False,
                "rack_id": spec.rack_id,
                "recommended_t_sup_c": round(t_sup, 3),
                "recommended_flow_frac": round(flow_frac, 4),
                "t_j_ucb95_c": round(pred.t_j_ucb95_c, 3),
                "t_hbm_ucb95_c": round(pred.t_hbm_ucb95_c, 3),
                "dew_point_margin_c": round(t_sup - t_dew, 3),
                "pump_trip_min_margin_c": round(eff_trip_margin, 3),
                "slew_delta_c": round(slew_d, 3),
                "reason": "inside_formal_cbf_safe_set_ucb95_and_no_recovery_pump_trip",
                "covered_scenarios": list(COVERED_SCENARIOS),
                "uncovered_scenarios": list(UNCOVERED_SCENARIOS),
            }
            return SafetyCertificate(**{**raw, "covered_scenarios": COVERED_SCENARIOS, "uncovered_scenarios": UNCOVERED_SCENARIOS, "sha256": _sign_cert_payload(raw)})

        # Project safely toward higher flow / cooler supply within slew & dew bounds
        next_flow = min(1.25, flow_frac + 0.05)
        next_t = round(max(t_min_dew, t_slew_lo, t_sup - 0.5), 3)
        if next_t < max(t_min_dew, t_slew_lo):
            next_t = max(t_min_dew, t_slew_lo)
        if abs(next_flow - flow_frac) < 1e-6 and abs(next_t - t_sup) < 1e-6:
            break
        flow_frac = next_flow
        t_sup = next_t

    return _fail_closed("no_feasible_setpoint_inside_formal_safe_set_within_slew_and_dew_barriers")
