"""Recovery agent endpoints: analysis, status and pause/resume (Phases 5 & 7)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.schemas.recovery import AgentAnalysisResponse, PolicyDecisionOut
from app.security import AuthPrincipal, require_role
from app.services.agent_state_service import build_agent_status, set_agent_paused
from app.services.recovery_service import (
    RecoveryConflictError,
    RecoveryNotEligibleError,
    RecoveryNotFoundError,
    analyze_transaction,
)

router = APIRouter(prefix="/agent", tags=["agent"])


class AgentControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="human_operator", min_length=1, max_length=80)


@router.post("/analyze/{transaction_id}", response_model=AgentAnalysisResponse)
def analyze_failed_transaction(
    transaction_id: int,
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("operator")),
) -> AgentAnalysisResponse:
    """Run diagnosis, ML context, strategy selection and a policy preview.

    The analysis records an audit event. It does not create or execute a
    recovery action. Use POST /api/recovery/{transaction_id}/recommend for
    that. The transaction can only be a failed payment attempt.
    """
    try:
        result = analyze_transaction(db, transaction_id)
    except RecoveryNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Transaction not found") from exc
    except RecoveryNotEligibleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RecoveryConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return AgentAnalysisResponse(
        **{**result, "policy": PolicyDecisionOut(**result["policy"])}
    )


@router.get("/status")
def agent_status(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> dict:
    """Return agent pause state, workflow counts and recent decisions."""
    return build_agent_status(db)


@router.post("/pause")
def pause_agent(
    payload: AgentControlRequest | None = None,
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_role("admin")),
) -> dict:
    payload = payload or AgentControlRequest()
    set_agent_paused(
        db,
        True,
        actor=principal.actor_id if settings.auth_enabled else payload.actor,
        actor_role=principal.role,
    )
    return build_agent_status(db)


@router.post("/resume")
def resume_agent(
    payload: AgentControlRequest | None = None,
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_role("admin")),
) -> dict:
    payload = payload or AgentControlRequest()
    set_agent_paused(
        db,
        False,
        actor=principal.actor_id if settings.auth_enabled else payload.actor,
        actor_role=principal.role,
    )
    return build_agent_status(db)
