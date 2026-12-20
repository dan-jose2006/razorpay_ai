"""Phase 1 tests: Checkout abandonment ingestion, HMAC, replay, delay, quiet hours, opt-out, and holdout."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import settings
from app.models.customer import Customer
from app.services.audit_service import verify_audit_chain
from app.services.checkout_service import (
    ingest_checkout_event,
    mark_checkout_recovered_for_order,
)


def _seed_customer(db: Session, *, opted_out: bool = False, tag: str = "1") -> Customer:
    c = Customer(
        name=f"Rohan Verma {tag}",
        email=f"r_{tag}***@example.com",
        notification_consent=not opted_out,
        opted_out=opted_out,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


def test_checkout_hmac_and_replay_protection(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_customer(db_session)
    secret = "test_checkout_secret_123"
    monkeypatch.setattr(settings, "razorpay_webhook_secret", secret)

    body = json.dumps(
        {
            "event_type": "checkout.dropped",
            "session_id": "sess_hmac_001",
            "order_id": "order_hmac_001",
            "payment_method": "card",
            "drop_stage": "3ds",
            "amount_paise": 199900,
            "holdout_group": False,
        }
    ).encode("utf-8")

    # Bad signature -> 401
    bad_resp = client.post(
        "/api/checkout/events",
        content=body,
        headers={
            "Content-Type": "application/json",
            "x-razorpay-signature": "invalid_sig",
            "x-razorpay-event-id": "evt_chk_hmac_1",
        },
    )
    assert bad_resp.status_code == 401

    # Valid signature -> 200
    good_sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    ok_resp = client.post(
        "/api/checkout/events",
        content=body,
        headers={
            "Content-Type": "application/json",
            "x-razorpay-signature": good_sig,
            "x-razorpay-event-id": "evt_chk_hmac_1",
        },
    )
    assert ok_resp.status_code == 200
    data = ok_resp.json()
    assert data["signature_verified"] is True
    assert data["duplicate"] is False
    assert data["fallback_method"] == "upi_intent"
    assert data["intent_score"] >= 0.7

    # Replay same event_id -> duplicate=True
    dup_resp = client.post(
        "/api/checkout/events",
        content=body,
        headers={
            "Content-Type": "application/json",
            "x-razorpay-signature": good_sig,
            "x-razorpay-event-id": "evt_chk_hmac_1",
        },
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json()["duplicate"] is True


def test_checkout_delay_timing_and_quiet_hours_deferral(db_session: Session) -> None:
    cust = _seed_customer(db_session)

    # 11:00 IST (05:30 UTC) -> allowed hours -> scheduled +15 min
    daytime_utc = datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc)
    payload_day = json.dumps(
        {
            "event_type": "checkout.dropped",
            "session_id": "sess_day_001",
            "order_id": "order_day_001",
            "customer_id": cust.id,
            "payment_method": "card",
            "drop_stage": "otp",
            "amount_paise": 120000,
            "holdout_group": False,
            "language": "hinglish",
        }
    ).encode("utf-8")
    out_day = ingest_checkout_event(db_session, raw_body=payload_day, now=daytime_utc)
    assert out_day.recovery_status == "scheduled"
    assert out_day.event.scheduled_send_at is not None
    diff = out_day.event.scheduled_send_at.replace(tzinfo=timezone.utc) - daytime_utc
    assert diff == timedelta(minutes=settings.checkout_recovery_delay_minutes)

    # 22:00 IST (16:30 UTC) -> quiet hours -> deferred to next 08:05 IST (02:35 UTC)
    night_utc = datetime(2026, 12, 18, 16, 30, tzinfo=timezone.utc)
    payload_night = json.dumps(
        {
            "event_type": "checkout.dropped",
            "session_id": "sess_night_001",
            "order_id": "order_night_001",
            "customer_id": cust.id,
            "payment_method": "upi",
            "drop_stage": "upi_collect",
            "amount_paise": 120000,
            "holdout_group": False,
        }
    ).encode("utf-8")
    out_night = ingest_checkout_event(db_session, raw_body=payload_night, now=night_utc)
    assert out_night.recovery_status == "deferred_quiet_hours"
    assert out_night.event.block_reason == "quiet_hours_ist_deferred"
    assert out_night.event.scheduled_send_at is not None
    assert out_night.event.scheduled_send_at.replace(tzinfo=timezone.utc) > night_utc


def test_checkout_opt_out_blocked_and_holdout_attribution(db_session: Session) -> None:
    opted_out_cust = _seed_customer(db_session, opted_out=True)
    daytime_utc = datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)

    # Opt-out must block
    out_blocked = ingest_checkout_event(
        db_session,
        raw_body=json.dumps(
            {
                "event_type": "checkout.dropped",
                "session_id": "sess_optout_001",
                "order_id": "order_optout_001",
                "customer_id": opted_out_cust.id,
                "payment_method": "upi",
                "drop_stage": "upi_collect",
                "amount_paise": 99900,
                "holdout_group": False,
            }
        ).encode("utf-8"),
        now=daytime_utc,
    )
    assert out_blocked.recovery_status == "blocked"
    assert out_blocked.event.block_reason == "customer_opted_out"

    # Holdout vs treated attribution
    active_cust = _seed_customer(db_session, opted_out=False, tag="active")
    out_holdout = ingest_checkout_event(
        db_session,
        raw_body=json.dumps(
            {
                "event_type": "checkout.dropped",
                "session_id": "sess_holdout_001",
                "order_id": "order_holdout_001",
                "customer_id": active_cust.id,
                "payment_method": "card",
                "drop_stage": "3ds",
                "amount_paise": 150000,
                "holdout_group": True,
            }
        ).encode("utf-8"),
        now=daytime_utc,
    )
    assert out_holdout.recovery_status == "holdout"

    out_treated = ingest_checkout_event(
        db_session,
        raw_body=json.dumps(
            {
                "event_type": "checkout.dropped",
                "session_id": "sess_treated_001",
                "order_id": "order_treated_001",
                "customer_id": active_cust.id,
                "payment_method": "card",
                "drop_stage": "3ds",
                "amount_paise": 150000,
                "holdout_group": False,
            }
        ).encode("utf-8"),
        now=daytime_utc,
    )
    assert out_treated.recovery_status == "scheduled"

    # Payment success attributes to treated, NOT holdout
    assert mark_checkout_recovered_for_order(db_session, "order_holdout_001", paid_at=daytime_utc + timedelta(hours=1)) == 0
    assert mark_checkout_recovered_for_order(db_session, "order_treated_001", paid_at=daytime_utc + timedelta(hours=1)) == 1

    chain = verify_audit_chain(db_session)
    assert chain["verified"] is True
