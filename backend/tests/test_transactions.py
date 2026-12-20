from fastapi.testclient import TestClient

from app.seed import seed_database


def test_seed_and_list_transactions(client: TestClient, db_session) -> None:
    result = seed_database(db_session)
    assert result["seeded"] is True
    assert result["transactions"] > 500

    response = client.get("/api/transactions", params={"page": 1, "page_size": 10})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == result["transactions"]
    assert len(body["items"]) == 10
    first = body["items"][0]
    assert first["is_synthetic"] is True
    assert first["source"] == "synthetic_demo"
    assert first["customer"]["email"].endswith("@example.test")


def test_filter_search_and_detail(client: TestClient, db_session) -> None:
    seed_database(db_session)

    failed = client.get("/api/transactions", params={"status": "failed", "page_size": 100})
    assert failed.status_code == 200
    assert all(item["payment_status"] == "failed" for item in failed.json()["items"])

    search = client.get("/api/transactions", params={"search": "customer001"})
    assert search.status_code == 200
    assert search.json()["total"] > 0
    assert all(
        item["customer"]["email"] == "c***@example.test"
        for item in search.json()["items"]
    )

    txn_id = search.json()["items"][0]["id"]
    detail = client.get(f"/api/transactions/{txn_id}")
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["id"] == txn_id
    assert len(detail_body["attempts"]) >= 1
    assert all(a["order_id"] == detail_body["order_id"] for a in detail_body["attempts"])


def test_invalid_filters_and_missing_transaction(client: TestClient) -> None:
    assert client.get("/api/transactions", params={"status": "bogus"}).status_code == 422
    assert client.get("/api/transactions", params={"method": "crypto"}).status_code == 422
    assert client.get("/api/transactions/999999").status_code == 404
    assert client.get("/api/transactions", params={"page": 0}).status_code == 422
