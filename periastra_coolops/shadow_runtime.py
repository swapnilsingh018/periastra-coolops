"""Stage 3 deployable read-only shadow telemetry daemon (`ShadowModeDaemon`).

Designed to sit passively beside a real CDU / BMS / Redfish endpoint for >= 30 consecutive
days with a structural zero-write guarantee:
- `authority_mode` is hard-locked to `"READ_ONLY_ADVISORY"`.
- `writes_issued` is structurally 0 (no actuator write path exists in this class).
- Every sample passes through `validate_live_sample()` -> `diagnose_rack()` ->
  `evaluate_refusal_gate()` -> `optimize_single_hour()` -> `compute_scheduler_headroom()`
  and is recorded in a restart-safe SQLite WAL hash-chained `PersistentAuditLedger`.
- Emits Pillar B fouling RUL forecasts and Pillar C Slurm/Kubernetes thermal headroom snapshots.
"""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
import json
import os
from typing import Any, Mapping, Sequence

from .calibration import CalibratedState, calibrate_rack_from_telemetry
from .diagnostics import diagnose_rack, forecast_fouling_rul
from .optimizer import compute_scheduler_headroom, optimize_single_hour, serialize_headroom
from .ot_security import PersistentAuditLedger
from .physics import RackModelSpec
from .protocols import decode_registers_to_sample, extract_redfish_telemetry
from .safety import evaluate_refusal_gate
from .validation import TelemetryValidationError, validate_live_sample


@dataclass(frozen=True)
class ShadowStepRecord:
    timestamp: float
    valid: bool
    error: str | None
    diagnosis_status: str | None
    fault_codes: tuple[str, ...]
    refusal_verdict: str | None
    certificate_status: str | None
    recommended_t_sup_c: float | None
    recommended_flow_frac: float | None
    headroom_kw: float | None
    fouling_est: float | None
    writes_issued: int


class ShadowModeDaemon:
    """Passive, zero-write Stage 3 shadow-telemetry runner backed by SQLite WAL."""

    def __init__(
        self,
        site_id: str,
        spec: RackModelSpec,
        cal: CalibratedState,
        ledger: PersistentAuditLedger,
        window_size: int = 32,
        jsonl_log_path: str | None = None,
    ) -> None:
        self.site_id = site_id
        self.spec = spec
        self.cal = cal
        self.ledger = ledger
        self._window: deque[dict[str, float]] = deque(maxlen=max(6, window_size))
        self._fouling_history: list[tuple[float, float]] = []
        self._jsonl_path = jsonl_log_path
        self._prev_t_sup_c: float | None = None
        self._prev_flow_frac: float | None = None

        # Structural read-only counters
        self._authority_mode = "READ_ONLY_ADVISORY"
        self._writes_issued = 0
        self.samples_processed = 0
        self.samples_rejected = 0
        self.fault_events = 0
        self.advisory_safe_steps = 0
        self.fail_closed_steps = 0

    @property
    def authority_mode(self) -> str:
        return self._authority_mode

    @property
    def writes_issued(self) -> int:
        return self._writes_issued

    def _emit_jsonl(self, payload: dict[str, Any]) -> None:
        if not self._jsonl_path:
            return
        os.makedirs(os.path.dirname(os.path.abspath(self._jsonl_path)), exist_ok=True)
        with open(self._jsonl_path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n")

    def process_modbus_registers(self, registers: Sequence[int], timestamp: float, tou_usd_kwh: float = 0.14) -> ShadowStepRecord:
        """Ingest one read-only Modbus FC03/FC04 register block into shadow mode."""
        try:
            sample = decode_registers_to_sample(registers, timestamp=timestamp, validate=False)
        except Exception as exc:
            return self._record_rejection(timestamp, f"modbus_decode_error: {exc}")
        return self.process_sample(sample, tou_usd_kwh=tou_usd_kwh)

    def process_redfish_snapshot(self, payload: Mapping[str, Any], timestamp: float, tou_usd_kwh: float = 0.14) -> ShadowStepRecord:
        """Ingest one read-only DMTF Redfish JSON snapshot into shadow mode."""
        try:
            sample = extract_redfish_telemetry(payload, timestamp=timestamp, validate=False)
        except Exception as exc:
            return self._record_rejection(timestamp, f"redfish_extract_error: {exc}")
        return self.process_sample(sample, tou_usd_kwh=tou_usd_kwh)

    def _record_rejection(self, ts: float, reason: str) -> ShadowStepRecord:
        self.samples_processed += 1
        self.samples_rejected += 1
        self.fail_closed_steps += 1
        self.ledger.append(
            "SHADOW_SAMPLE_REJECTED",
            self.site_id,
            self.spec.rack_id,
            "shadow_daemon_readonly",
            {"reason": reason, "writes_issued": 0},
            now_ts=ts,
        )
        rec = ShadowStepRecord(
            timestamp=ts,
            valid=False,
            error=reason,
            diagnosis_status=None,
            fault_codes=(),
            refusal_verdict="REFUSE_TO_BMS_BASELINE",
            certificate_status="FAIL_CLOSED_BMS_BASELINE",
            recommended_t_sup_c=None,
            recommended_flow_frac=None,
            headroom_kw=None,
            fouling_est=None,
            writes_issued=0,
        )
        self._emit_jsonl(asdict(rec))
        return rec

    def process_sample(self, raw_sample: Mapping[str, Any], tou_usd_kwh: float = 0.14) -> ShadowStepRecord:
        """Process one live telemetry reading passively without writing to any actuator."""
        ts_raw = raw_sample.get("timestamp", 0.0) if isinstance(raw_sample, Mapping) else 0.0
        ts = float(ts_raw) if isinstance(ts_raw, (int, float)) else 0.0
        try:
            clean = validate_live_sample(raw_sample, check_energy_balance=False)
        except TelemetryValidationError as exc:
            return self._record_rejection(ts, str(exc))

        self.samples_processed += 1
        self._window.append(clean)
        win = list(self._window)

        diag = diagnose_rack(self.spec, self.cal, win, now_ts=clean["timestamp"] + 1.0)
        ref = evaluate_refusal_gate(self.spec, self.cal, win, now_ts=clean["timestamp"] + 1.0)
        opt = optimize_single_hour(
            spec=self.spec,
            cal=self.cal,
            t_amb_c=clean["t_amb_c"],
            rh_pct=clean["rh_pct"],
            p_it_kw=clean["p_it_kw"],
            tou_usd_kwh=tou_usd_kwh,
            prev_t_sup_c=self._prev_t_sup_c,
            prev_flow_frac=self._prev_flow_frac,
            authority_mode="READ_ONLY_ADVISORY",
            refusal=ref,
        )
        hr = compute_scheduler_headroom(
            spec=self.spec,
            cal=self.cal,
            t_sup_c=clean["t_sup_c"],
            flow_lpm=clean["flow_lpm"],
            t_amb_c=clean["t_amb_c"],
            current_p_it_kw=clean["p_it_kw"],
            now_ts=clean["timestamp"],
        )

        self._fouling_history.append((clean["timestamp"], diag.estimated_fouling))
        fault_codes = tuple(f.code for f in diag.faults)
        if diag.status != "HEALTHY":
            self.fault_events += 1
        if opt.certificate.status == "SAFE_ADVISORY_ONLY":
            self.advisory_safe_steps += 1
            self._prev_t_sup_c = opt.certificate.recommended_t_sup_c
            self._prev_flow_frac = opt.certificate.recommended_flow_frac
        else:
            self.fail_closed_steps += 1

        self.ledger.append(
            "SHADOW_STEP_ADVISORY",
            self.site_id,
            self.spec.rack_id,
            "shadow_daemon_readonly",
            {
                "diag_status": diag.status,
                "fault_codes": list(fault_codes),
                "refusal": ref.verdict,
                "cert_status": opt.certificate.status,
                "cert_sha256": opt.certificate.sha256,
                "headroom_kw": hr.thermal_headroom_kw,
                "writes_issued": 0,
            },
            now_ts=clean["timestamp"],
        )

        rec = ShadowStepRecord(
            timestamp=clean["timestamp"],
            valid=True,
            error=None,
            diagnosis_status=diag.status,
            fault_codes=fault_codes,
            refusal_verdict=ref.verdict,
            certificate_status=opt.certificate.status,
            recommended_t_sup_c=opt.certificate.recommended_t_sup_c,
            recommended_flow_frac=opt.certificate.recommended_flow_frac,
            headroom_kw=hr.thermal_headroom_kw,
            fouling_est=round(diag.estimated_fouling, 4),
            writes_issued=0,
        )
        self._emit_jsonl({**asdict(rec), "headroom_feed": serialize_headroom(hr)})
        return rec

    def fouling_rul_summary(self) -> dict[str, Any] | None:
        """Compute Pillar B fouling RUL forecast if >= 5 observations exist."""
        if len(self._fouling_history) < 5:
            return None
        ts_list = [p[0] for p in self._fouling_history]
        f_list = [p[1] for p in self._fouling_history]
        return asdict(forecast_fouling_rul(ts_list, f_list))

    def status_summary(self) -> dict[str, Any]:
        chain_ok, n_events = self.ledger.verify_chain()
        return {
            "version": "0.9.0",
            "site_id": self.site_id,
            "rack_id": self.spec.rack_id,
            "physical_facility_validated": False,
            "authority_mode": self.authority_mode,
            "writes_issued": self.writes_issued,
            "samples_processed": self.samples_processed,
            "samples_rejected": self.samples_rejected,
            "fault_events": self.fault_events,
            "advisory_safe_steps": self.advisory_safe_steps,
            "fail_closed_steps": self.fail_closed_steps,
            "audit_chain_valid": chain_ok,
            "audit_events_count": n_events,
            "fouling_rul": self.fouling_rul_summary(),
        }
