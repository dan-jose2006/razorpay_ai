"""Razorpay Test Mode payment synchronization and verification (Phase 6).

Verification rules
------------------
- A payment is treated as successful only when the authoritative provider data
  says ``captured`` (webhook captured/order.paid, or API retrieval). Local
  status is then updated through the same state machine as every other path.
- A failed attempt cannot become succeeded. A retry is a new payment attempt
  with a new payment_id on the same order_id.
- Amount, currency and order_id from the provider must match the local
  transaction before a status change is applied.
- Mock data never verifies a payment. In mock mode the sync endpoints report
  that credentials are not configured and change no payment status.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.integrations.razorpay import client as razorpay_client_module
from app.integrations.razorpay.client import (
    RazorpayClientError,
    RazorpayNotFoundError,
)
from app.models.base import as_utc, utcnow
from app.models.transaction import PaymentStatus, Transaction, TransactionSource
from app.services.audit_service import record_audit
from app.services.failure import normalize_code
from app.services.normalization import normalize_payment_method
from app.services.recovery_service import sync_workflows_after_transaction_change
from app.services.status_machine import InvalidStatusTransition
from app.services.transaction_service import (
    TransactionRuleError,
    apply_status_update,
    create_transaction_record,
)

_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _notes_local_order_id(notes: Any) -> str | None:
    """Return the local order id stored in payment link notes, if valid."""
    if not isinstance(notes, dict):
        return None
    raw = notes.get("recoverai_order_id")
    if isinstance(raw, str):
        candidate = raw.strip()
        if candidate and _ID_RE.match(candidate):
            return candidate
    return None

PROVIDER_STATUS_MAP: dict[str, str] = {
    "captured": PaymentStatus.SUCCEEDED.value,
    "failed": PaymentStatus.FAILED.value,
    "authorized": PaymentStatus.PENDING.value,
    "created": PaymentStatus.PENDING.value,
    "refunded": PaymentStatus.REFUNDED.value,
}

DEFAULT_SYNC_WINDOW_DAYS = 7
MAX_SYNC_COUNT = 100


class PaymentSyncError(RuntimeError):
    """Base error for payment synchronization."""


class PaymentSyncValidationError(ValueError):
    """Provider data does not match the local payment or is invalid."""


class PaymentSyncConflictError(PaymentSyncError):
    """The provider status would break the payment state machine."""


class PaymentSyncProviderError(PaymentSyncError):
    """The Razorpay API failed."""


class PaymentSyncNotFoundError(LookupError):
    """The local transaction or provider payment does not exist."""


def _now(now: datetime | None) -> datetime:
    return as_utc(now) or utcnow()


def _parse_provider_timestamp(value: Any, now: datetime) -> datetime:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        seconds = int(value / 1000) if value > 10_000_000_000 else int(value)
        try:
            parsed = datetime.fromtimestamp(seconds, tz=timezone.utc)
            return min(parsed, now)
        except (OverflowError, OSError, ValueError):
            return now
    return now


def _validate_payment_entity(entity: Any) -> dict[str, Any]:
    if not isinstance(entity, dict):
        raise PaymentSyncValidationError("Provider payment entity must be an object.")
    if entity.get("mock") is True or entity.get("verified") is False:
        raise PaymentSyncValidationError("Mock payment data cannot verify a real payment.")
    if entity.get("entity") not in (None, "payment"):
        raise PaymentSyncValidationError("Provider entity is not a payment.")
    payment_id = entity.get("id")
    if not isinstance(payment_id, str) or not _ID_RE.match(payment_id.strip()):
        raise PaymentSyncValidationError("Provider payment id is missing or invalid.")
    amount = entity.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0 or amount > 10**12:
        raise PaymentSyncValidationError("Provider payment amount is missing or invalid.")
    currency = str(entity.get("currency") or "").strip().upper()
    if currency != "INR":
        raise PaymentSyncValidationError(
            f"Unsupported provider currency '{currency}'. Only INR is supported."
        )
    order_id = entity.get("order_id")
    if order_id is not None:
        if not isinstance(order_id, str) or not _ID_RE.match(order_id.strip()):
            raise PaymentSyncValidationError("Provider order_id is invalid.")
        order_id = order_id.strip()
    notes = entity.get("notes") if isinstance(entity.get("notes"), dict) else {}
    # Payment links use Razorpay's internal order id on the payment entity.
    # Prefer the local order id recorded in the link notes when present.
    order_id = _notes_local_order_id(notes) or order_id
    provider_status = str(entity.get("status") or "").strip().lower()
    if provider_status not in PROVIDER_STATUS_MAP:
        raise PaymentSyncValidationError(
            f"Unsupported provider payment status '{provider_status or 'missing'}'."
        )
    return {
        "payment_id": payment_id.strip(),
        "amount_paise": amount,
        "currency": currency,
        "order_id": order_id,
        "provider_status": provider_status,
        "target_status": PROVIDER_STATUS_MAP[provider_status],
        "error_code": normalize_code(entity.get("error_code") or None),
        "error_description": (
            str(entity.get("error_description")).strip()[:255]
            if entity.get("error_description")
            else None
        ),
        "payment_method": entity.get("method"),
        "email": entity.get("email"),
        "contact": entity.get("contact"),
        "created_at": entity.get("created_at"),
        "notes": notes,
    }


def _audit_sync(
    db: Session,
    *,
    transaction_id: int | None,
    previous_state: str | None,
    new_state: str | None,
    provider_status: str | None,
    created: bool,
    source: str,
    amount_paise: int | None,
    now: datetime,
    decision_reason: str | None = None,
) -> None:
    record_audit(
        db,
        transaction_id=transaction_id,
        actor_type="system",
        event_type="razorpay_payment_synced",
        previous_state=previous_state,
        new_state=new_state,
        decision_reason=decision_reason
        or (
            "Payment status reconciled from Razorpay Test Mode API "
            f"(provider status: {provider_status or 'unknown'}; reconciliation, not a signed webhook)."
            if source == "reconciliation"
            else "Payment status verified with Razorpay Test Mode API "
            f"(provider status: {provider_status or 'unknown'})."
        ),
        policy_result="synced",
        metadata={
            "provider": "razorpay",
            "mode": "razorpay_test",
            "simulated": False,
            "provider_status": provider_status,
            "created": created,
            "source": source,
            "reconciliation": source == "reconciliation",
            "amount_paise": amount_paise,
        },
        created_at=now,
    )


def sync_payment_with_entity(
    db: Session,
    entity: dict[str, Any],
    *,
    client,
    now: datetime | None = None,
    source: str = "sync",
    commit: bool = False,
    local_order_id: str | None = None,
) -> dict[str, Any]:
    """Create or update the local transaction from a verified payment entity."""
    timestamp = _now(now)
    if client is None or getattr(client, "simulated", True) or getattr(client, "mode", "mock") != "razorpay_test":
        raise PaymentSyncValidationError(
            "Only verified Razorpay Test Mode provider data can update a payment status."
        )
    parsed = _validate_payment_entity(entity)
    if local_order_id is not None:
        if not isinstance(local_order_id, str) or not _ID_RE.match(local_order_id.strip()):
            raise PaymentSyncValidationError("Local order_id is invalid.")
        parsed["order_id"] = local_order_id.strip()

    existing = (
        db.execute(
            select(Transaction).where(Transaction.payment_id == parsed["payment_id"])
        )
        .scalar_one_or_none()
    )

    if existing is not None:
        if int(existing.amount_paise) != parsed["amount_paise"]:
            raise PaymentSyncValidationError(
                "Provider payment amount does not match the local transaction amount."
            )
        if existing.currency != parsed["currency"]:
            raise PaymentSyncValidationError(
                "Provider payment currency does not match the local transaction currency."
            )
        if parsed["order_id"] is not None and parsed["order_id"] != existing.order_id:
            raise PaymentSyncValidationError(
                "Provider order_id does not match the local transaction order_id."
            )
        previous = existing.payment_status
        target = PaymentStatus(parsed["target_status"])
        try:
            apply_status_update(
                existing,
                target,
                failure_code=parsed["error_code"] if target == PaymentStatus.FAILED else None,
                failure_description=(
                    parsed["error_description"] if target == PaymentStatus.FAILED else None
                ),
                now=timestamp,
            )
        except InvalidStatusTransition as exc:
            raise PaymentSyncConflictError(str(exc)) from exc
        except TransactionRuleError as exc:
            raise PaymentSyncValidationError(str(exc)) from exc
        changed = previous != existing.payment_status
        if changed:
            sync_workflows_after_transaction_change(db, existing, previous, now=timestamp)
            _audit_sync(
                db,
                transaction_id=existing.id,
                previous_state=previous,
                new_state=existing.payment_status,
                provider_status=parsed["provider_status"],
                created=False,
                source=source,
                amount_paise=existing.amount_paise,
                now=timestamp,
            )
            db.flush()
        if commit:
            db.commit()
            db.refresh(existing)
        return {
            "transaction_id": existing.id,
            "payment_id": existing.payment_id,
            "order_id": existing.order_id,
            "mode": "razorpay_test",
            "provider": "razorpay",
            "simulated": False,
            "verified": True,
            "applied": True,
            "verified_status": True,
            "provider_status": parsed["provider_status"],
            "previous_status": previous,
            "new_status": existing.payment_status,
            "changed": changed,
            "created": False,
            "success_verified": existing.payment_status == PaymentStatus.SUCCEEDED.value,
            "message": (
                f"Transaction {existing.id} updated from '{previous}' to '{existing.payment_status}'."
                if changed
                else f"Transaction {existing.id} unchanged: already '{existing.payment_status}'."
            ),
        }

    # Create a new attempt from verified provider data.
    if parsed["order_id"]:
        max_stmt = select(func.max(Transaction.attempt_number)).where(
            Transaction.order_id == parsed["order_id"]
        )
    else:
        max_stmt = select(func.max(Transaction.attempt_number)).where(
            Transaction.payment_id == parsed["payment_id"]
        )
    max_attempt = db.execute(max_stmt).scalar_one()
    next_attempt = int(max_attempt or 0) + 1
    order_id = parsed["order_id"] or parsed["payment_id"]

    email: str | None = None
    raw_email = parsed["email"]
    if isinstance(raw_email, str):
        candidate = raw_email.strip().lower()
        if len(candidate) <= 255 and _EMAIL_RE.match(candidate):
            email = candidate
    customer_email = email or f"{parsed['payment_id'].lower()}@customer.razorpay.test"
    raw_name = parsed["notes"].get("customer_name")
    customer_name = (
        raw_name.strip()[:120]
        if isinstance(raw_name, str) and raw_name.strip()
        else "Razorpay Customer"
    )
    method: str | None
    try:
        method = normalize_payment_method(parsed["payment_method"], strict=False)
    except ValueError:
        method = None
    created_at = _parse_provider_timestamp(parsed["created_at"], timestamp)
    max_existing = db.execute(
        select(func.max(Transaction.created_at)).where(Transaction.order_id == order_id)
    ).scalar_one()
    max_dt = as_utc(max_existing)
    if max_dt is not None and created_at <= max_dt:
        created_at = max_dt + timedelta(microseconds=1)
    target = PaymentStatus(parsed["target_status"])

    txn = create_transaction_record(
        db,
        payment_id=parsed["payment_id"],
        order_id=order_id,
        customer_email=customer_email,
        customer_name=customer_name,
        amount_paise=parsed["amount_paise"],
        currency=parsed["currency"],
        payment_status=target,
        payment_method=method,
        failure_code=parsed["error_code"] if target == PaymentStatus.FAILED else None,
        failure_description=(
            parsed["error_description"] if target == PaymentStatus.FAILED else None
        ),
        attempt_number=next_attempt,
        created_at=created_at,
        source=TransactionSource.RAZORPAY_TEST.value,
        is_synthetic=False,
        commit=False,
    )
    db.flush()
    sync_workflows_after_transaction_change(db, txn, None, now=timestamp)
    _audit_sync(
        db,
        transaction_id=txn.id,
        previous_state=None,
        new_state=txn.payment_status,
        provider_status=parsed["provider_status"],
        created=True,
        source=source,
        amount_paise=txn.amount_paise,
        now=timestamp,
    )
    db.flush()
    if commit:
        db.commit()
        db.refresh(txn)
    return {
        "transaction_id": txn.id,
        "payment_id": txn.payment_id,
        "order_id": txn.order_id,
        "mode": "razorpay_test",
        "provider": "razorpay",
        "simulated": False,
        "verified": True,
        "applied": True,
        "verified_status": True,
        "provider_status": parsed["provider_status"],
        "previous_status": None,
        "new_status": txn.payment_status,
        "changed": True,
        "created": True,
        "success_verified": txn.payment_status == PaymentStatus.SUCCEEDED.value,
        "message": f"Transaction {txn.id} created with status '{txn.payment_status}'.",
    }


def _mock_sync_result(txn: Transaction | None, reason: str) -> dict[str, Any]:
    base: dict[str, Any] = {
        "mode": "mock",
        "provider": "razorpay_mock",
        "simulated": True,
        "verified": False,
        "applied": False,
        "verified_status": False,
        "provider_status": None,
        "changed": False,
        "created": False,
        "success_verified": False,
        "message": (
            "Razorpay Test Mode credentials are not configured. The labelled mock adapter "
            "cannot verify real payment status, so no payment status was changed. "
            "Set RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET to enable verification."
        ),
        "reason": reason,
    }
    if txn is not None:
        base.update(
            {
                "transaction_id": txn.id,
                "payment_id": txn.payment_id,
                "order_id": txn.order_id,
                "previous_status": txn.payment_status,
                "new_status": txn.payment_status,
            }
        )
    return base


def sync_transaction(
    db: Session,
    transaction_id: int,
    *,
    client=None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Retrieve a payment from Razorpay and verify/synchronize its status."""
    txn = db.get(Transaction, transaction_id)
    if txn is None:
        raise PaymentSyncNotFoundError(f"Transaction {transaction_id} not found")
    timestamp = _now(now)
    razorpay = client or razorpay_client_module.build_razorpay_client()

    if razorpay.simulated or getattr(razorpay, "mode", "mock") != "razorpay_test":
        result = _mock_sync_result(txn, "credentials_not_configured")
        record_audit(
            db,
            transaction_id=txn.id,
            actor_type="system",
            event_type="razorpay_sync_skipped",
            previous_state=txn.payment_status,
            new_state=txn.payment_status,
            decision_reason="Razorpay Test Mode credentials are not configured; status was not verified.",
            policy_result="skipped",
            metadata={
                "provider": getattr(razorpay, "provider", "razorpay_mock"),
                "mode": getattr(razorpay, "mode", "mock"),
                "simulated": True,
            },
            created_at=timestamp,
        )
        db.commit()
        return result

    try:
        payment = razorpay.fetch_payment(txn.payment_id)
    except RazorpayNotFoundError as exc:
        raise PaymentSyncNotFoundError("Payment not found on Razorpay.") from exc
    except RazorpayClientError as exc:
        raise PaymentSyncProviderError(str(exc)) from exc

    result = sync_payment_with_entity(
        db,
        payment,
        client=razorpay,
        now=timestamp,
        source="single_sync",
        commit=False,
    )
    db.commit()
    return result


def full_sync(
    db: Session,
    *,
    client=None,
    from_ts: int | None = None,
    to_ts: int | None = None,
    count: int = MAX_SYNC_COUNT,
    skip: int = 0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Fetch payments from Razorpay and reconcile them with local transactions."""
    timestamp = _now(now)
    if count < 1 or count > MAX_SYNC_COUNT:
        raise PaymentSyncValidationError(f"count must be between 1 and {MAX_SYNC_COUNT}.")
    if skip < 0:
        raise PaymentSyncValidationError("skip must be zero or greater.")
    if to_ts is None:
        to_ts = int(timestamp.timestamp())
    if from_ts is None:
        from_ts = int((timestamp - timedelta(days=DEFAULT_SYNC_WINDOW_DAYS)).timestamp())
    if from_ts < 0 or to_ts < from_ts:
        raise PaymentSyncValidationError("Invalid sync time range.")

    razorpay = client or razorpay_client_module.build_razorpay_client()

    if razorpay.simulated or getattr(razorpay, "mode", "mock") != "razorpay_test":
        summary = {
            "mode": "mock",
            "provider": getattr(razorpay, "provider", "razorpay_mock"),
            "configured": False,
            "simulated": True,
            "verified": False,
            "applied": False,
            "fetched": 0,
            "created": 0,
            "updated": 0,
            "unchanged": 0,
            "skipped": 0,
            "errors": [],
            "from_ts": from_ts,
            "to_ts": to_ts,
            "count": count,
            "skip": skip,
            "message": (
                "Razorpay Test Mode credentials are not configured. The mock adapter "
                "is active and no payment statuses were changed. Set RAZORPAY_KEY_ID "
                "and RAZORPAY_KEY_SECRET to enable full synchronization."
            ),
        }
        record_audit(
            db,
            transaction_id=None,
            actor_type="system",
            event_type="razorpay_sync_skipped",
            previous_state=None,
            new_state=None,
            decision_reason="Full sync skipped: Razorpay Test Mode credentials are not configured.",
            policy_result="skipped",
            metadata={"mode": "mock", "simulated": True},
            created_at=timestamp,
        )
        db.commit()
        return summary

    try:
        response = razorpay.fetch_payments(
            from_ts=from_ts, to_ts=to_ts, count=count, skip=skip
        )
    except RazorpayClientError as exc:
        raise PaymentSyncProviderError(str(exc)) from exc

    items = response.get("items")
    if not isinstance(items, list):
        raise PaymentSyncProviderError("Razorpay payments response is invalid.")

    created = updated = unchanged = 0
    errors: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []

    for item in items:
        payment_id = item.get("id") if isinstance(item, dict) else None
        try:
            result = sync_payment_with_entity(
                db,
                item,
                client=razorpay,
                now=timestamp,
                source="full_sync",
                commit=False,
            )
            if result["created"]:
                created += 1
            elif result["changed"]:
                updated += 1
            else:
                unchanged += 1
            results.append(result)
        except (PaymentSyncValidationError, PaymentSyncConflictError) as exc:
            errors.append({"payment_id": payment_id, "error": str(exc)})
        except TransactionRuleError as exc:
            errors.append({"payment_id": payment_id, "error": str(exc)})

    summary = {
        "mode": "razorpay_test",
        "provider": "razorpay",
        "configured": True,
        "simulated": False,
        "verified": True,
        "applied": True,
        "fetched": len(items),
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "skipped": len(errors),
        "errors": errors,
        "results": results,
        "from_ts": from_ts,
        "to_ts": to_ts,
        "count": count,
        "skip": skip,
        "message": (
            f"Fetched {len(items)} payment(s): {created} created, {updated} updated, "
            f"{unchanged} unchanged, {len(errors)} with errors."
        ),
    }
    record_audit(
        db,
        transaction_id=None,
        actor_type="system",
        event_type="razorpay_sync_completed",
        previous_state=None,
        new_state=None,
        decision_reason=summary["message"],
        policy_result="synced",
        metadata={
            "provider": "razorpay",
            "mode": "razorpay_test",
            "fetched": len(items),
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "skipped": len(errors),
            "from_ts": from_ts,
            "to_ts": to_ts,
            "count": count,
            "skip": skip,
        },
        created_at=timestamp,
    )
    db.commit()
    return summary


__all__ = [
    "DEFAULT_SYNC_WINDOW_DAYS",
    "MAX_SYNC_COUNT",
    "PROVIDER_STATUS_MAP",
    "PaymentSyncConflictError",
    "PaymentSyncError",
    "PaymentSyncNotFoundError",
    "PaymentSyncProviderError",
    "PaymentSyncValidationError",
    "full_sync",
    "sync_payment_with_entity",
    "sync_transaction",
]
