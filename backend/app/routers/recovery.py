"""Recovery workflow endpoints (Phase 5).

Route id meaning
----------------
- ``POST /recovery/{transaction_id}/recommend``: ``{id}`` is a transaction ID.
- ``GET /recovery/{action_id}`` and approve/execute/cancel: ``{id}`` is a
  recovery action ID.
"""

from __future__ import annotations

import math

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.recovery_action import ALL_ACTION_STATUSES, ALL_ACTION_TYPES
from app.models.transaction import Transaction
from app.security import AuthPrincipal, require_role
from app.services.analytics_service import build_recovery_summary
from app.services.compliance import render_compliant_message
from app.schemas.recovery import (
    ApproveRequest,
    CancelRequest,
    ExecuteRequest,
    RecommendRequest,
    RecoveryActionOut,
    RecoveryListResponse,
)
from app.services.recovery_service import (
    RecoveryConflictError,
    RecoveryExecutionError,
    RecoveryNotEligibleError,
    RecoveryNotFoundError,
    RecoveryPolicyBlockedError,
    RecoveryValidationError,
    approve_recovery,
    cancel_recovery,
    execute_recovery,
    get_recovery_action,
    list_recovery_actions,
    recommend_recovery,
)

router = APIRouter(prefix="/recovery", tags=["recovery"])


@router.get("", response_model=RecoveryListResponse)
def list_recovery(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    transaction_id: int | None = Query(default=None),
    action_type: str | None = Query(default=None),
    action_status: str | None = Query(default=None),
) -> RecoveryListResponse:
    if action_type is not None and action_type not in ALL_ACTION_TYPES:
        raise HTTPException(status_code=422, detail="Invalid action_type")
    if action_status is not None and action_status not in ALL_ACTION_STATUSES:
        raise HTTPException(status_code=422, detail="Invalid action_status")
    items, total = list_recovery_actions(
        db,
        page=page,
        page_size=page_size,
        transaction_id=transaction_id,
        action_type=action_type,
        action_status=action_status,
    )
    return RecoveryListResponse(
        items=[RecoveryActionOut.model_validate(a) for a in items],
        total=total,
        page=page,
        page_size=page_size,
        pages=math.ceil(total / page_size) if total else 0,
    )


@router.get("/summary")
def recovery_summary(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> dict:
    """Counts by status/type, recent verified recoveries and payment link counts."""
    return build_recovery_summary(db)


class MessagePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: int
    action_type: str
    language: str = "en"


@router.post("/preview-message")
def preview_recovery_message(
    payload: MessagePreviewRequest,
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> dict:
    txn = db.get(Transaction, payload.transaction_id)
    if txn is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    subject, body = render_compliant_message(
        action_type=payload.action_type,
        language=payload.language,
        customer_name=txn.customer.name if txn.customer else "Customer",
        order_id=txn.order_id,
        amount_display=f"INR {txn.amount_paise / 100:,.0f}",
        payment_link=f"https://rzp.io/i/{txn.order_id}",
    )
    return {"language": payload.language, "subject": subject, "body": body}


@router.get("/{action_id}", response_model=RecoveryActionOut)
def get_recovery(
    action_id: int,
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> RecoveryActionOut:
    try:
        action = get_recovery_action(db, action_id)
    except RecoveryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Recovery action not found") from exc
    return RecoveryActionOut.model_validate(action)


@router.post(
    "/{transaction_id}/recommend",
    response_model=RecoveryActionOut,
    status_code=status.HTTP_201_CREATED,
)
def recommend_recovery_action(
    transaction_id: int,
    payload: RecommendRequest | None = None,
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("operator")),
) -> RecoveryActionOut:
    """Create a recovery recommendation for a failed transaction.

    ``{transaction_id}`` is the transaction ID. The action passes the
    deterministic policy engine. A blocked recommendation is stored with
    status ``blocked`` and an audit log is written. The action does not run
    here.
    """
    try:
        action = recommend_recovery(
            db,
            transaction_id,
            action_type=payload.action_type if payload else None,
        )
    except RecoveryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Transaction not found") from exc
    except RecoveryNotEligibleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RecoveryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RecoveryConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return RecoveryActionOut.model_validate(action)


@router.post("/{action_id}/approve", response_model=RecoveryActionOut)
def approve_recovery_action(
    action_id: int,
    payload: ApproveRequest | None = None,
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_role("operator")),
) -> RecoveryActionOut:
    payload = payload or ApproveRequest()
    try:
        action = approve_recovery(
            db,
            action_id,
            approver=principal.actor_id if settings.auth_enabled else payload.approver,
            note=payload.note,
            actor_id=principal.actor_id,
            actor_role=principal.role,
        )
    except RecoveryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Recovery action not found") from exc
    except RecoveryPolicyBlockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RecoveryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RecoveryConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return RecoveryActionOut.model_validate(action)


@router.post("/{action_id}/execute", response_model=RecoveryActionOut)
def execute_recovery_action(
    action_id: int,
    payload: ExecuteRequest | None = None,
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_role("operator")),
) -> RecoveryActionOut:
    payload = payload or ExecuteRequest()
    try:
        action = execute_recovery(
            db,
            action_id,
            actor=principal.actor_id if settings.auth_enabled else payload.actor,
            actor_role=principal.role,
        )
    except RecoveryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Recovery action not found") from exc
    except RecoveryPolicyBlockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RecoveryConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RecoveryExecutionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return RecoveryActionOut.model_validate(action)


@router.post("/{action_id}/cancel", response_model=RecoveryActionOut)
def cancel_recovery_action(
    action_id: int,
    payload: CancelRequest | None = None,
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_role("operator")),
) -> RecoveryActionOut:
    payload = payload or CancelRequest()
    try:
        action = cancel_recovery(
            db,
            action_id,
            reason=payload.reason,
            actor=principal.actor_id if settings.auth_enabled else payload.actor,
            actor_role=principal.role,
        )
    except RecoveryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Recovery action not found") from exc
    except RecoveryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RecoveryConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return RecoveryActionOut.model_validate(action)
