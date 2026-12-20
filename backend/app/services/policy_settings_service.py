"""Admin runtime policy/budget overrides persisted in policy_settings (Phase 5).

Only allow-listed, non-secret policy and budget fields can be changed through
the API. Keys and other secrets stay in backend .env and are never editable
through an endpoint. Every change is audit-logged with the acting principal.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.base import as_utc, utcnow
from app.models.phase_features import PolicySetting
from app.services.audit_service import record_audit

# field -> (type, min, max)
ALLOWED_POLICY_FIELDS: dict[str, tuple[type, float, float]] = {
    "recovery_observation_window_days": (int, 1, 60),
    "recovery_require_approval": (bool, 0, 1),
    "recovery_max_retry_recommendations": (int, 0, 10),
    "recovery_max_reminders_per_order": (int, 0, 10),
    "recovery_max_attempts_per_transaction": (int, 1, 10),
    "recovery_max_contacts_per_customer_24h": (int, 0, 20),
    "recovery_max_contacts_per_customer_30d": (int, 0, 100),
    "recovery_daily_contact_cap": (int, 0, 100000),
    "recovery_daily_budget_cap_paise": (int, 0, 10_000_000_000),
    "recovery_batch_contact_cap": (int, 0, 100000),
    "recovery_batch_budget_cap_paise": (int, 0, 10_000_000_000),
    "recovery_auto_action_amount_limit_paise": (int, 0, 10_000_000_000),
    "recovery_enforce_quiet_hours": (bool, 0, 1),
    "checkout_recovery_delay_minutes": (int, 0, 1440),
    "degradation_enabled": (bool, 0, 1),
    "degradation_window_minutes": (int, 5, 1440),
    "degradation_drop_threshold_pct": (float, 1.0, 100.0),
    "degradation_hysteresis_pct": (float, 0.0, 100.0),
    "voice_max_attempts_per_order": (int, 0, 10),
}


class PolicySettingError(ValueError):
    """Invalid policy override field or value."""


def _coerce(field: str, value: Any) -> Any:
    expected, low, high = ALLOWED_POLICY_FIELDS[field]
    if expected is bool:
        if isinstance(value, bool):
            coerced: Any = value
        elif isinstance(value, int) and value in (0, 1):
            coerced = bool(value)
        else:
            raise PolicySettingError(f"{field} must be a boolean.")
        return coerced
    if isinstance(value, bool):
        raise PolicySettingError(f"{field} must be a number, not a boolean.")
    try:
        coerced = expected(value)
    except (TypeError, ValueError) as exc:
        raise PolicySettingError(f"{field} must be of type {expected.__name__}.") from exc
    if not (low <= float(coerced) <= high):
        raise PolicySettingError(f"{field} must be between {low} and {high}.")
    return coerced


def apply_persisted_policy_settings(db: Session) -> dict[str, Any]:
    """Load persisted overrides and apply them to runtime settings."""
    applied: dict[str, Any] = {}
    rows = list(
        db.execute(
            select(PolicySetting).where(PolicySetting.key.in_(tuple(ALLOWED_POLICY_FIELDS)))
        ).scalars()
    )
    for row in rows:
        raw = (row.value or {}).get("value")
        try:
            value = _coerce(row.key, raw)
        except PolicySettingError:
            continue
        setattr(settings, row.key, value)
        applied[row.key] = value
    return applied


def list_policy_overrides(db: Session) -> list[dict[str, Any]]:
    rows = list(
        db.execute(
            select(PolicySetting)
            .where(PolicySetting.key.in_(tuple(ALLOWED_POLICY_FIELDS)))
            .order_by(PolicySetting.key.asc())
        ).scalars()
    )
    return [
        {
            "key": row.key,
            "value": (row.value or {}).get("value"),
            "updated_by": row.updated_by,
            "updated_at": as_utc(row.updated_at).isoformat() if row.updated_at else None,
        }
        for row in rows
    ]


def update_policy_settings(
    db: Session,
    updates: dict[str, Any],
    *,
    actor_id: str,
    actor_role: str = "admin",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate, persist, apply and audit admin policy/budget changes."""
    if not updates:
        raise PolicySettingError("At least one policy field is required.")
    unknown = [key for key in updates if key not in ALLOWED_POLICY_FIELDS]
    if unknown:
        raise PolicySettingError(
            "These fields cannot be changed through the API: " + ", ".join(sorted(unknown))
            + ". Secret keys and credentials stay in backend .env only."
        )
    timestamp = as_utc(now) or utcnow()
    validated: dict[str, Any] = {}
    changes: dict[str, dict[str, Any]] = {}
    for key, value in updates.items():
        coerced = _coerce(key, value)
        previous = getattr(settings, key)
        validated[key] = coerced
        changes[key] = {"from": previous, "to": coerced}

    for key, value in validated.items():
        setattr(settings, key, value)
        row = db.execute(
            select(PolicySetting).where(PolicySetting.key == key)
        ).scalar_one_or_none()
        if row is None:
            row = PolicySetting(
                key=key,
                value={"value": value},
                updated_by=actor_id,
                updated_at=timestamp,
                created_at=timestamp,
            )
            db.add(row)
        else:
            row.value = {"value": value}
            row.updated_by = actor_id
            row.updated_at = timestamp

    record_audit(
        db,
        transaction_id=None,
        actor_type="human_operator",
        event_type="policy_settings_updated",
        previous_state="policy_before",
        new_state="policy_updated",
        decision_reason=f"Policy settings changed by {actor_id}: {', '.join(sorted(validated))}",
        policy_result="updated",
        metadata={
            "actor_id": actor_id,
            "actor_role": actor_role,
            "changes": changes,
        },
        created_at=timestamp,
    )
    db.commit()
    return {
        "updated": validated,
        "actor_id": actor_id,
        "actor_role": actor_role,
        "changes": changes,
    }


__all__ = [
    "ALLOWED_POLICY_FIELDS",
    "PolicySettingError",
    "apply_persisted_policy_settings",
    "list_policy_overrides",
    "update_policy_settings",
]
