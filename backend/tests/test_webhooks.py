import hashlib
import hmac
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401
from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models.transaction import Transaction
from app.models.webhook_event import WebhookEvent


def _entity(**overrides):
    entity = {
        "id": "pay_WH001",
        "entity": "payment",
        "amount": 75000,
        "currency": "INR",
        "status": "failed",
        "order_id": "order_WH001",
        "method": "upi",
        "error_code": "GATEWAY_ERROR",
        "error_description": "Temporary gateway failure",
        "email": "webhook.buyer@example.test",
        "contact": "+919999999999",
        "created_at": int(time.time()) - 120,
    }
    entity.update(overrides)
    return entity


def _event(event_id="evt_WH001", event="payment.failed", entity=None):
    if entity is None:
        status = {
            "payment.failed": "failed",
            "payment.captured": "captured",
            "payment.authorized": "authorized",
            "order.paid": "captured",
        }.get(event)
        entity = _entity(status=status) if status else _entity()
    return {
        "id": event_id,
        "entity": "event",
        "event": event,
        "payload": {"payment": {"entity": entity}},
    }


def _post(client: TestClient, payload: dict, headers: dict | None = None):
    return client.post("/api/webhooks/razorpay", json=payload, headers=headers or {})


def test_webhook_processed_then_duplicate_ignored(
    client: TestClient, db_session: Session, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "razorpay_webhook_secret", "")
    payload = _event()

    first = _post(client, payload)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["processing_status"] == "processed"
    assert body["duplicate"] is False
    assert body["signature_verified"] is False
    assert body["provider"] == "razorpay_mock"
    assert body["transaction_id"] is not None
    assert "created" in body["message"]

    db_session.expire_all()
    txns = db_session.execute(select(Transaction)).scalars().all()
    assert len(txns) == 1
    txn = txns[0]
    assert txn.payment_id == "pay_WH001"
    assert txn.order_id == "order_WH001"
    assert txn.payment_status == "failed"
    assert txn.failure_category == "temporary_gateway_issue"
    assert txn.failure_classified_at is not None
    assert txn.source == "razorpay_mock"
    assert txn.is_synthetic is True
    assert txn.attempt_number == 1
    assert txn.customer.email == "webhook.buyer@example.test"

    events = db_session.execute(select(WebhookEvent)).scalars().all()
    assert len(events) == 1
    assert events[0].provider == "razorpay_mock"
    assert events[0].provider_event_id == "evt_WH001"
    assert events[0].processing_status == "processed"
    assert events[0].processed_at is not None
    assert events[0].signature_verified is False

    duplicate = _post(client, payload)
    assert duplicate.status_code == 200
    dup_body = duplicate.json()
    assert dup_body["duplicate"] is True
    assert dup_body["processing_status"] == "processed"
    assert dup_body["transaction_id"] is None

    db_session.expire_all()
    assert db_session.execute(select(func.count(Transaction.id))).scalar_one() == 1
    assert db_session.execute(select(func.count(WebhookEvent.id))).scalar_one() == 1


def test_webhook_status_transitions_and_attempt_history(
    client: TestClient, db_session: Session, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "razorpay_webhook_secret", "")
    now = int(time.time())

    # Authorized then captured on the same payment_id is a valid transition.
    pay2 = _entity(
        id="pay_WH002",
        order_id="order_WH002",
        status="authorized",
        error_code=None,
        error_description=None,
        created_at=now - 100,
    )
    r = _post(client, _event("evt_WH101", "payment.authorized", pay2))
    assert r.status_code == 200
    txn_id = r.json()["transaction_id"]

    pay2_captured = dict(pay2, status="captured")
    r = _post(client, _event("evt_WH102", "payment.captured", pay2_captured))
    assert r.status_code == 200, r.text
    assert r.json()["processing_status"] == "processed"
    assert r.json()["transaction_id"] == txn_id
    assert "pending" in r.json()["message"] and "succeeded" in r.json()["message"]

    # Same status again under a new event ID is a safe no-op.
    r = _post(client, _event("evt_WH103", "payment.captured", pay2_captured))
    assert r.status_code == 200
    assert "unchanged" in r.json()["message"]

    # A failed attempt cannot move to succeeded.
    failed = _post(
        client,
        _event(
            "evt_WH104",
            "payment.failed",
            _entity(id="pay_WH003", order_id="order_WH003", status="failed"),
        ),
    )
    assert failed.status_code == 200
    failed_txn_id = failed.json()["transaction_id"]
    illegal = _post(
        client,
        _event(
            "evt_WH105",
            "payment.captured",
            _entity(
                id="pay_WH003",
                order_id="order_WH003",
                status="captured",
                error_code=None,
                error_description=None,
            ),
        ),
    )
    assert illegal.status_code == 409
    assert "Invalid status transition" in illegal.json()["detail"]

    db_session.expire_all()
    assert db_session.get(Transaction, failed_txn_id).payment_status == "failed"
    failed_event = db_session.execute(
        select(WebhookEvent).where(
            WebhookEvent.provider_event_id == "evt_WH105",
            WebhookEvent.provider == "razorpay_mock",
        )
    ).scalar_one()
    assert failed_event.processing_status == "failed"
    assert "Invalid status transition" in (failed_event.last_error or "")

    # Re-posting the failed event is treated as a duplicate, not reprocessed.
    again = _post(
        client,
        _event(
            "evt_WH105",
            "payment.captured",
            _entity(id="pay_WH003", status="captured", error_code=None, error_description=None),
        ),
    )
    assert again.status_code == 200
    assert again.json()["duplicate"] is True
    assert again.json()["processing_status"] == "failed"

    # A second attempt on the same order with a new payment_id becomes attempt 2.
    retry = _post(
        client,
        _event(
            "evt_WH106",
            "payment.captured",
            _entity(
                id="pay_WH004",
                order_id="order_WH003",
                status="captured",
                error_code=None,
                error_description=None,
                created_at=now,
            ),
        ),
    )
    assert retry.status_code == 200
    order = client.get("/api/orders/order_WH003").json()
    assert order["attempts_count"] == 2
    assert [a["attempt_number"] for a in order["attempts"]] == [1, 2]
    assert order["recovered"] is True
    assert order["at_risk"] is False


def test_webhook_unknown_failure_code_and_missing_code(
    client: TestClient, db_session: Session, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "razorpay_webhook_secret", "")

    r = _post(
        client,
        _event(
            "evt_WH201",
            "payment.failed",
            _entity(id="pay_WH201", error_code="SOME_NEW_CODE", error_description=None),
        ),
    )
    assert r.status_code == 200
    db_session.expire_all()
    txn = db_session.get(Transaction, r.json()["transaction_id"])
    assert txn.failure_code == "SOME_NEW_CODE"
    assert txn.failure_category == "unknown_failure"
    assert txn.failure_classified_at is not None

    r = _post(
        client,
        _event(
            "evt_WH202",
            "payment.failed",
            _entity(id="pay_WH202", error_code=None, error_description=None),
        ),
    )
    assert r.status_code == 200
    txn = db_session.get(Transaction, r.json()["transaction_id"])
    assert txn.failure_code is None
    assert txn.failure_category == "unknown_failure"
    assert txn.failure_classified_at is not None


def test_webhook_invalid_payloads(client: TestClient, db_session: Session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "razorpay_webhook_secret", "")

    assert client.post("/api/webhooks/razorpay", content=b"").status_code == 400
    assert (
        client.post(
            "/api/webhooks/razorpay",
            content=b"{not-json",
            headers={"content-type": "application/json"},
        ).status_code
        == 400
    )
    assert client.post("/api/webhooks/razorpay", json=["not", "an", "object"]).status_code == 400
    assert client.post("/api/webhooks/razorpay", json={"id": "evt_no_type"}).status_code == 400
    assert client.post("/api/webhooks/razorpay", json={"event": "payment.failed"}).status_code == 400

    # Missing payment entity -> 422, event recorded as failed.
    no_entity = {"id": "evt_WH301", "event": "payment.failed", "payload": {}}
    r = _post(client, no_entity)
    assert r.status_code == 422
    db_session.expire_all()
    ev = db_session.execute(
        select(WebhookEvent).where(WebhookEvent.provider_event_id == "evt_WH301")
    ).scalar_one()
    assert ev.processing_status == "failed"
    assert "payment entity is missing" in (ev.last_error or "")

    # Invalid amount -> 422.
    r = _post(
        client,
        _event("evt_WH302", "payment.failed", _entity(id="pay_WH302", amount="abc")),
    )
    assert r.status_code == 422

    # Entity status does not match event type -> 422.
    r = _post(
        client,
        _event("evt_WH303", "payment.failed", _entity(id="pay_WH303", status="captured")),
    )
    assert r.status_code == 422
    assert "does not match event" in json.dumps(r.json())

    # Unsupported event type is recorded and ignored with HTTP 200.
    r = _post(client, {"id": "evt_WH304", "event": "payment_link.paid", "payload": {}})
    assert r.status_code == 200
    assert r.json()["processing_status"] == "ignored"
    assert r.json()["duplicate"] is False

    db_session.expire_all()
    assert db_session.execute(select(func.count(Transaction.id))).scalar_one() == 0
    ignored = db_session.execute(
        select(WebhookEvent).where(WebhookEvent.provider_event_id == "evt_WH304")
    ).scalar_one()
    assert ignored.processing_status == "ignored"


def test_webhook_signature_verification(client: TestClient, db_session: Session, monkeypatch) -> None:
    secret = "whsec_test_secret_123"
    monkeypatch.setattr(settings, "razorpay_webhook_secret", secret)
    payload = _event(
        "evt_SIG001",
        "payment.captured",
        _entity(
            id="pay_SIG001",
            order_id="order_SIG001",
            status="captured",
            error_code=None,
            error_description=None,
        ),
    )
    body = json.dumps(payload).encode("utf-8")

    # Missing signature
    no_sig = client.post(
        "/api/webhooks/razorpay",
        content=body,
        headers={"content-type": "application/json"},
    )
    assert no_sig.status_code == 401

    # Wrong signature
    bad_sig = client.post(
        "/api/webhooks/razorpay",
        content=body,
        headers={
            "content-type": "application/json",
            "X-Razorpay-Signature": "deadbeef",
            "X-Razorpay-Event-Id": "evt_SIG001",
        },
    )
    assert bad_sig.status_code == 401

    db_session.expire_all()
    assert db_session.execute(select(func.count(WebhookEvent.id))).scalar_one() == 0
    assert db_session.execute(select(func.count(Transaction.id))).scalar_one() == 0

    signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    good = client.post(
        "/api/webhooks/razorpay",
        content=body,
        headers={
            "content-type": "application/json",
            "X-Razorpay-Signature": signature,
            "X-Razorpay-Event-Id": "evt_SIG001",
        },
    )
    assert good.status_code == 200, good.text
    good_body = good.json()
    assert good_body["processing_status"] == "processed"
    assert good_body["signature_verified"] is True
    assert good_body["provider"] == "razorpay"

    db_session.expire_all()
    txn = db_session.get(Transaction, good_body["transaction_id"])
    assert txn.payment_status == "succeeded"
    assert txn.source == "razorpay_test"
    assert txn.is_synthetic is False
    event = db_session.execute(
        select(WebhookEvent).where(WebhookEvent.provider_event_id == "evt_SIG001")
    ).scalar_one()
    assert event.provider == "razorpay"
    assert event.signature_verified is True

    # The same event with a bad signature is still rejected before duplicate lookup.
    replay_bad = client.post(
        "/api/webhooks/razorpay",
        content=body,
        headers={
            "content-type": "application/json",
            "X-Razorpay-Signature": "deadbeef",
            "X-Razorpay-Event-Id": "evt_SIG001",
        },
    )
    assert replay_bad.status_code == 401


def test_concurrent_duplicate_webhooks_processed_once(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "razorpay_webhook_secret", "")
    db_file = tmp_path / "webhook_concurrency.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def _override_get_db():
        session = TestSession()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db
    payload = _event(
        "evt_CONC001",
        "payment.failed",
        _entity(id="pay_CONC001", order_id="order_CONC001"),
    )
    barrier = threading.Barrier(2)

    def _worker():
        test_client = TestClient(app)
        barrier.wait(timeout=10)
        response = test_client.post("/api/webhooks/razorpay", json=payload)
        return response.status_code, response.json()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: _worker(), range(2)))
    finally:
        app.dependency_overrides.clear()
        engine.dispose()

    assert all(status_code == 200 for status_code, _ in results), results
    bodies = [body for _, body in results]
    assert sorted(body["duplicate"] for body in bodies) == [False, True]
    processed = [body for body in bodies if not body["duplicate"]][0]
    assert processed["processing_status"] == "processed"
    duplicate = [body for body in bodies if body["duplicate"]][0]
    assert duplicate["processing_status"] in {"processing", "processed"}

    with TestSession() as verify_session:
        assert verify_session.execute(select(func.count(WebhookEvent.id))).scalar_one() == 1
        assert verify_session.execute(select(func.count(Transaction.id))).scalar_one() == 1
        event = verify_session.execute(select(WebhookEvent)).scalar_one()
        assert event.processing_status == "processed"

    # A later retry is still a safe duplicate.
    follow_up_client = TestClient(app)
    try:
        app.dependency_overrides[get_db] = _override_get_db
        follow_up = follow_up_client.post("/api/webhooks/razorpay", json=payload)
        assert follow_up.status_code == 200
        assert follow_up.json()["duplicate"] is True
        assert follow_up.json()["processing_status"] == "processed"
    finally:
        app.dependency_overrides.clear()

    check_engine = create_engine(f"sqlite:///{db_file}")
    with check_engine.connect() as conn:
        from sqlalchemy import text

        assert conn.execute(text("SELECT COUNT(*) FROM webhook_events")).scalar_one() == 1
        assert conn.execute(text("SELECT COUNT(*) FROM transactions")).scalar_one() == 1
    check_engine.dispose()
