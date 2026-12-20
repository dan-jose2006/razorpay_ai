from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import groq_client as groq_module
from app.ai.groq_client import (
    GroqAIClient,
    GroqInvalidOutputError,
    GroqModelUnavailableError,
    GroqNotConfiguredError,
    GroqRateLimitError,
)
from app.ai.schemas import GroqDiagnosisOutput
from app.config import settings
from app.ml import config as ml_config
from app.ml import predictor as predictor_module
from app.ml.decision import STRATEGIES
from app.models.base import utcnow
from app.models.customer import Customer
from app.models.diagnosis import Diagnosis
from app.models.prediction import Prediction
from app.models.transaction import PaymentStatus, Transaction
from app.seed import seed_database


# ----------------------------- Fake Groq SDK helpers -----------------------------


class FakeModels:
    def __init__(self, model_ids=("test-model",), error=None):
        self.model_ids = list(model_ids)
        self.error = error
        self.calls = 0

    def list(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return SimpleNamespace(data=[SimpleNamespace(id=model_id) for model_id in self.model_ids])


class FakeCompletions:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if not self._responses:
            raise AssertionError("No fake Groq response left")
        response = self._responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class FakeGroqSDK:
    def __init__(self, responses, model_ids=("test-model",), list_error=None):
        self.models = FakeModels(model_ids=model_ids, error=list_error)
        self.chat = SimpleNamespace(completions=FakeCompletions(responses))


def _response(content: str):
    return SimpleNamespace(
        id="chatcmpl-test",
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
    )


def _valid_output_json(**overrides) -> str:
    data = {
        "diagnosis": "Possible temporary gateway issue",
        "evidence": ["Gateway failure code observed: GATEWAY_ERROR"],
        "confidence": "medium",
        "recommended_action": "payment_reminder",
        "reasoning": "The gateway code indicates a temporary issue.",
        "requires_human_approval": True,
    }
    data.update(overrides)
    return json.dumps(data)


class _TransientServerError(Exception):
    status_code = 500


class _RateLimited(Exception):
    status_code = 429


class _Unavailable(Exception):
    status_code = 503


@pytest.fixture()
def groq_settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "groq_api_key", "test-key-not-real")
    monkeypatch.setattr(settings, "groq_model", "test-model")
    monkeypatch.setattr(settings, "groq_timeout_seconds", 5.0)
    monkeypatch.setattr(settings, "groq_max_retries", 2)
    monkeypatch.setattr(settings, "groq_retry_backoff_seconds", 0.0)
    monkeypatch.setattr(settings, "groq_model_check_ttl_seconds", 600)
    return settings


def _install_fake_groq(
    monkeypatch: pytest.MonkeyPatch,
    responses,
    *,
    model_ids=("test-model",),
    list_error=None,
    max_retries: int = 2,
    backoff: float = 0.0,
):
    sdk = FakeGroqSDK(responses, model_ids=model_ids, list_error=list_error)
    client = GroqAIClient(sdk_client=sdk, sleep_fn=lambda _: None)
    monkeypatch.setattr(settings, "groq_api_key", "test-key-not-real")
    monkeypatch.setattr(settings, "groq_model", "test-model")
    monkeypatch.setattr(settings, "groq_timeout_seconds", 5.0)
    monkeypatch.setattr(settings, "groq_max_retries", max_retries)
    monkeypatch.setattr(settings, "groq_retry_backoff_seconds", backoff)
    monkeypatch.setattr(settings, "groq_model_check_ttl_seconds", 600)
    monkeypatch.setattr(groq_module, "get_groq_client", lambda: client)
    return sdk, client


def _seed_failed(db: Session) -> Transaction:
    seed_database(db)
    failed = (
        db.execute(
            select(Transaction)
            .where(Transaction.payment_status == PaymentStatus.FAILED.value)
            .order_by(Transaction.id)
        )
        .scalars()
        .first()
    )
    assert failed is not None
    return failed


def _create_failed_without_gateway_reason(db: Session) -> Transaction:
    customer = Customer(
        name="No Evidence",
        email="noevidence@example.test",
        notification_consent=True,
        opted_out=False,
    )
    db.add(customer)
    db.flush()
    now = utcnow()
    txn = Transaction(
        payment_id="pay_NOEV001",
        order_id="order_NOEV001",
        customer_id=customer.id,
        amount_paise=49900,
        currency="INR",
        payment_status=PaymentStatus.FAILED.value,
        payment_method="upi",
        failure_code=None,
        failure_description=None,
        failure_category="unknown_failure",
        failure_classified_at=now,
        attempt_number=1,
        source="manual",
        is_synthetic=False,
        created_at=now,
        updated_at=now,
    )
    db.add(txn)
    db.commit()
    db.refresh(txn)
    return txn


# ----------------------------- Groq client tests -----------------------------


def test_groq_client_validates_and_returns_structured_output(groq_settings, caplog) -> None:
    sdk = FakeGroqSDK([_response(_valid_output_json())])
    client = GroqAIClient(sdk_client=sdk, sleep_fn=lambda _: None)

    with caplog.at_level(logging.INFO, logger="recoverai.ai"):
        result = client.generate_structured(
            system_prompt="system prompt",
            user_prompt="user prompt",
            schema=GroqDiagnosisOutput,
            max_tokens=500,
        )

    assert isinstance(result.output, GroqDiagnosisOutput)
    assert result.output.recommended_action == "payment_reminder"
    assert result.provider == "groq"
    assert result.model_name == "test-model"
    assert result.attempts == 1
    assert result.request_id == "chatcmpl-test"
    assert sdk.models.calls == 1
    assert len(sdk.chat.completions.calls) == 1
    kwargs = sdk.chat.completions.calls[0]
    assert kwargs["model"] == "test-model"
    assert kwargs["response_format"] == {"type": "json_object"}
    assert kwargs["messages"][0] == {"role": "system", "content": "system prompt"}
    assert kwargs["messages"][1] == {"role": "user", "content": "user prompt"}
    assert kwargs["temperature"] == 0.0
    assert kwargs["max_tokens"] == 500

    availability = client.availability()
    assert availability["availability"] == "available"
    assert availability["last_success_at"] is not None
    assert availability["consecutive_failures"] == 0
    assert "test-key-not-real" not in caplog.text


def test_groq_client_retries_transient_error_then_succeeds(groq_settings) -> None:
    groq_settings.groq_retry_backoff_seconds = 0.25
    sleeps: list[float] = []
    sdk = FakeGroqSDK([_TransientServerError("temporary"), _response(_valid_output_json())])
    client = GroqAIClient(sdk_client=sdk, sleep_fn=sleeps.append)

    result = client.generate_structured(
        system_prompt="s", user_prompt="u", schema=GroqDiagnosisOutput
    )

    assert result.attempts == 2
    assert len(sdk.chat.completions.calls) == 2
    assert sleeps == [0.25]
    assert client.availability()["availability"] == "available"


def test_groq_client_rate_limit_retries_exhausted(groq_settings) -> None:
    groq_settings.groq_max_retries = 2
    sdk = FakeGroqSDK([_RateLimited(), _RateLimited(), _RateLimited()])
    client = GroqAIClient(sdk_client=sdk, sleep_fn=lambda _: None)

    with pytest.raises(GroqRateLimitError) as exc_info:
        client.generate_structured(
            system_prompt="s", user_prompt="u", schema=GroqDiagnosisOutput
        )

    assert exc_info.value.code == "rate_limited"
    assert len(sdk.chat.completions.calls) == 3
    availability = client.availability()
    assert availability["availability"] == "unavailable"
    assert availability["last_error_type"] == "rate_limited"
    assert availability["consecutive_failures"] == 1


@pytest.mark.parametrize(
    "content",
    [
        "this is not json",
        _valid_output_json(recommended_action="issue_refund"),
        _valid_output_json(extra_key="unexpected"),
        _valid_output_json(evidence=[]),
        _valid_output_json(confidence="very_high"),
    ],
)
def test_groq_client_rejects_invalid_output(groq_settings, content: str) -> None:
    sdk = FakeGroqSDK([_response(content)])
    client = GroqAIClient(sdk_client=sdk, sleep_fn=lambda _: None)

    with pytest.raises(GroqInvalidOutputError):
        client.generate_structured(
            system_prompt="s", user_prompt="u", schema=GroqDiagnosisOutput
        )

    # Invalid output is rejected immediately and is not retried.
    assert len(sdk.chat.completions.calls) == 1
    assert client.availability()["last_error_type"] == "invalid_output"


def test_groq_client_rejects_unavailable_model(groq_settings) -> None:
    sdk = FakeGroqSDK([], model_ids=("some-other-model",))
    client = GroqAIClient(sdk_client=sdk, sleep_fn=lambda _: None)

    with pytest.raises(GroqModelUnavailableError) as exc_info:
        client.generate_structured(
            system_prompt="s", user_prompt="u", schema=GroqDiagnosisOutput
        )

    assert exc_info.value.code == "model_unavailable"
    assert sdk.models.calls == 1
    assert sdk.chat.completions.calls == []
    assert client.availability()["last_error_type"] == "model_unavailable"


def test_groq_client_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "groq_model", "")
    sdk = FakeGroqSDK([])
    client = GroqAIClient(sdk_client=sdk)

    with pytest.raises(GroqNotConfiguredError):
        client.generate_structured(
            system_prompt="s", user_prompt="u", schema=GroqDiagnosisOutput
        )

    assert sdk.chat.completions.calls == []
    assert client.availability()["availability"] == "not_configured"


# ----------------------------- Diagnosis API tests -----------------------------


def test_diagnosis_with_groq_persists_validated_result(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = _seed_failed(db_session)
    sdk, _ai_client = _install_fake_groq(monkeypatch, [_response(_valid_output_json())])

    response = client.post(f"/api/diagnosis/{failed.id}")
    assert response.status_code == 200
    body = response.json()

    assert body["provider"] == "groq"
    assert body["model_name"] == "test-model"
    assert body["fallback_used"] is False
    assert body["fallback_reason"] is None
    assert body["confidence"] == "medium"
    assert body["recommended_action"] == "payment_reminder"
    assert body["requires_human_approval"] is True
    assert body["evidence"]
    assert body["reasoning"]
    assert isinstance(body["diagnosis_id"], int)
    assert body["observed"]["transaction"]["payment_id"] == failed.payment_id
    assert body["observed"]["transaction"]["gateway_failure_reason_present"] is True
    assert "customer_history" in body["observed"]
    assert 0.0 <= body["ml_recovery_probability"] <= 1.0
    assert body["ml_model_version"]

    stored = db_session.execute(
        select(Diagnosis).where(Diagnosis.id == body["diagnosis_id"])
    ).scalar_one()
    assert stored.provider == "groq"
    assert stored.model_name == "test-model"
    assert stored.fallback_used is False
    assert stored.recommended_action == body["recommended_action"]
    assert stored.transaction_id == failed.id

    predictions = list(
        db_session.execute(
            select(Prediction).where(Prediction.transaction_id == failed.id)
        ).scalars()
    )
    assert len(predictions) == 1

    assert len(sdk.chat.completions.calls) == 1
    kwargs = sdk.chat.completions.calls[0]
    assert kwargs["model"] == "test-model"
    user_prompt = kwargs["messages"][1]["content"]
    assert failed.payment_id in user_prompt
    assert "gateway_failure_code" in user_prompt
    # Customer PII (email/name) and the API key are never sent in the prompt.
    assert "@example.test" not in user_prompt
    assert failed.customer.name not in user_prompt
    assert "test-key-not-real" not in user_prompt


def test_diagnosis_fallback_when_groq_not_configured(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = _seed_failed(db_session)
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "groq_model", "")
    sdk = FakeGroqSDK([_response(_valid_output_json())])
    ai_client = GroqAIClient(sdk_client=sdk)
    monkeypatch.setattr(groq_module, "get_groq_client", lambda: ai_client)

    response = client.post(f"/api/diagnosis/{failed.id}")
    assert response.status_code == 200
    body = response.json()

    assert body["provider"] == "deterministic_fallback"
    assert body["model_name"] is None
    assert body["fallback_used"] is True
    assert body["fallback_reason"] == "not_configured"
    assert body["recommended_action"] in STRATEGIES
    assert body["confidence"] in {"low", "medium"}
    assert "deterministic rules" in body["reasoning"]
    assert any(
        "Deterministic failure classification" in item for item in body["evidence"]
    )
    assert body["observed"]["transaction"]["gateway_failure_reason_present"] is True
    assert sdk.chat.completions.calls == []

    stored = db_session.execute(
        select(Diagnosis).where(Diagnosis.id == body["diagnosis_id"])
    ).scalar_one()
    assert stored.fallback_used is True
    assert stored.fallback_reason == "not_configured"
    assert stored.provider == "deterministic_fallback"
    assert stored.model_name is None


def test_diagnosis_fallback_when_groq_unavailable(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = _seed_failed(db_session)
    sdk, ai_client = _install_fake_groq(
        monkeypatch, [_Unavailable("down"), _Unavailable("down")], max_retries=1
    )

    response = client.post(f"/api/diagnosis/{failed.id}")
    assert response.status_code == 200
    body = response.json()

    assert body["provider"] == "deterministic_fallback"
    assert body["fallback_used"] is True
    assert body["fallback_reason"] == "provider_unreachable"
    assert body["model_name"] is None
    assert len(sdk.chat.completions.calls) == 2

    availability = ai_client.availability()
    assert availability["availability"] == "unavailable"
    assert availability["last_error_type"] == "provider_unreachable"
    assert availability["consecutive_failures"] == 1


def test_diagnosis_fallback_on_invalid_output_and_unknown_action(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = _seed_failed(db_session)
    sdk, _ai_client = _install_fake_groq(
        monkeypatch,
        [
            _response("this is not json"),
            _response(_valid_output_json(recommended_action="issue_refund")),
        ],
    )

    first = client.post(f"/api/diagnosis/{failed.id}")
    second = client.post(f"/api/diagnosis/{failed.id}")

    for response in (first, second):
        assert response.status_code == 200
        body = response.json()
        assert body["fallback_used"] is True
        assert body["provider"] == "deterministic_fallback"
        assert body["fallback_reason"] == "invalid_output"
        assert body["model_name"] is None
        assert body["recommended_action"] in STRATEGIES

    assert len(sdk.chat.completions.calls) == 2
    rows = list(db_session.execute(select(Diagnosis)).scalars())
    assert len(rows) == 2
    assert all(row.fallback_used and row.fallback_reason == "invalid_output" for row in rows)


def test_diagnosis_missing_evidence_guardrail_and_compliant_ai(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    txn = _create_failed_without_gateway_reason(db_session)
    noncompliant = _valid_output_json(
        diagnosis="Temporary gateway issue",
        evidence=["Payment failed due to a temporary gateway error."],
        confidence="high",
        reasoning="The gateway likely failed temporarily.",
        recommended_action="payment_reminder",
    )
    compliant = _valid_output_json(
        diagnosis="Failure cause not clear from gateway metadata",
        evidence=["No gateway failure code or description was provided."],
        confidence="low",
        reasoning="Gateway evidence is missing, so the cause cannot be confirmed.",
        recommended_action="payment_reminder",
    )
    sdk, _ai_client = _install_fake_groq(
        monkeypatch, [_response(noncompliant), _response(compliant)]
    )

    first = client.post(f"/api/diagnosis/{txn.id}")
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["fallback_used"] is True
    assert first_body["fallback_reason"] == "guardrail_failed"
    assert first_body["provider"] == "deterministic_fallback"
    assert first_body["confidence"] == "low"
    assert any(
        "No gateway failure code or description was provided." in item
        for item in first_body["evidence"]
    )
    assert first_body["observed"]["transaction"]["gateway_failure_reason_present"] is False

    second = client.post(f"/api/diagnosis/{txn.id}")
    assert second.status_code == 200
    second_body = second.json()
    assert second_body["fallback_used"] is False
    assert second_body["fallback_reason"] is None
    assert second_body["provider"] == "groq"
    assert second_body["confidence"] == "low"
    assert second_body["model_name"] == "test-model"
    assert len(sdk.chat.completions.calls) == 2


def test_diagnosis_rejects_missing_and_non_failed(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    succeeded = (
        db_session.execute(
            select(Transaction)
            .where(Transaction.payment_status == PaymentStatus.SUCCEEDED.value)
            .order_by(Transaction.id)
        )
        .scalars()
        .first()
    )
    assert succeeded is not None

    missing = client.post("/api/diagnosis/999999")
    assert missing.status_code == 404

    not_eligible = client.post(f"/api/diagnosis/{succeeded.id}")
    assert not_eligible.status_code == 409
    assert "failed" in not_eligible.json()["detail"].lower()
    assert db_session.execute(select(Diagnosis)).first() is None


def test_diagnosis_survives_ml_unavailable(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    failed = _seed_failed(db_session)
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "groq_model", "")
    monkeypatch.setattr(ml_config, "model_path", lambda: tmp_path / "missing.joblib")
    monkeypatch.setattr(ml_config, "metadata_path", lambda: tmp_path / "missing.json")
    predictor_module.reset_predictor_cache()
    try:
        response = client.post(f"/api/diagnosis/{failed.id}")
        assert response.status_code == 200
        body = response.json()
        assert body["fallback_used"] is True
        assert body["fallback_reason"] == "not_configured"
        assert body["ml_recovery_probability"] is None
        assert body["ml_model_version"] is None
        assert any(
            "ML recovery probability unavailable" in item for item in body["evidence"]
        )
        assert db_session.execute(select(Prediction)).first() is None
    finally:
        predictor_module.reset_predictor_cache()


def test_health_reports_ai_availability_without_secrets(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "groq_model", "")
    groq_module.reset_groq_client_cache()
    try:
        response = client.get("/api/health")
        assert response.status_code == 200
        ai = response.json()["ai"]
        assert ai["configured"] is False
        assert ai["availability"] == "not_configured"
        assert ai["consecutive_failures"] == 0
        assert ai["last_error_type"] is None
        lowered = response.text.lower()
        for key in ("api_key", "key_secret", "webhook_secret", "password"):
            assert key not in lowered
    finally:
        groq_module.reset_groq_client_cache()
