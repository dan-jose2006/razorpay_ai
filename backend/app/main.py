"""FastAPI application entry point."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.database import SessionLocal
from app.security import (
    RateLimitMiddleware,
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
)
from app.routers import (
    agent,
    analytics,
    audit,
    batch,
    checkout,
    dashboard,
    degradation,
    diagnosis,
    health,
    orders,
    payments,
    predictions,
    recovery,
    settings as settings_router,
    transactions,
    voice,
    webhooks,
)

logger = logging.getLogger("recoverai")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.auto_seed:
        try:
            from app.seed import seed_if_empty

            with SessionLocal() as db:
                try:
                    from app.services.policy_settings_service import (
                        apply_persisted_policy_settings,
                    )

                    apply_persisted_policy_settings(db)
                except Exception as exc:  # pragma: no cover - defensive startup guard
                    logger.warning("Policy settings load skipped: %s", exc)
                result = seed_if_empty(db)
                if result.get("seeded"):
                    logger.info(
                        "Auto-seeded synthetic demo data: %s orders, %s payment attempts",
                        result["orders"],
                        result["transactions"],
                    )
                else:
                    logger.info("Seed skipped: %s", result.get("reason", "no action"))
        except Exception as exc:  # pragma: no cover - defensive startup guard
            logger.warning("Auto-seed skipped (run migrations first): %s", exc)
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=(
        "RecoverAI - Agentic Payment Recovery & Revenue Intelligence Platform. "
        "Phase 6: payment intelligence, CSV import, Razorpay Test Mode webhook ingestion "
        "with signature verification and idempotency, payment retrieval, Payment Links, "
        "payment status synchronization, trained ML predictions, evidence-grounded Groq AI "
        "diagnosis, and agentic recovery with a deterministic policy engine and audit logs."
    ),
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(RequestSizeLimitMiddleware)


@app.exception_handler(Exception)
async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled server error: %s", type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal error occurred. Please try again later."},
    )

API_PREFIX = "/api"
app.include_router(health.router, prefix=API_PREFIX)
app.include_router(dashboard.router, prefix=API_PREFIX)
app.include_router(transactions.router, prefix=API_PREFIX)
app.include_router(orders.router, prefix=API_PREFIX)
app.include_router(webhooks.router, prefix=API_PREFIX)
app.include_router(predictions.router, prefix=API_PREFIX)
app.include_router(diagnosis.router, prefix=API_PREFIX)
app.include_router(agent.router, prefix=API_PREFIX)
app.include_router(recovery.router, prefix=API_PREFIX)
app.include_router(audit.router, prefix=API_PREFIX)
app.include_router(payments.payments_router, prefix=API_PREFIX)
app.include_router(payments.payment_links_router, prefix=API_PREFIX)
app.include_router(analytics.router, prefix=API_PREFIX)
app.include_router(settings_router.router, prefix=API_PREFIX)
app.include_router(batch.router, prefix=API_PREFIX)
app.include_router(checkout.router, prefix=API_PREFIX)
app.include_router(degradation.router, prefix=API_PREFIX)
app.include_router(voice.router, prefix=API_PREFIX)


@app.get("/", include_in_schema=False)
def root() -> dict:
    return {
        "name": settings.app_name,
        "version": settings.app_version,
        "docs": "/docs",
        "health": "/api/health",
    }
