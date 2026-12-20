"""Audit log read endpoint (Phase 5)."""

from __future__ import annotations

import csv
import io
import math

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.audit_log import AuditLog
from app.schemas.recovery import AuditListResponse, AuditLogOut
from app.security import AuthPrincipal, require_role
from app.services.audit_service import verify_audit_chain
from app.services.recovery_service import list_audit_logs

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=AuditListResponse)
def list_audit(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    transaction_id: int | None = Query(default=None),
    event_type: str | None = Query(default=None, max_length=60),
    actor_type: str | None = Query(default=None, max_length=40),
    policy_result: str | None = Query(default=None, max_length=30),
) -> AuditListResponse:
    items, total = list_audit_logs(
        db,
        page=page,
        page_size=page_size,
        transaction_id=transaction_id,
        event_type=event_type,
        actor_type=actor_type,
        policy_result=policy_result,
    )
    return AuditListResponse(
        items=[AuditLogOut.model_validate(row) for row in items],
        total=total,
        page=page,
        page_size=page_size,
        pages=math.ceil(total / page_size) if total else 0,
    )


@router.get("/facets")
def audit_facets(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> dict:
    """Distinct event types, actor types and policy results for filters."""
    event_types = sorted(
        value
        for value in db.execute(select(AuditLog.event_type).distinct()).scalars().all()
        if value
    )
    actor_types = sorted(
        value
        for value in db.execute(select(AuditLog.actor_type).distinct()).scalars().all()
        if value
    )
    policy_results = sorted(
        value
        for value in db.execute(
            select(AuditLog.policy_result).where(AuditLog.policy_result.is_not(None)).distinct()
        )
        .scalars()
        .all()
        if value
    )
    return {
        "event_types": event_types,
        "actor_types": actor_types,
        "policy_results": policy_results,
    }


@router.get("/verify")
def verify_audit(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> dict:
    """Verify SHA-256 hash chain integrity of the append-only audit log."""
    return verify_audit_chain(db)


@router.get("/export")
def export_audit_csv(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> StreamingResponse:
    """Export redacted audit log rows as CSV."""
    rows = list(db.execute(select(AuditLog).order_by(AuditLog.id.asc())).scalars())
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "id",
            "created_at",
            "transaction_id",
            "actor_type",
            "event_type",
            "previous_state",
            "new_state",
            "policy_result",
            "decision_reason",
            "prev_hash",
            "entry_hash",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row.id,
                row.created_at.isoformat() if row.created_at else "",
                row.transaction_id or "",
                row.actor_type,
                row.event_type,
                row.previous_state or "",
                row.new_state or "",
                row.policy_result or "",
                row.decision_reason or "",
                row.prev_hash or "",
                row.entry_hash or "",
            ]
        )
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=recoverai_audit_export.csv"},
    )
