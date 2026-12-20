from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.customer import Customer
from app.models.transaction import Transaction


def _payload(**overrides):
    payload = {
        "payment_id": "pay_TM001",
        "order_id": "order_TM001",
        "customer_email": "Asha@Example.Test",
        "customer_name": "Asha Rao",
        "amount_paise": 49900,
        "currency": "INR",
        "payment_status": "failed",
        "payment_method": "UPI",
        "failure_code": "gateway_error",
        "failure_description": "Gateway returned a temporary error",
        "attempt_number": 1,
    }
    payload.update(overrides)
    return payload


def test_create_valid_failed_transaction(client: TestClient, db_session: Session) -> None:
    response = client.post("/api/transactions", json=_payload())
    assert response.status_code == 201
    body = response.json()

    assert body["payment_id"] == "pay_TM001"
    assert body["customer"]["email"] == "a***@example.test"
    assert body["customer"]["name"] == "Asha Rao"
    assert body["payment_method"] == "upi"
    assert body["failure_code"] == "GATEWAY_ERROR"
    assert body["failure_category"] == "temporary_gateway_issue"
    assert body["failure_classified_at"] is not None
    assert body["source"] == "manual"
    assert body["is_synthetic"] is False

    assert db_session.execute(select(func.count(Transaction.id))).scalar_one() == 1
    assert db_session.execute(select(func.count(Customer.id))).scalar_one() == 1


def test_create_transaction_invalid_inputs(client: TestClient) -> None:
    invalid_overrides = [
        {"amount_paise": 0},
        {"amount_paise": -100},
        {"amount_paise": "abc"},
        {"currency": "USD"},
        {"payment_method": "crypto"},
        {"payment_status": "succeeded", "failure_code": "GATEWAY_ERROR"},
        {"payment_status": "succeeded", "failure_description": "Should not be allowed"},
        {"customer_email": "not-an-email"},
        {"payment_id": "bad id/with spaces"},
        {"created_at": (utcnow() + timedelta(days=1)).isoformat()},
    ]
    for index, override in enumerate(invalid_overrides):
        payload = _payload(payment_id=f"pay_BAD_{index}", order_id=f"order_BAD_{index}")
        payload.update(override)
        response = client.post("/api/transactions", json=payload)
        assert response.status_code == 422, (override, response.text)

    # Unknown extra field is rejected.
    response = client.post("/api/transactions", json=_payload(payment_id="pay_EXTRA", surprise="x"))
    assert response.status_code == 422

    # Duplicate payment_id is a conflict.
    assert client.post("/api/transactions", json=_payload()).status_code == 201
    duplicate = client.post("/api/transactions", json=_payload(order_id="order_OTHER"))
    assert duplicate.status_code == 409


def test_unknown_failure_code_stays_unknown(client: TestClient) -> None:
    response = client.post(
        "/api/transactions",
        json=_payload(
            payment_id="pay_UNK001",
            failure_code="BRAND_NEW_GATEWAY_CODE",
        ),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["failure_code"] == "BRAND_NEW_GATEWAY_CODE"
    assert body["failure_category"] == "unknown_failure"
    assert body["failure_classified_at"] is not None

    # Missing failure code also classifies as unknown_failure.
    response = client.post(
        "/api/transactions",
        json=_payload(
            payment_id="pay_UNK002",
            failure_code=None,
            failure_description=None,
        ),
    )
    assert response.status_code == 201
    assert response.json()["failure_category"] == "unknown_failure"
    assert response.json()["failure_code"] is None


def test_status_transitions_are_validated(client: TestClient, db_session: Session) -> None:
    created = client.post(
        "/api/transactions",
        json=_payload(
            payment_id="pay_TRANS001",
            order_id="order_TRANS001",
            payment_status="created",
            failure_code=None,
            failure_description=None,
        ),
    ).json()

    # created -> pending
    r = client.patch(f"/api/transactions/{created['id']}", json={"payment_status": "pending"})
    assert r.status_code == 200 and r.json()["payment_status"] == "pending"

    # pending -> failed records deterministic classification
    r = client.patch(
        f"/api/transactions/{created['id']}",
        json={"payment_status": "failed", "failure_code": "SOME_FUTURE_CODE"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["payment_status"] == "failed"
    assert body["failure_category"] == "unknown_failure"
    assert body["failure_classified_at"] is not None

    # A failed attempt cannot become succeeded. A retry must be a new attempt.
    r = client.patch(f"/api/transactions/{created['id']}", json={"payment_status": "succeeded"})
    assert r.status_code == 409
    assert "Invalid status transition" in r.json()["detail"]
    db_session.expire_all()
    assert db_session.get(Transaction, created["id"]).payment_status == "failed"

    # failed -> cancelled is allowed
    r = client.patch(f"/api/transactions/{created['id']}", json={"payment_status": "cancelled"})
    assert r.status_code == 200 and r.json()["payment_status"] == "cancelled"

    # cancelled is terminal
    r = client.patch(f"/api/transactions/{created['id']}", json={"payment_status": "pending"})
    assert r.status_code == 409

    # succeeded -> refunded allowed; refunded -> failed blocked
    ok_txn = client.post(
        "/api/transactions",
        json=_payload(
            payment_id="pay_TRANS002",
            order_id="order_TRANS002",
            payment_status="succeeded",
            failure_code=None,
            failure_description=None,
        ),
    ).json()
    assert client.patch(f"/api/transactions/{ok_txn['id']}", json={"payment_status": "refunded"}).status_code == 200
    assert client.patch(f"/api/transactions/{ok_txn['id']}", json={"payment_status": "failed"}).status_code == 409

    # Validation and not-found cases
    assert client.patch(f"/api/transactions/{ok_txn['id']}", json={"payment_status": "bogus"}).status_code == 422
    assert (
        client.patch(
            f"/api/transactions/{ok_txn['id']}",
            json={"payment_status": "succeeded", "failure_code": "GATEWAY_ERROR"},
        ).status_code
        == 422
    )
    assert client.patch("/api/transactions/999999", json={"payment_status": "pending"}).status_code == 404


def test_attempt_history_order_grouping_and_metrics(client: TestClient, db_session: Session) -> None:
    now = utcnow()
    # Order A: attempt 1 fails, attempt 2 succeeds -> verified recovery.
    a1 = client.post(
        "/api/transactions",
        json=_payload(
            payment_id="pay_GRP_A1",
            order_id="order_GRP_A",
            amount_paise=250000,
            failure_code="GATEWAY_ERROR",
            attempt_number=1,
            created_at=(now - timedelta(days=3)).isoformat(),
        ),
    )
    assert a1.status_code == 201
    a2 = client.post(
        "/api/transactions",
        json=_payload(
            payment_id="pay_GRP_A2",
            order_id="order_GRP_A",
            amount_paise=250000,
            payment_status="succeeded",
            failure_code=None,
            failure_description=None,
            attempt_number=2,
            created_at=(now - timedelta(days=1)).isoformat(),
        ),
    )
    assert a2.status_code == 201

    # Order B: two failed attempts on one obligation -> count the amount once.
    for attempt in (1, 2):
        res = client.post(
            "/api/transactions",
            json=_payload(
                payment_id=f"pay_GRP_B{attempt}",
                order_id="order_GRP_B",
                amount_paise=100000,
                failure_code="CARD_DECLINED",
                attempt_number=attempt,
                created_at=(now - timedelta(days=1, hours=attempt)).isoformat(),
            ),
        )
        assert res.status_code == 201

    detail = client.get(f"/api/transactions/{a1.json()['id']}")
    assert detail.status_code == 200
    detail_body = detail.json()
    assert len(detail_body["attempts"]) == 2
    assert [a["attempt_number"] for a in detail_body["attempts"]] == [1, 2]
    assert detail_body["order"]["order_id"] == "order_GRP_A"
    assert detail_body["order"]["attempts_count"] == 2
    assert detail_body["order"]["latest_status"] == "succeeded"
    assert detail_body["order"]["at_risk"] is False
    assert detail_body["order"]["recovered"] is True
    assert detail_body["order"]["recovered_at"] is not None

    order = client.get("/api/orders/order_GRP_B")
    assert order.status_code == 200
    order_body = order.json()
    assert order_body["attempts_count"] == 2
    assert order_body["amount_paise"] == 100000
    assert order_body["at_risk"] is True
    assert order_body["recovered"] is False
    assert len(order_body["attempts"]) == 2
    assert client.get("/api/orders/order_MISSING").status_code == 404

    metrics = client.get("/api/dashboard/overview").json()["metrics"]
    assert metrics["total_transactions"] == 4
    assert metrics["total_orders"] == 2
    assert metrics["revenue_at_risk_paise"] == 100000
    assert metrics["at_risk_orders"] == 1
    assert metrics["verified_recovered_revenue_paise"] == 250000
    assert metrics["recovered_orders"] == 1


def test_list_sorting_filtering_dates_and_facets(client: TestClient) -> None:
    rows = [
        ("pay_S1", "order_S1", 50000, "card", "succeeded", None, "2026-12-01T10:00:00Z"),
        ("pay_S2", "order_S2", 80000, "upi", "failed", "TIMEOUT", "2026-12-05T10:00:00Z"),
        ("pay_S3", "order_S3", 30000, "wallet", "pending", None, "2026-12-10T10:00:00Z"),
        ("pay_S4", "order_S4", 20000, "netbanking", "failed", "CARD_DECLINED", "2026-12-12T10:00:00Z"),
    ]
    for payment_id, order_id, amount, method, status, code, created in rows:
        res = client.post(
            "/api/transactions",
            json=_payload(
                payment_id=payment_id,
                order_id=order_id,
                customer_email=f"{payment_id.lower()}@example.test",
                amount_paise=amount,
                payment_method=method,
                payment_status=status,
                failure_code=code,
                failure_description="Declined" if code else None,
                created_at=created,
            ),
        )
        assert res.status_code == 201, res.text

    by_category = client.get("/api/transactions", params={"failure_category": "timeout"})
    assert by_category.status_code == 200
    assert [i["payment_id"] for i in by_category.json()["items"]] == ["pay_S2"]

    by_date = client.get(
        "/api/transactions",
        params={"date_from": "2026-12-09", "date_to": "2026-12-11"},
    )
    assert [i["payment_id"] for i in by_date.json()["items"]] == ["pay_S3"]

    asc = client.get(
        "/api/transactions", params={"sort_by": "amount_paise", "sort_order": "asc"}
    ).json()["items"]
    assert [i["payment_id"] for i in asc] == ["pay_S4", "pay_S3", "pay_S1", "pay_S2"]

    desc = client.get(
        "/api/transactions", params={"sort_by": "amount_paise", "sort_order": "desc"}
    ).json()["items"]
    assert [i["payment_id"] for i in desc] == ["pay_S2", "pay_S1", "pay_S3", "pay_S4"]

    chronological = client.get(
        "/api/transactions", params={"sort_by": "created_at", "sort_order": "asc"}
    ).json()["items"]
    assert [i["payment_id"] for i in chronological] == ["pay_S1", "pay_S2", "pay_S3", "pay_S4"]

    combined = client.get(
        "/api/transactions",
        params={"status": "failed", "method": "upi", "sort_by": "payment_id", "sort_order": "asc"},
    ).json()
    assert [i["payment_id"] for i in combined["items"]] == ["pay_S2"]

    assert client.get("/api/transactions", params={"failure_category": "bogus"}).status_code == 422
    assert (
        client.get(
            "/api/transactions", params={"date_from": "2026-12-12", "date_to": "2026-12-01"}
        ).status_code
        == 422
    )
    assert client.get("/api/transactions", params={"sort_by": "password"}).status_code == 422

    facets = client.get("/api/transactions/facets")
    assert facets.status_code == 200
    facet_body = facets.json()
    assert facet_body["total"] == 4
    assert set(facet_body["statuses"]) == {"succeeded", "failed", "pending"}
    assert set(facet_body["methods"]) == {"card", "upi", "wallet", "netbanking"}
    assert set(facet_body["failure_categories"]) == {"timeout", "payment_declined"}
    assert facet_body["sources"] == ["manual"]
    assert facet_body["min_created_at"].startswith("2026-12-01")
