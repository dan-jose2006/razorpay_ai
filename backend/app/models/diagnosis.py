"""Diagnosis model: stored AI or deterministic diagnosis for one transaction."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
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


class Diagnosis(Base):
    """One diagnosis record for a failed payment attempt."""

    __tablename__ = "diagnoses"
    __table_args__ = (
        CheckConstraint(
            "confidence IN ('low', 'medium', 'high')",
            name="ck_diagnoses_confidence",
        ),
        CheckConstraint(
            "recommended_action IN ('payment_reminder', 'checkout_abandonment_recovery', "
            "'retry_recommendation', 'customer_support_escalation', 'stop_recovery')",
            name="ck_diagnoses_recommended_action",
        ),
        CheckConstraint(
            "ml_recovery_probability IS NULL OR "
            "(ml_recovery_probability >= 0 AND ml_recovery_probability <= 1)",
            name="ck_diagnoses_ml_probability_range",
        ),
        Index("ix_diagnoses_transaction_id", "transaction_id"),
        Index("ix_diagnoses_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    model_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    diagnosis: Mapped[str] = mapped_column(String(500), nullable=False)
    evidence: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    confidence: Mapped[str] = mapped_column(String(20), nullable=False)
    recommended_action: Mapped[str] = mapped_column(String(40), nullable=False)
    reasoning: Mapped[str] = mapped_column(Text, nullable=False)
    requires_human_approval: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    fallback_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fallback_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    ml_recovery_probability: Mapped[float | None] = mapped_column(Float, nullable=True)
    ml_model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
