"""Analytics and settings read models (Phase 7)."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.groq_client import get_groq_client
from app.config import settings
from app.integrations.notifications import get_notification_adapter
from app.ml.config import metadata_path
from app.models.base import as_utc, utcnow
from app.models.payment_link import OPEN_LINK_STATUSES, PaymentLink
from app.models.recovery_action import (
    ALL_ACTION_STATUSES,
    ALL_ACTION_TYPES,
    RecoveryAction,
)
from app.models.transaction import Transaction
from app.services.agent_state_service import get_agent_state
from app.services.metrics import build_obligations, compute_overview, is_at_risk_obligation


def _ml_evaluation_summary() -> dict[str, Any]:
    path = metadata_path()
    if not path.exists():
        return {
            "available": False,
            "message": "Model metadata was not found. Run python -m app.ml.train to create it.",
        }
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {
            "available": False,
            "message": "Model metadata could not be read.",
        }

    models: dict[str, Any] = {}
    test_fields = (
        "accuracy",
        "precision",
        "recall",
        "f1",
        "roc_auc",
        "pr_auc",
        "brier_score",
        "log_loss",
        "threshold",
    )
    cv_fields = ("pr_auc_mean", "pr_auc_std", "roc_auc_mean", "roc_auc_std", "brier_score_mean")
    for key, value in (meta.get("models") or {}).items():
        if not isinstance(value, dict):
            continue
        models[key] = {
            "display_name": value.get("display_name"),
            "cv": {field: (value.get("cv") or {}).get(field) for field in cv_fields},
            "test": {field: (value.get("test") or {}).get(field) for field in test_fields},
        }

    selected_test = meta.get("selected_test_metrics") or {}
    calibration = selected_test.get("calibration") if isinstance(selected_test, dict) else None
    ece = calibration.get("ece") if isinstance(calibration, dict) else None
    selected_test_summary = {
        field: selected_test.get(field) for field in test_fields
    }
    selected_test_summary["ece"] = ece

    selected_cv = meta.get("selected_cv_metrics") or {}
    split = meta.get("split") or {}
    return {
        "available": True,
        "model_version": meta.get("model_version"),
        "model_name": meta.get("model_name"),
        "display_name": meta.get("display_name"),
        "training_date": meta.get("training_date"),
        "dataset_version": meta.get("dataset_version"),
        "dataset_rows": meta.get("dataset_rows"),
        "dataset_positive_rate": meta.get("dataset_positive_rate"),
        "dataset_source": meta.get("dataset_source"),
        "synthetic_data": meta.get("synthetic_data"),
        "target": meta.get("target"),
        "split": {
            "method": split.get("method"),
            "train_rows": split.get("train_rows"),
            "test_rows": split.get("test_rows"),
            "test_fraction": split.get("test_fraction"),
        },
        "risk_thresholds": meta.get("risk_thresholds"),
        "selected_model": meta.get("selected_model"),
        "selected_cv_metrics": {field: selected_cv.get(field) for field in cv_fields},
        "selected_test_metrics": selected_test_summary,
        "models": models,
        "notes": meta.get("notes") or [],
    }


def build_recovery_summary(db: Session) -> dict[str, Any]:
    """Counts by status/type plus recent verified recoveries and link counts."""
    status_rows = db.execute(
        select(RecoveryAction.action_status, func.count(RecoveryAction.id)).group_by(
            RecoveryAction.action_status
        )
    ).all()
    status_counts = {status: 0 for status in ALL_ACTION_STATUSES}
    for status, count in status_rows:
        status_counts[status] = int(count)

    type_rows = db.execute(
        select(RecoveryAction.action_type, func.count(RecoveryAction.id)).group_by(
            RecoveryAction.action_type
        )
    ).all()
    type_counts = {action_type: 0 for action_type in ALL_ACTION_TYPES}
    for action_type, count in type_rows:
        type_counts[action_type] = int(count)

    completed_notifications = int(
        db.execute(
            select(func.count(RecoveryAction.id)).where(
                RecoveryAction.action_status == "completed",
                RecoveryAction.action_type != "stop_recovery",
            )
        ).scalar_one()
    )
    approved_reminders = int(
        db.execute(
            select(func.count(RecoveryAction.id)).where(
                RecoveryAction.action_status == "approved",
                RecoveryAction.action_type.in_(
                    ("payment_reminder", "checkout_abandonment_recovery", "retry_recommendation")
                ),
            )
        ).scalar_one()
    )
    failed_actions = status_counts.get("failed", 0)
    blocked_actions = status_counts.get("blocked", 0)

    transactions = list(
        db.execute(
            select(Transaction).order_by(Transaction.created_at.asc(), Transaction.id.asc())
        ).scalars()
    )
    obligations = build_obligations(transactions)
    recovered = [o for o in obligations if o.recovered_at is not None]
    latest_by_order: dict[str, Transaction] = {}
    for txn in transactions:
        latest_by_order[txn.order_id] = txn
    recent_recovered = sorted(
        recovered, key=lambda o: o.recovered_at or o.latest_created_at, reverse=True
    )[:10]
    recent_verified_recoveries = []
    for obligation in recent_recovered:
        latest = latest_by_order.get(obligation.order_id)
        recent_verified_recoveries.append(
            {
                "order_id": obligation.order_id,
                "amount_paise": obligation.amount_paise,
                "recovered_at": obligation.recovered_at,
                "first_failure_at": obligation.first_failure_at,
                "first_failure_category": obligation.first_failure_category,
                "customer_name": latest.customer.name if latest and latest.customer else None,
                "source": obligation.source,
                "is_synthetic": obligation.is_synthetic,
            }
        )

    link_status_rows = db.execute(
        select(PaymentLink.status, func.count(PaymentLink.id)).group_by(PaymentLink.status)
    ).all()
    link_counts = {status: int(count) for status, count in link_status_rows}
    link_provider_rows = db.execute(
        select(PaymentLink.provider, func.count(PaymentLink.id)).group_by(PaymentLink.provider)
    ).all()
    open_links = int(
        db.execute(
            select(func.count(PaymentLink.id)).where(PaymentLink.status.in_(OPEN_LINK_STATUSES))
        ).scalar_one()
    )

    return {
        "counts_by_status": status_counts,
        "counts_by_type": type_counts,
        "pending_approvals": status_counts.get("pending_approval", 0),
        "approved_actions": status_counts.get("approved", 0),
        "scheduled_reminders": approved_reminders,
        "executed_notifications": completed_notifications,
        "blocked_actions": blocked_actions,
        "failed_actions": failed_actions,
        "cancelled_actions": status_counts.get("cancelled", 0),
        "completed_actions": status_counts.get("completed", 0),
        "active_workflows": status_counts.get("pending_approval", 0)
        + status_counts.get("approved", 0),
        "verified_recovered_orders": len(recovered),
        "verified_recovered_revenue_paise": sum(o.amount_paise for o in recovered),
        "recent_verified_recoveries": recent_verified_recoveries,
        "payment_links": {
            "total": sum(link_counts.values()),
            "open": open_links,
            "by_status": link_counts,
            "by_provider": {provider: int(count) for provider, count in link_provider_rows},
        },
    }


def build_analytics_overview(db: Session) -> dict[str, Any]:
    overview = compute_overview(db)
    category_rows = db.execute(
        select(
            Transaction.failure_category,
            func.count(Transaction.id),
            func.sum(Transaction.amount_paise),
        )
        .where(Transaction.failure_category.is_not(None))
        .group_by(Transaction.failure_category)
        .order_by(func.count(Transaction.id).desc())
    ).all()
    failure_category_breakdown = [
        {
            "category": category,
            "attempts": int(count),
            "amount_paise": int(amount or 0),
        }
        for category, count, amount in category_rows
        if category
    ]

    # Order-level at-risk counts by first failure category for clearer analytics.
    transactions = list(
        db.execute(
            select(Transaction).order_by(Transaction.created_at.asc(), Transaction.id.asc())
        ).scalars()
    )
    obligations = build_obligations(transactions)
    at_risk_by_category: dict[str, dict[str, int]] = defaultdict(
        lambda: {"orders": 0, "amount_paise": 0}
    )
    for obligation in obligations:
        if obligation.first_failure_category and is_at_risk_obligation(obligation):
            bucket = at_risk_by_category[obligation.first_failure_category]
            bucket["orders"] += 1
            bucket["amount_paise"] += obligation.amount_paise
    at_risk_category_breakdown = [
        {"category": category, "orders": values["orders"], "amount_paise": values["amount_paise"]}
        for category, values in sorted(
            at_risk_by_category.items(), key=lambda item: item[1]["amount_paise"], reverse=True
        )
    ]

    return {
        **overview,
        "failure_category_breakdown": failure_category_breakdown,
        "at_risk_by_failure_category": at_risk_category_breakdown,
        "recovery_summary": build_recovery_summary(db),
        "ml_evaluation": _ml_evaluation_summary(),
    }


def build_settings_payload(db: Session) -> dict[str, Any]:
    ai_availability = get_groq_client().availability()
    adapter = get_notification_adapter()
    state = get_agent_state(db)
    return {
        "ai": {
            "provider": "groq",
            "configured": settings.groq_configured,
            "model_configured": bool(settings.groq_model),
            "model_name": settings.groq_model or None,
            "availability": ai_availability["availability"],
            "last_success_at": ai_availability["last_success_at"],
            "last_error_at": ai_availability["last_error_at"],
            "last_error_type": ai_availability["last_error_type"],
            "consecutive_failures": ai_availability["consecutive_failures"],
            "fallback": "deterministic_fallback when Groq is not configured or unavailable",
        },
        "payments": {
            "provider": "razorpay",
            "mode": settings.razorpay_effective_mode,
            "configured": settings.razorpay_configured,
            "webhook_configured": settings.razorpay_webhook_configured,
            "test_mode": settings.razorpay_test_mode,
            "key_mode": settings.razorpay_key_mode,
            "live_keys_blocked": settings.razorpay_live_keys_blocked,
            "payment_links_supported": True,
        },
        "recovery_policy": {
            "observation_window_days": settings.recovery_observation_window_days,
            "require_approval": settings.recovery_require_approval,
            "max_retry_recommendations": settings.recovery_max_retry_recommendations,
            "max_reminders_per_order": settings.recovery_max_reminders_per_order,
            "max_attempts_per_transaction": settings.recovery_max_attempts_per_transaction,
            "max_contacts_per_customer_24h": settings.recovery_max_contacts_per_customer_24h,
            "max_contacts_per_customer_30d": settings.recovery_max_contacts_per_customer_30d,
            "daily_contact_cap": settings.recovery_daily_contact_cap,
            "daily_budget_cap_paise": settings.recovery_daily_budget_cap_paise,
            "batch_contact_cap": settings.recovery_batch_contact_cap,
            "batch_budget_cap_paise": settings.recovery_batch_budget_cap_paise,
            "auto_action_amount_limit_paise": settings.recovery_auto_action_amount_limit_paise,
            "enforce_quiet_hours": settings.recovery_enforce_quiet_hours,
            "quiet_hours_ist": (
                f"{settings.recovery_quiet_hours_start_ist:02d}:00-"
                f"{settings.recovery_quiet_hours_end_ist:02d}:00 IST"
            ),
            "checkout_recovery_delay_minutes": settings.checkout_recovery_delay_minutes,
            "degradation_enabled": settings.degradation_enabled,
            "voice_max_attempts_per_order": settings.voice_max_attempts_per_order,
        },
        "notifications": {
            "provider": adapter.provider_name,
            "simulated": bool(adapter.simulated),
            "channel": "email",
            "detail": "Simulated notifications only. No real email, SMS or charge is sent.",
        },
        "agent": {
            "paused": bool(state.paused),
            "status": "paused" if state.paused else "running",
            "updated_at": as_utc(state.updated_at),
        },
        "security": {
            "authentication_enabled": bool(settings.auth_enabled),
            "roles": ["viewer", "operator", "admin"],
            "operator_can": ["view", "approve recovery actions", "execute recovery actions"],
            "admin_only": [
                "kill switch (agent pause/resume)",
                "budgets and policy settings",
                "degradation manual override",
                "API keys (backend .env only)",
            ],
            "secrets_exposed": False,
            "note": (
                "Credentials stay in backend .env and are never editable through the API. "
                "Set AUTH_ENABLED=true and configure role tokens (token:role:actor) in backend .env "
                "to enforce roles on the backend."
            ),
        },
        "generated_at": utcnow(),
    }


__all__ = [
    "build_analytics_overview",
    "build_recovery_summary",
    "build_settings_payload",
]
