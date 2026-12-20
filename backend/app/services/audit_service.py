"""Append-only, tamper-evident audit logging with SHA-256 hash chaining and PII redaction."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.models.base import as_utc, utcnow
from app.services.redaction import redact_dict, redact_text

GENESIS_HASH = "0" * 64


def compute_audit_hash(
    *,
    prev_hash: str,
    transaction_id: int | None,
    actor_type: str,
    event_type: str,
    previous_state: str | None,
    new_state: str | None,
    decision_reason: str | None,
    policy_result: str | None,
    metadata: dict[str, Any] | None,
    created_at: datetime,
) -> str:
    """Compute deterministic SHA-256 digest for one audit log entry."""
    ts = as_utc(created_at) or created_at
    payload = {
        "prev_hash": prev_hash,
        "transaction_id": transaction_id,
        "actor_type": actor_type,
        "event_type": event_type,
        "previous_state": previous_state,
        "new_state": new_state,
        "decision_reason": decision_reason,
        "policy_result": policy_result,
        "metadata": metadata or {},
        "created_at": ts.isoformat(),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _latest_entry_hash(db: Session) -> str:
    """Return the latest entry_hash in the session or DB (including pending flushed/unflushed rows)."""
    pending = [
        obj
        for obj in db.new
        if isinstance(obj, AuditLog) and obj.entry_hash is not None
    ]
    if pending:
        return pending[-1].entry_hash or GENESIS_HASH

    latest = db.execute(
        select(AuditLog.entry_hash).order_by(AuditLog.id.desc()).limit(1)
    ).scalar_one_or_none()
    return latest or GENESIS_HASH


def record_audit(
    db: Session,
    *,
    transaction_id: int | None,
    actor_type: str,
    event_type: str,
    previous_state: str | None = None,
    new_state: str | None = None,
    decision_reason: str | None = None,
    policy_result: str | None = None,
    metadata: dict[str, Any] | None = None,
    created_at: datetime | None = None,
) -> AuditLog:
    """Add a redacted, hash-chained audit log row to the session. The caller commits."""
    ts = as_utc(created_at) or utcnow()
    safe_reason = redact_text(decision_reason) if decision_reason else None
    safe_meta = redact_dict(metadata or {})
    prev_hash = _latest_entry_hash(db)
    entry_hash = compute_audit_hash(
        prev_hash=prev_hash,
        transaction_id=transaction_id,
        actor_type=actor_type,
        event_type=event_type,
        previous_state=previous_state,
        new_state=new_state,
        decision_reason=safe_reason,
        policy_result=policy_result,
        metadata=safe_meta,
        created_at=ts,
    )
    row = AuditLog(
        transaction_id=transaction_id,
        actor_type=actor_type,
        event_type=event_type,
        previous_state=previous_state,
        new_state=new_state,
        decision_reason=safe_reason,
        policy_result=policy_result,
        meta=safe_meta,
        prev_hash=prev_hash,
        entry_hash=entry_hash,
        created_at=ts,
    )
    db.add(row)
    return row


def verify_audit_chain(db: Session) -> dict[str, Any]:
    """Verify hash-chain integrity across all chained audit_logs rows."""
    rows = list(
        db.execute(select(AuditLog).order_by(AuditLog.id.asc())).scalars()
    )
    expected_prev = GENESIS_HASH
    checked = 0
    latest_hash: str | None = None

    for row in rows:
        if row.entry_hash is None:
            # Legacy pre-migration row without hash
            continue
        checked += 1
        if row.prev_hash != expected_prev:
            return {
                "verified": False,
                "checked_entries": checked,
                "total_entries": len(rows),
                "broken_at_id": row.id,
                "reason": "prev_hash_mismatch",
                "latest_hash": latest_hash,
            }
        recomputed = compute_audit_hash(
            prev_hash=row.prev_hash or GENESIS_HASH,
            transaction_id=row.transaction_id,
            actor_type=row.actor_type,
            event_type=row.event_type,
            previous_state=row.previous_state,
            new_state=row.new_state,
            decision_reason=row.decision_reason,
            policy_result=row.policy_result,
            metadata=row.meta,
            created_at=row.created_at,
        )
        if row.entry_hash != recomputed:
            return {
                "verified": False,
                "checked_entries": checked,
                "total_entries": len(rows),
                "broken_at_id": row.id,
                "reason": "entry_hash_mismatch",
                "latest_hash": latest_hash,
            }
        expected_prev = row.entry_hash
        latest_hash = row.entry_hash

    return {
        "verified": True,
        "checked_entries": checked,
        "total_entries": len(rows),
        "broken_at_id": None,
        "reason": None,
        "latest_hash": latest_hash,
    }


__all__ = ["GENESIS_HASH", "compute_audit_hash", "record_audit", "verify_audit_chain"]
