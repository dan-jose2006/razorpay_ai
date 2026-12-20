"""Financial metrics and dashboard aggregations.

Money is handled as integer paise.

Definitions
-----------
Payment attempt
    One row in ``transactions``. A payment ID identifies one attempt.
Payment obligation (order)
    All attempts that share an ``order_id``. Each order has one latest attempt
    and a stable amount. Order-level metrics never double count attempts.

Revenue at risk
    Sum of amounts of unique unpaid obligations whose latest attempt is failed,
    pending, or created, and which have no successful attempt. Cancelled and
    refunded orders are excluded.

Verified recovered revenue
    Sum of amounts of obligations that had a failed attempt and later had a
    successful attempt (verified success after a failure). Ordinary successful
    payments are not counted.

Recovery rate
    Recovered obligations within the observation window divided by eligible
    failed obligations whose observation window has completed (recovered within
    the window, or failed and older than the window). Unresolved obligations
    inside the window are excluded from the denominator.

Active workflows
    Number of recovery workflows currently waiting for approval or approved
    and not yet executed, cancelled or stopped (Phase 5).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.base import as_utc, utcnow
from app.models.batch_run import BatchRun
from app.models.recovery_action import ACTIVE_STATUSES, RecoveryAction
from app.models.transaction import FailureCategory, PaymentStatus, Transaction
from app.services.agent_state_service import is_agent_paused
from app.services.audit_service import verify_audit_chain

TREND_DAYS = 30

_STATUS_PENDING = {PaymentStatus.CREATED.value, PaymentStatus.PENDING.value}
_STATUS_TERMINAL_NOT_AT_RISK = {PaymentStatus.CANCELLED.value, PaymentStatus.REFUNDED.value}


@dataclass
class Obligation:
    order_id: str
    amount_paise: int
    latest_status: str
    latest_payment_method: str | None
    latest_created_at: datetime
    has_succeeded: bool
    first_failure_at: datetime | None
    first_failure_category: str | None
    first_failure_method: str | None
    recovered_at: datetime | None
    source: str
    is_synthetic: bool


def build_obligations(transactions: list[Transaction]) -> list[Obligation]:
    grouped: dict[str, list[Transaction]] = defaultdict(list)
    for txn in transactions:
        grouped[txn.order_id].append(txn)

    obligations: list[Obligation] = []
    for order_id, attempts in grouped.items():
        attempts.sort(key=lambda t: (as_utc(t.created_at) or utcnow(), t.id))
        latest = attempts[-1]
        succeeded = [t for t in attempts if t.payment_status == PaymentStatus.SUCCEEDED.value]
        first_failure = next((t for t in attempts if t.payment_status == PaymentStatus.FAILED.value), None)

        recovered_at: datetime | None = None
        if first_failure is not None and succeeded:
            failure_time = as_utc(first_failure.created_at)
            later_successes = [
                t
                for t in succeeded
                if failure_time is not None and (as_utc(t.created_at) or failure_time) >= failure_time
            ]
            if later_successes:
                recovered_at = as_utc(later_successes[0].created_at)

        obligations.append(
            Obligation(
                order_id=order_id,
                amount_paise=latest.amount_paise,
                latest_status=latest.payment_status,
                latest_payment_method=latest.payment_method,
                latest_created_at=as_utc(latest.created_at) or utcnow(),
                has_succeeded=bool(succeeded),
                first_failure_at=as_utc(first_failure.created_at) if first_failure else None,
                first_failure_category=(
                    (first_failure.failure_category or FailureCategory.UNKNOWN_FAILURE.value)
                    if first_failure
                    else None
                ),
                first_failure_method=first_failure.payment_method if first_failure else None,
                recovered_at=recovered_at,
                source=latest.source,
                is_synthetic=latest.is_synthetic,
            )
        )
    return obligations


def is_at_risk_obligation(obligation: Obligation) -> bool:
    """True when an order is an unpaid eligible obligation (no success, not cancelled/refunded)."""
    return (
        not obligation.has_succeeded
        and obligation.latest_status not in _STATUS_TERMINAL_NOT_AT_RISK
        and obligation.latest_status
        in {
            PaymentStatus.FAILED.value,
            PaymentStatus.PENDING.value,
            PaymentStatus.CREATED.value,
        }
    )


def _day_range(now: datetime, days: int = TREND_DAYS) -> list[date]:
    end = now.date()
    start = end - timedelta(days=days - 1)
    return [start + timedelta(days=i) for i in range(days)]


def compute_overview(
    db: Session,
    now: datetime | None = None,
    window_days: int | None = None,
) -> dict:
    now = as_utc(now) or utcnow()
    window_days = window_days or settings.recovery_observation_window_days
    window = timedelta(days=window_days)

    transactions = list(
        db.execute(
            select(Transaction).order_by(Transaction.created_at.asc(), Transaction.id.asc())
        ).scalars()
    )
    obligations = build_obligations(transactions)

    # ---- Attempt-level counts ----
    total_transactions = len(transactions)
    successful_payments = sum(
        1 for t in transactions if t.payment_status == PaymentStatus.SUCCEEDED.value
    )
    failed_payments = sum(1 for t in transactions if t.payment_status == PaymentStatus.FAILED.value)
    pending_payments = sum(1 for t in transactions if t.payment_status in _STATUS_PENDING)

    # ---- Order-level financial metrics ----
    at_risk_orders = [o for o in obligations if is_at_risk_obligation(o)]
    revenue_at_risk_paise = sum(o.amount_paise for o in at_risk_orders)

    recovered_obligations = [o for o in obligations if o.recovered_at is not None]
    verified_recovered_revenue_paise = sum(o.amount_paise for o in recovered_obligations)

    recovered_in_window = 0
    expired_failures = 0
    unresolved = 0
    for o in obligations:
        if o.first_failure_at is None:
            continue
        if o.recovered_at is not None and (o.recovered_at - o.first_failure_at) <= window:
            recovered_in_window += 1
        elif (now - o.first_failure_at) > window:
            expired_failures += 1
        else:
            unresolved += 1

    completed_denominator = recovered_in_window + expired_failures
    recovery_rate = (
        round((recovered_in_window / completed_denominator) * 100, 2)
        if completed_denominator
        else 0.0
    )

    # ---- Daily trend (last TREND_DAYS days) ----
    days = _day_range(now, TREND_DAYS)
    daily: dict[date, dict] = {
        d: {
            "date": d,
            "at_risk_paise": 0,
            "recovered_paise": 0,
            "recovered_count": 0,
            "successful": 0,
            "failed": 0,
        }
        for d in days
    }

    for txn in transactions:
        created_day = (as_utc(txn.created_at) or now).date()
        if created_day in daily:
            if txn.payment_status == PaymentStatus.SUCCEEDED.value:
                daily[created_day]["successful"] += 1
            elif txn.payment_status == PaymentStatus.FAILED.value:
                daily[created_day]["failed"] += 1

    for o in obligations:
        if o.first_failure_at is not None:
            fail_day = o.first_failure_at.date()
            if fail_day in daily:
                daily[fail_day]["at_risk_paise"] += o.amount_paise
        if o.recovered_at is not None:
            rec_day = o.recovered_at.date()
            if rec_day in daily:
                daily[rec_day]["recovered_paise"] += o.amount_paise
                daily[rec_day]["recovered_count"] += 1

    # ---- Payment method distribution (order-level) ----
    method_totals: dict[str, dict] = defaultdict(lambda: {"count": 0, "amount_paise": 0})
    for o in obligations:
        method = o.latest_payment_method or o.first_failure_method or "unknown"
        method_totals[method]["count"] += 1
        method_totals[method]["amount_paise"] += o.amount_paise
    method_distribution = [
        {"method": method, "count": values["count"], "amount_paise": values["amount_paise"]}
        for method, values in sorted(
            method_totals.items(), key=lambda kv: kv[1]["amount_paise"], reverse=True
        )
    ]

    # ---- Recovery performance by failure category ----
    category_totals: dict[str, dict] = defaultdict(lambda: {"failed": 0, "recovered": 0})
    for o in obligations:
        if o.first_failure_at is None:
            continue
        category = o.first_failure_category or FailureCategory.UNKNOWN_FAILURE.value
        category_totals[category]["failed"] += 1
        if o.recovered_at is not None and (o.recovered_at - o.first_failure_at) <= window:
            category_totals[category]["recovered"] += 1
    recovery_by_category = [
        {
            "category": category,
            "failed_orders": values["failed"],
            "recovered_orders": values["recovered"],
            "recovery_rate_percent": round((values["recovered"] / values["failed"]) * 100, 2)
            if values["failed"]
            else 0.0,
        }
        for category, values in sorted(
            category_totals.items(), key=lambda kv: kv[1]["failed"], reverse=True
        )
    ]

    # ---- Recovery time distribution ----
    bucket_order = ["Same day", "1-3 days", "4-7 days", "More than 7 days"]
    bucket_counts = {name: 0 for name in bucket_order}
    for o in recovered_obligations:
        assert o.first_failure_at is not None and o.recovered_at is not None
        delta = o.recovered_at - o.first_failure_at
        if delta <= timedelta(days=1):
            bucket_counts["Same day"] += 1
        elif delta <= timedelta(days=3):
            bucket_counts["1-3 days"] += 1
        elif delta <= timedelta(days=7):
            bucket_counts["4-7 days"] += 1
        else:
            bucket_counts["More than 7 days"] += 1
    recovery_time_distribution = [{"bucket": name, "count": bucket_counts[name]} for name in bucket_order]

    # ---- Source mix (transparency: synthetic vs real provider data) ----
    source_totals: dict[tuple[str, bool], dict] = defaultdict(
        lambda: {"transactions": 0, "amount_paise": 0}
    )
    for txn in transactions:
        key = (txn.source, bool(txn.is_synthetic))
        source_totals[key]["transactions"] += 1
        source_totals[key]["amount_paise"] += txn.amount_paise
    source_mix = [
        {
            "source": source,
            "is_synthetic": is_synthetic,
            "transactions": values["transactions"],
            "amount_paise": values["amount_paise"],
        }
        for (source, is_synthetic), values in sorted(
            source_totals.items(), key=lambda kv: kv[1]["transactions"], reverse=True
        )
    ]

    active_workflows = int(
        db.execute(
            select(func.count(RecoveryAction.id)).where(
                RecoveryAction.action_status.in_(ACTIVE_STATUSES)
            )
        ).scalar_one()
    )

    # ---- Latest batch run (holdout vs treated) ----
    latest_batch_row = db.execute(
        select(BatchRun).order_by(BatchRun.id.desc()).limit(1)
    ).scalar_one_or_none()
    latest_batch = None
    if latest_batch_row is not None:
        rep = latest_batch_row.report_json or {}
        latest_batch = {
            "id": latest_batch_row.id,
            "batch_size": latest_batch_row.batch_size,
            "profile": latest_batch_row.profile,
            "gross_recovered_paise": latest_batch_row.gross_recovered_paise,
            "holdout_recovered_paise": latest_batch_row.holdout_recovered_paise,
            "holdout_rate_percent": (rep.get("holdout") or {}).get("recovery_rate_percent", 0.0),
            "treated_recovered_paise": latest_batch_row.treated_recovered_paise,
            "treated_rate_percent": (rep.get("treated") or {}).get("recovery_rate_percent", 0.0),
            "incremental_recovered_paise": latest_batch_row.incremental_recovered_paise,
            "incremental_lift_percent": latest_batch_row.incremental_lift_percent,
            "created_at": as_utc(latest_batch_row.created_at).isoformat() if latest_batch_row.created_at else None,
        }

    # ---- Revenue at risk by scenario ----
    at_risk_order_ids = {o.order_id for o in at_risk_orders}
    scenario_risk: dict[str, dict[str, int]] = defaultdict(lambda: {"orders": 0, "amount_paise": 0})
    seen_risk_orders: set[str] = set()
    for txn in transactions:
        if txn.order_id in at_risk_order_ids and txn.order_id not in seen_risk_orders:
            seen_risk_orders.add(txn.order_id)
            scen = txn.scenario or (txn.failure_category or "general_payment_failure")
            scenario_risk[scen]["orders"] += 1
            scenario_risk[scen]["amount_paise"] += txn.amount_paise
    revenue_at_risk_by_scenario = [
        {"scenario": k, "orders": v["orders"], "amount_paise": v["amount_paise"]}
        for k, v in sorted(scenario_risk.items(), key=lambda kv: kv[1]["amount_paise"], reverse=True)
    ]

    # ---- Safety status ----
    since_24h = now - timedelta(hours=24)
    contacts_today, budget_today = db.execute(
        select(func.count(RecoveryAction.id), func.coalesce(func.sum(Transaction.amount_paise), 0))
        .join(Transaction, RecoveryAction.transaction_id == Transaction.id)
        .where(
            RecoveryAction.action_status == "completed",
            RecoveryAction.executed_at.is_not(None),
            RecoveryAction.executed_at >= since_24h,
        )
    ).one()
    chain = verify_audit_chain(db)
    safety_status = {
        "agent_paused": is_agent_paused(db),
        "contacts_used_today": int(contacts_today or 0),
        "daily_contact_cap": settings.recovery_daily_contact_cap,
        "budget_used_today_paise": int(budget_today or 0),
        "daily_budget_cap_paise": settings.recovery_daily_budget_cap_paise,
        "audit_chain_verified": bool(chain.get("verified")),
        "audit_checked_entries": int(chain.get("checked_entries", 0)),
    }

    return {
        "metrics": {
            "total_transactions": total_transactions,
            "total_orders": len(obligations),
            "successful_payments": successful_payments,
            "failed_payments": failed_payments,
            "pending_payments": pending_payments,
            "revenue_at_risk_paise": revenue_at_risk_paise,
            "at_risk_orders": len(at_risk_orders),
            "verified_recovered_revenue_paise": verified_recovered_revenue_paise,
            "recovered_orders": len(recovered_obligations),
            "recovery_rate_percent": recovery_rate,
            "active_workflows": active_workflows,
            "observation_window_days": window_days,
            "recovered_in_window_orders": recovered_in_window,
            "completed_failed_orders": completed_denominator,
            "unresolved_failed_orders": unresolved,
        },
        "daily_trend": [daily[d] for d in days],
        "payment_method_distribution": method_distribution,
        "recovery_by_category": recovery_by_category,
        "recovery_time_distribution": recovery_time_distribution,
        "source_mix": source_mix,
        "latest_batch": latest_batch,
        "revenue_at_risk_by_scenario": revenue_at_risk_by_scenario,
        "safety_status": safety_status,
        "generated_at": now,
    }
