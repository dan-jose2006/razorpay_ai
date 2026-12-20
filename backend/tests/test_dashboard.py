from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.customer import Customer
from app.models.transaction import FailureCategory, PaymentStatus, Transaction


def _txn(
    customer_id: int,
    *,
    payment_id: str,
    order_id: str,
    status: PaymentStatus,
    days_ago: float,
    amount_paise: int,
    attempt: int = 1,
    method: str = "upi",
    failure_code: str | None = None,
    failure_category: FailureCategory | None = None,
) -> Transaction:
    created = utcnow() - timedelta(days=days_ago)
    return Transaction(
        payment_id=payment_id,
        order_id=order_id,
        customer_id=customer_id,
        amount_paise=amount_paise,
        currency="INR",
        payment_status=status.value,
        payment_method=method,
        failure_code=failure_code,
        failure_description="seeded test failure" if status == PaymentStatus.FAILED else None,
        failure_category=failure_category.value if failure_category else None,
        attempt_number=attempt,
        source="synthetic_demo",
        is_synthetic=True,
        created_at=created,
        updated_at=created,
    )


def _seed_metrics_fixture(db: Session) -> None:
    customer = Customer(name="Test User", email="test@example.test", notification_consent=True, opted_out=False)
    db.add(customer)
    db.flush()

    rows = [
        # Order A: one failed attempt 10 days ago, never recovered -> expired failure, at risk
        _txn(customer.id, payment_id="pay_A1", order_id="order_A", status=PaymentStatus.FAILED,
             days_ago=10, amount_paise=100_000, failure_code="GATEWAY_ERROR",
             failure_category=FailureCategory.TEMPORARY_GATEWAY_ISSUE),
        # Order B: failed 5 days ago, succeeded 2 days ago -> verified recovery within window
        _txn(customer.id, payment_id="pay_B1", order_id="order_B", status=PaymentStatus.FAILED,
             days_ago=5, amount_paise=200_000, method="card", failure_code="TIMEOUT",
             failure_category=FailureCategory.TIMEOUT),
        _txn(customer.id, payment_id="pay_B2", order_id="order_B", status=PaymentStatus.SUCCEEDED,
             days_ago=2, amount_paise=200_000, method="card", attempt=2),
        # Order C: ordinary success -> not recovered revenue, not at risk
        _txn(customer.id, payment_id="pay_C1", order_id="order_C", status=PaymentStatus.SUCCEEDED,
             days_ago=4, amount_paise=50_000, method="netbanking"),
        # Order D: two failed attempts, same order -> counted once (unresolved, inside window)
        _txn(customer.id, payment_id="pay_D1", order_id="order_D", status=PaymentStatus.FAILED,
             days_ago=2, amount_paise=30_000, failure_code="CARD_DECLINED",
             failure_category=FailureCategory.PAYMENT_DECLINED),
        _txn(customer.id, payment_id="pay_D2", order_id="order_D", status=PaymentStatus.FAILED,
             days_ago=1, amount_paise=30_000, attempt=2, failure_code="CARD_DECLINED",
             failure_category=FailureCategory.PAYMENT_DECLINED),
        # Order E: pending attempt -> at risk, no failure recorded
        _txn(customer.id, payment_id="pay_E1", order_id="order_E", status=PaymentStatus.PENDING,
             days_ago=1, amount_paise=70_000, method="wallet"),
    ]
    db.add_all(rows)
    db.commit()


def test_overview_metrics_are_order_level_and_verified(client: TestClient, db_session: Session) -> None:
    _seed_metrics_fixture(db_session)

    response = client.get("/api/dashboard/overview")
    assert response.status_code == 200
    body = response.json()
    m = body["metrics"]

    assert m["total_transactions"] == 7
    assert m["total_orders"] == 5
    assert m["successful_payments"] == 2
    assert m["failed_payments"] == 4
    assert m["pending_payments"] == 1

    # A (100000) + D (30000 once, not twice) + E (70000)
    assert m["revenue_at_risk_paise"] == 200_000
    assert m["at_risk_orders"] == 3

    # Only order B had a failure followed by a verified success.
    assert m["verified_recovered_revenue_paise"] == 200_000
    assert m["recovered_orders"] == 1

    # Recovered-in-window (B=1) / (B + expired failure A=1); D is unresolved and excluded.
    assert m["completed_failed_orders"] == 2
    assert m["unresolved_failed_orders"] == 1
    assert m["recovery_rate_percent"] == 50.0
    assert m["active_workflows"] == 0

    assert len(body["daily_trend"]) == 30
    methods = {item["method"]: item for item in body["payment_method_distribution"]}
    assert methods["card"]["count"] == 1
    assert methods["card"]["amount_paise"] == 200_000
    assert body["source_mix"][0]["is_synthetic"] is True


def test_overview_empty_database(client: TestClient) -> None:
    response = client.get("/api/dashboard/overview")
    assert response.status_code == 200
    m = response.json()["metrics"]
    assert m["total_transactions"] == 0
    assert m["revenue_at_risk_paise"] == 0
    assert m["recovery_rate_percent"] == 0.0
