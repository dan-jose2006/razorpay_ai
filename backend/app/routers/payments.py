"""Razorpay payment synchronization and Payment Link endpoints (Phase 6)."""

from __future__ import annotations

import math

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.payment_link import ALL_LINK_STATUSES
from app.schemas.payment import (
    FullSyncRequest,
    FullSyncResponse,
    PaymentLinkCancelRequest,
    PaymentLinkCreate,
    PaymentLinkListResponse,
    PaymentLinkOut,
    PaymentLinkSyncResponse,
    PaymentSyncResult,
)
from app.services.payment_link_service import (
    PaymentLinkConflictError,
    PaymentLinkNotEligibleError,
    PaymentLinkNotFoundError,
    PaymentLinkProviderError,
    cancel_payment_link,
    create_payment_link,
    get_payment_link,
    list_payment_links,
    sync_payment_link,
)
from app.services.razorpay_sync_service import (
    PaymentSyncConflictError,
    PaymentSyncNotFoundError,
    PaymentSyncProviderError,
    PaymentSyncValidationError,
    full_sync,
    sync_transaction,
)

payments_router = APIRouter(prefix="/payments", tags=["payments"])
payment_links_router = APIRouter(prefix="/payment-links", tags=["payment-links"])


# ----------------------------- Payments sync -----------------------------


@payments_router.post("/sync", response_model=FullSyncResponse)
def sync_all_payments(
    payload: FullSyncRequest | None = None,
    db: Session = Depends(get_db),
) -> FullSyncResponse:
    """Fetch recent Razorpay payments and reconcile local transaction statuses.

    With Test Mode credentials, the Razorpay API is used and only captured
    payments are stored as succeeded. Without credentials, the mock adapter
    reports what is missing and changes no payment status.
    """
    payload = payload or FullSyncRequest()
    try:
        result = full_sync(
            db,
            from_ts=payload.from_ts,
            to_ts=payload.to_ts,
            count=payload.count,
            skip=payload.skip,
        )
    except PaymentSyncValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PaymentSyncProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return FullSyncResponse(**result)


@payments_router.post("/{transaction_id}/sync", response_model=PaymentSyncResult)
def sync_one_transaction(
    transaction_id: int,
    db: Session = Depends(get_db),
) -> PaymentSyncResult:
    """Retrieve one payment from Razorpay and verify its status.

    Only authoritative Razorpay Test Mode data can change a payment status.
    In mock mode the response shows ``verified=false`` and no status changes.
    """
    try:
        result = sync_transaction(db, transaction_id)
    except PaymentSyncNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PaymentSyncConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PaymentSyncValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PaymentSyncProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return PaymentSyncResult(**result)


# ----------------------------- Payment links -----------------------------


@payment_links_router.post(
    "", response_model=PaymentLinkOut, status_code=status.HTTP_201_CREATED
)
def create_payment_link_endpoint(
    payload: PaymentLinkCreate,
    db: Session = Depends(get_db),
) -> PaymentLinkOut:
    """Create a payment link for an unpaid order or failed/pending transaction."""
    try:
        link = create_payment_link(
            db,
            transaction_id=payload.transaction_id,
            order_id=payload.order_id,
            description=payload.description,
            reuse_existing=False,
            source="api",
            commit=True,
        )
    except PaymentLinkNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PaymentLinkNotEligibleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PaymentLinkConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PaymentLinkProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return PaymentLinkOut.model_validate(link)


@payment_links_router.get("", response_model=PaymentLinkListResponse)
def list_payment_links_endpoint(
    db: Session = Depends(get_db),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    transaction_id: int | None = Query(default=None),
    order_id: str | None = Query(default=None, max_length=64),
    status_filter: str | None = Query(default=None, alias="status"),
    provider: str | None = Query(default=None, max_length=30),
) -> PaymentLinkListResponse:
    if status_filter is not None and status_filter not in ALL_LINK_STATUSES:
        raise HTTPException(status_code=422, detail="Invalid payment link status")
    items, total = list_payment_links(
        db,
        page=page,
        page_size=page_size,
        transaction_id=transaction_id,
        order_id=order_id,
        status=status_filter,
        provider=provider,
    )
    return PaymentLinkListResponse(
        items=[PaymentLinkOut.model_validate(link) for link in items],
        total=total,
        page=page,
        page_size=page_size,
        pages=math.ceil(total / page_size) if total else 0,
    )


@payment_links_router.get("/{link_id}", response_model=PaymentLinkOut)
def get_payment_link_endpoint(
    link_id: int, db: Session = Depends(get_db)
) -> PaymentLinkOut:
    try:
        link = get_payment_link(db, link_id)
    except PaymentLinkNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Payment link not found") from exc
    return PaymentLinkOut.model_validate(link)


@payment_links_router.post("/{link_id}/sync", response_model=PaymentLinkSyncResponse)
def sync_payment_link_endpoint(
    link_id: int, db: Session = Depends(get_db)
) -> PaymentLinkSyncResponse:
    """Reconcile the payment link with Razorpay and verify any captured payment."""
    try:
        link, payment_result = sync_payment_link(db, link_id, source="reconciliation")
    except PaymentLinkNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Payment link not found") from exc
    except PaymentSyncConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PaymentSyncValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (PaymentLinkProviderError, PaymentSyncProviderError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except PaymentLinkConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return PaymentLinkSyncResponse(
        payment_link=PaymentLinkOut.model_validate(link),
        payment_result=PaymentSyncResult(**payment_result) if payment_result else None,
    )


@payment_links_router.post("/{link_id}/cancel", response_model=PaymentLinkOut)
def cancel_payment_link_endpoint(
    link_id: int,
    payload: PaymentLinkCancelRequest | None = None,
    db: Session = Depends(get_db),
) -> PaymentLinkOut:
    payload = payload or PaymentLinkCancelRequest()
    try:
        link = cancel_payment_link(db, link_id, actor=payload.actor)
    except PaymentLinkNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Payment link not found") from exc
    except PaymentLinkConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PaymentLinkProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return PaymentLinkOut.model_validate(link)
