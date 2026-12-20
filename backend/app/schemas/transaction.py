"""Transaction API schemas."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.base import utcnow
from app.models.transaction import PaymentStatus
from app.services.failure import normalize_code
from app.services.normalization import normalize_payment_method
from app.services.redaction import mask_email, redact_text

_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_FAILURE_CODE_RE = re.compile(r"^[A-Za-z0-9_\-\.]{1,64}$")


class CustomerBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str
    notification_consent: bool
    opted_out: bool

    @field_validator("email", mode="before")
    @classmethod
    def _mask_email(cls, value: str) -> str:
        return mask_email(value)

    @field_validator("name", mode="before")
    @classmethod
    def _redact_name(cls, value: str) -> str:
        return redact_text(value)


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    payment_id: str
    order_id: str
    customer: CustomerBrief
    amount_paise: int
    currency: str
    payment_status: str
    payment_method: str | None
    failure_code: str | None
    failure_description: str | None
    failure_category: str | None
    failure_classified_at: datetime | None = None
    attempt_number: int
    scenario: str | None = None
    source: str
    is_synthetic: bool
    created_at: datetime
    updated_at: datetime


class TransactionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payment_id: str = Field(min_length=1, max_length=64)
    order_id: str = Field(min_length=1, max_length=64)
    customer_email: str = Field(min_length=3, max_length=255)
    customer_name: str | None = Field(default=None, max_length=120)
    amount_paise: int = Field(gt=0, le=10**12)
    currency: str = "INR"
    payment_status: PaymentStatus = PaymentStatus.CREATED
    payment_method: str | None = None
    failure_code: str | None = Field(default=None, max_length=64)
    failure_description: str | None = Field(default=None, max_length=255)
    attempt_number: int = Field(default=1, ge=1, le=100)
    created_at: datetime | None = None

    @field_validator("payment_id", "order_id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not _ID_RE.match(cleaned):
            raise ValueError("must be 1-64 characters using letters, numbers, '_' or '-'")
        return cleaned

    @field_validator("customer_email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("must be a valid email address")
        return cleaned

    @field_validator("customer_name")
    @classmethod
    def _clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if cleaned != "INR":
            raise ValueError("only INR is supported")
        return cleaned

    @field_validator("payment_method")
    @classmethod
    def _normalize_method(cls, value: str | None) -> str | None:
        return normalize_payment_method(value, strict=True)

    @field_validator("failure_code")
    @classmethod
    def _normalize_failure_code(cls, value: str | None) -> str | None:
        code = normalize_code(value)
        if code is None:
            return None
        if not _FAILURE_CODE_RE.match(code):
            raise ValueError("must be at most 64 characters using letters, numbers, '_', '-' or '.'")
        return code

    @field_validator("failure_description")
    @classmethod
    def _clean_failure_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("created_at")
    @classmethod
    def _normalize_created_at(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        else:
            value = value.astimezone(timezone.utc)
        if value > utcnow() + timedelta(minutes=5):
            raise ValueError("created_at cannot be in the future")
        return value

    @model_validator(mode="after")
    def _validate_failure_fields(self) -> TransactionCreate:
        if self.payment_status != PaymentStatus.FAILED and (
            self.failure_code is not None or self.failure_description is not None
        ):
            raise ValueError(
                "failure_code and failure_description are only allowed when payment_status is 'failed'"
            )
        return self


class TransactionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payment_status: PaymentStatus
    failure_code: str | None = Field(default=None, max_length=64)
    failure_description: str | None = Field(default=None, max_length=255)

    @field_validator("failure_code")
    @classmethod
    def _normalize_failure_code(cls, value: str | None) -> str | None:
        code = normalize_code(value)
        if code is None:
            return None
        if not _FAILURE_CODE_RE.match(code):
            raise ValueError("must be at most 64 characters using letters, numbers, '_', '-' or '.'")
        return code

    @field_validator("failure_description")
    @classmethod
    def _clean_failure_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def _validate_failure_fields(self) -> TransactionUpdate:
        if self.payment_status != PaymentStatus.FAILED and (
            self.failure_code is not None or self.failure_description is not None
        ):
            raise ValueError(
                "failure_code and failure_description are only allowed when payment_status is 'failed'"
            )
        return self


class OrderSummary(BaseModel):
    order_id: str
    attempts_count: int
    first_attempt_at: datetime
    latest_attempt_at: datetime
    latest_status: str
    at_risk: bool
    recovered: bool
    recovered_at: datetime | None


class TransactionDetail(TransactionOut):
    order: OrderSummary
    attempts: list[TransactionOut] = []


class TransactionListResponse(BaseModel):
    items: list[TransactionOut]
    total: int
    page: int
    page_size: int
    pages: int


class OrderDetail(BaseModel):
    order_id: str
    customer: CustomerBrief
    amount_paise: int
    currency: str
    attempts_count: int
    latest_status: str
    first_attempt_at: datetime
    latest_attempt_at: datetime
    at_risk: bool
    recovered: bool
    recovered_at: datetime | None
    attempts: list[TransactionOut]


class TransactionFacets(BaseModel):
    statuses: list[str]
    methods: list[str]
    failure_categories: list[str]
    sources: list[str]
    min_created_at: datetime | None
    max_created_at: datetime | None
    total: int
