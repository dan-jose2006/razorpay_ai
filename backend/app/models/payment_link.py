"""Payment link model: a provider payment link created for an unpaid order."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.base import utcnow


class PaymentLinkStatus(str, Enum):
    CREATED = "created"
    ISSUED = "issued"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


OPEN_LINK_STATUSES: tuple[str, ...] = (
    PaymentLinkStatus.CREATED.value,
    PaymentLinkStatus.ISSUED.value,
    PaymentLinkStatus.PARTIALLY_PAID.value,
)

ALL_LINK_STATUSES: tuple[str, ...] = tuple(s.value for s in PaymentLinkStatus)


class PaymentLink(Base):
    """A Razorpay Test Mode payment link or a clearly labelled mock link."""

    __tablename__ = "payment_links"
    __table_args__ = (
        UniqueConstraint("provider", "provider_link_id", name="uq_payment_link_provider_id"),
        CheckConstraint(
            "status IN ('created', 'issued', 'partially_paid', 'paid', 'expired', 'cancelled')",
            name="ck_payment_links_status",
        ),
        Index("ix_payment_links_transaction_id", "transaction_id"),
        Index("ix_payment_links_order_id", "order_id"),
        Index("ix_payment_links_status", "status"),
        Index("ix_payment_links_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), nullable=True
    )
    recovery_action_id: Mapped[int | None] = mapped_column(
        ForeignKey("recovery_actions.id", ondelete="SET NULL"), nullable=True
    )
    order_id: Mapped[str] = mapped_column(String(64), nullable=False)
    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    provider_link_id: Mapped[str] = mapped_column(String(64), nullable=False)
    short_url: Mapped[str] = mapped_column(String(500), nullable=False)
    reference_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    amount_paid_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=PaymentLinkStatus.CREATED.value
    )
    payment_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    provider_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
