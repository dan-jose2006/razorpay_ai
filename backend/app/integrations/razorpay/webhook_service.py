"""Idempotent Razorpay webhook processing and payment synchronization.

Concurrency model
-----------------
1. The event row is inserted and committed first. The unique constraint on
   ``(provider, provider_event_id)`` makes this insert an atomic claim. When two
   requests arrive at the same time, only one insert succeeds. The other gets an
   integrity error, rolls back, reads the existing event, and returns a
   duplicate response without touching transactions.
2. Only the request that claimed the event processes the payment update.
3. Processing failures are recorded on the event row (status ``failed`` plus
   ``last_error``) so the audit trail is preserved and retries stay safe.

Signature behavior
------------------
- When ``RAZORPAY_WEBHOOK_SECRET`` is configured, requests must have a valid
  ``X-Razorpay-Signature`` HMAC. Verified events are stored with provider
  ``razorpay`` and transactions get source ``razorpay_test``.
- When no secret is configured, events are NOT authenticated. They are
  processed through a clearly labelled mock path: provider ``razorpay_mock``,
  source ``razorpay_mock``, ``is_synthetic = true``. Never present these as
  verified Razorpay events.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.integrations.razorpay.events import (
    SUPPORTED_EVENT_TYPES,
    SUPPORTED_PAYMENT_LINK_EVENT_TYPES,
    ParsedPaymentEvent,
    ParsedPaymentLinkEvent,
    extract_payment_link_event,
    RazorpayEventValidationError,
    RazorpayPayloadError,
    RazorpaySignatureError,
    extract_event_identity,
    parse_payment_event,
    verify_razorpay_signature,
)
from app.models.base import as_utc, utcnow
from app.models.payment_link import PaymentLink
from app.models.transaction import PaymentStatus, Transaction, TransactionSource
from app.models.webhook_event import WebhookEvent
from app.services.audit_service import record_audit
from app.services.checkout_service import mark_checkout_recovered_for_order
from app.services.recovery_service import sync_workflows_after_transaction_change
from app.services.status_machine import InvalidStatusTransition
from app.services.transaction_service import (
    TransactionRuleError,
    apply_status_update,
    create_transaction_record,
)


@dataclass
class WebhookOutcome:
    provider: str
    provider_event_id: str
    event_type: str
    processing_status: str
    duplicate: bool
    signature_verified: bool
    transaction_id: int | None
    message: str
    payment_link_id: str | None = None


class WebhookConflictError(Exception):
    """Event is valid, but the payment status transition is not allowed."""


def _duplicate_message(event: WebhookEvent) -> str:
    if event.processing_status == "processed":
        return "Duplicate event ignored: already processed."
    if event.processing_status == "failed":
        return (
            "Duplicate event ignored: first processing failed "
            f"({event.last_error or 'unknown error'})."
        )
    if event.processing_status == "ignored":
        return "Duplicate event ignored: event type is not processed."
    return f"Duplicate event ignored: event is already recorded with status '{event.processing_status}'."


def _mark_event_failed(db: Session, event_db_id: int, error: str) -> None:
    """Undo partial payment changes, then record the failure on the event row."""
    db.rollback()
    event = db.get(WebhookEvent, event_db_id)
    if event is None:
        return
    event.processing_status = "failed"
    event.last_error = error[:500]
    event.processed_at = utcnow()
    db.commit()


def _sync_payment_event(
    db: Session,
    parsed: ParsedPaymentEvent,
    *,
    source: str,
    is_synthetic: bool,
    now: datetime,
) -> tuple[int, str]:
    existing = db.execute(
        select(Transaction).where(Transaction.payment_id == parsed.payment_id)
    ).scalar_one_or_none()

    if existing is None:
        max_attempt = db.execute(
            select(func.max(Transaction.attempt_number)).where(
                Transaction.order_id == parsed.order_id
            )
        ).scalar_one()
        next_attempt = int(max_attempt or 0) + 1
        customer_email = (
            parsed.customer_email or f"{parsed.payment_id.lower()}@customer.razorpay.test"
        )
        customer_name = parsed.customer_name or "Razorpay Customer"
        created_at = as_utc(parsed.occurred_at) or now
        if created_at > now:
            created_at = now
        # Keep a new attempt after older attempts of the same order, even when
        # the provider timestamp is only second-precision.
        max_existing = db.execute(
            select(func.max(Transaction.created_at)).where(
                Transaction.order_id == parsed.order_id
            )
        ).scalar_one()
        max_dt = as_utc(max_existing)
        if max_dt is not None and created_at <= max_dt:
            created_at = max_dt + timedelta(microseconds=1)
        txn = create_transaction_record(
            db,
            payment_id=parsed.payment_id,
            order_id=parsed.order_id,
            customer_email=customer_email,
            customer_name=customer_name,
            amount_paise=parsed.amount_paise,
            currency=parsed.currency,
            payment_status=parsed.target_status,
            payment_method=parsed.payment_method,
            failure_code=parsed.failure_code,
            failure_description=parsed.failure_description,
            attempt_number=next_attempt,
            created_at=created_at,
            source=source,
            is_synthetic=is_synthetic,
            commit=False,
        )
        db.flush()
        sync_workflows_after_transaction_change(db, txn, None, now=now)
        if txn.payment_status == PaymentStatus.SUCCEEDED.value:
            mark_checkout_recovered_for_order(
                db, txn.order_id, paid_at=created_at, commit=False
            )
        return txn.id, f"Transaction {txn.id} created with status '{txn.payment_status}'."

    before = existing.payment_status
    apply_status_update(
        existing,
        parsed.target_status,
        failure_code=parsed.failure_code,
        failure_description=parsed.failure_description,
        now=now,
    )
    db.flush()
    if before != existing.payment_status:
        sync_workflows_after_transaction_change(db, existing, before, now=now)
        if existing.payment_status == PaymentStatus.SUCCEEDED.value:
            mark_checkout_recovered_for_order(
                db, existing.order_id, paid_at=now, commit=False
            )
    if before == existing.payment_status:
        return existing.id, f"Transaction {existing.id} unchanged: already '{existing.payment_status}'."
    return existing.id, f"Transaction {existing.id} updated from '{before}' to '{existing.payment_status}'."


def _sync_payment_link_event(
    db: Session,
    link_event: ParsedPaymentLinkEvent,
    *,
    provider: str,
    source: str,
    is_synthetic: bool,
    now: datetime,
) -> tuple[int | None, str]:
    """Update the local payment link and process any captured payment."""
    link = db.execute(
        select(PaymentLink).where(
            PaymentLink.provider == provider,
            PaymentLink.provider_link_id == link_event.link_id,
        )
    ).scalar_one_or_none()
    if link is None:
        link = db.execute(
            select(PaymentLink).where(
                PaymentLink.provider_link_id == link_event.link_id
            )
        ).scalar_one_or_none()

    txn_id: int | None = None
    message: str
    if link_event.payment is not None:
        txn_id, message = _sync_payment_event(
            db,
            link_event.payment,
            source=source,
            is_synthetic=is_synthetic,
            now=now,
        )
    else:
        message = (
            f"Payment link {link_event.link_id} status '{link_event.link_status}' recorded. "
            "No payment entity was included, so no transaction status was changed."
        )

    if link is not None:
        previous = link.status
        link.status = link_event.link_status
        link.updated_at = now
        if link_event.link_status == "paid":
            link.paid_at = now
        elif link_event.link_status == "cancelled":
            link.cancelled_at = now
        elif link_event.link_status == "expired":
            link.expired_at = now
        if link_event.payment is not None:
            link.payment_id = link_event.payment.payment_id
        if link.transaction_id is None and txn_id is not None:
            link.transaction_id = txn_id
        link.provider_payload = {
            "last_event_id": link_event.provider_event_id,
            "last_event_type": link_event.event_type,
            "link_status": link_event.link_status,
        }
        record_audit(
            db,
            transaction_id=link.transaction_id or txn_id,
            actor_type="system",
            event_type=f"payment_link_{link_event.link_status}",
            previous_state=previous,
            new_state=link.status,
            decision_reason=message,
            policy_result="synced",
            metadata={
                "payment_link_id": link.id,
                "provider": provider,
                "provider_link_id": link_event.link_id,
                "event_type": link_event.event_type,
                "provider_event_id": link_event.provider_event_id,
                "payment_transaction_id": txn_id,
                "signature_verified": not is_synthetic,
                "simulated": is_synthetic,
            },
            created_at=now,
        )
    else:
        record_audit(
            db,
            transaction_id=txn_id,
            actor_type="system",
            event_type=f"payment_link_{link_event.link_status}",
            previous_state=None,
            new_state=link_event.link_status,
            decision_reason=message,
            policy_result="synced",
            metadata={
                "provider": provider,
                "provider_link_id": link_event.link_id,
                "unmatched_local_link": True,
                "event_type": link_event.event_type,
                "provider_event_id": link_event.provider_event_id,
                "simulated": is_synthetic,
            },
            created_at=now,
        )
    db.flush()
    return txn_id, message


def handle_razorpay_webhook(
    db: Session,
    *,
    raw_body: bytes,
    signature: str | None = None,
    header_event_id: str | None = None,
    secret: str | None = None,
) -> WebhookOutcome:
    if not raw_body:
        raise RazorpayPayloadError("Webhook request body is empty.")

    webhook_secret = settings.razorpay_webhook_secret if secret is None else secret
    if webhook_secret:
        if not verify_razorpay_signature(raw_body, signature, webhook_secret):
            raise RazorpaySignatureError("Invalid or missing Razorpay webhook signature.")
        verified = True
        provider = "razorpay"
        source = TransactionSource.RAZORPAY_TEST.value
        is_synthetic = False
    else:
        verified = False
        provider = "razorpay_mock"
        source = TransactionSource.RAZORPAY_MOCK.value
        is_synthetic = True

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RazorpayPayloadError("Webhook body must be valid UTF-8 JSON.") from exc

    provider_event_id, event_type = extract_event_identity(payload, header_event_id)
    now = utcnow()

    # Atomic claim: commit the event row before processing any payment change.
    event = WebhookEvent(
        provider=provider,
        provider_event_id=provider_event_id,
        event_type=event_type,
        payload=payload,
        processing_status="processing",
        signature_verified=verified,
        received_at=now,
    )
    db.add(event)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.execute(
            select(WebhookEvent).where(
                WebhookEvent.provider == provider,
                WebhookEvent.provider_event_id == provider_event_id,
            )
        ).scalar_one_or_none()
        if existing is None:
            raise
        return WebhookOutcome(
            provider=existing.provider,
            provider_event_id=existing.provider_event_id,
            event_type=existing.event_type,
            processing_status=existing.processing_status,
            duplicate=True,
            signature_verified=existing.signature_verified,
            transaction_id=None,
            message=_duplicate_message(existing),
        )

    event_db_id = event.id

    if event_type in SUPPORTED_PAYMENT_LINK_EVENT_TYPES:
        try:
            link_event = extract_payment_link_event(payload, event_type, provider_event_id)
        except RazorpayEventValidationError as exc:
            _mark_event_failed(db, event_db_id, str(exc))
            raise
        if link_event is None:
            event.processing_status = "ignored"
            event.processed_at = now
            db.commit()
            return WebhookOutcome(
                provider=provider,
                provider_event_id=provider_event_id,
                event_type=event_type,
                processing_status="ignored",
                duplicate=False,
                signature_verified=verified,
                transaction_id=None,
                message=f"Event type '{event_type}' has no payment link entity and was ignored.",
            )
        try:
            txn_id, message = _sync_payment_link_event(
                db,
                link_event,
                provider=provider,
                source=source,
                is_synthetic=is_synthetic,
                now=now,
            )
        except InvalidStatusTransition as exc:
            _mark_event_failed(db, event_db_id, str(exc))
            raise WebhookConflictError(str(exc)) from exc
        except TransactionRuleError as exc:
            _mark_event_failed(db, event_db_id, str(exc))
            raise RazorpayEventValidationError(
                [{"field": "payment", "message": str(exc)}]
            ) from exc
        except Exception as exc:
            _mark_event_failed(
                db, event_db_id, f"Unexpected processing error: {type(exc).__name__}: {exc}"
            )
            raise
        event.processing_status = "processed"
        event.processed_at = utcnow()
        event.last_error = None
        db.commit()
        return WebhookOutcome(
            provider=provider,
            provider_event_id=provider_event_id,
            event_type=event_type,
            processing_status="processed",
            duplicate=False,
            signature_verified=verified,
            transaction_id=txn_id,
            message=message,
            payment_link_id=link_event.link_id,
        )

    if event_type not in SUPPORTED_EVENT_TYPES:
        event.processing_status = "ignored"
        event.processed_at = now
        db.commit()
        return WebhookOutcome(
            provider=provider,
            provider_event_id=provider_event_id,
            event_type=event_type,
            processing_status="ignored",
            duplicate=False,
            signature_verified=verified,
            transaction_id=None,
            message=f"Event type '{event_type}' is not processed in Phase 2.",
        )

    try:
        parsed = parse_payment_event(payload, event_type, provider_event_id)
    except RazorpayEventValidationError as exc:
        _mark_event_failed(db, event_db_id, str(exc))
        raise

    try:
        transaction_id, message = _sync_payment_event(
            db, parsed, source=source, is_synthetic=is_synthetic, now=now
        )
    except InvalidStatusTransition as exc:
        _mark_event_failed(db, event_db_id, str(exc))
        raise WebhookConflictError(str(exc)) from exc
    except TransactionRuleError as exc:
        _mark_event_failed(db, event_db_id, str(exc))
        raise RazorpayEventValidationError(
            [{"field": "payment", "message": str(exc)}]
        ) from exc
    except Exception as exc:
        _mark_event_failed(
            db, event_db_id, f"Unexpected processing error: {type(exc).__name__}: {exc}"
        )
        raise

    event.processing_status = "processed"
    event.processed_at = utcnow()
    event.last_error = None
    db.commit()

    return WebhookOutcome(
        provider=provider,
        provider_event_id=provider_event_id,
        event_type=event_type,
        processing_status="processed",
        duplicate=False,
        signature_verified=verified,
        transaction_id=transaction_id,
        message=message,
        payment_link_id=None,
    )
