"""Settings endpoints (Phase 7 + Phase 5 roles).

GET returns configuration status and policy values; secrets are never exposed.
PATCH /policy is Admin-only: it changes allow-listed budgets and policy
settings in the database, applies them at runtime and audit-logs the actor.
Keys and credentials stay in backend .env and cannot be changed here.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.database import get_db
from app.security import AuthPrincipal, require_role
from app.services.analytics_service import build_settings_payload
from app.services.policy_settings_service import (
    PolicySettingError,
    list_policy_overrides,
    update_policy_settings,
)

router = APIRouter(prefix="/settings", tags=["settings"])


class PolicyUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recovery_observation_window_days: int | None = None
    recovery_require_approval: bool | None = None
    recovery_max_retry_recommendations: int | None = None
    recovery_max_reminders_per_order: int | None = None
    recovery_max_attempts_per_transaction: int | None = None
    recovery_max_contacts_per_customer_24h: int | None = None
    recovery_max_contacts_per_customer_30d: int | None = None
    recovery_daily_contact_cap: int | None = None
    recovery_daily_budget_cap_paise: int | None = None
    recovery_batch_contact_cap: int | None = None
    recovery_batch_budget_cap_paise: int | None = None
    recovery_auto_action_amount_limit_paise: int | None = None
    recovery_enforce_quiet_hours: bool | None = None
    checkout_recovery_delay_minutes: int | None = None
    degradation_enabled: bool | None = None
    degradation_window_minutes: int | None = None
    degradation_drop_threshold_pct: float | None = None
    degradation_hysteresis_pct: float | None = None
    voice_max_attempts_per_order: int | None = None


@router.get("")
def get_settings_status(
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_role("operator")),
) -> dict[str, Any]:
    payload = build_settings_payload(db)
    payload["current_actor"] = {"actor_id": principal.actor_id, "role": principal.role}
    payload["policy_overrides"] = list_policy_overrides(db)
    return payload


@router.get("/policy")
def get_policy_overrides(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("operator")),
) -> dict[str, Any]:
    return {"overrides": list_policy_overrides(db)}


@router.patch("/policy")
def patch_policy_settings(
    payload: PolicyUpdateRequest,
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_role("admin")),
) -> dict[str, Any]:
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    try:
        result = update_policy_settings(
            db,
            updates,
            actor_id=principal.actor_id,
            actor_role=principal.role,
        )
    except PolicySettingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return result
