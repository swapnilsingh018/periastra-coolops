"""Stage 3 (Hardware & Shadow), Stage 4 (Fault Alerts), and Stage 5 (Switchback M&V) evaluation harnesses.

These evaluators do NOT fabricate hardware measurements; they ingest real measured CSV/dict logs
from physical GPU benches, cold-plate test rigs, 30-day read-only shadow deployments, Stage 4
partner alert logs, and Stage 5 randomized ON/OFF switchback trials, checking every strict
numeric exit criterion from the terminal-stage specification.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import random
from typing import Any, Mapping, Sequence

from .calibration import calibrate_rack_from_telemetry, predict_calibrated
from .physics import MicrochannelGeometry, RackModelSpec, microchannel_cht_solve


def fit_gpu_leakage_vs_temperature(
    measurements: Sequence[Mapping[str, Any]],
    t_ref_c: float = 25.0,
    min_gpus: int = 3,
    n_bootstrap: int = 200,
    seed: int = 314,
) -> dict[str, Any]:
    """Stage 3 Gate 1: fit measured P_total(T) = P_dyn + P_leak0 * exp(beta * (T - T_ref)).

    Requires measurements at constant clock/workload across >= 3 target-class GPUs (`gpu_id`,
    `t_j_c`, `p_gpu_w`). Uses grid + linear least-squares profile likelihood over `beta`
    with bootstrap 95% CI so no third-party optimizer is needed.
    """
    if len(measurements) < 12:
        raise ValueError("Need at least 12 measured (gpu_id, t_j_c, p_gpu_w) points across temperatures")

    gpu_ids = {str(m["gpu_id"]) for m in measurements}
    pts = [(float(m["t_j_c"]), float(m["p_gpu_w"])) for m in measurements]

    def _fit_subset(subset: Sequence[tuple[float, float]]) -> tuple[float, float, float, float]:
        # Profile least-squares over beta in [0.002, 0.080] / C
        best_sse = float("inf")
        best = (0.0, 0.0, 0.02, 0.0)
        n = len(subset)
        for k in range(157):
            beta = 0.002 + k * 0.0005
            xs = [math.exp(beta * (t - t_ref_c)) for t, _ in subset]
            ys = [p for _, p in subset]
            mx = sum(xs) / n
            my = sum(ys) / n
            sxx = sum((x - mx) ** 2 for x in xs)
            if sxx < 1e-12:
                continue
            p_leak0 = max(0.0, sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx)
            p_dyn = my - p_leak0 * mx
            sse = sum((y - (p_dyn + p_leak0 * x)) ** 2 for x, y in zip(xs, ys))
            if sse < best_sse:
                best_sse = sse
                best = (p_dyn, p_leak0, beta, math.sqrt(sse / n))
        return best

    p_dyn, p_leak0, beta_hat, rmse_w = _fit_subset(pts)
    rng = random.Random(seed)
    boot_betas: list[float] = []
    boot_p0: list[float] = []
    n = len(pts)
    for _ in range(n_bootstrap):
        sample = [pts[rng.randrange(n)] for _ in range(n)]
        _, bp0, bbeta, _ = _fit_subset(sample)
        boot_betas.append(bbeta)
        boot_p0.append(bp0)
    boot_betas.sort()
    boot_p0.sort()
    lo_idx = int(0.025 * n_bootstrap)
    hi_idx = min(n_bootstrap - 1, int(0.975 * n_bootstrap))

    passed = len(gpu_ids) >= min_gpus and rmse_w <= 15.0 and beta_hat > 0.0
    return {
        "gate": "stage3_gpu_leakage_characterization",
        "passed": passed,
        "gpus_measured": len(gpu_ids),
        "n_points": n,
        "p_dyn_fit_w": round(p_dyn, 2),
        "p_leak_25c_fit_w": round(p_leak0, 2),
        "p_leak_25c_ci95_w": [round(boot_p0[lo_idx], 2), round(boot_p0[hi_idx], 2)],
        "beta_per_c": round(beta_hat, 4),
        "beta_ci95_per_c": [round(boot_betas[lo_idx], 4), round(boot_betas[hi_idx], 4)],
        "fit_rmse_w": round(rmse_w, 3),
    }


def evaluate_coldplate_rig_measurements(
    rig_points: Sequence[Mapping[str, Any]],
    spec: MicrochannelGeometry,
    min_points: int = 20,
    mae_limit_c: float = 1.0,
    dp_mape_limit_pct: float = 10.0,
) -> dict[str, Any]:
    """Stage 3 Gate 2: validate physical cold-plate test rig (>=20 points, MAE <=1.0 C, dP <=10%)."""
    if len(rig_points) == 0:
        raise ValueError("rig_points cannot be empty")
    t_errs: list[float] = []
    dp_errs_pct: list[float] = []
    for pt in rig_points:
        q_total_w = float(pt["q_flux_w_cm2"]) * 1e4 * spec.heated_area_m2
        flow_m3_s = float(pt["flow_lpm"]) / 60000.0
        res = microchannel_cht_solve(
            spec,
            flow_m3_s=flow_m3_s,
            q_total_w=q_total_w,
            t_in_c=float(pt["t_in_c"]),
        )
        t_meas = float(pt["t_base_meas_c"])
        dp_meas = float(pt["dp_meas_kpa"])
        t_errs.append(abs(res.t_wall_max_c - t_meas))
        dp_errs_pct.append(abs(res.dp_kpa - dp_meas) / max(abs(dp_meas), 1e-6) * 100.0)

    n = len(t_errs)
    mae_c = sum(t_errs) / n
    max_c = max(t_errs)
    dp_mape = sum(dp_errs_pct) / n
    passed = n >= min_points and mae_c <= mae_limit_c and dp_mape <= dp_mape_limit_pct
    return {
        "gate": "stage3_coldplate_rig_validation",
        "passed": passed,
        "n_points": n,
        "mae_c": round(mae_c, 4),
        "max_err_c": round(max_c, 4),
        "dp_mape_pct": round(dp_mape, 2),
    }


def evaluate_30day_shadow_telemetry(
    rows: Sequence[Mapping[str, Any]],
    spec: RackModelSpec,
    writes_issued: int = 0,
    min_days: float = 30.0,
    calibration_days: float = 7.0,
) -> dict[str, Any]:
    """Stage 3 Gate 3: 30-day read-only shadow telemetry gate.

    Calibrates strictly on chronological prefix (`<= calibration_days`), scores untouched future
    telemetry (`> calibration_days`), and requires:
    - `writes_issued == 0` (zero actuator writes during shadow validation)
    - `span_days >= 30.0`
    - `MAE <= 1.0 C`, `P95 <= 2.0 C`, `93.0% <= empirical_95_coverage <= 97.5%`
    """
    if len(rows) < 60:
        raise ValueError("Shadow telemetry log too short")
    ordered = sorted(rows, key=lambda r: float(r["timestamp"]))
    t0 = float(ordered[0]["timestamp"])
    t1 = float(ordered[-1]["timestamp"])
    span_days = (t1 - t0) / 86400.0

    split_ts = t0 + calibration_days * 86400.0
    cal_rows = [r for r in ordered if float(r["timestamp"]) <= split_ts]
    eval_rows = [r for r in ordered if float(r["timestamp"]) > split_ts]
    if len(cal_rows) < 24 or len(eval_rows) < 24:
        raise ValueError("Insufficient rows in chronological calibration/evaluation split")

    cal = calibrate_rack_from_telemetry(spec, cal_rows, alpha=0.05)
    abs_errs: list[float] = []
    covered = 0
    for r in eval_rows:
        pred = predict_calibrated(
            spec, cal, float(r["t_sup_c"]), float(r["flow_lpm"]), float(r["t_amb_c"]), float(r["p_it_kw"])
        )
        tj_true = float(r["t_j_c"])
        abs_errs.append(abs(pred.t_j_mean_c - tj_true))
        if pred.t_j_low95_c <= tj_true <= pred.t_j_ucb95_c:
            covered += 1

    abs_errs.sort()
    n_eval = len(abs_errs)
    mae_c = sum(abs_errs) / n_eval
    p95_c = abs_errs[min(n_eval - 1, int(math.ceil(0.95 * n_eval)) - 1)]
    cov_pct = (covered / n_eval) * 100.0

    passed = (
        writes_issued == 0
        and span_days >= min_days - 1e-6
        and mae_c <= 1.0
        and p95_c <= 2.0
        and 93.0 <= cov_pct <= 97.5
    )
    return {
        "gate": "stage3_30day_readonly_shadow",
        "passed": passed,
        "writes_issued": writes_issued,
        "span_days": round(span_days, 2),
        "n_cal_rows": len(cal_rows),
        "n_eval_rows": n_eval,
        "mae_c": round(mae_c, 4),
        "p95_err_c": round(p95_c, 4),
        "conformal_coverage_95_pct": round(cov_pct, 2),
    }


def evaluate_stage4_fault_alerts(
    predicted_events: Sequence[Mapping[str, Any]],
    ground_truth_faults: Sequence[Mapping[str, Any]],
    n_racks: int,
    n_days: float,
    match_window_s: float = 3600.0,
) -> dict[str, Any]:
    """Stage 4 Gate: recall >= 95%, precision >= 90%, false alarms < 0.5 / 100 racks / day."""
    if n_racks <= 0 or n_days <= 0.0:
        raise ValueError("n_racks and n_days must be positive")
    matched_gt: set[int] = set()
    tp = 0
    fp = 0
    for pred in predicted_events:
        p_rack = str(pred["rack_id"])
        p_ts = float(pred["timestamp"])
        hit_idx: int | None = None
        for idx, gt in enumerate(ground_truth_faults):
            if idx in matched_gt:
                continue
            if str(gt["rack_id"]) == p_rack and abs(p_ts - float(gt["timestamp"])) <= match_window_s:
                hit_idx = idx
                break
        if hit_idx is not None:
            matched_gt.add(hit_idx)
            tp += 1
        else:
            fp += 1

    fn = len(ground_truth_faults) - len(matched_gt)
    recall = tp / max(1, tp + fn)
    precision = tp / max(1, tp + fp)
    far_per_100_racks_day = (fp / (n_racks * n_days)) * 100.0
    passed = recall >= 0.95 and precision >= 0.90 and far_per_100_racks_day < 0.5
    return {
        "gate": "stage4_fault_alert_performance",
        "passed": passed,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "recall_pct": round(recall * 100.0, 2),
        "precision_pct": round(precision * 100.0, 2),
        "false_alarms_per_100_racks_day": round(far_per_100_racks_day, 4),
    }


@dataclass(frozen=True)
class SwitchbackBlock:
    block_id: str
    treatment_on: bool
    facility_energy_kwh: float
    useful_compute_jobs: float
    safety_breaches: int = 0
    recommendations_total: int = 0
    recommendations_accepted: int = 0


def evaluate_stage5_switchback_mv(
    blocks: Sequence[SwitchbackBlock],
    min_weeks: float = 8.0,
    block_hours: float = 24.0,
    n_bootstrap: int = 1000,
    seed: int = 555,
) -> dict[str, Any]:
    """Stage 5 Gate: randomized ON/OFF switchback M&V with 95% bootstrap CI excluding zero.

    Requires:
    - Duration >= 8 weeks (blocks * block_hours / 168 >= 8.0)
    - 0 safety breaches across all ON blocks
    - Operator acceptance >= 70%
    - Either facility energy saving >= 2.0% (95% CI_low > 0) OR compute gain >= 0.5% (95% CI_low > 0)
    """
    on_blocks = [b for b in blocks if b.treatment_on]
    off_blocks = [b for b in blocks if not b.treatment_on]
    if len(on_blocks) < 6 or len(off_blocks) < 6:
        raise ValueError("Switchback trial requires at least 6 ON and 6 OFF randomized blocks")

    total_weeks = (len(blocks) * block_hours) / 168.0
    breaches = sum(b.safety_breaches for b in on_blocks)
    tot_rec = sum(b.recommendations_total for b in on_blocks)
    acc_rec = sum(b.recommendations_accepted for b in on_blocks)
    accept_pct = (acc_rec / tot_rec * 100.0) if tot_rec > 0 else 100.0

    def _energy_saving_pct(on_s: Sequence[SwitchbackBlock], off_s: Sequence[SwitchbackBlock]) -> float:
        m_on = sum(b.facility_energy_kwh for b in on_s) / len(on_s)
        m_off = sum(b.facility_energy_kwh for b in off_s) / len(off_s)
        return (m_off - m_on) / max(m_off, 1e-9) * 100.0

    def _compute_gain_pct(on_s: Sequence[SwitchbackBlock], off_s: Sequence[SwitchbackBlock]) -> float:
        m_on = sum(b.useful_compute_jobs for b in on_s) / len(on_s)
        m_off = sum(b.useful_compute_jobs for b in off_s) / len(off_s)
        return (m_on - m_off) / max(m_off, 1e-9) * 100.0

    e_sav = _energy_saving_pct(on_blocks, off_blocks)
    c_gain = _compute_gain_pct(on_blocks, off_blocks)

    rng = random.Random(seed)
    boot_e: list[float] = []
    boot_c: list[float] = []
    for _ in range(n_bootstrap):
        s_on = [on_blocks[rng.randrange(len(on_blocks))] for _ in range(len(on_blocks))]
        s_off = [off_blocks[rng.randrange(len(off_blocks))] for _ in range(len(off_blocks))]
        boot_e.append(_energy_saving_pct(s_on, s_off))
        boot_c.append(_compute_gain_pct(s_on, s_off))
    boot_e.sort()
    boot_c.sort()
    lo = int(0.025 * n_bootstrap)
    hi = min(n_bootstrap - 1, int(0.975 * n_bootstrap))

    e_pass = e_sav >= 2.0 and boot_e[lo] > 0.0
    c_pass = c_gain >= 0.5 and boot_c[lo] > 0.0
    passed = total_weeks >= min_weeks - 1e-6 and breaches == 0 and accept_pct >= 70.0 and (e_pass or c_pass)
    return {
        "gate": "stage5_randomized_switchback_mv",
        "passed": passed,
        "duration_weeks": round(total_weeks, 2),
        "n_on_blocks": len(on_blocks),
        "n_off_blocks": len(off_blocks),
        "safety_breaches": breaches,
        "operator_acceptance_pct": round(accept_pct, 2),
        "energy_saving_pct": round(e_sav, 3),
        "energy_saving_ci95_pct": [round(boot_e[lo], 3), round(boot_e[hi], 3)],
        "compute_gain_pct": round(c_gain, 3),
        "compute_gain_ci95_pct": [round(boot_c[lo], 3), round(boot_c[hi], 3)],
    }
