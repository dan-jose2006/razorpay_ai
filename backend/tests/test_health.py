from fastapi.testclient import TestClient


def test_health_ok(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"]["connected"] is True
    assert body["database"]["dialect"] == "sqlite"
    assert body["ai"]["provider"] == "groq"
    assert "timestamp" in body


def test_health_never_exposes_secrets(client: TestClient) -> None:
    body = client.get("/api/health").text.lower()
    for key in ("api_key", "key_secret", "webhook_secret", "password"):
        assert key not in body
