"""Checkout abandonment & session event model."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.base import utcnow

if TYPE_CHECKING:
    from app.models.customer import Customer
    from app.models.transaction import Transaction


class CheckoutEvent(Base):
    __tablename__ = "checkout_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    order_id: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    payment_method: Mapped[str | None] = mapped_column(String(40), nullable=True)
    drop_stage: Mapped[str | None] = mapped_column(String(40), nullable=True)
    amount_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="INR")
    intent_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    drop_reason_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    recommended_strategy: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fallback_method: Mapped[str | None] = mapped_column(String(40), nullable=True)
    holdout_group: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    recovery_status: Mapped[str] = mapped_column(String(40), nullable=False, default="pending")
    scheduled_send_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    channel: Mapped[str] = mapped_column(String(20), nullable=False, default="whatsapp")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="hinglish")
    block_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    message_preview: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_event_id: Mapped[str | None] = mapped_column(String(120), nullable=True, unique=True)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    customer: Mapped[Customer | None] = relationship("Customer")
    transaction: Mapped[Transaction | None] = relationship("Transaction")
