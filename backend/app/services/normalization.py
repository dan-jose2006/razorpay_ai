"""Normalization helpers for payment methods and statuses.

Used by the CSV importer, the Razorpay adapter and manual transaction creation.
"""

from __future__ import annotations

from app.models.transaction import PaymentStatus

SUPPORTED_METHODS: tuple[str, ...] = ("upi", "card", "netbanking", "wallet", "emi", "paylater")
SUPPORTED_STATUSES: tuple[str, ...] = tuple(status.value for status in PaymentStatus)

_METHOD_ALIASES: dict[str, str] = {
    "upi": "upi",
    "vpa": "upi",
    "card": "card",
    "cards": "card",
    "credit_card": "card",
    "debit_card": "card",
    "creditcard": "card",
    "debitcard": "card",
    "cc": "card",
    "dc": "card",
    "netbanking": "netbanking",
    "net_banking": "netbanking",
    "net_bank": "netbanking",
    "wallet": "wallet",
    "wallets": "wallet",
    "emi": "emi",
    "paylater": "paylater",
    "pay_later": "paylater",
    "bnpl": "paylater",
}

_STATUS_ALIASES: dict[str, str] = {
    "created": "created",
    "new": "created",
    "initiated": "created",
    "pending": "pending",
    "in_progress": "pending",
    "processing": "pending",
    "authorized": "pending",
    "awaiting_payment": "pending",
    "failed": "failed",
    "failure": "failed",
    "declined": "failed",
    "error": "failed",
    "succeeded": "succeeded",
    "success": "succeeded",
    "successful": "succeeded",
    "captured": "succeeded",
    "paid": "succeeded",
    "completed": "succeeded",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "refunded": "refunded",
    "refund": "refunded",
}


def _clean_token(value: str) -> str:
    return value.strip().lower().replace("-", "_").replace(" ", "_")


def normalize_payment_method(value: str | None, *, strict: bool = True) -> str | None:
    """Normalize a payment method name.

    Empty values return ``None``. Unknown values raise ``ValueError`` in strict
    mode; in non-strict mode they are returned lower-cased and truncated.
    """
    if value is None:
        return None
    cleaned = _clean_token(str(value))
    if not cleaned:
        return None
    if cleaned in _METHOD_ALIASES:
        return _METHOD_ALIASES[cleaned]
    if strict:
        raise ValueError(
            f"Unsupported payment_method '{value}'. Supported values: {', '.join(SUPPORTED_METHODS)}"
        )
    return cleaned[:30]


def normalize_payment_status(value: str) -> str:
    """Normalize a payment status name. Unknown values raise ``ValueError``."""
    if value is None or not str(value).strip():
        raise ValueError(
            f"payment_status is required. Supported values: {', '.join(SUPPORTED_STATUSES)}"
        )
    cleaned = _clean_token(str(value))
    if cleaned in _STATUS_ALIASES:
        return _STATUS_ALIASES[cleaned]
    raise ValueError(
        f"Unsupported payment_status '{value}'. Supported values: {', '.join(SUPPORTED_STATUSES)}"
    )
