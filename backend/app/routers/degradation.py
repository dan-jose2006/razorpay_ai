"""Live payment degradation detector endpoints.

GET  /api/degradation/status   viewer   current alerts, config and time-series
POST /api/degradation/detect   operator run one detection pass
POST /api/degradation/inject   operator add clearly labelled synthetic traffic
POST /api/degradation/override admin    clear alerts or pause/resume detection
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.security import AuthPrincipal, require_role
from app.services.degradation_service import (
    evaluate_degradation,
    get_degradation_status,
    inject_simulated_degradation,
    override_degradation,
)

router = APIRouter(prefix="/degradation", tags=["degradation"])


class InjectDegradationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: str = "netbanking"
    dropped_rate_pct: float | None = Field(default=None, ge=0, le=100)
    baseline_rate_pct: float | None = Field(default=None, ge=0, le=100)


class OverrideDegradationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["clear", "pause_detection", "resume_detection"]
    method: str | None = None
    reason: str | None = None


@router.get("/status")
def degradation_status(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> dict:
    return get_degradation_status(db)


@router.post("/detect")
def detect_degradation(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("operator")),
) -> dict:
    evaluate_degradation(db)
    return get_degradation_status(db)


@router.post("/inject")
def inject_degradation(
    payload: InjectDegradationRequest | None = None,
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("operator")),
) -> dict:
    req = payload or InjectDegradationRequest()
    try:
        return inject_simulated_degradation(
            db,
            method=req.method,
            dropped_rate_pct=req.dropped_rate_pct,
            baseline_rate_pct=req.baseline_rate_pct,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/override")
def override_degradation_alert(
    payload: OverrideDegradationRequest,
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_role("admin")),
) -> dict:
    try:
        return override_degradation(
            db,
            action=payload.action,
            method=payload.method,
            reason=payload.reason,
            actor_id=principal.actor_id,
            actor_role=principal.role,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
