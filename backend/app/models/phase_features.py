"""Models for live payment degradation, simulated voice recovery, and runtime policy overrides."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.base import utcnow


class DegradationAlert(Base):
    """Rolling-window payment degradation alert for one payment method/rail."""

    __tablename__ = "degradation_alerts"
    __table_args__ = (
        Index("ix_degradation_alerts_method_status", "method", "status"),
        Index("ix_degradation_alerts_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    method: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    window_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    baseline_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=1440)
    baseline_rate_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    current_rate_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    drop_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    baseline_sample: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_sample: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    z_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    alternate_rail: Mapped[str] = mapped_column(String(40), nullable=False, default="upi")
    strategy_switch: Mapped[str] = mapped_column(
        String(40), nullable=False, default="retry_recommendation"
    )
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    override_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    override_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class VoiceCall(Base):
    """Simulated voice recovery call record. Every row is synthetic."""

    __tablename__ = "voice_calls"
    __table_args__ = (
        Index("ix_voice_calls_order_id", "order_id"),
        Index("ix_voice_calls_transaction_id", "transaction_id"),
        Index("ix_voice_calls_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True
    )
    order_id: Mapped[str] = mapped_column(String(64), nullable=False)
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id", ondelete="SET NULL"), nullable=True
    )
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="hinglish")
    script_text: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(String(30), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    provider: Mapped[str] = mapped_column(
        String(40), nullable=False, default="simulated_voice"
    )
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    promise_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class PolicySetting(Base):
    """Admin runtime override for a recovery policy value (non-secret)."""

    __tablename__ = "policy_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(80), nullable=False, unique=True, index=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_by: Mapped[str] = mapped_column(String(80), nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
