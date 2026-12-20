"""Shared transaction write logic: creation, status updates, classification.

Every path that records a failed payment (manual API, CSV import, Razorpay
webhook) uses these helpers so failure classification stays deterministic and
consistent.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.base import as_utc, utcnow
from app.models.customer import Customer
from app.models.transaction import PaymentStatus, Transaction
from app.services.failure import classify_failure, default_description, normalize_code
from app.services.status_machine import allowed_next_statuses, validate_transition

MAX_AMOUNT_PAISE = 10**12


class TransactionRuleError(ValueError):
    """Raised when a transaction write breaks a business rule."""


def classify_failure_fields(
    failure_code: str | None,
    failure_description: str | None,
    when: datetime | None = None,
) -> dict:
    """Return deterministic classification fields for a failed attempt."""
    code = normalize_code(failure_code)
    description = (failure_description or "").strip() or None
    if description is None and code is not None:
        description = default_description(code)
    return {
        "failure_code": code,
        "failure_description": description[:255] if description else None,
        "failure_category": classify_failure(code).value,
        "failure_classified_at": as_utc(when) or utcnow(),
    }


def get_or_create_customer(
    db: Session,
    email: str,
    name: str | None = None,
) -> Customer:
    normalized_email = email.strip().lower()
    customer = db.execute(
        select(Customer).where(Customer.email == normalized_email)
    ).scalar_one_or_none()
    if customer is not None:
        return customer
    display_name = (name or "").strip() or normalized_email.split("@")[0]
    customer = Customer(
        name=display_name[:120],
        email=normalized_email,
        notification_consent=True,
        opted_out=False,
    )
    db.add(customer)
    db.flush()
    return customer


def create_transaction_record(
    db: Session,
    *,
    payment_id: str,
    order_id: str,
    customer_email: str,
    customer_name: str | None = None,
    amount_paise: int,
    currency: str = "INR",
    payment_status: PaymentStatus | str = PaymentStatus.CREATED,
    payment_method: str | None = None,
    failure_code: str | None = None,
    failure_description: str | None = None,
    attempt_number: int = 1,
    created_at: datetime | None = None,
    source: str,
    is_synthetic: bool = False,
    commit: bool = False,
) -> Transaction:
    status = PaymentStatus(payment_status) if isinstance(payment_status, str) else payment_status
    code = normalize_code(failure_code)
    description = (failure_description or "").strip() or None

    if status != PaymentStatus.FAILED and (code is not None or description is not None):
        raise TransactionRuleError(
            "failure_code and failure_description are only allowed when payment_status is 'failed'"
        )
    if amount_paise <= 0 or amount_paise > MAX_AMOUNT_PAISE:
        raise TransactionRuleError("amount_paise must be greater than 0 and at most 1000000000000")
    if currency != "INR":
        raise TransactionRuleError(f"Unsupported currency '{currency}'. Only INR is supported.")
    if attempt_number < 1:
        raise TransactionRuleError("attempt_number must be at least 1")

    customer = get_or_create_customer(db, customer_email, customer_name)
    now = utcnow()
    created = as_utc(created_at) or now

    txn = Transaction(
        payment_id=payment_id.strip(),
        order_id=order_id.strip(),
        customer_id=customer.id,
        amount_paise=amount_paise,
        currency=currency,
        payment_status=status.value,
        payment_method=payment_method,
        attempt_number=attempt_number,
        source=source,
        is_synthetic=is_synthetic,
        created_at=created,
        updated_at=now,
    )
    if status == PaymentStatus.FAILED:
        for field, value in classify_failure_fields(code, description, now).items():
            setattr(txn, field, value)

    db.add(txn)
    db.flush()
    if commit:
        db.commit()
        db.refresh(txn)
    return txn


def apply_status_update(
    txn: Transaction,
    new_status: PaymentStatus | str,
    *,
    failure_code: str | None = None,
    failure_description: str | None = None,
    now: datetime | None = None,
) -> Transaction:
    """Validate and apply a status update to one payment attempt.

    Raises ``InvalidStatusTransition`` for forbidden transitions and
    ``TransactionRuleError`` for invalid failure metadata.
    """
    target = PaymentStatus(new_status) if isinstance(new_status, str) else new_status
    current = PaymentStatus(txn.payment_status)
    code = normalize_code(failure_code)
    description = (failure_description or "").strip() or None
    timestamp = as_utc(now) or utcnow()

    if target != PaymentStatus.FAILED and (code is not None or description is not None):
        raise TransactionRuleError(
            "failure_code and failure_description are only allowed when payment_status is 'failed'"
        )

    if current == target:
        # Idempotent update. For failed attempts, failure metadata may be refined.
        if target == PaymentStatus.FAILED and (code is not None or description is not None):
            effective_code = code if code is not None else txn.failure_code
            effective_desc = description if description is not None else txn.failure_description
            for field, value in classify_failure_fields(effective_code, effective_desc, timestamp).items():
                setattr(txn, field, value)
            txn.updated_at = timestamp
        return txn

    validate_transition(current, target)

    txn.payment_status = target.value
    txn.updated_at = timestamp
    if target == PaymentStatus.FAILED:
        effective_code = code if code is not None else txn.failure_code
        effective_desc = description if description is not None else txn.failure_description
        for field, value in classify_failure_fields(effective_code, effective_desc, timestamp).items():
            setattr(txn, field, value)
    return txn


def transition_error_detail(current: PaymentStatus, allowed: set[PaymentStatus]) -> str:
    allowed_text = ", ".join(sorted(s.value for s in allowed)) or "none"
    return (
        f"Cannot change payment status from '{current.value}'. "
        f"Allowed next states: {allowed_text}."
    )


__all__ = [
    "MAX_AMOUNT_PAISE",
    "TransactionRuleError",
    "allowed_next_statuses",
    "apply_status_update",
    "classify_failure_fields",
    "create_transaction_record",
    "get_or_create_customer",
    "transition_error_detail",
]
