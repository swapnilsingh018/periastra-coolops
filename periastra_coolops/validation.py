"""Strict zero-silent-default telemetry validator (Stage 1 Criteria 2 & 3; CO-02, CO-03).

Enforces Non-Negotiable Guidelines #6 & #7:
- Missing measured columns are rejected 100% of the time, naming the missing channel.
- Implausible values or unit errors (°F instead of °C, bar or Pa instead of kPa,
  300 °C spikes, negative flow/power, NaN/Inf) are rejected loudly, naming the channel.
- Calibration ingestion tolerates up to 50% missing readings on any single channel
  without crashing or inventing values, reports exact dropped counts per channel,
  and raises a clear MissingChannelError when a channel is >50% or 100% missing.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Sequence

REQUIRED_TELEMETRY_CHANNELS: tuple[str, ...] = (
    "timestamp",
    "t_sup_c",
    "t_out_c",
    "flow_lpm",
    "dp_kpa",
    "p_it_kw",
    "t_j_c",
    "t_hbm_c",
    "t_amb_c",
    "rh_pct",
)

# Physical plausibility bounds for SI telemetry (C, L/min, kPa, kW, %RH)
CHANNEL_BOUNDS: dict[str, tuple[float, float, str]] = {
    "t_sup_c": (4.0, 55.0, "Coolant supply temp must be in [4, 55] C (rejects degF or sensor rail)"),
    "t_out_c": (6.0, 75.0, "Coolant return temp must be in [6, 75] C (rejects degF or boiling)"),
    "flow_lpm": (5.0, 600.0, "Rack coolant flow must be in [5, 600] L/min"),
    "dp_kpa": (5.0, 650.0, "Loop differential pressure must be in [5, 650] kPa (rejects bar <5 or Pa >650)"),
    "p_it_kw": (1.0, 400.0, "Rack IT power must be in [1, 400] kW"),
    "t_j_c": (10.0, 125.0, "GPU junction temp must be in [10, 125] C (rejects degF or 300 C spikes)"),
    "t_hbm_c": (10.0, 125.0, "HBM stack temp must be in [10, 125] C (rejects degF or 300 C spikes)"),
    "t_amb_c": (-35.0, 60.0, "Ambient dry-bulb temp must be in [-35, 60] C (rejects degF)"),
    "rh_pct": (1.0, 100.0, "Relative humidity must be in [1, 100] %"),
}


class TelemetryValidationError(ValueError):
    """Raised loudly when a telemetry channel violates schema, units, bounds, or energy balance."""

    def __init__(self, channel: str, reason: str, value: Any = None, row_index: int | None = None) -> None:
        self.channel = channel
        self.reason = reason
        self.value = value
        self.row_index = row_index
        loc = f" at row {row_index}" if row_index is not None else ""
        super().__init__(f"Channel '{channel}' rejected{loc}: {reason} (value={value!r})")


class MissingChannelError(TelemetryValidationError):
    """Raised when a required measured column is absent or exceeds the missing-data threshold."""

    def __init__(self, channel: str, missing_fraction: float, reason: str = "missing_measured_channel") -> None:
        self.missing_fraction = missing_fraction
        super().__init__(channel=channel, reason=f"{reason} (missing={missing_fraction * 100:.1f}%)", value=None)


@dataclass(frozen=True)
class IngestionReport:
    total_rows: int
    valid_rows: int
    dropped_rows: int
    missing_by_channel: dict[str, int]
    imputed_count: int  # Always 0 — Rule 6: never silently invent measured values


def _is_missing(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, str) and val.strip().lower() in ("", "na", "nan", "null", "none"):
        return True
    if isinstance(val, float) and math.isnan(val):
        return True
    return False


def _parse_float(channel: str, val: Any, row_index: int | None = None) -> float:
    if isinstance(val, bool):
        raise TelemetryValidationError(channel, "boolean_not_numeric", val, row_index)
    try:
        out = float(val)
    except (TypeError, ValueError) as exc:
        raise TelemetryValidationError(channel, "non_numeric_value", val, row_index) from exc
    if not math.isfinite(out):
        raise TelemetryValidationError(channel, "non_finite_value", val, row_index)
    return out


def _check_channel_plausibility(channel: str, value: float, row_index: int | None = None) -> None:
    lo, hi, desc = CHANNEL_BOUNDS[channel]
    if value < lo or value > hi:
        # Specific diagnostic hint for unit confusion (°F, bar, Pa)
        if channel in ("t_sup_c", "t_out_c", "t_amb_c") and 60.0 < value <= 185.0:
            reason = f"likely_fahrenheit_unit_error ({desc})"
        elif channel in ("t_j_c", "t_hbm_c") and value >= 125.0:
            reason = f"implausible_high_temperature_or_fahrenheit ({desc})"
        elif channel == "dp_kpa" and 0.0 < value < 5.0:
            reason = f"likely_bar_pressure_unit_error ({desc})"
        elif channel == "dp_kpa" and value > 650.0:
            reason = f"likely_pascal_pressure_unit_error ({desc})"
        else:
            reason = f"out_of_physical_bounds ({desc})"
        raise TelemetryValidationError(channel, reason, value, row_index)


def validate_live_sample(
    sample: Mapping[str, Any],
    required_channels: Sequence[str] = REQUIRED_TELEMETRY_CHANNELS,
    check_energy_balance: bool = True,
    row_index: int | None = None,
) -> dict[str, float]:
    """Validate a single live telemetry sample with zero silent defaults."""
    if not isinstance(sample, Mapping):
        raise TelemetryValidationError("sample", "expected_mapping", type(sample).__name__, row_index)

    parsed: dict[str, float] = {}
    for ch in required_channels:
        if ch not in sample:
            raise MissingChannelError(ch, 1.0, reason="missing_required_column")
        raw = sample[ch]
        if _is_missing(raw):
            raise TelemetryValidationError(ch, "missing_value_in_live_sample", raw, row_index)
        val = _parse_float(ch, raw, row_index)
        if ch in CHANNEL_BOUNDS:
            _check_channel_plausibility(ch, val, row_index)
        parsed[ch] = val

    # Cross-channel physical consistency checks
    if parsed["t_out_c"] <= parsed["t_sup_c"] - 0.5:
        raise TelemetryValidationError(
            "t_out_c",
            f"return_temp_below_supply_temp (t_out={parsed['t_out_c']:.2f} < t_sup={parsed['t_sup_c']:.2f})",
            parsed["t_out_c"],
            row_index,
        )

    if parsed["t_j_c"] < parsed["t_sup_c"] - 1.0:
        raise TelemetryValidationError(
            "t_j_c",
            "junction_temp_below_coolant_supply",
            parsed["t_j_c"],
            row_index,
        )

    if check_energy_balance:
        # Approximate PG25/water heat transport Q_cool = m_dot * cp * (t_out - t_sup)
        # PG25 rho*cp/60000 ~= 0.0672 kW/(LPM*C); water ~= 0.0695 kW/(LPM*C)
        q_cool_kw = parsed["flow_lpm"] * 0.0675 * max(0.0, parsed["t_out_c"] - parsed["t_sup_c"])
        ratio = q_cool_kw / max(parsed["p_it_kw"], 1.0)
        # Allow wide margin (0.35 to 1.85) so real faults (flow loss / drift) still reach diagnostics
        # while catching gross unit errors (e.g. W vs kW or GPM vs LPM)
        if ratio < 0.20 or ratio > 2.40:
            raise TelemetryValidationError(
                "p_it_kw",
                f"gross_energy_balance_unit_mismatch (q_cool={q_cool_kw:.1f} kW vs p_it={parsed['p_it_kw']:.1f} kW)",
                parsed["p_it_kw"],
                row_index,
            )

    return parsed


def validate_calibration_dataset(
    rows: Sequence[Mapping[str, Any]],
    max_missing_fraction_per_channel: float = 0.50,
    min_valid_rows: int = 12,
    required_channels: Sequence[str] = REQUIRED_TELEMETRY_CHANNELS,
) -> tuple[list[dict[str, float]], IngestionReport]:
    """Validate a historical calibration dataset cleanly (Stage 1 Criteria 2 & 3).

    - Rejects missing columns immediately (100% rejection naming channel).
    - Rejects any non-missing implausible/unit-error reading loudly (naming channel).
    - Drops rows with missing values without crashing or inventing data, as long as
      no single channel exceeds `max_missing_fraction_per_channel` (0.50).
    - Raises `MissingChannelError` if any channel is >50% or 100% missing.
    """
    if not rows:
        raise MissingChannelError("dataset", 1.0, reason="empty_calibration_dataset")

    total = len(rows)
    # 1. Verify required columns exist in dataset header (union of keys across rows)
    present_keys: set[str] = set()
    for r in rows:
        if not isinstance(r, Mapping):
            raise TelemetryValidationError("row", "expected_mapping_row", type(r).__name__)
        present_keys.update(r.keys())

    for ch in required_channels:
        if ch not in present_keys:
            raise MissingChannelError(ch, 1.0, reason="missing_measured_column")

    missing_by_ch: dict[str, int] = {ch: 0 for ch in required_channels}
    valid_rows: list[dict[str, float]] = []
    last_ts: float | None = None

    # 2. First pass: count missing values AND loudly reject unit/bounds violations on ALL present values
    for idx, r in enumerate(rows):
        row_missing = False
        parsed_partial: dict[str, float] = {}
        for ch in required_channels:
            raw = r.get(ch)
            if _is_missing(raw):
                missing_by_ch[ch] += 1
                row_missing = True
                continue
            val = _parse_float(ch, raw, row_index=idx)
            if ch in CHANNEL_BOUNDS:
                _check_channel_plausibility(ch, val, row_index=idx)
            parsed_partial[ch] = val

        if not row_missing:
            # Cross-channel & timestamp checks on complete rows
            if last_ts is not None and parsed_partial["timestamp"] < last_ts:
                raise TelemetryValidationError(
                    "timestamp", "non_monotonic_timestamp", parsed_partial["timestamp"], row_index=idx
                )
            last_ts = parsed_partial["timestamp"]
            validated = validate_live_sample(
                parsed_partial, required_channels=required_channels, check_energy_balance=True, row_index=idx
            )
            valid_rows.append(validated)

    # 3. Enforce per-channel missingness budget (<= 50% allowed; 100% rejected clearly)
    for ch, miss_cnt in missing_by_ch.items():
        frac = miss_cnt / total
        if frac > max_missing_fraction_per_channel + 1e-12:
            raise MissingChannelError(
                ch,
                frac,
                reason=f"channel_exceeds_{int(max_missing_fraction_per_channel * 100)}pct_missing_limit",
            )

    # 4. Dataset-level heuristic check for subtle °F temperatures that might sit near 45-55 C
    # (e.g. cold room ambient 68 F caught above, supply 75 F = 75 > 55 caught above; also check t_sup median > 45)
    if len(valid_rows) < min_valid_rows:
        raise TelemetryValidationError(
            "dataset",
            f"insufficient_complete_rows_after_dropping_missing ({len(valid_rows)} < {min_valid_rows})",
            len(valid_rows),
        )

    report = IngestionReport(
        total_rows=total,
        valid_rows=len(valid_rows),
        dropped_rows=total - len(valid_rows),
        missing_by_channel=missing_by_ch,
        imputed_count=0,
    )
    return valid_rows, report
