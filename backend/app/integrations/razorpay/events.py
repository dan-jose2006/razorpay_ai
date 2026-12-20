"""Razorpay webhook parsing, validation and signature verification.

Supported payment events (Phase 2):
- payment.failed     -> failed
- payment.authorized -> pending (authorized, not yet captured)
- payment.captured   -> succeeded
- order.paid         -> succeeded

Unsupported event types are recorded as ``ignored`` so the provider does not
retry them. Credentials and secrets stay on the backend.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.models.transaction import PaymentStatus
from app.services.normalization import normalize_payment_method

SUPPORTED_EVENT_TYPES: dict[str, str] = {
    "payment.failed": PaymentStatus.FAILED.value,
    "payment.authorized": PaymentStatus.PENDING.value,
    "payment.captured": PaymentStatus.SUCCEEDED.value,
    "order.paid": PaymentStatus.SUCCEEDED.value,
}

SUPPORTED_PAYMENT_LINK_EVENT_TYPES: dict[str, str] = {
    "payment_link.paid": "paid",
    "payment_link.cancelled": "cancelled",
    "payment_link.expired": "expired",
}

_LINK_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")

# What the payment entity's own status must be for each supported event.
_EXPECTED_ENTITY_STATUSES: dict[str, set[str]] = {
    "payment.failed": {"failed"},
    "payment.authorized": {"authorized"},
    "payment.captured": {"captured"},
    "order.paid": {"captured"},
}

_PAYMENT_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RazorpayWebhookError(Exception):
    """Base error for Razorpay webhook handling."""


class RazorpaySignatureError(RazorpayWebhookError):
    """Signature is missing or does not match the configured webhook secret."""


class RazorpayPayloadError(RazorpayWebhookError):
    """Envelope is not valid JSON or is missing required top-level fields."""


class RazorpayEventValidationError(RazorpayWebhookError):
    """A supported event has an invalid payment entity."""

    def __init__(self, errors: list[dict[str, str]]):
        self.errors = errors
        first = errors[0]["message"] if errors else "Invalid event payload"
        super().__init__(f"Invalid Razorpay event payload: {first}")


class PaymentEntity(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=64)
    entity: str | None = None
    amount: int = Field(gt=0, le=10**12)
    currency: str = "INR"
    status: str | None = None
    order_id: str | None = Field(default=None, max_length=64)
    method: str | None = Field(default=None, max_length=40)
    error_code: str | None = Field(default=None, max_length=64)
    error_description: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=255)
    contact: str | None = None
    created_at: int | float | None = None
    notes: dict[str, Any] | None = None

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not _PAYMENT_ID_RE.match(cleaned):
            raise ValueError("must be 1-64 characters using letters, numbers, '_' or '-'")
        return cleaned

    @field_validator("order_id")
    @classmethod
    def _validate_order_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not _PAYMENT_ID_RE.match(cleaned):
            raise ValueError("must be 1-64 characters using letters, numbers, '_' or '-'")
        return cleaned

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if cleaned != "INR":
            raise ValueError(f"unsupported currency '{cleaned}'; only INR is supported")
        return cleaned

    @field_validator("created_at")
    @classmethod
    def _validate_created_at(cls, value: int | float | None) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or value < 0:
            raise ValueError("must be a non-negative Unix timestamp")
        # Razorpay sends seconds. Accept milliseconds defensively.
        seconds = int(value / 1000) if value > 10_000_000_000 else int(value)
        return seconds


@dataclass
class ParsedPaymentEvent:
    provider_event_id: str
    event_type: str
    target_status: PaymentStatus
    payment_id: str
    order_id: str
    amount_paise: int
    currency: str
    payment_method: str | None
    failure_code: str | None
    failure_description: str | None
    customer_email: str | None
    customer_name: str | None
    occurred_at: datetime | None


@dataclass
class ParsedPaymentLinkEvent:
    provider_event_id: str
    event_type: str
    link_id: str
    reference_id: str | None
    link_status: str
    payment: ParsedPaymentEvent | None


def extract_payment_link_event(
    payload: dict[str, Any],
    event_type: str,
    provider_event_id: str,
) -> ParsedPaymentLinkEvent | None:
    """Parse a payment_link.* webhook event.

    Returns ``None`` when the payload has no payment_link entity, so legacy
    placeholder events remain ignored. For ``payment_link.paid`` the included
    payment entity is parsed with the same validation as ``payment.captured``.
    """
    if event_type not in SUPPORTED_PAYMENT_LINK_EVENT_TYPES:
        return None
    payload_block = payload.get("payload")
    link_block = payload_block.get("payment_link") if isinstance(payload_block, dict) else None
    entity = link_block.get("entity") if isinstance(link_block, dict) else None
    if not isinstance(entity, dict):
        return None

    link_id = entity.get("id")
    if not isinstance(link_id, str) or not _LINK_ID_RE.match(link_id.strip()):
        raise RazorpayEventValidationError(
            [{"field": "payload.payment_link.entity.id", "message": "invalid payment link id"}]
        )
    reference_id: str | None = None
    raw_reference = entity.get("reference_id")
    if raw_reference is not None:
        if not isinstance(raw_reference, str) or not raw_reference.strip():
            raise RazorpayEventValidationError(
                [{"field": "payload.payment_link.entity.reference_id", "message": "invalid reference_id"}]
            )
        candidate_ref = raw_reference.strip()
        if len(candidate_ref) > 64:
            raise RazorpayEventValidationError(
                [{"field": "payload.payment_link.entity.reference_id", "message": "reference_id is too long"}]
            )
        reference_id = candidate_ref

    link_status = SUPPORTED_PAYMENT_LINK_EVENT_TYPES[event_type]
    payment: ParsedPaymentEvent | None = None
    if event_type == "payment_link.paid":
        payment_block = payload_block.get("payment") if isinstance(payload_block, dict) else None
        payment_entity = payment_block.get("entity") if isinstance(payment_block, dict) else None
        if isinstance(payment_entity, dict):
            parsed = parse_payment_event(
                {"payload": {"payment": {"entity": payment_entity}}},
                "payment.captured",
                provider_event_id,
            )
            # The link reference_id is the local order id. Razorpay's payment
            # entity carries Razorpay's internal order_id instead, so the link
            # reference must win when it is present.
            if reference_id:
                parsed = replace(parsed, order_id=reference_id)
            payment = parsed

    return ParsedPaymentLinkEvent(
        provider_event_id=provider_event_id,
        event_type=event_type,
        link_id=link_id.strip(),
        reference_id=reference_id,
        link_status=link_status,
        payment=payment,
    )


def verify_razorpay_signature(raw_body: bytes, signature: str | None, secret: str) -> bool:
    """Verify ``X-Razorpay-Signature``: hex HMAC-SHA256 of the raw body."""
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def extract_event_identity(payload: Any, header_event_id: str | None) -> tuple[str, str]:
    """Return ``(provider_event_id, event_type)`` from the envelope."""
    if not isinstance(payload, dict):
        raise RazorpayPayloadError("Webhook body must be a JSON object.")

    event_type = payload.get("event")
    if not isinstance(event_type, str) or not event_type.strip():
        raise RazorpayPayloadError("Webhook payload is missing the 'event' field.")

    event_id = header_event_id if header_event_id and header_event_id.strip() else payload.get("id")
    if not isinstance(event_id, str) or not event_id.strip():
        raise RazorpayPayloadError(
            "Webhook event ID is missing. Provide the X-Razorpay-Event-Id header or payload 'id'."
        )
    event_id = event_id.strip()
    if len(event_id) > 128:
        raise RazorpayPayloadError("Webhook event ID must be at most 128 characters.")
    return event_id, event_type.strip()


def parse_payment_event(
    payload: dict[str, Any],
    event_type: str,
    provider_event_id: str,
) -> ParsedPaymentEvent:
    """Validate and extract payment metadata for a supported event."""
    if event_type not in SUPPORTED_EVENT_TYPES:
        raise ValueError(f"Unsupported event type: {event_type}")

    payload_block = payload.get("payload")
    payment_block = payload_block.get("payment") if isinstance(payload_block, dict) else None
    entity = payment_block.get("entity") if isinstance(payment_block, dict) else None
    if not isinstance(entity, dict):
        raise RazorpayEventValidationError(
            [{"field": "payload.payment.entity", "message": "payment entity is missing"}]
        )

    try:
        payment = PaymentEntity.model_validate(entity)
    except ValidationError as exc:
        errors = [
            {
                "field": ".".join(str(part) for part in error["loc"]) or "payment",
                "message": error["msg"],
            }
            for error in exc.errors()
        ]
        raise RazorpayEventValidationError(errors) from exc

    allowed_statuses = _EXPECTED_ENTITY_STATUSES[event_type]
    if payment.status is not None and payment.status.strip().lower() not in allowed_statuses:
        raise RazorpayEventValidationError(
            [
                {
                    "field": "payload.payment.entity.status",
                    "message": (
                        f"payment status '{payment.status}' does not match event '{event_type}'"
                    ),
                }
            ]
        )

    method: str | None
    try:
        method = normalize_payment_method(payment.method, strict=False)
    except ValueError:
        method = None

    email: str | None = None
    if payment.email:
        candidate = payment.email.strip().lower()
        if len(candidate) <= 255 and _EMAIL_RE.match(candidate):
            email = candidate

    notes = payment.notes if isinstance(payment.notes, dict) else {}
    customer_name: str | None = None
    raw_name = notes.get("customer_name")
    if isinstance(raw_name, str) and raw_name.strip():
        customer_name = raw_name.strip()[:120]

    # Razorpay payment links create an internal Razorpay order. The local order
    # reference is stored in the link notes and copied onto the payment.
    order_id = payment.order_id or payment.id
    raw_note_order = notes.get("recoverai_order_id")
    if isinstance(raw_note_order, str):
        candidate_order = raw_note_order.strip()
        if candidate_order and _PAYMENT_ID_RE.match(candidate_order):
            order_id = candidate_order

    occurred_at: datetime | None = None
    if payment.created_at is not None:
        try:
            occurred_at = datetime.fromtimestamp(payment.created_at, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            raise RazorpayEventValidationError(
                [{"field": "payload.payment.entity.created_at", "message": "timestamp is out of range"}]
            )

    target_status = PaymentStatus(SUPPORTED_EVENT_TYPES[event_type])
    is_failure = target_status == PaymentStatus.FAILED

    return ParsedPaymentEvent(
        provider_event_id=provider_event_id,
        event_type=event_type,
        target_status=target_status,
        payment_id=payment.id,
        order_id=order_id,
        amount_paise=payment.amount,
        currency=payment.currency,
        payment_method=method,
        failure_code=(payment.error_code or None) if is_failure else None,
        failure_description=(payment.error_description or None) if is_failure else None,
        customer_email=email,
        customer_name=customer_name,
        occurred_at=occurred_at,
    )
