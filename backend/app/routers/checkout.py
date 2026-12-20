"""Checkout abandonment ingestion and scenario summary endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.checkout_service import (
    CheckoutPayloadError,
    CheckoutSignatureError,
    get_checkout_scenario_summary,
    ingest_checkout_event,
)

router = APIRouter(prefix="/checkout", tags=["checkout"])


class CheckoutWebhookResponse(BaseModel):
    event_id: int
    session_id: str
    order_id: str
    event_type: str
    duplicate: bool
    signature_verified: bool
    recovery_status: str
    intent_score: float | None = None
    drop_reason_category: str | None = None
    fallback_method: str | None = None
    holdout_group: bool = False
    block_reason: str | None = None
    is_synthetic: bool = True
    message: str


@router.post("/events", response_model=CheckoutWebhookResponse)
async def ingest_checkout_webhook(
    request: Request,
    db: Session = Depends(get_db),
) -> CheckoutWebhookResponse:
    """Ingest checkout.opened / checkout.method_selected / checkout.dropped with HMAC & replay protection."""
    raw_body = await request.body()
    signature = request.headers.get("x-razorpay-signature") or request.headers.get("x-checkout-signature")
    header_event_id = request.headers.get("x-razorpay-event-id") or request.headers.get("x-checkout-event-id")
    try:
        outcome = ingest_checkout_event(
            db,
            raw_body=raw_body,
            signature=signature,
            header_event_id=header_event_id,
        )
    except CheckoutSignatureError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except CheckoutPayloadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    ev = outcome.event
    return CheckoutWebhookResponse(
        event_id=ev.id,
        session_id=ev.session_id,
        order_id=ev.order_id,
        event_type=ev.event_type,
        duplicate=outcome.duplicate,
        signature_verified=outcome.signature_verified,
        recovery_status=outcome.recovery_status,
        intent_score=ev.intent_score,
        drop_reason_category=ev.drop_reason_category,
        fallback_method=ev.fallback_method,
        holdout_group=ev.holdout_group,
        block_reason=ev.block_reason,
        is_synthetic=ev.is_synthetic,
        message=outcome.message,
    )


@router.get("/summary")
def checkout_summary(db: Session = Depends(get_db)) -> dict:
    """Return live checkout abandonment recovery metrics & recent dropped sessions."""
    return get_checkout_scenario_summary(db)
