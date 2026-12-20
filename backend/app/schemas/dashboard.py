"""Dashboard overview schemas."""

from datetime import date, datetime

from typing import Any

from pydantic import BaseModel


class OverviewMetrics(BaseModel):
    total_transactions: int
    total_orders: int
    successful_payments: int
    failed_payments: int
    pending_payments: int
    revenue_at_risk_paise: int
    at_risk_orders: int
    verified_recovered_revenue_paise: int
    recovered_orders: int
    recovery_rate_percent: float
    active_workflows: int
    observation_window_days: int
    recovered_in_window_orders: int
    completed_failed_orders: int
    unresolved_failed_orders: int


class DailyTrendPoint(BaseModel):
    date: date
    at_risk_paise: int
    recovered_paise: int
    recovered_count: int
    successful: int
    failed: int


class PaymentMethodSlice(BaseModel):
    method: str
    count: int
    amount_paise: int


class RecoveryByCategoryPoint(BaseModel):
    category: str
    failed_orders: int
    recovered_orders: int
    recovery_rate_percent: float


class RecoveryTimeBucket(BaseModel):
    bucket: str
    count: int


class SourceMixItem(BaseModel):
    source: str
    is_synthetic: bool
    transactions: int
    amount_paise: int


class DashboardOverviewResponse(BaseModel):
    metrics: OverviewMetrics
    daily_trend: list[DailyTrendPoint]
    payment_method_distribution: list[PaymentMethodSlice]
    recovery_by_category: list[RecoveryByCategoryPoint]
    recovery_time_distribution: list[RecoveryTimeBucket]
    source_mix: list[SourceMixItem]
    latest_batch: dict[str, Any] | None = None
    revenue_at_risk_by_scenario: list[dict[str, Any]] = []
    safety_status: dict[str, Any] | None = None
    generated_at: datetime
