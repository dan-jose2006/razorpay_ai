"""Phase 3 tests: Hinglish voice recovery (simulated)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.audit_log import AuditLog
from app.models.batch_run import PromiseToPay
from app.models.customer import Customer
from app.models.phase_features import VoiceCall
from app.models.recovery_action import RecoveryAction
from app.models.transaction import PaymentStatus, Transaction
from app.services.audit_service import verify_audit_chain
from app.services.voice_service import (
    generate_voice_script,
    simulate_voice_call,
    validate_voice_script,
)


def _make_failed(
    db: Session,
    *,
    tag: str = "1",
    amount_paise: int = 149900,
    customer: Customer | None = None,
) -> tuple[Transaction, Customer]:
    if customer is None:
        customer = Customer(
            name=f"Voice Customer {tag}",
            email=f"voice_{tag}@example.test",
            notification_consent=True,
            opted_out=False,
        )
        db.add(customer)
        db.flush()
    txn = Transaction(
        payment_id=f"pay_voice_{tag}",
        order_id=f"order_voice_{tag}",
        customer_id=customer.id,
        amount_paise=amount_paise,
        currency="INR",
        payment_status=PaymentStatus.FAILED.value,
        payment_method="upi",
        failure_code="GATEWAY_ERROR",
        failure_description="Temporary gateway issue",
        failure_category="temporary_gateway_issue",
        attempt_number=1,
        source="synthetic_demo",
        is_synthetic=True,
        created_at=datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc),
    )
    db.add(txn)
    db.commit()
    db.refresh(txn)
    db.refresh(customer)
    return txn, customer


def test_voice_script_guardrails_all_languages(db_session: Session) -> None:
    txn, _ = _make_failed(db_session, tag="script")
    for lang in ("en", "hi", "hinglish"):
        script = generate_voice_script(txn, lang)
        assert script["guardrails"]["compliant"] is True
        assert script["guardrails"]["required_disclosure_present"] is True
        assert script["guardrails"]["opt_out_present"] is True
        assert script["guardrails"]["prohibited_terms_found"] == []
        assert txn.order_id in script["script"]
        assert "simulated" in script["script"].lower() or "सिम्युलेटेड" in script["script"]
        assert script["is_simulated"] is True

    # Threatening / pressuring script must be rejected.
    bad = validate_voice_script(
        "Pay now or police will arrest you. This is a threat.",
        language="en",
        merchant="RecoverAI Merchant",
        order_id="order_x",
    )
    assert bad["compliant"] is False
    assert "prohibited_pressure_language" in bad["issues"]
    assert "missing_identity_or_purpose_disclosure" in bad["issues"]
    assert "missing_opt_out_instruction" in bad["issues"]

    # Missing opt-out must be rejected even when disclosure is present.
    no_opt_out = validate_voice_script(
        "Hello, this is an automated payment reminder from RecoverAI Merchant "
        "about order order_x. Please complete your payment.",
        language="en",
        merchant="RecoverAI Merchant",
        order_id="order_x",
    )
    assert no_opt_out["compliant"] is False
    assert "missing_opt_out_instruction" in no_opt_out["issues"]


def test_voice_call_window_blocked_outside_allowed_hours(db_session: Session) -> None:
    txn, _ = _make_failed(db_session, tag="window")
    night_utc = datetime(2026, 12, 18, 16, 30, tzinfo=timezone.utc)  # 22:00 IST
    result = simulate_voice_call(db_session, txn.id, outcome="answered", now=night_utc)
    assert result["status"] == "blocked"
    assert "outside_allowed_hours_ist" in result["rule_codes"]
    assert result["is_simulated"] is True
    assert db_session.execute(select(VoiceCall)).scalars().first() is None
    blocked_audits = list(
        db_session.execute(
            select(AuditLog).where(AuditLog.event_type == "voice_call_blocked")
        ).scalars()
    )
    assert len(blocked_audits) == 1
    assert verify_audit_chain(db_session)["verified"] is True


def test_voice_opt_out_propagates_and_stops_workflows(db_session: Session) -> None:
    txn, cust = _make_failed(db_session, tag="optout")
    # A second failed attempt for the same order receives the simulated call.
    txn2 = Transaction(
        payment_id="pay_voice_optout_2",
        order_id=txn.order_id,
        customer_id=cust.id,
        amount_paise=txn.amount_paise,
        currency="INR",
        payment_status=PaymentStatus.FAILED.value,
        payment_method="upi",
        failure_code="GATEWAY_ERROR",
        failure_category="temporary_gateway_issue",
        attempt_number=2,
        source="synthetic_demo",
        is_synthetic=True,
        created_at=datetime(2026, 12, 18, 5, 5, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 18, 5, 5, tzinfo=timezone.utc),
    )
    db_session.add(txn2)
    # Open recovery action on the first attempt must be stopped on opt-out.
    action = RecoveryAction(
        transaction_id=txn.id,
        action_type="payment_reminder",
        action_status="pending_approval",
        recommended_reason="Open reminder awaiting approval",
        outcome="awaiting_approval",
        idempotency_key="voice-optout-open-1",
        policy_result="approval_required",
    )
    db_session.add(action)
    db_session.commit()
    db_session.refresh(txn2)

    day_utc = datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)  # 11:30 IST
    result = simulate_voice_call(
        db_session, txn2.id, outcome="opted_out", language="hinglish", now=day_utc
    )
    assert result["status"] == "simulated"
    assert result["is_simulated"] is True
    assert result["call"]["is_synthetic"] is True
    db_session.refresh(cust)
    assert cust.opted_out is True
    assert cust.notification_consent is False
    db_session.refresh(action)
    assert action.action_status == "cancelled"

    # A second call is blocked by the opt-out rule.
    second = simulate_voice_call(
        db_session, txn2.id, outcome="answered", language="hinglish", now=day_utc + timedelta(hours=1)
    )
    assert second["status"] == "blocked"
    assert "customer_opted_out" in second["rule_codes"]
    assert verify_audit_chain(db_session)["verified"] is True


def test_voice_promise_captured_feeds_promise_tracker(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    txn, _ = _make_failed(db_session, tag="promise")
    day_utc = datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)
    result = simulate_voice_call(
        db_session, txn.id, outcome="promise_captured", language="en", now=day_utc
    )
    assert result["status"] == "simulated"
    promise_out = result["promise"]
    assert promise_out is not None
    assert promise_out["status"] == "pending"
    assert promise_out["order_id"] == txn.order_id
    assert result["call"]["promise_id"] == promise_out["id"]

    promise = db_session.get(PromiseToPay, promise_out["id"])
    assert promise is not None
    assert promise.order_id == txn.order_id
    assert promise.amount_paise == txn.amount_paise
    assert "SIMULATED voice call" in (promise.note or "")
    assert verify_audit_chain(db_session)["verified"] is True


def test_voice_max_attempts_and_high_value_approval(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "recovery_max_contacts_per_customer_24h", 5)
    monkeypatch.setattr(settings, "voice_max_attempts_per_order", 2)
    txn, _ = _make_failed(db_session, tag="attempts")
    day_utc = datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)

    first = simulate_voice_call(db_session, txn.id, outcome="answered", now=day_utc)
    assert first["status"] == "simulated"
    second = simulate_voice_call(
        db_session, txn.id, outcome="voicemail", now=day_utc + timedelta(minutes=10)
    )
    assert second["status"] == "simulated"
    third = simulate_voice_call(
        db_session, txn.id, outcome="answered", now=day_utc + timedelta(minutes=20)
    )
    assert third["status"] == "blocked"
    assert "voice_max_attempts_exceeded" in third["rule_codes"]

    # High-value transaction needs explicit operator approval.
    hv_txn, _ = _make_failed(db_session, tag="highvalue", amount_paise=900000)
    unconfirmed = simulate_voice_call(
        db_session, hv_txn.id, outcome="answered", now=day_utc + timedelta(hours=2)
    )
    assert unconfirmed["status"] == "blocked"
    assert "human_approval_required" in unconfirmed["rule_codes"]
    confirmed = simulate_voice_call(
        db_session,
        hv_txn.id,
        outcome="answered",
        confirm_high_value=True,
        now=day_utc + timedelta(hours=2, minutes=5),
    )
    assert confirmed["status"] == "simulated"


def test_voice_endpoints_summary_script_and_simulate(client: TestClient, db_session: Session) -> None:
    txn, _ = _make_failed(db_session, tag="api")
    script = client.get(
        f"/api/voice/script?transaction_id={txn.id}&language=hinglish"
    )
    assert script.status_code == 200
    body = script.json()
    assert body["guardrails"]["compliant"] is True
    assert body["is_simulated"] is True

    summary = client.get("/api/voice/summary")
    assert summary.status_code == 200
    summary_body = summary.json()
    assert summary_body["is_simulated"] is True
    assert summary_body["provider"] == "simulated_voice"
    assert any(t["transaction_id"] == txn.id for t in summary_body["sample_targets"])
    assert set(summary_body["outcomes"]) == {
        "answered",
        "promise_captured",
        "opted_out",
        "voicemail",
        "no_answer",
    }
