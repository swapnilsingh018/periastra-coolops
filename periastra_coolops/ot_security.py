"""Cryptographic operator write-approval, SQLite WAL audit ledger & read-back gate (CO-40, Exit Criterion 8).

Eliminates the v0.6.1 vulnerability where any non-empty string granted write approval:
- Every supervisory write requires a valid HMAC-SHA256 signed ApprovalToken bound to:
  (operator_id, role in {'OPERATOR','ADMIN'}, site_id, rack_id, unique nonce, issued_at,
  expires_at, target_t_sup_c, target_flow_frac).
- Forged, expired, replayed, arbitrary-string, and wrong-site approvals are all rejected 100%.
- Defaults strictly to READ_ONLY_ADVISORY.
- Every accepted write performs mandatory actuator read-back verification (`|rb - cmd| <= tol`);
  on mismatch, executes immediate baseline rollback and records a tamper-evident SQLite WAL chain.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import sqlite3
import time
from typing import Any, Callable


@dataclass(frozen=True)
class ApprovalToken:
    operator_id: str
    role: str  # "OPERATOR" | "ADMIN"
    site_id: str
    rack_id: str
    nonce: str
    issued_at: float
    expires_at: float
    target_t_sup_c: float
    target_flow_frac: float
    signature_hex: str


@dataclass(frozen=True)
class WriteOutcome:
    accepted: bool
    status: str  # "APPLIED_AND_VERIFIED" | "REJECTED" | "ROLLED_BACK_ON_READBACK_MISMATCH"
    reason: str
    readback_t_sup_c: float | None
    readback_flow_frac: float | None
    ledger_seq: int | None
    ledger_hash: str | None


class WriteApprovalError(PermissionError):
    """Raised when a supervisory write token fails cryptographic or policy validation."""


def _canonical_token_bytes(
    operator_id: str,
    role: str,
    site_id: str,
    rack_id: str,
    nonce: str,
    issued_at: float,
    expires_at: float,
    target_t_sup_c: float,
    target_flow_frac: float,
) -> bytes:
    payload = {
        "operator_id": operator_id,
        "role": role,
        "site_id": site_id,
        "rack_id": rack_id,
        "nonce": nonce,
        "issued_at": round(float(issued_at), 3),
        "expires_at": round(float(expires_at), 3),
        "target_t_sup_c": round(float(target_t_sup_c), 3),
        "target_flow_frac": round(float(target_flow_frac), 4),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def mint_approval_token(
    secret_key: bytes,
    operator_id: str,
    role: str,
    site_id: str,
    rack_id: str,
    nonce: str,
    target_t_sup_c: float,
    target_flow_frac: float,
    ttl_s: float = 300.0,
    now_ts: float | None = None,
) -> ApprovalToken:
    """Create a cryptographically signed operator approval token."""
    if not secret_key or len(secret_key) < 16:
        raise ValueError("secret_key must be at least 16 bytes")
    if role not in ("OPERATOR", "ADMIN"):
        raise ValueError(f"role '{role}' cannot approve writes")
    if not operator_id.strip() or not site_id.strip() or not nonce.strip():
        raise ValueError("operator_id, site_id, and nonce must be non-empty")
    now = time.time() if now_ts is None else float(now_ts)
    exp = now + float(ttl_s)
    msg = _canonical_token_bytes(
        operator_id, role, site_id, rack_id, nonce, now, exp, target_t_sup_c, target_flow_frac
    )
    sig = hmac.new(secret_key, msg, hashlib.sha256).hexdigest()
    return ApprovalToken(
        operator_id=operator_id,
        role=role,
        site_id=site_id,
        rack_id=rack_id,
        nonce=nonce,
        issued_at=now,
        expires_at=exp,
        target_t_sup_c=round(float(target_t_sup_c), 3),
        target_flow_frac=round(float(target_flow_frac), 4),
        signature_hex=sig,
    )


class PersistentAuditLedger:
    """Restart-safe SQLite WAL hash-chained audit ledger and consumed-nonce store."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=FULL;")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                event_type TEXT NOT NULL,
                site_id TEXT NOT NULL,
                rack_id TEXT NOT NULL,
                operator_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS consumed_nonces (
                nonce TEXT PRIMARY KEY,
                site_id TEXT NOT NULL,
                consumed_at REAL NOT NULL
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def consume_nonce(self, nonce: str, site_id: str, now_ts: float) -> bool:
        """Atomically record a nonce; returns False if already consumed (replay attack)."""
        try:
            self._conn.execute(
                "INSERT INTO consumed_nonces (nonce, site_id, consumed_at) VALUES (?, ?, ?)",
                (nonce, site_id, float(now_ts)),
            )
            self._conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def append(
        self,
        event_type: str,
        site_id: str,
        rack_id: str,
        operator_id: str,
        payload: dict[str, Any],
        now_ts: float | None = None,
    ) -> tuple[int, str]:
        ts = time.time() if now_ts is None else float(now_ts)
        cur = self._conn.execute("SELECT entry_hash FROM audit_events ORDER BY seq DESC LIMIT 1")
        row = cur.fetchone()
        prev_hash = row[0] if row else "0" * 64
        payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        body = f"{prev_hash}|{ts:.6f}|{event_type}|{site_id}|{rack_id}|{operator_id}|{payload_json}".encode("utf-8")
        entry_hash = hashlib.sha256(body).hexdigest()
        cur2 = self._conn.execute(
            """
            INSERT INTO audit_events (ts, event_type, site_id, rack_id, operator_id, payload_json, prev_hash, entry_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ts, event_type, site_id, rack_id, operator_id, payload_json, prev_hash, entry_hash),
        )
        self._conn.commit()
        return int(cur2.lastrowid), entry_hash

    def verify_chain(self) -> tuple[bool, int]:
        """Verify complete cryptographic hash chain across all stored audit rows."""
        rows = self._conn.execute(
            "SELECT seq, ts, event_type, site_id, rack_id, operator_id, payload_json, prev_hash, entry_hash "
            "FROM audit_events ORDER BY seq ASC"
        ).fetchall()
        expected_prev = "0" * 64
        for _, ts, event_type, site_id, rack_id, operator_id, payload_json, prev_hash, entry_hash in rows:
            if prev_hash != expected_prev:
                return False, len(rows)
            body = f"{prev_hash}|{ts:.6f}|{event_type}|{site_id}|{rack_id}|{operator_id}|{payload_json}".encode("utf-8")
            if hashlib.sha256(body).hexdigest() != entry_hash:
                return False, len(rows)
            expected_prev = entry_hash
        return True, len(rows)


class SupervisoryWriteController:
    """Enforces READ_ONLY default, cryptographic approval, read-back verification, and instant rollback."""

    def __init__(
        self,
        site_id: str,
        secret_key: bytes,
        ledger: PersistentAuditLedger,
        authority_mode: str = "READ_ONLY_ADVISORY",
        baseline_t_sup_c: float = 24.0,
        baseline_flow_frac: float = 1.0,
    ) -> None:
        if not secret_key or len(secret_key) < 16:
            raise ValueError("secret_key must be >= 16 bytes")
        self.site_id = site_id
        self._secret_key = secret_key
        self.ledger = ledger
        self.authority_mode = authority_mode
        self.baseline_t_sup_c = baseline_t_sup_c
        self.baseline_flow_frac = baseline_flow_frac

    def verify_token(
        self,
        token: Any,
        rack_id: str,
        target_t_sup_c: float,
        target_flow_frac: float,
        now_ts: float | None = None,
    ) -> ApprovalToken:
        """Validate token type, site binding, role, expiry, setpoint binding, signature, and replay nonce."""
        if not isinstance(token, ApprovalToken):
            raise WriteApprovalError("approval_must_be_signed_ApprovalToken_not_raw_string")
        if token.role not in ("OPERATOR", "ADMIN"):
            raise WriteApprovalError(f"insufficient_role: {token.role}")
        if token.site_id != self.site_id:
            raise WriteApprovalError(f"wrong_site_id: token={token.site_id} expected={self.site_id}")
        if token.rack_id != rack_id:
            raise WriteApprovalError(f"wrong_rack_id: token={token.rack_id} expected={rack_id}")
        now = time.time() if now_ts is None else float(now_ts)
        if now > token.expires_at:
            raise WriteApprovalError("approval_token_expired")
        if now < token.issued_at - 5.0:
            raise WriteApprovalError("approval_token_not_yet_valid")
        if abs(token.target_t_sup_c - round(float(target_t_sup_c), 3)) > 1e-6:
            raise WriteApprovalError("setpoint_t_sup_mismatch_with_signed_token")
        if abs(token.target_flow_frac - round(float(target_flow_frac), 4)) > 1e-6:
            raise WriteApprovalError("setpoint_flow_mismatch_with_signed_token")

        msg = _canonical_token_bytes(
            token.operator_id,
            token.role,
            token.site_id,
            token.rack_id,
            token.nonce,
            token.issued_at,
            token.expires_at,
            token.target_t_sup_c,
            token.target_flow_frac,
        )
        expected_sig = hmac.new(self._secret_key, msg, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected_sig, token.signature_hex):
            raise WriteApprovalError("forged_or_invalid_hmac_signature")

        if not self.ledger.consume_nonce(token.nonce, self.site_id, now):
            raise WriteApprovalError("replayed_approval_nonce")

        return token

    def execute_write(
        self,
        token: Any,
        rack_id: str,
        target_t_sup_c: float,
        target_flow_frac: float,
        write_fn: Callable[[float, float], None],
        readback_fn: Callable[[], tuple[float, float]],
        now_ts: float | None = None,
        t_sup_tol_c: float = 0.25,
        flow_tol: float = 0.03,
    ) -> WriteOutcome:
        """Execute an operator-approved write with mandatory read-back confirmation and automatic rollback."""
        now = time.time() if now_ts is None else float(now_ts)
        if self.authority_mode != "BOUNDED_SUPERVISORY":
            seq, h = self.ledger.append(
                "WRITE_BLOCKED_READ_ONLY",
                self.site_id,
                rack_id,
                getattr(token, "operator_id", "unknown"),
                {"target_t_sup_c": target_t_sup_c, "authority_mode": self.authority_mode},
                now_ts=now,
            )
            return WriteOutcome(False, "REJECTED", "authority_mode_is_read_only", None, None, seq, h)

        try:
            valid = self.verify_token(token, rack_id, target_t_sup_c, target_flow_frac, now_ts=now)
        except WriteApprovalError as exc:
            seq, h = self.ledger.append(
                "WRITE_REJECTED_AUTH",
                self.site_id,
                rack_id,
                getattr(token, "operator_id", "invalid"),
                {"reason": str(exc)},
                now_ts=now,
            )
            return WriteOutcome(False, "REJECTED", str(exc), None, None, seq, h)

        try:
            write_fn(valid.target_t_sup_c, valid.target_flow_frac)
            rb_t, rb_f = readback_fn()
        except Exception as exc:
            try:
                write_fn(self.baseline_t_sup_c, self.baseline_flow_frac)
            except Exception:
                pass
            seq, h = self.ledger.append(
                "WRITE_ROLLED_BACK_ACTUATOR_ERROR",
                self.site_id,
                rack_id,
                valid.operator_id,
                {"error": str(exc), "reverted_to_t_sup_c": self.baseline_t_sup_c},
                now_ts=now,
            )
            return WriteOutcome(False, "ROLLED_BACK_ON_ACTUATOR_ERROR", f"actuator_error: {exc}", None, None, seq, h)
        if abs(rb_t - valid.target_t_sup_c) > t_sup_tol_c or abs(rb_f - valid.target_flow_frac) > flow_tol:
            # Instant reversible handoff back to BMS baseline
            write_fn(self.baseline_t_sup_c, self.baseline_flow_frac)
            seq, h = self.ledger.append(
                "WRITE_ROLLED_BACK_READBACK_MISMATCH",
                self.site_id,
                rack_id,
                valid.operator_id,
                {
                    "commanded_t_sup_c": valid.target_t_sup_c,
                    "readback_t_sup_c": rb_t,
                    "commanded_flow_frac": valid.target_flow_frac,
                    "readback_flow_frac": rb_f,
                    "reverted_to_t_sup_c": self.baseline_t_sup_c,
                },
                now_ts=now,
            )
            return WriteOutcome(
                False,
                "ROLLED_BACK_ON_READBACK_MISMATCH",
                f"readback_mismatch (t_sup={rb_t:.2f} vs {valid.target_t_sup_c:.2f})",
                rb_t,
                rb_f,
                seq,
                h,
            )

        seq, h = self.ledger.append(
            "WRITE_APPLIED_AND_VERIFIED",
            self.site_id,
            rack_id,
            valid.operator_id,
            {
                "t_sup_c": valid.target_t_sup_c,
                "flow_frac": valid.target_flow_frac,
                "readback_t_sup_c": rb_t,
                "readback_flow_frac": rb_f,
                "nonce": valid.nonce,
            },
            now_ts=now,
        )
        return WriteOutcome(True, "APPLIED_AND_VERIFIED", "verified_by_readback", rb_t, rb_f, seq, h)
