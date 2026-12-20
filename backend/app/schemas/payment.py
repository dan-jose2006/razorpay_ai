"""Payment link and Razorpay synchronization schemas (Phase 6)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PaymentLinkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: int | None = Field(default=None, ge=1)
    order_id: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _require_target(self) -> PaymentLinkCreate:
        if self.transaction_id is None and not (self.order_id and self.order_id.strip()):
            raise ValueError("Provide transaction_id or order_id.")
        if self.order_id is not None and self.order_id.strip() != self.order_id:
            self.order_id = self.order_id.strip()
        return self


class PaymentLinkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    transaction_id: int | None
    recovery_action_id: int | None
    order_id: str
    provider: str
    provider_link_id: str
    short_url: str
    reference_id: str | None
    amount_paise: int
    amount_paid_paise: int
    currency: str
    description: str | None
    status: str
    payment_id: str | None
    is_simulated: bool
    created_at: datetime
    updated_at: datetime
    paid_at: datetime | None
    cancelled_at: datetime | None
    expired_at: datetime | None


class PaymentLinkListResponse(BaseModel):
    items: list[PaymentLinkOut]
    total: int
    page: int
    page_size: int
    pages: int


class PaymentLinkCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="human_operator", min_length=1, max_length=80)


class PaymentSyncResult(BaseModel):
    transaction_id: int | None = None
    payment_id: str | None = None
    order_id: str | None = None
    mode: str
    provider: str
    simulated: bool
    verified: bool
    applied: bool
    verified_status: bool = False
    provider_status: str | None = None
    previous_status: str | None = None
    new_status: str | None = None
    changed: bool = False
    created: bool = False
    success_verified: bool = False
    message: str
    reason: str | None = None


class FullSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_ts: int | None = Field(default=None, ge=0)
    to_ts: int | None = Field(default=None, ge=0)
    count: int = Field(default=100, ge=1, le=100)
    skip: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _validate_range(self) -> FullSyncRequest:
        if self.from_ts is not None and self.to_ts is not None and self.to_ts < self.from_ts:
            raise ValueError("to_ts must be greater than or equal to from_ts.")
        return self


class FullSyncResponse(BaseModel):
    mode: str
    provider: str
    configured: bool
    simulated: bool
    verified: bool
    applied: bool
    fetched: int
    created: int
    updated: int
    unchanged: int
    skipped: int
    errors: list[dict[str, Any]] = []
    results: list[PaymentSyncResult] = []
    from_ts: int
    to_ts: int
    count: int
    skip: int
    message: str


class PaymentLinkSyncResponse(BaseModel):
    payment_link: PaymentLinkOut
    payment_result: PaymentSyncResult | None = None
