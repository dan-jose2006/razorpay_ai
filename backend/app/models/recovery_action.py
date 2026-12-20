"""Recovery action model: one recommended or executed recovery workflow step."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.base import utcnow


class RecoveryActionType(str, Enum):
    PAYMENT_REMINDER = "payment_reminder"
    CHECKOUT_ABANDONMENT_RECOVERY = "checkout_abandonment_recovery"
    RETRY_RECOMMENDATION = "retry_recommendation"
    CUSTOMER_SUPPORT_ESCALATION = "customer_support_escalation"
    STOP_RECOVERY = "stop_recovery"


class RecoveryActionStatus(str, Enum):
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    COMPLETED = "completed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    FAILED = "failed"


ACTIVE_STATUSES: tuple[str, ...] = (
    RecoveryActionStatus.PENDING_APPROVAL.value,
    RecoveryActionStatus.APPROVED.value,
)

ALL_ACTION_STATUSES: tuple[str, ...] = tuple(s.value for s in RecoveryActionStatus)
ALL_ACTION_TYPES: tuple[str, ...] = tuple(t.value for t in RecoveryActionType)


class RecoveryAction(Base):
    """A recovery workflow action for one failed payment attempt.

    A recommendation is first checked by the deterministic policy engine.
    Only approved actions can execute. The idempotency key is unique so the
    same action cannot be created twice.
    """

    __tablename__ = "recovery_actions"
    __table_args__ = (
        CheckConstraint(
            "action_type IN ('payment_reminder', 'checkout_abandonment_recovery', "
            "'retry_recommendation', 'customer_support_escalation', 'stop_recovery')",
            name="ck_recovery_actions_action_type",
        ),
        CheckConstraint(
            "action_status IN ('pending_approval', 'approved', 'completed', "
            "'blocked', 'cancelled', 'failed')",
            name="ck_recovery_actions_action_status",
        ),
        Index("ix_recovery_actions_transaction_id", "transaction_id"),
        Index("ix_recovery_actions_status", "action_status"),
        Index("ix_recovery_actions_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False
    )
    action_type: Mapped[str] = mapped_column(String(40), nullable=False)
    action_status: Mapped[str] = mapped_column(String(30), nullable=False)
    recommended_reason: Mapped[str] = mapped_column(Text, nullable=False)
    scheduled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    executed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    outcome: Mapped[str | None] = mapped_column(String(255), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(
        String(120), nullable=False, unique=True, index=True
    )
    policy_result: Mapped[str | None] = mapped_column(String(30), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approval_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    execution_result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
