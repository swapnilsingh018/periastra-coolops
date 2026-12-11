"""Canonical SHA-256 Operational & N+1 Fault Sign-Off Certificates for Periastra CoolOps."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Tuple

CERT_SCHEMA = "periastra.coolops.cert.v1"


def canonical_json_bytes(payload: Dict[str, Any]) -> bytes:
    cleaned = {k: v for k, v in payload.items() if k != "sha256"}
    return json.dumps(
        cleaned,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def sign_certificate(payload: Dict[str, Any]) -> Dict[str, Any]:
    body = {"schema": CERT_SCHEMA, **payload}
    body.pop("sha256", None)
    digest = hashlib.sha256(canonical_json_bytes(body)).hexdigest()
    body["sha256"] = digest
    return body


def verify_certificate(cert: Dict[str, Any]) -> Tuple[bool, str, str]:
    if not isinstance(cert, dict):
        return False, "", ""
    claimed = str(cert.get("sha256", ""))
    try:
        expected = hashlib.sha256(canonical_json_bytes(cert)).hexdigest()
    except (TypeError, ValueError):
        return False, "", claimed
    return (claimed == expected and len(claimed) == 64), expected, claimed
