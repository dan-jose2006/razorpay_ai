from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.integrations.razorpay import client as razorpay_client_module
from app.integrations.razorpay.client import (
    MockRazorpayPaymentClient,
    RazorpayAPIError,
    RazorpayAuthError,
    RazorpayClientError,
    RazorpayNotFoundError,
    RazorpayPaymentClient,
)
from app.models.audit_log import AuditLog
from app.models.customer import Customer
from app.models.payment_link import PaymentLink
from app.models.recovery_action import RecoveryAction
from app.models.transaction import PaymentStatus, Transaction
from app.services.transaction_service import create_transaction_record


@pytest.fixture(autouse=True)
def _reset_mock_client():
    razorpay_client_module.reset_mock_client()
    yield
    razorpay_client_module.reset_mock_client()


def _payment(**overrides) -> dict:
    data = {
        "id": "pay_RZP001",
        "entity": "payment",
        "amount": 49900,
        "currency": "INR",
        "status": "captured",
        "order_id": "order_RZP001",
        "method": "upi",
        "email": "rzp.buyer@example.test",
        "error_code": None,
        "error_description": None,
        "created_at": int(time.time()) - 60,
    }
    data.update(overrides)
    return data


def _make_txn(
    db: Session,
    *,
    payment_id: str,
    order_id: str,
    status: str = "failed",
    amount_paise: int = 49900,
    email: str = "rzp.buyer@example.test",
    failure_code: str | None = "GATEWAY_ERROR",
    attempt_number: int = 1,
) -> Transaction:
    txn = create_transaction_record(
        db,
        payment_id=payment_id,
        order_id=order_id,
        customer_email=email,
        customer_name="Razorpay Test Buyer",
        amount_paise=amount_paise,
        payment_status=status,
        payment_method="upi",
        failure_code=failure_code if status == "failed" else None,
        failure_description="Gateway error" if status == "failed" else None,
        attempt_number=attempt_number,
        source="manual",
        is_synthetic=False,
    )
    db.commit()
    db.refresh(txn)
    return txn


class FakeRazorpayClient:
    """Fake Test Mode client injected in place of the real HTTP adapter."""

    mode = "razorpay_test"
    provider = "razorpay"
    simulated = False

    def __init__(self) -> None:
        self.payments: dict[str, dict] = {}
        self.links: dict[str, dict] = {}
        self.list_items: list[dict] = []
        self.created_payloads: list[dict] = []
        self.cancelled: list[str] = []
        self.fetch_error: Exception | None = None
        self.create_error: Exception | None = None
        self.list_error: Exception | None = None
        self.cancel_error: Exception | None = None
        self._counter = 0

    def fetch_payment(self, payment_id: str) -> dict:
        if self.fetch_error is not None:
            raise self.fetch_error
        if payment_id in self.payments:
            return dict(self.payments[payment_id])
        raise RazorpayNotFoundError("Payment not found on Razorpay.", status_code=404)

    def fetch_payments(self, *, from_ts: int, to_ts: int, count: int = 100, skip: int = 0) -> dict:
        if self.list_error is not None:
            raise self.list_error
        return {"entity": "collection", "count": len(self.list_items), "items": list(self.list_items)}

    def create_payment_link(self, payload: dict) -> dict:
        self.created_payloads.append(dict(payload))
        if self.create_error is not None:
            raise self.create_error
        self._counter += 1
        link_id = f"plink_TEST{self._counter:04d}"
        response = {
            "id": link_id,
            "entity": "payment_link",
            "amount": payload.get("amount"),
            "amount_paid": 0,
            "currency": payload.get("currency", "INR"),
            "reference_id": payload.get("reference_id"),
            "description": payload.get("description"),
            "customer": payload.get("customer"),
            "short_url": f"https://rzp.io/rzp/{link_id}",
            "status": "created",
            "created_at": int(time.time()),
        }
        self.links[link_id] = response
        return dict(response)

    def fetch_payment_link(self, link_id: str) -> dict:
        if self.fetch_error is not None:
            raise self.fetch_error
        if link_id not in self.links:
            raise RazorpayNotFoundError("Payment link not found.", status_code=404)
        return dict(self.links[link_id])

    def cancel_payment_link(self, link_id: str) -> dict:
        if self.cancel_error is not None:
            raise self.cancel_error
        self.cancelled.append(link_id)
        if link_id not in self.links:
            raise RazorpayNotFoundError("Payment link not found.", status_code=404)
        link = dict(self.links[link_id])
        link["status"] = "cancelled"
        link["cancelled_at"] = int(time.time())
        self.links[link_id] = link
        return dict(link)


def _install_fake(monkeypatch: pytest.MonkeyPatch, fake: FakeRazorpayClient) -> FakeRazorpayClient:
    monkeypatch.setattr(razorpay_client_module, "build_razorpay_client", lambda: fake)
    return fake


# ----------------------------- Configuration / health -----------------------------


def test_health_reports_test_mode_configuration_without_secrets(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "razorpay_key_id", "")
    monkeypatch.setattr(settings, "razorpay_key_secret", "")
    monkeypatch.setattr(settings, "recovery_max_contacts_per_customer_24h", 2)
    monkeypatch.setattr(settings, "razorpay_webhook_secret", "")
    monkeypatch.setattr(settings, "razorpay_test_mode", True)

    response = client.get("/api/health")
    assert response.status_code == 200
    payments = response.json()["payments"]
    assert payments["mode"] == "mock"
    assert payments["configured"] is False
    assert payments["test_mode"] is True
    assert payments["key_mode"] == "not_configured"
    assert payments["live_keys_blocked"] is False
    assert payments["payment_links_supported"] is True
    assert payments["integration_phase"] == "Phase 6"

    monkeypatch.setattr(settings, "razorpay_key_id", "rzp_test_example")
    monkeypatch.setattr(settings, "razorpay_key_secret", "test-secret")
    payments = client.get("/api/health").json()["payments"]
    assert payments["mode"] == "razorpay_test"
    assert payments["configured"] is True
    assert payments["key_mode"] == "test"
    assert payments["live_keys_blocked"] is False

    # Live keys are blocked while Test Mode is on (default).
    monkeypatch.setattr(settings, "razorpay_key_id", "rzp_live_example")
    payments = client.get("/api/health").json()["payments"]
    assert payments["mode"] == "mock"
    assert payments["configured"] is False
    assert payments["key_mode"] == "live"
    assert payments["live_keys_blocked"] is True

    # Explicitly disabling Test Mode allows live keys.
    monkeypatch.setattr(settings, "razorpay_test_mode", False)
    payments = client.get("/api/health").json()["payments"]
    assert payments["mode"] == "razorpay_live"
    assert payments["configured"] is True
    assert payments["live_keys_blocked"] is False

    lowered = response.text.lower()
    for key in ("key_secret", "webhook_secret", "password", "test-secret"):
        assert key not in lowered


# ----------------------------- Client adapters -----------------------------


def test_real_client_calls_razorpay_endpoints_with_basic_auth() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.headers["authorization"].startswith("Basic ")
        decoded = base64.b64decode(request.headers["authorization"].split(" ", 1)[1]).decode()
        assert decoded == "rzp_test_key:test_secret"
        path = request.url.path
        if path == "/v1/payments/pay_123":
            return httpx.Response(200, json=_payment(id="pay_123", order_id="order_123"))
        if path == "/v1/payments":
            return httpx.Response(200, json={"entity": "collection", "count": 0, "items": []})
        if path == "/v1/payment_links" and request.method == "POST":
            body = json.loads(request.content)
            return httpx.Response(
                201,
                json={
                    "id": "plink_123",
                    "entity": "payment_link",
                    "short_url": "https://rzp.io/rzp/plink_123",
                    "amount": body["amount"],
                    "currency": "INR",
                    "status": "created",
                    "reference_id": body.get("reference_id"),
                },
            )
        if path == "/v1/payment_links/plink_123" and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": "plink_123",
                    "short_url": "https://rzp.io/rzp/plink_123",
                    "status": "paid",
                    "amount_paid": 49900,
                },
            )
        if path == "/v1/payment_links/plink_123/cancel" and request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "id": "plink_123",
                    "short_url": "https://rzp.io/rzp/plink_123",
                    "status": "cancelled",
                },
            )
        return httpx.Response(404, json={"error": {"description": "not found"}})

    api = RazorpayPaymentClient(
        "rzp_test_key",
        "test_secret",
        base_url="https://api.razorpay.test",
        transport=httpx.MockTransport(handler),
    )

    payment = api.fetch_payment("pay_123")
    assert payment["id"] == "pay_123"
    assert payment["status"] == "captured"

    listing = api.fetch_payments(from_ts=100, to_ts=200, count=50, skip=5)
    assert listing["items"] == []
    listing_request = seen[-1]
    assert listing_request.url.params["from"] == "100"
    assert listing_request.url.params["to"] == "200"
    assert listing_request.url.params["count"] == "50"
    assert listing_request.url.params["skip"] == "5"

    link = api.create_payment_link(
        {
            "amount": 49900,
            "currency": "INR",
            "reference_id": "order_123",
            "customer": {"name": "Buyer", "email": "buyer@example.test"},
            "notify": {"email": False, "sms": False},
            "reminder_enable": False,
        }
    )
    assert link["id"] == "plink_123"
    assert "rzp.io" in link["short_url"]
    create_request = seen[-1]
    assert create_request.method == "POST"
    assert json.loads(create_request.content)["amount"] == 49900

    fetched = api.fetch_payment_link("plink_123")
    assert fetched["status"] == "paid"

    cancelled = api.cancel_payment_link("plink_123")
    assert cancelled["status"] == "cancelled"


def test_real_client_error_mapping() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/pay_401"):
            return httpx.Response(401, json={"error": {"description": "bad auth"}})
        if request.url.path.endswith("/pay_404"):
            return httpx.Response(404, json={"error": {"description": "missing"}})
        if request.url.path.endswith("/pay_500"):
            return httpx.Response(500, json={"error": {"description": "server error"}})
        if request.url.path.endswith("/pay_net"):
            raise httpx.ConnectError("network down")
        return httpx.Response(200, json={"id": "pay_ok"})

    api = RazorpayPaymentClient(
        "rzp_test_key",
        "test_secret",
        base_url="https://api.razorpay.test",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(RazorpayAuthError):
        api.fetch_payment("pay_401")
    with pytest.raises(RazorpayNotFoundError):
        api.fetch_payment("pay_404")
    with pytest.raises(RazorpayAPIError) as exc_info:
        api.fetch_payment("pay_500")
    assert exc_info.value.status_code == 500
    with pytest.raises(RazorpayClientError):
        api.fetch_payment("pay_net")
    with pytest.raises(RazorpayClientError):
        api.fetch_payment("bad id!")


def test_mock_adapter_is_clearly_labelled() -> None:
    mock = MockRazorpayPaymentClient()
    link = mock.create_payment_link(
        {"amount": 49900, "currency": "INR", "reference_id": "order_MOCK1"}
    )
    assert link["mock"] is True
    assert link["simulated"] is True
    assert link["provider"] == "razorpay_mock"
    assert link["id"].startswith("plink_MOCK")
    assert "checkout.recoverai.test" in link["short_url"]
    assert "provider=mock" in link["short_url"]

    fetched = mock.fetch_payment_link(link["id"])
    assert fetched["status"] == "created"
    cancelled = mock.cancel_payment_link(link["id"])
    assert cancelled["status"] == "cancelled"
    with pytest.raises(RazorpayNotFoundError):
        mock.fetch_payment_link("plink_UNKNOWN")

    payment = mock.fetch_payment("pay_MOCKPAY1")
    assert payment["mock"] is True
    assert payment["verified"] is False
    assert mock.fetch_payments(from_ts=0, to_ts=10)["items"] == []


# ----------------------------- Payment links API (mock mode) -----------------------------


def test_payment_link_api_mock_mode_create_list_cancel(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "razorpay_key_id", "")
    monkeypatch.setattr(settings, "razorpay_key_secret", "")
    monkeypatch.setattr(settings, "recovery_max_contacts_per_customer_24h", 2)
    txn = _make_txn(db_session, payment_id="pay_LNK001", order_id="order_LNK001")

    created = client.post("/api/payment-links", json={"transaction_id": txn.id})
    assert created.status_code == 201, created.text
    link = created.json()
    assert link["transaction_id"] == txn.id
    assert link["order_id"] == "order_LNK001"
    assert link["provider"] == "razorpay_mock"
    assert link["is_simulated"] is True
    assert link["status"] == "created"
    assert link["amount_paise"] == 49900
    assert link["currency"] == "INR"
    assert link["short_url"].startswith("https://checkout.recoverai.test/")

    duplicate = client.post("/api/payment-links", json={"transaction_id": txn.id})
    assert duplicate.status_code == 409

    listing = client.get("/api/payment-links", params={"transaction_id": txn.id})
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == link["id"]

    detail = client.get(f"/api/payment-links/{link['id']}")
    assert detail.status_code == 200
    assert detail.json()["provider_link_id"] == link["provider_link_id"]

    sync = client.post(f"/api/payment-links/{link['id']}/sync")
    assert sync.status_code == 200, sync.text
    assert sync.json()["payment_link"]["status"] == "created"
    assert sync.json()["payment_result"] is None

    cancel = client.post(
        f"/api/payment-links/{link['id']}/cancel", json={"actor": "ops_user"}
    )
    assert cancel.status_code == 200, cancel.text
    assert cancel.json()["status"] == "cancelled"
    assert cancel.json()["cancelled_at"] is not None
    assert client.post(f"/api/payment-links/{link['id']}/cancel").status_code == 409

    audits = list(
        db_session.execute(
            select(AuditLog).where(AuditLog.transaction_id == txn.id)
        ).scalars()
    )
    assert "payment_link_created" in {a.event_type for a in audits}
    assert "payment_link_cancelled" in {a.event_type for a in audits}

    assert client.get("/api/payment-links/999999").status_code == 404
    assert client.post("/api/payment-links", json={}).status_code == 422
    assert client.post("/api/payment-links", json={"transaction_id": 999999}).status_code == 404
    assert client.post("/api/payment-links", json={"order_id": "order_MISSING"}).status_code == 404
    assert (
        client.get("/api/payment-links", params={"status": "bad"}).status_code == 422
    )


def test_payment_link_blocked_for_succeeded_or_cancelled_order(
    client: TestClient, db_session: Session
) -> None:
    success = _make_txn(
        db_session, payment_id="pay_LNKS001", order_id="order_LNKS001", status="succeeded"
    )
    response = client.post("/api/payment-links", json={"transaction_id": success.id})
    assert response.status_code == 409
    assert "successful" in response.json()["detail"].lower()

    cancelled = _make_txn(
        db_session, payment_id="pay_LNKC001", order_id="order_LNKC001", status="cancelled"
    )
    response = client.post("/api/payment-links", json={"transaction_id": cancelled.id})
    assert response.status_code == 409

    # Order-level creation works for a failed order.
    failed = _make_txn(db_session, payment_id="pay_LNKO001", order_id="order_LNKO001")
    by_order = client.post("/api/payment-links", json={"order_id": failed.order_id})
    assert by_order.status_code == 201
    assert by_order.json()["transaction_id"] == failed.id


# ----------------------------- Payment status sync -----------------------------


def test_single_payment_sync_verifies_captured_and_handles_conflict(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _install_fake(monkeypatch, FakeRazorpayClient())

    pending = _make_txn(
        db_session, payment_id="pay_SYN001", order_id="order_SYN001", status="pending"
    )
    fake.payments["pay_SYN001"] = _payment(
        id="pay_SYN001", order_id="order_SYN001", status="captured"
    )
    response = client.post(f"/api/payments/{pending.id}/sync")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["mode"] == "razorpay_test"
    assert result["verified"] is True
    assert result["applied"] is True
    assert result["provider_status"] == "captured"
    assert result["previous_status"] == "pending"
    assert result["new_status"] == "succeeded"
    assert result["changed"] is True
    assert result["success_verified"] is True
    db_session.refresh(pending)
    assert pending.payment_status == PaymentStatus.SUCCEEDED.value
    audit = db_session.execute(
        select(AuditLog).where(
            AuditLog.transaction_id == pending.id,
            AuditLog.event_type == "razorpay_payment_synced",
        )
    ).scalars().first()
    assert audit is not None

    # A failed attempt cannot become succeeded on the same payment_id.
    failed = _make_txn(db_session, payment_id="pay_SYN002", order_id="order_SYN002")
    fake.payments["pay_SYN002"] = _payment(
        id="pay_SYN002", order_id="order_SYN002", status="captured"
    )
    conflict = client.post(f"/api/payments/{failed.id}/sync")
    assert conflict.status_code == 409
    db_session.refresh(failed)
    assert failed.payment_status == PaymentStatus.FAILED.value

    # Failed status from the provider refines failure metadata safely.
    failed2 = _make_txn(db_session, payment_id="pay_SYN003", order_id="order_SYN003")
    fake.payments["pay_SYN003"] = _payment(
        id="pay_SYN003",
        order_id="order_SYN003",
        status="failed",
        error_code="INSUFFICIENT_FUNDS",
        error_description="Not enough balance",
    )
    refined = client.post(f"/api/payments/{failed2.id}/sync")
    assert refined.status_code == 200
    db_session.refresh(failed2)
    assert failed2.failure_code == "INSUFFICIENT_FUNDS"
    assert failed2.payment_status == PaymentStatus.FAILED.value

    # Provider data that does not match the local transaction is rejected.
    mismatch = _make_txn(
        db_session, payment_id="pay_SYN004", order_id="order_SYN004", status="pending"
    )
    fake.payments["pay_SYN004"] = _payment(
        id="pay_SYN004", order_id="order_SYN004", status="captured", amount=50000
    )
    bad_amount = client.post(f"/api/payments/{mismatch.id}/sync")
    assert bad_amount.status_code == 422
    fake.payments["pay_SYN004"] = _payment(
        id="pay_SYN004", order_id="order_OTHER", status="captured"
    )
    bad_order = client.post(f"/api/payments/{mismatch.id}/sync")
    assert bad_order.status_code == 422
    db_session.refresh(mismatch)
    assert mismatch.payment_status == PaymentStatus.PENDING.value

    # Mock payment data is never accepted as verification.
    fake.payments["pay_SYN004"] = {"id": "pay_SYN004", "amount": 49900, "currency": "INR",
                                   "status": "captured", "order_id": "order_SYN004", "mock": True}
    mock_data = client.post(f"/api/payments/{mismatch.id}/sync")
    assert mock_data.status_code == 422

    # Provider errors.
    fake.fetch_error = RazorpayNotFoundError("missing", status_code=404)
    assert client.post(f"/api/payments/{mismatch.id}/sync").status_code == 404
    fake.fetch_error = RazorpayAPIError("boom", status_code=500)
    assert client.post(f"/api/payments/{mismatch.id}/sync").status_code == 502
    fake.fetch_error = None
    assert client.post("/api/payments/999999/sync").status_code == 404


def test_single_sync_in_mock_mode_changes_no_payment_status(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "razorpay_key_id", "")
    monkeypatch.setattr(settings, "razorpay_key_secret", "")
    monkeypatch.setattr(settings, "recovery_max_contacts_per_customer_24h", 2)
    txn = _make_txn(db_session, payment_id="pay_MOCKSYNC1", order_id="order_MOCKSYNC1")

    response = client.post(f"/api/payments/{txn.id}/sync")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "mock"
    assert body["simulated"] is True
    assert body["verified"] is False
    assert body["applied"] is False
    assert body["changed"] is False
    assert body["success_verified"] is False
    assert "credentials" in body["message"].lower()
    db_session.refresh(txn)
    assert txn.payment_status == PaymentStatus.FAILED.value

    audit = db_session.execute(
        select(AuditLog).where(
            AuditLog.transaction_id == txn.id,
            AuditLog.event_type == "razorpay_sync_skipped",
        )
    ).scalars().first()
    assert audit is not None


def test_full_sync_creates_updates_skips_and_stops_recovery(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _install_fake(monkeypatch, FakeRazorpayClient())

    existing_pending = _make_txn(
        db_session, payment_id="pay_FULL003", order_id="order_FULL003", status="pending"
    )
    existing_failed = _make_txn(
        db_session, payment_id="pay_FULL004", order_id="order_FULL004"
    )
    existing_success = _make_txn(
        db_session, payment_id="pay_FULL005", order_id="order_FULL005", status="succeeded"
    )
    existing_mismatch = _make_txn(
        db_session,
        payment_id="pay_FULL006",
        order_id="order_FULL006",
        status="pending",
        amount_paise=10000,
    )
    workflow_txn = _make_txn(db_session, payment_id="pay_FULLWORK", order_id="order_FULLWORK")
    rec = client.post(
        f"/api/recovery/{workflow_txn.id}/recommend", json={"action_type": "payment_reminder"}
    )
    assert rec.status_code == 201
    action_id = rec.json()["id"]

    fake.list_items = [
        _payment(
            id="pay_FULL001",
            order_id="order_FULL001",
            status="failed",
            error_code="CARD_DECLINED",
            error_description="Card declined",
            email="full.buyer@example.test",
        ),
        _payment(
            id="pay_FULL002",
            order_id="order_FULL001",
            status="captured",
            email="full.buyer@example.test",
        ),
        _payment(id="pay_FULL003", order_id="order_FULL003", status="captured"),
        _payment(id="pay_FULL004", order_id="order_FULL004", status="captured"),
        _payment(id="pay_FULL005", order_id="order_FULL005", status="captured"),
        _payment(id="pay_FULL006", order_id="order_FULL006", status="captured", amount=99900),
        _payment(id="pay_FULL007", order_id="order_FULL007", status="disputed"),
        _payment(id="pay_FULL008", order_id="order_FULLWORK", status="captured"),
    ]

    response = client.post(
        "/api/payments/sync", json={"from_ts": 1000, "to_ts": 2000, "count": 50, "skip": 0}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "razorpay_test"
    assert body["configured"] is True
    assert body["verified"] is True
    assert body["applied"] is True
    assert body["fetched"] == 8
    assert body["created"] == 3  # FULL001 failed, FULL002 success, FULL008 success
    assert body["updated"] == 1  # FULL003 pending -> succeeded
    assert body["unchanged"] == 1  # FULL005 already succeeded
    assert body["skipped"] == 3  # FULL004 conflict, FULL006 mismatch, FULL007 unsupported
    error_ids = {e["payment_id"] for e in body["errors"]}
    assert error_ids == {"pay_FULL004", "pay_FULL006", "pay_FULL007"}

    db_session.expire_all()
    full_failed = db_session.execute(
        select(Transaction).where(Transaction.payment_id == "pay_FULL001")
    ).scalar_one()
    assert full_failed.payment_status == "failed"
    assert full_failed.failure_code == "CARD_DECLINED"
    assert full_failed.failure_category == "payment_declined"
    assert full_failed.source == "razorpay_test"
    assert full_failed.is_synthetic is False

    full_success = db_session.execute(
        select(Transaction).where(Transaction.payment_id == "pay_FULL002")
    ).scalar_one()
    assert full_success.payment_status == "succeeded"
    assert full_success.order_id == "order_FULL001"
    assert full_success.attempt_number == 2

    db_session.refresh(existing_pending)
    assert existing_pending.payment_status == "succeeded"
    db_session.refresh(existing_failed)
    assert existing_failed.payment_status == "failed"
    db_session.refresh(existing_success)
    assert existing_success.payment_status == "succeeded"
    db_session.refresh(existing_mismatch)
    assert existing_mismatch.payment_status == "pending"

    # The verified success on the order stopped the open workflow.
    action = db_session.get(RecoveryAction, action_id)
    db_session.refresh(action)
    assert action.action_status == "cancelled"
    assert "payment_succeeded_verified" in action.outcome

    sync_audit = db_session.execute(
        select(AuditLog).where(AuditLog.event_type == "razorpay_sync_completed")
    ).scalars().first()
    assert sync_audit is not None
    assert sync_audit.meta["created"] == 3

    # A repeat sync is idempotent: nothing new is created.
    second = client.post(
        "/api/payments/sync", json={"from_ts": 1000, "to_ts": 2000, "count": 50}
    )
    assert second.status_code == 200
    assert second.json()["created"] == 0
    assert second.json()["fetched"] == 8

    # Validation and mock mode behavior.
    assert client.post("/api/payments/sync", json={"count": 0}).status_code == 422
    assert (
        client.post("/api/payments/sync", json={"from_ts": 2000, "to_ts": 1000}).status_code
        == 422
    )


def test_full_sync_mock_mode_reports_missing_credentials(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "razorpay_key_id", "")
    monkeypatch.setattr(settings, "razorpay_key_secret", "")
    monkeypatch.setattr(settings, "recovery_max_contacts_per_customer_24h", 2)
    response = client.post("/api/payments/sync", json={"count": 10})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "mock"
    assert body["configured"] is False
    assert body["applied"] is False
    assert body["fetched"] == 0
    assert "credentials" in body["message"].lower()
    audit = db_session.execute(
        select(AuditLog).where(AuditLog.event_type == "razorpay_sync_skipped")
    ).scalars().first()
    assert audit is not None


# ----------------------------- Real payment links + sync -----------------------------


def test_payment_link_creation_real_mode_and_sync_verifies_success(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _install_fake(monkeypatch, FakeRazorpayClient())
    failed = _make_txn(db_session, payment_id="pay_LNKRFAIL", order_id="order_LNKR001")

    created = client.post(
        "/api/payment-links",
        json={"transaction_id": failed.id, "description": "Recovery link"},
    )
    assert created.status_code == 201, created.text
    link = created.json()
    assert link["provider"] == "razorpay"
    assert link["is_simulated"] is False
    assert link["short_url"].startswith("https://rzp.io/rzp/")
    assert link["description"] == "Recovery link"
    payload = fake.created_payloads[0]
    assert payload["amount"] == 49900
    assert payload["currency"] == "INR"
    assert payload["reference_id"] == "order_LNKR001"
    assert payload["customer"]["email"] == "rzp.buyer@example.test"
    assert payload["notify"] == {"email": False, "sms": False}
    assert payload["reminder_enable"] is False
    assert payload["notes"]["recoverai_transaction_id"] == str(failed.id)

    # Provider reports the link as paid with a captured payment.
    fake.links[link["provider_link_id"]].update(
        {
            "status": "paid",
            "amount_paid": 49900,
            "paid_at": int(time.time()),
            "payments": [{"payment_id": "pay_LNKPAY1", "status": "captured"}],
        }
    )
    fake.payments["pay_LNKPAY1"] = _payment(
        id="pay_LNKPAY1",
        order_id="order_LNKR001",
        status="captured",
        email="rzp.buyer@example.test",
        created_at=int(time.time()),
    )

    synced = client.post(f"/api/payment-links/{link['id']}/sync")
    assert synced.status_code == 200, synced.text
    body = synced.json()
    assert body["payment_link"]["status"] == "paid"
    assert body["payment_link"]["payment_id"] == "pay_LNKPAY1"
    assert body["payment_link"]["paid_at"] is not None
    assert body["payment_link"]["amount_paid_paise"] == 49900
    result = body["payment_result"]
    assert result["verified"] is True
    assert result["success_verified"] is True
    assert result["provider_status"] == "captured"
    assert result["new_status"] == "succeeded"
    assert result["created"] is True

    order = client.get("/api/orders/order_LNKR001").json()
    assert order["attempts_count"] == 2
    assert order["latest_status"] == "succeeded"
    assert order["recovered"] is True

    # No new link for an already recovered order; paid link cannot be cancelled.
    assert client.post("/api/payment-links", json={"transaction_id": failed.id}).status_code == 409
    assert client.post(f"/api/payment-links/{link['id']}/cancel").status_code == 409

    db_session.expire_all()
    audits = list(
        db_session.execute(
            select(AuditLog).where(AuditLog.transaction_id == failed.id)
        ).scalars()
    )
    audit_events = {a.event_type for a in audits}
    assert "payment_link_created" in audit_events
    assert "payment_link_synced" in audit_events
    synced_audit = next(a for a in audits if a.event_type == "payment_link_synced")
    assert synced_audit.meta.get("source") == "reconciliation"
    assert synced_audit.meta.get("reconciliation") is True
    assert "reconciliation" in (synced_audit.decision_reason or "").lower()

    timeline = client.get("/api/orders/order_LNKR001/timeline")
    assert timeline.status_code == 200, timeline.text
    assert timeline.json()["verified_recovered"] is True
    assert timeline.json()["reconciliation"] is True


def test_payment_link_sync_maps_internal_razorpay_order_to_local_link_order(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _install_fake(monkeypatch, FakeRazorpayClient())
    failed = _make_txn(db_session, payment_id="pay_LNKR2FAIL", order_id="order_LNKR002")
    created = client.post("/api/payment-links", json={"transaction_id": failed.id})
    assert created.status_code == 201, created.text
    link = created.json()

    # Razorpay returns its own internal order_id on the payment entity.
    fake.links[link["provider_link_id"]].update(
        {
            "status": "paid",
            "amount_paid": 49900,
            "paid_at": int(time.time()),
            "payments": [{"payment_id": "pay_LNKR2PAY", "status": "captured"}],
        }
    )
    fake.payments["pay_LNKR2PAY"] = _payment(
        id="pay_LNKR2PAY",
        order_id="order_RZPINTERNAL002",
        status="captured",
        email="rzp.buyer@example.test",
        created_at=int(time.time()),
        notes={"recoverai_order_id": "order_LNKR002", "recoverai_transaction_id": str(failed.id)},
    )

    synced = client.post(f"/api/payment-links/{link['id']}/sync")
    assert synced.status_code == 200, synced.text
    body = synced.json()
    assert body["payment_link"]["status"] == "paid"
    assert body["payment_result"]["new_status"] == "succeeded"
    assert body["payment_result"]["order_id"] == "order_LNKR002"

    db_session.expire_all()
    paid_row = (
        db_session.execute(
            select(Transaction).where(Transaction.payment_id == "pay_LNKR2PAY")
        )
        .scalars()
        .first()
    )
    assert paid_row is not None
    assert paid_row.order_id == "order_LNKR002"
    assert paid_row.payment_status == "succeeded"
    assert (
        db_session.execute(
            select(Transaction).where(Transaction.order_id == "order_RZPINTERNAL002")
        ).scalars().all()
        == []
    )
    order = client.get("/api/orders/order_LNKR002").json()
    assert order["recovered"] is True
    assert order["latest_status"] == "succeeded"


def test_payment_link_cancel_real_mode_and_provider_errors(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _install_fake(monkeypatch, FakeRazorpayClient())
    txn = _make_txn(db_session, payment_id="pay_LNKC001", order_id="order_LNKC001")
    created = client.post("/api/payment-links", json={"transaction_id": txn.id})
    assert created.status_code == 201
    link = created.json()

    cancelled = client.post(f"/api/payment-links/{link['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert fake.cancelled == [link["provider_link_id"]]

    fake.create_error = RazorpayAPIError("provider down", status_code=500)
    txn2 = _make_txn(db_session, payment_id="pay_LNKC002", order_id="order_LNKC002")
    failed_create = client.post("/api/payment-links", json={"transaction_id": txn2.id})
    assert failed_create.status_code == 502

    link2_txn = _make_txn(db_session, payment_id="pay_LNKC003", order_id="order_LNKC003")
    fake.create_error = None
    link2 = client.post("/api/payment-links", json={"transaction_id": link2_txn.id}).json()
    fake.fetch_error = RazorpayAPIError("provider down", status_code=500)
    assert client.post(f"/api/payment-links/{link2['id']}/sync").status_code == 502
    fake.cancel_error = RazorpayAPIError("provider down", status_code=500)
    assert client.post(f"/api/payment-links/{link2['id']}/cancel").status_code == 502
    fake.cancel_error = None
    fake.fetch_error = None
    still_open = client.get(f"/api/payment-links/{link2['id']}").json()
    assert still_open["status"] == "created"


# ----------------------------- Payment link webhooks -----------------------------


def _link_webhook_payload(
    event_id: str,
    event: str,
    *,
    link_id: str,
    reference_id: str,
    payment_entity: dict | None = None,
) -> dict:
    payload: dict = {
        "id": event_id,
        "entity": "event",
        "event": event,
        "payload": {
            "payment_link": {
                "entity": {
                    "id": link_id,
                    "entity": "payment_link",
                    "reference_id": reference_id,
                    "status": "paid" if event == "payment_link.paid" else event.split(".")[-1],
                }
            }
        },
    }
    if payment_entity is not None:
        payload["payload"]["payment"] = {"entity": payment_entity}
    return payload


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


def test_signed_payment_link_paid_webhook_marks_link_and_stops_recovery(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "whsec_link_secret_123"
    monkeypatch.setattr(settings, "razorpay_webhook_secret", secret)
    monkeypatch.setattr(settings, "razorpay_key_id", "")
    monkeypatch.setattr(settings, "razorpay_key_secret", "")
    monkeypatch.setattr(settings, "recovery_max_contacts_per_customer_24h", 2)

    failed = _make_txn(db_session, payment_id="pay_WLF001", order_id="order_WLF001")
    rec = client.post(
        f"/api/recovery/{failed.id}/recommend", json={"action_type": "payment_reminder"}
    )
    assert rec.status_code == 201
    action_id = rec.json()["id"]
    link = client.post("/api/payment-links", json={"transaction_id": failed.id}).json()

    payment_entity = _payment(
        id="pay_WLF002",
        order_id="order_WLF001",
        status="captured",
        amount=49900,
        email="rzp.buyer@example.test",
        created_at=int(time.time()),
    )
    payload = _link_webhook_payload(
        "evt_LINKPAID1",
        "payment_link.paid",
        link_id=link["provider_link_id"],
        reference_id="order_WLF001",
        payment_entity=payment_entity,
    )

    # Invalid signature is rejected and changes nothing.
    body = json.dumps(payload).encode("utf-8")
    bad = client.post(
        "/api/webhooks/razorpay",
        content=body,
        headers={
            "content-type": "application/json",
            "X-Razorpay-Signature": "deadbeef",
            "X-Razorpay-Event-Id": "evt_LINKPAID1",
        },
    )
    assert bad.status_code == 401
    db_session.refresh(failed)
    assert failed.payment_status == "failed"

    good = _signed_post(client, payload, secret)
    assert good.status_code == 200, good.text
    response = good.json()
    assert response["processing_status"] == "processed"
    assert response["signature_verified"] is True
    assert response["provider"] == "razorpay"
    assert response["payment_link_id"] == link["provider_link_id"]
    assert response["transaction_id"] is not None

    db_session.expire_all()
    link_row = db_session.get(PaymentLink, link["id"])
    db_session.refresh(link_row)
    assert link_row.status == "paid"
    assert link_row.payment_id == "pay_WLF002"
    assert link_row.paid_at is not None

    order = client.get("/api/orders/order_WLF001").json()
    assert order["latest_status"] == "succeeded"
    assert order["recovered"] is True
    new_txn = db_session.get(Transaction, response["transaction_id"])
    assert new_txn.payment_status == "succeeded"
    assert new_txn.source == "razorpay_test"
    assert new_txn.is_synthetic is False
    assert new_txn.attempt_number == 2

    action = db_session.get(RecoveryAction, action_id)
    db_session.refresh(action)
    assert action.action_status == "cancelled"
    assert "payment_succeeded_verified" in action.outcome

    # Duplicate event is ignored.
    duplicate = _signed_post(client, payload, secret)
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["transaction_id"] is None

    db_session.expire_all()
    assert (
        db_session.execute(
            select(Transaction).where(Transaction.order_id == "order_WLF001")
        ).scalars().all().__len__()
        == 2
    )
    event_types = {
        a.event_type
        for a in db_session.execute(
            select(AuditLog).where(AuditLog.transaction_id == failed.id)
        ).scalars()
    }
    assert "payment_link_paid" in event_types
    assert "workflow_stopped" in event_types


def test_signed_payment_link_cancelled_webhook_updates_link_only(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "whsec_link_secret_456"
    monkeypatch.setattr(settings, "razorpay_webhook_secret", secret)
    monkeypatch.setattr(settings, "razorpay_key_id", "")
    monkeypatch.setattr(settings, "razorpay_key_secret", "")
    monkeypatch.setattr(settings, "recovery_max_contacts_per_customer_24h", 2)
    failed = _make_txn(db_session, payment_id="pay_WLC001", order_id="order_WLC001")
    link = client.post("/api/payment-links", json={"transaction_id": failed.id}).json()

    payload = _link_webhook_payload(
        "evt_LINKCAN1",
        "payment_link.cancelled",
        link_id=link["provider_link_id"],
        reference_id="order_WLC001",
    )
    response = _signed_post(client, payload, secret)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["processing_status"] == "processed"
    assert body["payment_link_id"] == link["provider_link_id"]
    assert body["transaction_id"] is None

    db_session.expire_all()
    link_row = db_session.get(PaymentLink, link["id"])
    db_session.refresh(link_row)
    assert link_row.status == "cancelled"
    assert link_row.cancelled_at is not None
    db_session.refresh(failed)
    assert failed.payment_status == "failed"


# ----------------------------- Recovery execution uses payment links -----------------------------


def test_recovery_execution_creates_and_reuses_simulated_payment_link(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "razorpay_key_id", "")
    monkeypatch.setattr(settings, "razorpay_key_secret", "")
    monkeypatch.setattr(settings, "recovery_max_contacts_per_customer_24h", 2)
    txn1 = _make_txn(db_session, payment_id="pay_EXE001", order_id="order_EXE001", attempt_number=1)
    txn2 = _make_txn(db_session, payment_id="pay_EXE002", order_id="order_EXE001", attempt_number=2)

    for txn in (txn1, txn2):
        rec = client.post(f"/api/recovery/{txn.id}/recommend", json={"action_type": "payment_reminder"})
        assert rec.status_code == 201
        assert rec.json()["action_status"] == "pending_approval"
        action_id = rec.json()["id"]
        approved = client.post(f"/api/recovery/{action_id}/approve", json={"approver": "ops"})
        assert approved.status_code == 200
        executed = client.post(f"/api/recovery/{action_id}/execute")
        assert executed.status_code == 200, executed.text
        result = executed.json()["execution_result"]
        assert result["simulated"] is True
        assert result["payment_link_provider"] == "razorpay_mock"
        assert result["payment_link_simulated"] is True
        assert result["payment_link_provider_id"].startswith("plink_MOCK")
        assert "simulated_notification" in result["provider"]

    db_session.expire_all()
    links = list(
        db_session.execute(
            select(PaymentLink).where(PaymentLink.order_id == "order_EXE001")
        ).scalars()
    )
    assert len(links) == 1
    assert links[0].provider == "razorpay_mock"
    assert links[0].is_simulated is True
    assert links[0].recovery_action_id is not None


def test_recovery_execution_fails_cleanly_if_payment_link_provider_fails(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _install_fake(monkeypatch, FakeRazorpayClient())
    txn = _make_txn(db_session, payment_id="pay_EXEF001", order_id="order_EXEF001")
    rec = client.post(f"/api/recovery/{txn.id}/recommend", json={"action_type": "payment_reminder"})
    action_id = rec.json()["id"]
    assert client.post(f"/api/recovery/{action_id}/approve", json={"approver": "ops"}).status_code == 200

    fake.create_error = RazorpayAPIError("provider unavailable", status_code=503)
    response = client.post(f"/api/recovery/{action_id}/execute")
    assert response.status_code == 502
    action = db_session.get(RecoveryAction, action_id)
    db_session.refresh(action)
    assert action.action_status == "failed"
    assert action.outcome == "payment_link_creation_failed"
    db_session.refresh(txn)
    assert txn.payment_status == PaymentStatus.FAILED.value
