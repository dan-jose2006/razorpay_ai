"""Recovery and audit API schemas (Phase 5)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ActionTypeLiteral = Literal[
    "payment_reminder",
    "checkout_abandonment_recovery",
    "retry_recommendation",
    "customer_support_escalation",
    "stop_recovery",
]
ActionStatusLiteral = Literal[
    "pending_approval",
    "approved",
    "completed",
    "blocked",
    "cancelled",
    "failed",
]


class RecoveryActionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    transaction_id: int
    action_type: str
    action_status: str
    recommended_reason: str
    scheduled_at: datetime | None
    executed_at: datetime | None
    completed_at: datetime | None
    outcome: str | None
    idempotency_key: str
    policy_result: str | None
    approved_by: str | None
    approved_at: datetime | None
    approval_note: str | None
    execution_result: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class RecoveryListResponse(BaseModel):
    items: list[RecoveryActionOut]
    total: int
    page: int
    page_size: int
    pages: int


class RecommendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: ActionTypeLiteral | None = None


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approver: str = Field(default="human_operator", min_length=1, max_length=80)
    note: str | None = Field(default=None, max_length=500)


class ExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="system", min_length=1, max_length=80)


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=200)
    actor: str = Field(default="human_operator", min_length=1, max_length=80)


class PolicyDecisionOut(BaseModel):
    policy_result: str
    allowed: bool
    requires_approval: bool
    rule_codes: list[str]
    reasons: list[str]


class AgentDiagnosisOut(BaseModel):
    diagnosis_id: int
    provider: str
    fallback_used: bool
    fallback_reason: str | None
    confidence: str
    diagnosis: str
    recommended_action: str
    requires_human_approval: bool


class AgentMLOut(BaseModel):
    prediction_id: int | None
    recovery_probability: float | None
    model_version: str | None


class AgentAnalysisResponse(BaseModel):
    transaction_id: int
    payment_id: str
    order_id: str
    transaction_status: str
    payment_updated: bool
    recommended_action: str
    recommended_reason: str
    strategy_source: str
    diagnosis: AgentDiagnosisOut
    ml: AgentMLOut
    policy: PolicyDecisionOut
    executed: bool


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    transaction_id: int | None
    actor_type: str
    event_type: str
    previous_state: str | None
    new_state: str | None
    decision_reason: str | None
    policy_result: str | None
    metadata: dict[str, Any] | None = Field(default=None, validation_alias="meta")
    created_at: datetime


class AuditListResponse(BaseModel):
    items: list[AuditLogOut]
    total: int
    page: int
    page_size: int
    pages: int
