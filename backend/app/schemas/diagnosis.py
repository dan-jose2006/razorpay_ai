"""Diagnosis API response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel


class ObservedTransaction(BaseModel):
    payment_id: str
    order_id: str
    amount_paise: int
    currency: str
    payment_method: str | None
    payment_status: str
    attempt_number: int
    failure_code: str | None
    failure_description: str | None
    failure_category: str | None
    failure_classified_at: datetime | None
    failed_at: datetime
    source: str
    is_synthetic: bool
    gateway_failure_reason_present: bool


class ObservedAttempt(BaseModel):
    payment_id: str
    attempt_number: int
    payment_status: str
    payment_method: str | None
    failure_code: str | None
    failure_category: str | None
    created_at: datetime


class CustomerHistorySummary(BaseModel):
    notification_consent: bool
    opted_out: bool
    earlier_attempts: int
    earlier_successes: int
    earlier_failures: int
    previous_success_rate: float


class ObservedContext(BaseModel):
    transaction: ObservedTransaction
    previous_attempts: list[ObservedAttempt]
    customer_history: CustomerHistorySummary


class DiagnosisResponse(BaseModel):
    diagnosis_id: int
    transaction_id: int
    provider: str
    model_name: str | None
    fallback_used: bool
    fallback_reason: str | None
    diagnosis: str
    evidence: list[str]
    confidence: Literal["low", "medium", "high"]
    recommended_action: str
    reasoning: str
    requires_human_approval: bool
    ml_recovery_probability: float | None
    ml_model_version: str | None
    created_at: datetime
    observed: ObservedContext


class DiagnosisErrorDetail(BaseModel):
    detail: Any = None
