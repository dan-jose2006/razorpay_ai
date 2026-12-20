"""Deterministic recovery policy engine (Phase 5 + Hardened Bounds).

Every recovery action, both at recommendation/approval time and again at
execution time, is checked here. The rules are deterministic and use only
stored data. Neither the ML model nor the AI model can bypass this gate.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.base import as_utc, utcnow
from app.models.recovery_action import ACTIVE_STATUSES, ALL_ACTION_TYPES, RecoveryAction
from app.models.transaction import PaymentStatus, Transaction
from app.services.compliance import is_within_allowed_hours_ist

POLICY_ALLOWED = "allowed"
POLICY_APPROVAL_REQUIRED = "approval_required"
POLICY_BLOCKED = "blocked"

_CUSTOMER_FACING_TYPES = {
    "payment_reminder",
    "checkout_abandonment_recovery",
    "retry_recommendation",
    "customer_support_escalation",
}
_COUNTED_ACTION_STATUSES = (
    "pending_approval",
    "approved",
    "completed",
)

HARD_DECLINE_KEYWORDS = (
    "stolen",
    "lost_card",
    "lost card",
    "fraud",
    "account_closed",
    "closed_account",
    "invalid_mandate",
    "mandate_revoked",
    "chargeback",
    "dispute",
    "do_not_honor_permanently",
    "restricted_card",
)


@dataclass
class PolicyDecision:
    policy_result: str
    rule_codes: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    requires_approval: bool = False

    @property
    def allowed(self) -> bool:
        return self.policy_result != POLICY_BLOCKED

    @property
    def blocked(self) -> bool:
        return self.policy_result == POLICY_BLOCKED

    def as_dict(self) -> dict:
        return {
            "policy_result": self.policy_result,
            "allowed": self.allowed,
            "requires_approval": self.requires_approval,
            "rule_codes": list(self.rule_codes),
            "reasons": list(self.reasons),
        }


def is_hard_decline(txn: Transaction) -> bool:
    """Return True when failure code or description indicates a permanent hard decline."""
    haystack = f"{txn.failure_code or ''} {txn.failure_description or ''}".lower()
    return any(kw in haystack for kw in HARD_DECLINE_KEYWORDS)


def _order_attempts(db: Session, order_id: str) -> list[Transaction]:
    return list(
        db.execute(
            select(Transaction)
            .where(Transaction.order_id == order_id)
            .order_by(Transaction.created_at.asc(), Transaction.id.asc())
        ).scalars()
    )


def _count_order_actions(
    db: Session,
    order_id: str,
    action_types: tuple[str, ...],
    *,
    exclude_action_id: int | None = None,
) -> int:
    stmt = (
        select(func.count(RecoveryAction.id))
        .join(Transaction, RecoveryAction.transaction_id == Transaction.id)
        .where(
            Transaction.order_id == order_id,
            RecoveryAction.action_type.in_(action_types),
            RecoveryAction.action_status.in_(_COUNTED_ACTION_STATUSES),
        )
    )
    if exclude_action_id is not None:
        stmt = stmt.where(RecoveryAction.id != exclude_action_id)
    return int(db.execute(stmt).scalar_one())


def _count_transaction_actions(
    db: Session,
    transaction_id: int,
    *,
    exclude_action_id: int | None = None,
) -> int:
    stmt = select(func.count(RecoveryAction.id)).where(
        RecoveryAction.transaction_id == transaction_id,
        RecoveryAction.action_status.in_(_COUNTED_ACTION_STATUSES),
        RecoveryAction.action_type != "stop_recovery",
    )
    if exclude_action_id is not None:
        stmt = stmt.where(RecoveryAction.id != exclude_action_id)
    return int(db.execute(stmt).scalar_one())


def _count_customer_contacts_since(
    db: Session,
    customer_id: int,
    since: datetime,
    *,
    exclude_action_id: int | None = None,
) -> int:
    stmt = (
        select(func.count(RecoveryAction.id))
        .join(Transaction, RecoveryAction.transaction_id == Transaction.id)
        .where(
            Transaction.customer_id == customer_id,
            RecoveryAction.action_type.in_(tuple(_CUSTOMER_FACING_TYPES)),
            RecoveryAction.action_status == "completed",
            RecoveryAction.executed_at.is_not(None),
            RecoveryAction.executed_at >= since,
        )
    )
    if exclude_action_id is not None:
        stmt = stmt.where(RecoveryAction.id != exclude_action_id)
    return int(db.execute(stmt).scalar_one())


def _daily_budget_usage(
    db: Session,
    since: datetime,
    *,
    exclude_action_id: int | None = None,
) -> tuple[int, int]:
    stmt = (
        select(func.count(RecoveryAction.id), func.coalesce(func.sum(Transaction.amount_paise), 0))
        .join(Transaction, RecoveryAction.transaction_id == Transaction.id)
        .where(
            RecoveryAction.action_type.in_(tuple(_CUSTOMER_FACING_TYPES)),
            RecoveryAction.action_status == "completed",
            RecoveryAction.executed_at.is_not(None),
            RecoveryAction.executed_at >= since,
        )
    )
    if exclude_action_id is not None:
        stmt = stmt.where(RecoveryAction.id != exclude_action_id)
    row = db.execute(stmt).one()
    return int(row[0] or 0), int(row[1] or 0)


def evaluate_policy(
    db: Session,
    txn: Transaction,
    action_type: str,
    *,
    exclude_action_id: int | None = None,
    now: datetime | None = None,
    enforce_quiet_hours: bool | None = None,
) -> PolicyDecision:
    """Evaluate deterministic policy rules and hard bounds for one action."""
    ref_now = as_utc(now) or utcnow()
    rule_codes: list[str] = []
    reasons: list[str] = []

    def block(code: str, reason: str) -> None:
        if code not in rule_codes:
            rule_codes.append(code)
            reasons.append(reason)

    if action_type not in ALL_ACTION_TYPES:
        block("invalid_action_type", f"Action type '{action_type}' is not allowed.")
        return PolicyDecision(
            policy_result=POLICY_BLOCKED,
            rule_codes=rule_codes,
            reasons=reasons,
            requires_approval=False,
        )

    is_stop = action_type == "stop_recovery"
    attempts = _order_attempts(db, txn.order_id)
    has_verified_success = any(
        a.payment_status == PaymentStatus.SUCCEEDED.value for a in attempts
    )
    latest_status = attempts[-1].payment_status if attempts else txn.payment_status
    order_cancelled_or_refunded = latest_status in {
        PaymentStatus.CANCELLED.value,
        PaymentStatus.REFUNDED.value,
    }
    customer = txn.customer

    # 1. Payment state validation: a verified success stops recovery.
    if has_verified_success and not is_stop:
        block(
            "payment_succeeded",
            "A verified successful payment exists for this order; recovery must stop.",
        )

    # 2. Cancelled or refunded transactions are not eligible for recovery.
    if order_cancelled_or_refunded and not is_stop:
        block(
            "order_cancelled_or_refunded",
            "The order is cancelled or refunded; recovery actions are not allowed.",
        )

    # 3. Only failed attempts can receive recovery actions.
    if txn.payment_status != PaymentStatus.FAILED.value and not is_stop:
        block(
            "payment_state_invalid",
            f"Transaction status is '{txn.payment_status}'; recovery requires a failed attempt.",
        )

    # 4. Hard decline check: never retry or message on fraud, stolen/lost card, closed account, dispute.
    if not is_stop and is_hard_decline(txn):
        block(
            "hard_decline_no_retry",
            "Hard decline or dispute detected; automated recovery and retries are prohibited.",
        )

    # 5. Retry / observation window expiry check.
    txn_created = as_utc(txn.created_at)
    if (
        not is_stop
        and txn_created is not None
        and (ref_now - txn_created) > timedelta(days=settings.recovery_observation_window_days)
    ):
        block(
            "retry_window_expired",
            f"Transaction is older than the {settings.recovery_observation_window_days}-day recovery window.",
        )

    # 6. Opt-out and customer consent rules + frequency caps (24h / 30d).
    if customer is not None and not is_stop and action_type in _CUSTOMER_FACING_TYPES:
        if bool(customer.opted_out):
            block(
                "customer_opted_out",
                "The customer opted out of recovery communication.",
            )
        if not bool(customer.notification_consent):
            block(
                "customer_consent_missing",
                "The customer has not given notification consent.",
            )
        contacts_24h = _count_customer_contacts_since(
            db,
            customer.id,
            ref_now - timedelta(hours=24),
            exclude_action_id=exclude_action_id,
        )
        if contacts_24h >= settings.recovery_max_contacts_per_customer_24h:
            block(
                "customer_24h_contact_cap_exceeded",
                "Customer 24-hour outbound contact limit reached.",
            )
        contacts_30d = _count_customer_contacts_since(
            db,
            customer.id,
            ref_now - timedelta(days=30),
            exclude_action_id=exclude_action_id,
        )
        if contacts_30d >= settings.recovery_max_contacts_per_customer_30d:
            block(
                "customer_30d_contact_cap_exceeded",
                "Customer 30-day outbound contact limit reached.",
            )

    # 7. Quiet hours check (08:00 - 19:00 IST) for customer-facing actions.
    check_quiet = (
        settings.recovery_enforce_quiet_hours
        if enforce_quiet_hours is None
        else enforce_quiet_hours
    )
    if check_quiet and not is_stop and action_type in _CUSTOMER_FACING_TYPES:
        if not is_within_allowed_hours_ist(ref_now):
            block(
                "outside_allowed_hours_ist",
                "Outbound contact blocked outside allowed IST hours (08:00–19:00 IST).",
            )

    # 8. Daily global contact and budget caps.
    if not is_stop and action_type in _CUSTOMER_FACING_TYPES:
        daily_contacts, daily_amount = _daily_budget_usage(
            db,
            ref_now - timedelta(hours=24),
            exclude_action_id=exclude_action_id,
        )
        if daily_contacts >= settings.recovery_daily_contact_cap:
            block(
                "daily_contact_cap_exceeded",
                "Daily outbound contact budget cap reached.",
            )
        if daily_amount + txn.amount_paise > settings.recovery_daily_budget_cap_paise:
            block(
                "daily_budget_cap_exceeded",
                "Daily automated recovery amount cap reached.",
            )

    # 9. Duplicate action detection & max 3 recovery attempts per transaction.
    stmt = select(RecoveryAction.id).where(
        RecoveryAction.transaction_id == txn.id,
    )
    if exclude_action_id is not None:
        stmt = stmt.where(RecoveryAction.id != exclude_action_id)
    active_exists = db.execute(
        stmt.where(RecoveryAction.action_status.in_(ACTIVE_STATUSES)).limit(1)
    ).scalar_one_or_none()
    same_completed = db.execute(
        stmt.where(
            RecoveryAction.action_type == action_type,
            RecoveryAction.action_status == "completed",
        ).limit(1)
    ).scalar_one_or_none()
    if active_exists is not None or same_completed is not None:
        block(
            "duplicate_action_exists",
            "An active or already completed action exists for this transaction.",
        )

    if not is_stop:
        txn_attempts = _count_transaction_actions(
            db,
            txn.id,
            exclude_action_id=exclude_action_id,
        )
        if txn_attempts >= settings.recovery_max_attempts_per_transaction:
            block(
                "transaction_attempt_limit_exceeded",
                "Maximum recovery attempts for this transaction reached.",
            )

    # 10. Retry and reminder limits per order.
    if action_type == "retry_recommendation":
        used_retries = _count_order_actions(
            db,
            txn.order_id,
            ("retry_recommendation",),
            exclude_action_id=exclude_action_id,
        )
        if used_retries >= settings.recovery_max_retry_recommendations:
            block(
                "retry_limit_exceeded",
                "The retry recommendation limit for this order is reached.",
            )

    if action_type in ("payment_reminder", "checkout_abandonment_recovery"):
        used_reminders = _count_order_actions(
            db,
            txn.order_id,
            ("payment_reminder", "checkout_abandonment_recovery"),
            exclude_action_id=exclude_action_id,
        )
        if used_reminders >= settings.recovery_max_reminders_per_order:
            block(
                "reminder_limit_exceeded",
                "The reminder limit for this order is reached.",
            )

    if rule_codes:
        return PolicyDecision(
            policy_result=POLICY_BLOCKED,
            rule_codes=rule_codes,
            reasons=reasons,
            requires_approval=False,
        )

    # 11. Approval requirements: stop_recovery is auto-allowed; high-value always requires approval.
    high_value = txn.amount_paise > settings.recovery_auto_action_amount_limit_paise
    if is_stop:
        return PolicyDecision(
            policy_result=POLICY_ALLOWED,
            rule_codes=[],
            reasons=["Policy allows stop_recovery without approval."],
            requires_approval=False,
        )

    if settings.recovery_require_approval or high_value:
        reason = (
            "High-value transaction exceeds auto-action limit; human approval required."
            if high_value
            else "Policy requires human approval before execution."
        )
        return PolicyDecision(
            policy_result=POLICY_APPROVAL_REQUIRED,
            rule_codes=[],
            reasons=[reason],
            requires_approval=True,
        )

    return PolicyDecision(
        policy_result=POLICY_ALLOWED,
        rule_codes=[],
        reasons=["Policy allows this action without approval."],
        requires_approval=False,
    )


__all__ = [
    "HARD_DECLINE_KEYWORDS",
    "POLICY_ALLOWED",
    "POLICY_APPROVAL_REQUIRED",
    "POLICY_BLOCKED",
    "PolicyDecision",
    "evaluate_policy",
    "is_hard_decline",
]
