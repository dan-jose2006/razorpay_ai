"""Webhook response schemas."""

from pydantic import BaseModel


class WebhookResponse(BaseModel):
    provider: str
    provider_event_id: str
    event_type: str
    processing_status: str
    duplicate: bool
    signature_verified: bool
    transaction_id: int | None = None
    payment_link_id: str | None = None
    message: str
