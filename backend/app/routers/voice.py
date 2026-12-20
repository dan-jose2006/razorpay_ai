"""Simulated voice recovery endpoints (Phase 3)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.transaction import Transaction
from app.security import AuthPrincipal, require_role
from app.services.voice_service import (
    VoiceNotFoundError,
    VoiceValidationError,
    generate_voice_script,
    get_voice_summary,
    simulate_voice_call,
)

router = APIRouter(prefix="/voice", tags=["voice"])


class SimulateCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: int
    outcome: Literal["answered", "promise_captured", "opted_out", "voicemail", "no_answer"] = (
        "promise_captured"
    )
    language: Literal["en", "hi", "hinglish"] = "hinglish"
    confirm_high_value: bool = False


@router.get("/summary")
def voice_summary(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> dict:
    return get_voice_summary(db)


@router.get("/script")
def voice_script(
    transaction_id: int = Query(..., ge=1),
    language: str = Query(default="hinglish"),
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> dict:
    txn = db.get(Transaction, transaction_id)
    if txn is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return generate_voice_script(txn, language)


@router.post("/calls/simulate")
def simulate_call(
    payload: SimulateCallRequest,
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_role("operator")),
) -> dict:
    try:
        return simulate_voice_call(
            db,
            payload.transaction_id,
            outcome=payload.outcome,
            language=payload.language,
            confirm_high_value=payload.confirm_high_value,
            actor_id=principal.actor_id,
            actor_role=principal.role,
        )
    except VoiceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except VoiceValidationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
