"""Resilience, fallback, 503, and CORS tests for ML predictions and AI diagnosis."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.ai import groq_client as groq_module
from app.config import settings
from app.ml import config as ml_config
from app.ml.predictor import reset_predictor_cache
from app.models.customer import Customer
from app.models.transaction import PaymentStatus, Transaction


def _seed_failed_transaction(db_session: Session) -> Transaction:
    customer = Customer(
        name="Asha Mehta",
        email="a***@example.com",
        notification_consent=True,
        opted_out=False,
    )
    db_session.add(customer)
    db_session.flush()

    txn = Transaction(
        payment_id="pay_RESILIENCE001",
        order_id="order_RESILIENCE001",
        customer_id=customer.id,
        amount_paise=79900,
        currency="INR",
        payment_method="upi",
        payment_status=PaymentStatus.FAILED.value,
        attempt_number=1,
        failure_code="GATEWAY_ERROR",
        failure_description="Temporary gateway timeout",
        failure_category="temporary_gateway_issue",
        failure_classified_at=datetime.now(timezone.utc),
        source="synthetic_demo",
        is_synthetic=True,
        created_at=datetime.now(timezone.utc),
    )
    db_session.add(txn)
    db_session.commit()
    db_session.refresh(txn)
    return txn


def test_diagnosis_returns_deterministic_fallback_when_groq_missing(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "groq_model", "")
    groq_module.reset_groq_client_cache()

    txn = _seed_failed_transaction(db_session)
    resp = client.post(f"/api/diagnosis/{txn.id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "deterministic_fallback"
    assert body["fallback_used"] is True
    assert body["fallback_reason"] == "not_configured"
    assert body["transaction_id"] == txn.id


def test_diagnosis_returns_deterministic_fallback_on_llm_timeout(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "groq_api_key", "gsk_test_dummy_key")
    monkeypatch.setattr(settings, "groq_model", "openai/gpt-oss-120b")

    class _TimeoutClient:
        def is_configured(self) -> bool:
            return True

        def generate_structured(self, **_kwargs):  # type: ignore[no-untyped-def]
            raise groq_module.GroqTimeoutError("Groq request timed out.", retryable=True, attempts=3)

    monkeypatch.setattr(groq_module, "get_groq_client", lambda: _TimeoutClient())

    txn = _seed_failed_transaction(db_session)
    resp = client.post(f"/api/diagnosis/{txn.id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "deterministic_fallback"
    assert body["fallback_used"] is True
    assert body["fallback_reason"] == "timeout"


def test_prediction_returns_503_when_ml_artifact_missing(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    missing_model = tmp_path / "does_not_exist.joblib"
    missing_meta = tmp_path / "does_not_exist.json"
    monkeypatch.setattr(ml_config, "model_path", lambda: missing_model)
    monkeypatch.setattr(ml_config, "metadata_path", lambda: missing_meta)
    reset_predictor_cache()

    txn = _seed_failed_transaction(db_session)
    try:
        resp = client.post(f"/api/predictions/{txn.id}")
        assert resp.status_code == 503
        detail = resp.json()["detail"]
        assert "unavailable" in detail.lower()
        assert "train" in detail.lower()

        # Diagnosis must still succeed via fallback without crashing
        diag_resp = client.post(f"/api/diagnosis/{txn.id}")
        assert diag_resp.status_code == 200
        assert diag_resp.json()["provider"] == "deterministic_fallback"
    finally:
        reset_predictor_cache()


@pytest.mark.parametrize("origin", ["http://127.0.0.1:5173", "http://localhost:5173"])
def test_cors_allows_frontend_origins(client: TestClient, origin: str) -> None:
    preflight = client.options(
        "/api/diagnosis/1",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == origin

    health = client.get("/api/health", headers={"Origin": origin})
    assert health.status_code == 200
    assert health.headers.get("access-control-allow-origin") == origin
