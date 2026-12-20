"""Payment Link service (Phase 6).

Creates Razorpay Test Mode payment links, or clearly labelled mock links when
Test Mode credentials are not configured. Links are never created for orders
that already have a verified success or are cancelled/refunded.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.integrations.razorpay import client as razorpay_client_module
from app.integrations.razorpay.client import RazorpayClientError
from app.models.base import as_utc, utcnow
from app.models.payment_link import OPEN_LINK_STATUSES, PaymentLink, PaymentLinkStatus
from app.models.transaction import PaymentStatus, Transaction
from app.services.audit_service import record_audit

_PROVIDER_LINK_STATUSES = {
    "created": PaymentLinkStatus.CREATED.value,
    "issued": PaymentLinkStatus.ISSUED.value,
    "partially_paid": PaymentLinkStatus.PARTIALLY_PAID.value,
    "paid": PaymentLinkStatus.PAID.value,
    "expired": PaymentLinkStatus.EXPIRED.value,
    "cancelled": PaymentLinkStatus.CANCELLED.value,
}


class PaymentLinkNotFoundError(LookupError):
    """The payment link, transaction or order does not exist."""


class PaymentLinkNotEligibleError(ValueError):
    """The order or transaction cannot receive a payment link."""


class PaymentLinkConflictError(RuntimeError):
    """The payment link state does not allow this operation."""


class PaymentLinkProviderError(RuntimeError):
    """The payment provider failed to create, read or cancel the link."""


def _now(now: datetime | None) -> datetime:
    return as_utc(now) or utcnow()


def normalize_provider_link_status(value: Any) -> str:
    text = str(value or "").strip().lower()
    return _PROVIDER_LINK_STATUSES.get(text, PaymentLinkStatus.CREATED.value)


def _timestamp_to_datetime(value: Any, fallback: datetime) -> datetime:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        seconds = int(value / 1000) if value > 10_000_000_000 else int(value)
        try:
            return datetime.fromtimestamp(seconds, tz=fallback.tzinfo)
        except (OverflowError, OSError, ValueError):
            return fallback
    return fallback


def _order_attempts(db: Session, order_id: str) -> list[Transaction]:
    return list(
        db.execute(
            select(Transaction)
            .where(Transaction.order_id == order_id)
            .order_by(Transaction.created_at.asc(), Transaction.id.asc())
        ).scalars()
    )


def get_payment_link(db: Session, link_id: int) -> PaymentLink:
    link = db.get(PaymentLink, link_id)
    if link is None:
        raise PaymentLinkNotFoundError(f"Payment link {link_id} not found")
    return link


def list_payment_links(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    transaction_id: int | None = None,
    order_id: str | None = None,
    status: str | None = None,
    provider: str | None = None,
) -> tuple[list[PaymentLink], int]:
    filters = []
    if transaction_id is not None:
        filters.append(PaymentLink.transaction_id == transaction_id)
    if order_id is not None:
        filters.append(PaymentLink.order_id == order_id)
    if status is not None:
        filters.append(PaymentLink.status == status)
    if provider is not None:
        filters.append(PaymentLink.provider == provider)

    count_stmt = select(func.count(PaymentLink.id))
    stmt = select(PaymentLink)
    for f in filters:
        count_stmt = count_stmt.where(f)
        stmt = stmt.where(f)
    total = int(db.execute(count_stmt).scalar_one())
    stmt = (
        stmt.order_by(PaymentLink.created_at.desc(), PaymentLink.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(db.execute(stmt).scalars()), total


def _resolve_target(
    db: Session,
    *,
    transaction_id: int | None,
    order_id: str | None,
) -> tuple[Transaction, str]:
    txn: Transaction | None = None
    if transaction_id is not None:
        txn = db.get(Transaction, transaction_id)
        if txn is None:
            raise PaymentLinkNotFoundError(f"Transaction {transaction_id} not found")
        if order_id is not None and order_id.strip() != txn.order_id:
            raise PaymentLinkNotEligibleError(
                "The provided order_id does not match the transaction order."
            )
        resolved_order_id = txn.order_id
    elif order_id is not None and order_id.strip():
        resolved_order_id = order_id.strip()
        attempts = _order_attempts(db, resolved_order_id)
        if not attempts:
            raise PaymentLinkNotFoundError(f"Order '{resolved_order_id}' not found")
        # Prefer the latest failed attempt; otherwise the latest attempt.
        failed = [a for a in attempts if a.payment_status == PaymentStatus.FAILED.value]
        txn = failed[-1] if failed else attempts[-1]
    else:
        raise PaymentLinkNotEligibleError(
            "Provide transaction_id or order_id to create a payment link."
        )

    attempts = _order_attempts(db, resolved_order_id)
    if any(a.payment_status == PaymentStatus.SUCCEEDED.value for a in attempts):
        raise PaymentLinkNotEligibleError(
            "A verified successful payment exists for this order. A new payment link is not allowed."
        )
    latest_status = attempts[-1].payment_status if attempts else txn.payment_status
    if latest_status in {PaymentStatus.CANCELLED.value, PaymentStatus.REFUNDED.value}:
        raise PaymentLinkNotEligibleError(
            "The order is cancelled or refunded. A payment link is not allowed."
        )
    if txn.payment_status not in {
        PaymentStatus.FAILED.value,
        PaymentStatus.PENDING.value,
        PaymentStatus.CREATED.value,
    }:
        raise PaymentLinkNotEligibleError(
            f"Transaction status '{txn.payment_status}' is not eligible for a payment link."
        )
    return txn, resolved_order_id


def create_payment_link(
    db: Session,
    *,
    transaction_id: int | None = None,
    order_id: str | None = None,
    recovery_action_id: int | None = None,
    description: str | None = None,
    reuse_existing: bool = False,
    source: str = "api",
    client=None,
    now: datetime | None = None,
    commit: bool = False,
) -> PaymentLink:
    """Create (or reuse) a payment link for an unpaid order."""
    timestamp = _now(now)
    txn, resolved_order_id = _resolve_target(
        db, transaction_id=transaction_id, order_id=order_id
    )
    razorpay = client or razorpay_client_module.build_razorpay_client()

    existing = (
        db.execute(
            select(PaymentLink)
            .where(
                PaymentLink.order_id == resolved_order_id,
                PaymentLink.provider == razorpay.provider,
                PaymentLink.status.in_(OPEN_LINK_STATUSES),
            )
            .order_by(PaymentLink.created_at.desc(), PaymentLink.id.desc())
        )
        .scalars()
        .first()
    )
    if existing is not None:
        if reuse_existing:
            return existing
        raise PaymentLinkConflictError(
            f"An open payment link (id={existing.id}) already exists for this order."
        )

    customer = txn.customer
    description_text = (description or f"Payment for order {resolved_order_id}").strip()[:255]
    payload: dict[str, Any] = {
        "amount": int(txn.amount_paise),
        "currency": txn.currency,
        "accept_partial": False,
        "reference_id": resolved_order_id[:64],
        "description": description_text,
        "customer": {
            "name": customer.name if customer else "Customer",
            "email": customer.email if customer else "",
        },
        "notify": {"email": False, "sms": False},
        "reminder_enable": False,
        "notes": {
            "recoverai_transaction_id": str(txn.id),
            "recoverai_order_id": resolved_order_id,
            "recoverai_source": source[:60],
        },
    }

    try:
        data = razorpay.create_payment_link(payload)
    except RazorpayClientError as exc:
        raise PaymentLinkProviderError(str(exc)) from exc

    provider_link_id = str(data.get("id") or "")[:64]
    short_url = str(data.get("short_url") or "")
    if not provider_link_id or not short_url:
        raise PaymentLinkProviderError(
            "Payment provider response is missing the payment link id or URL."
        )

    status = normalize_provider_link_status(data.get("status"))
    link = PaymentLink(
        transaction_id=txn.id,
        recovery_action_id=recovery_action_id,
        order_id=resolved_order_id,
        provider=razorpay.provider,
        provider_link_id=provider_link_id,
        short_url=short_url[:500],
        reference_id=resolved_order_id[:64],
        amount_paise=int(data.get("amount") or txn.amount_paise),
        amount_paid_paise=int(data.get("amount_paid") or 0),
        currency=str(data.get("currency") or txn.currency).upper(),
        description=description_text,
        status=status,
        payment_id=None,
        is_simulated=bool(razorpay.simulated),
        provider_payload=data,
        created_at=timestamp,
        updated_at=timestamp,
        paid_at=None,
        cancelled_at=None,
        expired_at=None,
    )
    db.add(link)
    db.flush()
    record_audit(
        db,
        transaction_id=txn.id,
        actor_type="system",
        event_type="payment_link_created",
        previous_state=None,
        new_state=status,
        decision_reason=(
            f"Payment link created with provider '{razorpay.provider}'"
            + (" (simulated mock link)." if razorpay.simulated else " (Razorpay Test Mode).")
        ),
        policy_result="created",
        metadata={
            "payment_link_id": link.id,
            "provider": razorpay.provider,
            "provider_link_id": provider_link_id,
            "simulated": bool(razorpay.simulated),
            "order_id": resolved_order_id,
            "recovery_action_id": recovery_action_id,
            "amount_paise": link.amount_paise,
        },
        created_at=timestamp,
    )
    if commit:
        db.commit()
        db.refresh(link)
    return link


def cancel_payment_link(
    db: Session,
    link_id: int,
    *,
    actor: str = "human_operator",
    client=None,
    now: datetime | None = None,
) -> PaymentLink:
    link = get_payment_link(db, link_id)
    if link.status not in OPEN_LINK_STATUSES:
        raise PaymentLinkConflictError(
            "Only open payment links can be cancelled. "
            f"Current status is '{link.status}'."
        )
    timestamp = _now(now)
    razorpay = client or razorpay_client_module.build_razorpay_client()

    if not link.is_simulated:
        if razorpay.simulated:
            raise PaymentLinkProviderError(
                "This payment link belongs to Razorpay Test Mode, but Test Mode credentials "
                "are not configured now. Configure RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET."
            )
        try:
            razorpay.cancel_payment_link(link.provider_link_id)
        except RazorpayClientError as exc:
            raise PaymentLinkProviderError(str(exc)) from exc

    previous = link.status
    link.status = PaymentLinkStatus.CANCELLED.value
    link.cancelled_at = timestamp
    link.updated_at = timestamp
    record_audit(
        db,
        transaction_id=link.transaction_id,
        actor_type=actor,
        event_type="payment_link_cancelled",
        previous_state=previous,
        new_state=link.status,
        decision_reason="Payment link cancelled.",
        policy_result="cancelled",
        metadata={
            "payment_link_id": link.id,
            "provider": link.provider,
            "provider_link_id": link.provider_link_id,
            "simulated": bool(link.is_simulated),
        },
        created_at=timestamp,
    )
    db.commit()
    db.refresh(link)
    return link


def _extract_payment_id_from_link(data: dict) -> str | None:
    if isinstance(data.get("payment_id"), str) and data["payment_id"].strip():
        return data["payment_id"].strip()
    payments = data.get("payments")
    if isinstance(payments, list):
        for item in payments:
            if isinstance(item, str) and item.strip():
                return item.strip()
            if isinstance(item, dict):
                candidate = item.get("payment_id") or item.get("id")
                if isinstance(candidate, str) and candidate.strip():
                    status = str(item.get("status") or "").lower()
                    if not status or status == "captured":
                        return candidate.strip()
    return None


def sync_payment_link(
    db: Session,
    link_id: int,
    *,
    client=None,
    now: datetime | None = None,
    source: str = "payment_link_sync",
) -> tuple[PaymentLink, dict | None]:
    """Refresh a link from the provider and verify any captured payment."""
    from app.services.razorpay_sync_service import sync_payment_with_entity

    link = get_payment_link(db, link_id)
    timestamp = _now(now)
    razorpay = client or razorpay_client_module.build_razorpay_client()

    if link.provider != razorpay.provider:
        raise PaymentLinkProviderError(
            f"Payment link provider is '{link.provider}', but the active provider is "
            f"'{razorpay.provider}'. Configure the matching Razorpay Test Mode credentials."
        )

    try:
        data = razorpay.fetch_payment_link(link.provider_link_id)
    except RazorpayClientError as exc:
        raise PaymentLinkProviderError(str(exc)) from exc

    previous = link.status
    new_status = normalize_provider_link_status(data.get("status"))
    link.status = new_status
    link.amount_paid_paise = int(data.get("amount_paid") or link.amount_paid_paise or 0)
    link.provider_payload = data
    link.updated_at = timestamp
    if data.get("paid_at") is not None:
        link.paid_at = _timestamp_to_datetime(data.get("paid_at"), timestamp)
    if data.get("cancelled_at") is not None:
        link.cancelled_at = _timestamp_to_datetime(data.get("cancelled_at"), timestamp)
    if data.get("expired_at") is not None:
        link.expired_at = _timestamp_to_datetime(data.get("expired_at"), timestamp)
    if new_status == PaymentLinkStatus.PAID.value and link.paid_at is None:
        link.paid_at = timestamp

    payment_result: dict | None = None
    provider_payment_id = _extract_payment_id_from_link(data)
    if provider_payment_id:
        link.payment_id = provider_payment_id

    if new_status == PaymentLinkStatus.PAID.value and provider_payment_id:
        try:
            payment_data = razorpay.fetch_payment(provider_payment_id)
        except RazorpayClientError as exc:
            raise PaymentLinkProviderError(str(exc)) from exc
        payment_result = sync_payment_with_entity(
            db,
            payment_data,
            client=razorpay,
            now=timestamp,
            source=source,
            commit=False,
            local_order_id=link.order_id,
        )
    elif new_status == PaymentLinkStatus.PAID.value:
        # The provider confirms the link is paid, but no payment ID is present.
        # Do not mark a transaction as recovered without a verified payment.
        payment_result = {
            "verified": False,
            "applied": False,
            "message": (
                "Payment link is marked paid by the provider, but no payment ID was "
                "returned. The transaction was not changed."
            ),
        }

    record_audit(
        db,
        transaction_id=link.transaction_id,
        actor_type="system",
        event_type="payment_link_synced",
        previous_state=previous,
        new_state=link.status,
        decision_reason=(
            f"Payment link reconciled with provider '{link.provider}' "
            "(reconciliation, not a signed webhook)."
            if source == "reconciliation"
            else f"Payment link synchronized with provider '{link.provider}'."
        ),
        policy_result="synced",
        metadata={
            "payment_link_id": link.id,
            "provider": link.provider,
            "provider_status": data.get("status"),
            "payment_id": link.payment_id,
            "payment_result": payment_result,
            "source": source,
            "reconciliation": source == "reconciliation",
            "simulated": bool(link.is_simulated),
        },
        created_at=timestamp,
    )
    db.commit()
    db.refresh(link)
    return link, payment_result


__all__ = [
    "PaymentLinkConflictError",
    "PaymentLinkNotEligibleError",
    "PaymentLinkNotFoundError",
    "PaymentLinkProviderError",
    "cancel_payment_link",
    "create_payment_link",
    "get_payment_link",
    "list_payment_links",
    "normalize_provider_link_status",
    "sync_payment_link",
]
