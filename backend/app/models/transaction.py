"""Transaction (payment attempt) model and shared enums."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.base import utcnow

if TYPE_CHECKING:
    from app.models.customer import Customer


class PaymentStatus(str, Enum):
    CREATED = "created"
    PENDING = "pending"
    FAILED = "failed"
    SUCCEEDED = "succeeded"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class FailureCategory(str, Enum):
    TEMPORARY_GATEWAY_ISSUE = "temporary_gateway_issue"
    PAYMENT_DECLINED = "payment_declined"
    CUSTOMER_ACTION_REQUIRED = "customer_action_required"
    TIMEOUT = "timeout"
    AUTHENTICATION_FAILURE = "authentication_failure"
    UNKNOWN_FAILURE = "unknown_failure"


class TransactionSource(str, Enum):
    SYNTHETIC_DEMO = "synthetic_demo"
    RAZORPAY_TEST = "razorpay_test"
    RAZORPAY_MOCK = "razorpay_mock"
    CSV_IMPORT = "csv_import"
    MANUAL = "manual"


class Transaction(Base):
    """A single payment attempt.

    One order can have several attempts. Order-level obligations are derived by
    grouping on ``order_id`` so that repeated attempts are not double counted in
    financial metrics.
    """

    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("amount_paise > 0", name="ck_transactions_amount_positive"),
        CheckConstraint("attempt_number >= 1", name="ck_transactions_attempt_positive"),
        Index("ix_transactions_order_id", "order_id"),
        Index("ix_transactions_status_created", "payment_status", "created_at"),
        Index("ix_transactions_failure_category", "failure_category"),
        Index("ix_transactions_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payment_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    order_id: Mapped[str] = mapped_column(String(64), nullable=False)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    payment_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=PaymentStatus.CREATED.value
    )
    payment_method: Mapped[str | None] = mapped_column(String(30), nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    failure_category: Mapped[str | None] = mapped_column(String(40), nullable=True)
    failure_classified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    scenario: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source: Mapped[str] = mapped_column(
        String(30), nullable=False, default=TransactionSource.SYNTHETIC_DEMO.value
    )
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    customer: Mapped[Customer] = relationship(back_populates="transactions", lazy="joined")

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Transaction id={self.id} payment_id={self.payment_id} status={self.payment_status}>"
