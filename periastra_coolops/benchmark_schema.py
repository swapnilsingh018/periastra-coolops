"""Pillar A: Open Liquid-Cooling Infrastructure Benchmark Schema & Evaluator.

Defines the fixed anonymized telemetry schema, PII/customer-identifier scrubber check,
labelled fault event format, and standardized scoring tasks:
1. Fault detection (recall, precision, false alarms per 100 racks per day).
2. Calibrated temperature prediction (MAE, P95 error, 95% interval empirical coverage).
3. Constrained control evaluation (limit violations, dew-point breaches, slew breaches).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

BENCHMARK_SCHEMA_VERSION = "periastra.dlc-bench.v1"

FORBIDDEN_PII_KEYS: frozenset[str] = frozenset(
    {
        "customer_name",
        "tenant_id",
        "organization",
        "ip_address",
        "hostname",
        "mac_address",
        "street_address",
        "gps_lat",
        "gps_lon",
    }
)


@dataclass(frozen=True)
class FaultBenchmarkScore:
    recall: float
    precision: float
    false_alarms_per_100_racks_day: float
    meets_terminal_target: bool


@dataclass(frozen=True)
class TwinBenchmarkScore:
    mae_c: float
    p95_abs_err_c: float
    coverage_95_pct: float
    meets_terminal_target: bool


def validate_anonymized_record(record: Mapping[str, Any]) -> list[str]:
    """Ensure no customer-identifiable fields leak into open-benchmark releases (Pillar A guideline)."""
    errors: list[str] = []
    for k in record.keys():
        if str(k).lower() in FORBIDDEN_PII_KEYS:
            errors.append(f"forbidden_pii_field: {k}")
    for req in ("site_hash", "rack_hash", "timestamp_rel_s", "t_sup_c", "t_out_c", "flow_lpm", "dp_kpa", "p_it_kw"):
        if req not in record:
            errors.append(f"missing_schema_field: {req}")
    return errors


def score_fault_predictions(
    truth_fault_flags: Sequence[bool],
    pred_fault_flags: Sequence[bool],
    rack_days_observed: float,
) -> FaultBenchmarkScore:
    if len(truth_fault_flags) != len(pred_fault_flags) or not truth_fault_flags:
        raise ValueError("truth_fault_flags and pred_fault_flags must have equal non-zero length")
    tp = sum(1 for t, p in zip(truth_fault_flags, pred_fault_flags) if t and p)
    fp = sum(1 for t, p in zip(truth_fault_flags, pred_fault_flags) if (not t) and p)
    fn = sum(1 for t, p in zip(truth_fault_flags, pred_fault_flags) if t and (not p))
    recall = tp / max(1, tp + fn)
    precision = tp / max(1, tp + fp)
    fa_rate = (fp / max(1e-6, rack_days_observed)) * 100.0
    ok = recall >= 0.95 and precision >= 0.90 and fa_rate < 0.5
    return FaultBenchmarkScore(recall=recall, precision=precision, false_alarms_per_100_racks_day=fa_rate, meets_terminal_target=ok)


def score_twin_predictions(
    y_true_c: Sequence[float],
    y_pred_c: Sequence[float],
    y_low95_c: Sequence[float],
    y_high95_c: Sequence[float],
) -> TwinBenchmarkScore:
    n = len(y_true_c)
    if not n or not (len(y_pred_c) == len(y_low95_c) == len(y_high95_c) == n):
        raise ValueError("All prediction sequences must have equal non-zero length")
    abs_errs = sorted(abs(yt - yp) for yt, yp in zip(y_true_c, y_pred_c))
    mae = sum(abs_errs) / n
    p95 = abs_errs[min(n - 1, int(0.95 * (n - 1)))]
    cov = (sum(1 for yt, lo, hi in zip(y_true_c, y_low95_c, y_high95_c) if lo <= yt <= hi) / n) * 100.0
    ok = mae <= 1.0 and p95 <= 2.0 and (93.0 <= cov <= 97.0)
    return TwinBenchmarkScore(mae_c=mae, p95_abs_err_c=p95, coverage_95_pct=cov, meets_terminal_target=ok)
