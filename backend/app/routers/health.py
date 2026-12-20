"""Health endpoint."""

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai.groq_client import get_groq_client
from app.config import settings
from app.database import get_db
from app.models.base import utcnow
from app.schemas.health import (
    AiStatus,
    DatabaseStatus,
    HealthResponse,
    PaymentStatusInfo,
)

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health(db: Session = Depends(get_db)) -> HealthResponse:
    db_connected = True
    dialect = settings.database_url.split(":", 1)[0].split("+", 1)[0]
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_connected = False
        dialect = "unavailable"

    ai_availability = get_groq_client().availability()

    return HealthResponse(
        status="ok" if db_connected else "degraded",
        app=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        database=DatabaseStatus(connected=db_connected, dialect=dialect),
        ai=AiStatus(
            configured=settings.groq_configured,
            model_configured=bool(settings.groq_model),
            model_name=settings.groq_model or None,
            availability=ai_availability["availability"],
            last_success_at=ai_availability["last_success_at"],
            last_error_at=ai_availability["last_error_at"],
            last_error_type=ai_availability["last_error_type"],
            consecutive_failures=ai_availability["consecutive_failures"],
        ),
        payments=PaymentStatusInfo(
            mode=settings.razorpay_effective_mode,
            configured=settings.razorpay_configured,
            webhook_configured=settings.razorpay_webhook_configured,
            test_mode=settings.razorpay_test_mode,
            key_mode=settings.razorpay_key_mode,
            live_keys_blocked=settings.razorpay_live_keys_blocked,
            payment_links_supported=True,
        ),
        timestamp=utcnow(),
    )
