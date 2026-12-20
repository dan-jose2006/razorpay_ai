"""Phase 4 tests: Razorpay Test Mode link on approval, timeline, and signed webhook."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.integrations.razorpay import client as razorpay_client_module
from app.models.audit_log import AuditLog
from app.models.base import utcnow
from app.models.checkout_event import CheckoutEvent
from app.models.customer import Customer
from app.models.payment_link import PaymentLink
from app.models.recovery_action import RecoveryAction
from app.models.transaction import PaymentStatus, Transaction
from app.services.audit_service import verify_audit_chain


class FakeRazorpayClient:
    provider = "razorpay"
    simulated = False
    mode = "razorpay_test"

    def __init__(self) -> None:
        self.created: list[dict] = []

    def create_payment_link(self, payload: dict) -> dict:
        self.created.append(payload)
        return {
            "id": "plink_TESTLINK01",
            "entity": "payment_link",
            "amount": payload["amount"],
            "amount_paid": 0,
            "currency": payload["currency"],
            "reference_id": payload.get("reference_id"),
            "short_url": "https://rzp.io/i/TESTLINK01",
            "status": "created",
            "created_at": int(time.time()),
        }


def _make_failed_txn(db: Session) -> tuple[Transaction, Customer]:
    cust = Customer(
        name="Test Mode Buyer",
        email="testmode.buyer@example.test",
        notification_consent=True,
        opted_out=False,
    )
    db.add(cust)
    db.flush()
    txn = Transaction(
        payment_id="pay_TMODE_001",
        order_id="order_TMODE_001",
        customer_id=cust.id,
        amount_paise=149900,
        currency="INR",
        payment_status=PaymentStatus.FAILED.value,
        payment_method="netbanking",
        failure_code="GATEWAY_ERROR",
        failure_description="Temporary gateway timeout",
        failure_category="temporary_gateway_issue",
        attempt_number=1,
        source="synthetic_demo",
        is_synthetic=True,
        created_at=utcnow() - timedelta(hours=1),
        updated_at=utcnow() - timedelta(hours=1),
    )
    db.add(txn)
    db.commit()
    db.refresh(txn)
    return txn, cust


def test_approval_creates_real_test_link_and_timeline_shows_it(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "razorpay_key_id", "rzp_test_demo_key")
    monkeypatch.setattr(settings, "razorpay_key_secret", "rzp_test_demo_secret")
    fake = FakeRazorpayClient()
    monkeypatch.setattr(razorpay_client_module, "build_razorpay_client", lambda: fake)

    txn, _ = _make_failed_txn(db_session)
    rec = client.post(
        f"/api/recovery/{txn.id}/recommend", json={"action_type": "payment_reminder"}
    )
    assert rec.status_code == 201, rec.text
    action_id = rec.json()["id"]
    assert rec.json()["action_status"] == "pending_approval"

    approved = client.post(
        f"/api/recovery/{action_id}/approve",
        json={"approver": "ops_user", "note": "approved for test link"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["action_status"] == "approved"
    assert len(fake.created) == 1

    link = (
        db_session.execute(
            select(PaymentLink).where(PaymentLink.order_id == txn.order_id)
        )
        .scalars()
        .first()
    )
    assert link is not None
    assert link.provider == "razorpay"
    assert link.provider_link_id == "plink_TESTLINK01"
    assert link.short_url == "https://rzp.io/i/TESTLINK01"
    assert link.recovery_action_id == action_id
    assert link.is_simulated is False

    audit_types = set(
        db_session.execute(select(AuditLog.event_type)).scalars().all()
    )
    assert "payment_link_created_on_approval" in audit_types

    timeline = client.get(f"/api/orders/{txn.order_id}/timeline")
    assert timeline.status_code == 200
    body = timeline.json()
    assert body["payment_link"] is not None
    assert body["payment_link"]["short_url"] == "https://rzp.io/i/TESTLINK01"
    assert body["payment_link"]["provider"] == "razorpay"
    assert body["payment_link"]["is_simulated"] is False
    assert any(step["stage"] == "payment_link" for step in body["steps"])
    assert verify_audit_chain(db_session)["verified"] is True


def test_signed_payment_link_paid_webhook_marks_recovered_and_attributes_checkout(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "whsec_test_link_secret"
    monkeypatch.setattr(settings, "razorpay_webhook_secret", secret)
    monkeypatch.setattr(settings, "razorpay_key_id", "")
    monkeypatch.setattr(settings, "razorpay_key_secret", "")

    txn, cust = _make_failed_txn(db_session)
    # A scheduled checkout abandonment session for the same order.
    checkout = CheckoutEvent(
        session_id="sess_tmode_checkout",
        order_id=txn.order_id,
        customer_id=cust.id,
        transaction_id=txn.id,
        event_type="checkout.dropped",
        payment_method="netbanking",
        drop_stage="bank_redirect",
        amount_paise=txn.amount_paise,
        recovery_status="scheduled",
        holdout_group=False,
        is_synthetic=True,
        created_at=utcnow() - timedelta(hours=1),
    )
    db_session.add(checkout)
    # Local link row matching the provider link id in the webhook.
    link = PaymentLink(
        transaction_id=txn.id,
        order_id=txn.order_id,
        provider="razorpay",
        provider_link_id="plink_PAID01",
        short_url="https://rzp.io/i/PAID01",
        reference_id=txn.order_id,
        amount_paise=txn.amount_paise,
        amount_paid_paise=0,
        currency="INR",
        description="Recovery payment",
        status="created",
        is_simulated=False,
        provider_payload={},
        created_at=utcnow() - timedelta(minutes=30),
        updated_at=utcnow() - timedelta(minutes=30),
    )
    db_session.add(link)
    db_session.commit()

    payload = {
        "id": "evt_TMODE_PAID_1",
        "entity": "event",
        "event": "payment_link.paid",
        "payload": {
            "payment_link": {
                "entity": {
                    "id": "plink_PAID01",
                    "entity": "payment_link",
                    "reference_id": txn.order_id,
                    "status": "paid",
                }
            },
            "payment": {
                "entity": {
                    "id": "pay_TMODE_PAID_002",
                    "entity": "payment",
                    "amount": txn.amount_paise,
                    "currency": "INR",
                    "status": "captured",
                    "order_id": txn.order_id,
                    "method": "upi",
                    "email": "testmode.buyer@example.test",
                    "error_code": None,
                    "error_description": None,
                    "created_at": int(time.time()),
                }
            },
        },
    }
    body = json.dumps(payload).encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    headers = {
        "content-type": "application/json",
        "X-Razorpay-Signature": signature,
        "X-Razorpay-Event-Id": "evt_TMODE_PAID_1",
    }

    # Invalid signature is rejected.
    bad = client.post(
        "/api/webhooks/razorpay",
        content=body,
        headers={**headers, "X-Razorpay-Signature": "bad_signature"},
    )
    assert bad.status_code == 401

    first = client.post("/api/webhooks/razorpay", content=body, headers=headers)
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["processing_status"] == "processed"
    assert first_body["duplicate"] is False
    assert first_body["signature_verified"] is True

    db_session.expire_all()
    paid_txn = (
        db_session.execute(
            select(Transaction).where(Transaction.payment_id == "pay_TMODE_PAID_002")
        )
        .scalars()
        .first()
    )
    assert paid_txn is not None
    assert paid_txn.payment_status == PaymentStatus.SUCCEEDED.value
    refreshed_link = db_session.get(PaymentLink, link.id)
    assert refreshed_link is not None
    assert refreshed_link.status == "paid"
    refreshed_checkout = db_session.get(CheckoutEvent, checkout.id)
    assert refreshed_checkout is not None
    assert refreshed_checkout.recovery_status == "recovered"

    timeline = client.get(f"/api/orders/{txn.order_id}/timeline")
    assert timeline.status_code == 200
    assert timeline.json()["verified_recovered"] is True

    # Duplicate replay is idempotent.
    duplicate = client.post("/api/webhooks/razorpay", content=body, headers=headers)
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    assert verify_audit_chain(db_session)["verified"] is True


def _signed_post(client: TestClient, payload: dict, secret: str):
    body = json.dumps(payload).encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return client.post(
        "/api/webhooks/razorpay",
        content=body,
        headers={
            "content-type": "application/json",
            "X-Razorpay-Signature": signature,
            "X-Razorpay-Event-Id": payload["id"],
        },
    )


def test_realistic_payment_link_paid_after_failed_attempt_binds_local_order(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real Razorpay payloads carry Razorpay's internal order_id on the payment.

    The failed card attempt arrives first, then payment_link.paid. Both must be
    attributed to the local link order, and the failed attempts must stay failed.
    """
    secret = "whsec_realistic_link_secret"
    monkeypatch.setattr(settings, "razorpay_webhook_secret", secret)
    monkeypatch.setattr(settings, "razorpay_key_id", "")
    monkeypatch.setattr(settings, "razorpay_key_secret", "")

    txn, _ = _make_failed_txn(db_session)
    razorpay_order_id = "order_UEEYy8ufeivEjj"
    link = PaymentLink(
        transaction_id=txn.id,
        order_id=txn.order_id,
        provider="razorpay",
        provider_link_id="plink_REAL001",
        short_url="https://rzp.io/rzp/REAL001",
        reference_id=txn.order_id,
        amount_paise=txn.amount_paise,
        amount_paid_paise=0,
        currency="INR",
        description="Recovery payment",
        status="created",
        is_simulated=False,
        provider_payload={},
        created_at=utcnow() - timedelta(minutes=30),
        updated_at=utcnow() - timedelta(minutes=30),
    )
    db_session.add(link)
    db_session.commit()
    notes = {
        "recoverai_order_id": txn.order_id,
        "recoverai_transaction_id": str(txn.id),
        "recoverai_source": "recovery_approval",
    }
    now = int(time.time())

    failed_payment = {
        "id": "pay_REAL_FAILED_1",
        "entity": "payment",
        "amount": txn.amount_paise,
        "currency": "INR",
        "status": "failed",
        "order_id": razorpay_order_id,
        "method": "card",
        "error_code": "BAD_REQUEST_ERROR",
        "error_description": "international cards not supported",
        "email": "testmode.buyer@example.test",
        "created_at": now - 120,
        "notes": notes,
    }
    failed_event = {
        "id": "evt_REAL_FAILED_1",
        "entity": "event",
        "event": "payment.failed",
        "payload": {"payment": {"entity": failed_payment}},
    }
    first = _signed_post(client, failed_event, secret)
    assert first.status_code == 200, first.text
    assert first.json()["processing_status"] == "processed"

    db_session.expire_all()
    failed_row = (
        db_session.execute(
            select(Transaction).where(Transaction.payment_id == "pay_REAL_FAILED_1")
        )
        .scalars()
        .first()
    )
    assert failed_row is not None
    assert failed_row.order_id == txn.order_id
    assert failed_row.payment_status == PaymentStatus.FAILED.value
    assert failed_row.attempt_number == 2

    paid_payment = {
        "id": "pay_REAL_PAID_1",
        "entity": "payment",
        "amount": txn.amount_paise,
        "currency": "INR",
        "status": "captured",
        "order_id": razorpay_order_id,
        "method": "card",
        "email": "testmode.buyer@example.test",
        "created_at": now,
        "notes": notes,
    }
    paid_event = {
        "id": "evt_REAL_PAID_1",
        "entity": "event",
        "event": "payment_link.paid",
        "payload": {
            "payment_link": {
                "entity": {
                    "id": "plink_REAL001",
                    "entity": "payment_link",
                    "amount": txn.amount_paise,
                    "amount_paid": txn.amount_paise,
                    "currency": "INR",
                    "reference_id": txn.order_id,
                    "status": "paid",
                }
            },
            "payment": {"entity": paid_payment},
        },
    }
    good = _signed_post(client, paid_event, secret)
    assert good.status_code == 200, good.text
    body = good.json()
    assert body["processing_status"] == "processed"
    assert body["signature_verified"] is True
    assert body["provider"] == "razorpay"
    assert body["payment_link_id"] == "plink_REAL001"

    db_session.expire_all()
    paid_row = (
        db_session.execute(
            select(Transaction).where(Transaction.payment_id == "pay_REAL_PAID_1")
        )
        .scalars()
        .first()
    )
    assert paid_row is not None
    assert paid_row.order_id == txn.order_id
    assert paid_row.payment_status == PaymentStatus.SUCCEEDED.value
    assert paid_row.source == "razorpay_test"
    assert paid_row.is_synthetic is False
    assert paid_row.attempt_number == 3

    # No phantom order was created for Razorpay's internal order id.
    phantom = db_session.execute(
        select(Transaction).where(Transaction.order_id == razorpay_order_id)
    ).scalars().all()
    assert phantom == []

    db_session.refresh(txn)
    assert txn.payment_status == PaymentStatus.FAILED.value
    failed_row = db_session.get(Transaction, failed_row.id)
    assert failed_row.payment_status == PaymentStatus.FAILED.value
    refreshed_link = db_session.get(PaymentLink, link.id)
    assert refreshed_link is not None
    assert refreshed_link.status == "paid"
    assert refreshed_link.payment_id == "pay_REAL_PAID_1"
    assert refreshed_link.paid_at is not None

    timeline = client.get(f"/api/orders/{txn.order_id}/timeline")
    assert timeline.status_code == 200
    assert timeline.json()["verified_recovered"] is True
    order = client.get(f"/api/orders/{txn.order_id}").json()
    assert order["recovered"] is True
    assert order["latest_status"] == "succeeded"

    # Duplicate delivery is ignored and the audit chain still verifies.
    duplicate = _signed_post(client, paid_event, secret)
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    assert verify_audit_chain(db_session)["verified"] is True
