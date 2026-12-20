"""Razorpay webhook endpoint (idempotent event ingestion)."""

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.integrations.razorpay.events import (
    RazorpayEventValidationError,
    RazorpayPayloadError,
    RazorpaySignatureError,
    verify_razorpay_signature,
)
from app.integrations.razorpay.webhook_service import (
    WebhookConflictError,
    handle_razorpay_webhook,
)
from app.schemas.webhook import WebhookResponse

logger = logging.getLogger("recoverai.webhooks")

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def _safe_log_value(value: object, max_len: int = 120) -> str:
    """Make an event field safe for one-line logs (no control characters)."""
    if not isinstance(value, str):
        return "-"
    cleaned = "".join(ch if ch.isprintable() and not ch.isspace() else "_" for ch in value.strip())
    return cleaned[:max_len] or "-"


def _peek_event_identity(raw_body: bytes, header_event_id: str | None) -> tuple[str, str]:
    """Best-effort event type and id for logging only. Never raises."""
    event_type = "-"
    event_id = _safe_log_value(header_event_id)
    try:
        payload = json.loads(raw_body.decode("utf-8"))
        if isinstance(payload, dict):
            event_type = _safe_log_value(payload.get("event"))
            if event_id == "-":
                event_id = _safe_log_value(payload.get("id"))
    except Exception:
        pass
    return event_type, event_id


def _signature_status(raw_body: bytes, signature: str | None) -> str:
    """Return yes/no when a secret is set, or no_secret_mock when it is not."""
    secret = settings.razorpay_webhook_secret
    if not secret:
        return "no_secret_mock"
    return "yes" if verify_razorpay_signature(raw_body, signature, secret) else "no"


async def _handle_razorpay_webhook(request: Request, db: Session) -> WebhookResponse:
    raw_body = await request.body()
    signature = request.headers.get("x-razorpay-signature")
    header_event_id = request.headers.get("x-razorpay-event-id")
    event_type, event_id = _peek_event_identity(raw_body, header_event_id)
    signature_valid = _signature_status(raw_body, signature)
    status_code = 500
    duplicate = False

    try:
        try:
            outcome = handle_razorpay_webhook(
                db,
                raw_body=raw_body,
                signature=signature,
                header_event_id=header_event_id,
            )
        except RazorpaySignatureError as exc:
            status_code = 401
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except RazorpayPayloadError as exc:
            status_code = 400
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RazorpayEventValidationError as exc:
            status_code = 422
            raise HTTPException(
                status_code=422,
                detail={"message": str(exc), "errors": exc.errors},
            ) from exc
        except WebhookConflictError as exc:
            status_code = 409
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        status_code = 200
        duplicate = outcome.duplicate
        if outcome.event_type:
            event_type = _safe_log_value(outcome.event_type)
        if outcome.provider_event_id:
            event_id = _safe_log_value(outcome.provider_event_id)

        return WebhookResponse(
            provider=outcome.provider,
            provider_event_id=outcome.provider_event_id,
            event_type=outcome.event_type,
            processing_status=outcome.processing_status,
            duplicate=outcome.duplicate,
            signature_verified=outcome.signature_verified,
            transaction_id=outcome.transaction_id,
            payment_link_id=outcome.payment_link_id,
            message=outcome.message,
        )
    finally:
        # Log each request at INFO without secrets or payload contents.
        logger.info(
            "razorpay webhook path=%s event_type=%s event_id=%s signature_valid=%s "
            "duplicate=%s status_code=%s",
            request.url.path,
            event_type,
            event_id,
            signature_valid,
            duplicate,
            status_code,
        )


@router.post("/razorpay", response_model=WebhookResponse)
@router.post("/razorpay/", response_model=WebhookResponse, include_in_schema=False)
async def razorpay_webhook(request: Request, db: Session = Depends(get_db)) -> WebhookResponse:
    """Receive Razorpay webhooks without API-key auth.

    The route accepts the exact Razorpay path and the trailing-slash alias so
    neither returns a 307 redirect. Authenticity comes from the HMAC signature.
    """
    return await _handle_razorpay_webhook(request, db)
