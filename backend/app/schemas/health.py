"""Health and configuration status schemas."""

from datetime import datetime

from pydantic import BaseModel


class DatabaseStatus(BaseModel):
    connected: bool
    dialect: str


class AiStatus(BaseModel):
    provider: str = "groq"
    configured: bool
    model_configured: bool
    model_name: str | None = None
    integration_phase: str = "Phase 4"
    # In-memory provider monitoring. Never contains secrets.
    availability: str = "unknown"
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error_type: str | None = None
    consecutive_failures: int = 0


class PaymentStatusInfo(BaseModel):
    provider: str = "razorpay"
    mode: str
    configured: bool
    webhook_configured: bool
    test_mode: bool = True
    key_mode: str = "not_configured"
    live_keys_blocked: bool = False
    payment_links_supported: bool = True
    integration_phase: str = "Phase 6"


class HealthResponse(BaseModel):
    status: str
    app: str
    version: str
    environment: str
    database: DatabaseStatus
    ai: AiStatus
    payments: PaymentStatusInfo
    timestamp: datetime
