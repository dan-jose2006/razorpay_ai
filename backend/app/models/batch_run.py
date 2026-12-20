"""Batch run and promise-to-pay models."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.base import utcnow


class BatchRun(Base):
    """Persisted result of a bounded batch recovery simulation run."""

    __tablename__ = "batch_runs"
    __table_args__ = (Index("ix_batch_runs_created_at", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_size: Mapped[int] = mapped_column(Integer, nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    profile: Mapped[str] = mapped_column(String(20), nullable=False, default="demo")
    dry_run: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    revenue_at_risk_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    gross_recovered_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    net_recovered_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    holdout_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    holdout_recovered_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    holdout_recovered_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    treated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    treated_recovered_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    treated_recovered_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    incremental_recovered_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    incremental_lift_percent: Mapped[float] = mapped_column(nullable=False, default=0.0)
    contacts_sent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    report_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class PromiseToPay(Base):
    """Promise-to-pay commitment tracked for overdue receivables and recovery."""

    __tablename__ = "promises_to_pay"
    __table_args__ = (Index("ix_promises_order_id", "order_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[str] = mapped_column(String(64), nullable=False)
    transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True
    )
    customer_name: Mapped[str] = mapped_column(String(120), nullable=False)
    amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    due_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    next_follow_up_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
