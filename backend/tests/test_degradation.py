"""Phase 2 tests: live payment degradation detector."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.customer import Customer
from app.models.phase_features import DegradationAlert
from app.models.transaction import PaymentStatus, Transaction
from app.services.audit_service import verify_audit_chain
from app.services.degradation_service import (
    evaluate_degradation,
    get_active_degradation_alert,
    get_degradation_status,
)
from app.services.recovery_service import recommend_recovery
from app.services.strategy_selector import select_strategy


def _customer(db: Session) -> Customer:
    c = Customer(
        name="Degradation Tester",
        email="deg.tester@example.test",
        notification_consent=True,
        opted_out=False,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


def _add_attempts(
    db: Session,
    customer: Customer,
    *,
    method: str,
    tag: str,
    succeeded: int,
    failed: int,
    start: datetime,
    end: datetime,
) -> None:
    total = succeeded + failed
    span = max(1.0, (end - start).total_seconds())
    for i in range(total):
        created = start + timedelta(seconds=span * (i + 0.5) / total)
        db.add(
            Transaction(
                payment_id=f"pay_{tag}_{i:03d}",
                order_id=f"order_{tag}_{i:03d}",
                customer_id=customer.id,
                amount_paise=120000,
                currency="INR",
                payment_status=(
                    PaymentStatus.SUCCEEDED.value if i < succeeded else PaymentStatus.FAILED.value
                ),
                payment_method=method,
                failure_code=None if i < succeeded else "GATEWAY_ERROR",
                failure_category=None if i < succeeded else "temporary_gateway_issue",
                attempt_number=1,
                source="synthetic_demo",
                is_synthetic=True,
                created_at=created,
                updated_at=created,
            )
        )
    db.commit()


def test_degradation_detection_threshold_creates_alert_and_audit(db_session: Session) -> None:
    cust = _customer(db_session)
    now = datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc)
    # Baseline: 47/50 = 94% over the trailing window.
    _add_attempts(
        db_session,
        cust,
        method="netbanking",
        tag="base",
        succeeded=47,
        failed=3,
        start=now - timedelta(minutes=180),
        end=now - timedelta(minutes=40),
    )
    # Current: 24/40 = 60% in the last 30 minutes.
    _add_attempts(
        db_session,
        cust,
        method="netbanking",
        tag="cur",
        succeeded=24,
        failed=16,
        start=now - timedelta(minutes=29),
        end=now - timedelta(minutes=1),
    )

    outcome = evaluate_degradation(db_session, now=now)
    assert outcome["enabled"] is True
    assert len(outcome["created"]) == 1
    alert = outcome["created"][0]
    assert alert["method"] == "netbanking"
    assert alert["status"] == "active"
    assert alert["baseline_rate_pct"] == pytest.approx(94.0)
    assert alert["current_rate_pct"] == pytest.approx(60.0)
    assert alert["drop_pct"] == pytest.approx(34.0)
    assert alert["alternate_rail"] == "upi"
    assert alert["strategy_switch"] == "retry_recommendation"
    assert alert["z_score"] >= 1.96

    from app.models.audit_log import AuditLog
    from sqlalchemy import select

    event_types = set(
        db_session.execute(select(AuditLog.event_type)).scalars().all()
    )
    assert "degradation_alert_created" in event_types
    assert "degradation_strategy_switch" in event_types
    assert verify_audit_chain(db_session)["verified"] is True


def test_degradation_min_sample_guard_blocks_alert(db_session: Session) -> None:
    cust = _customer(db_session)
    now = datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc)
    _add_attempts(
        db_session,
        cust,
        method="netbanking",
        tag="base",
        succeeded=47,
        failed=3,
        start=now - timedelta(minutes=180),
        end=now - timedelta(minutes=40),
    )
    # Only 5 recent attempts (min sample is 20) and all failed.
    _add_attempts(
        db_session,
        cust,
        method="netbanking",
        tag="cur",
        succeeded=0,
        failed=5,
        start=now - timedelta(minutes=25),
        end=now - timedelta(minutes=1),
    )
    outcome = evaluate_degradation(db_session, now=now)
    assert outcome["created"] == []
    assert get_active_degradation_alert(db_session, "netbanking") is None


def test_degradation_hysteresis_clears_only_after_recovery(db_session: Session) -> None:
    cust = _customer(db_session)
    now = datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc)
    _add_attempts(
        db_session,
        cust,
        method="netbanking",
        tag="hbase",
        succeeded=47,
        failed=3,
        start=now - timedelta(minutes=180),
        end=now - timedelta(minutes=40),
    )
    _add_attempts(
        db_session,
        cust,
        method="netbanking",
        tag="hcur",
        succeeded=24,
        failed=16,
        start=now - timedelta(minutes=29),
        end=now - timedelta(minutes=1),
    )
    first = evaluate_degradation(db_session, now=now)
    assert len(first["created"]) == 1
    alert_id = first["created"][0]["id"]

    # One window later: no new traffic, does not clear and does not flap.
    later = now + timedelta(minutes=40)
    second = evaluate_degradation(db_session, now=later)
    assert second["cleared"] == []
    assert second["created"] == []
    assert get_active_degradation_alert(db_session, "netbanking") is not None

    # Traffic recovers to 93% in the current window -> alert clears.
    _add_attempts(
        db_session,
        cust,
        method="netbanking",
        tag="hrec",
        succeeded=28,
        failed=2,
        start=later - timedelta(minutes=28),
        end=later - timedelta(minutes=1),
    )
    third = evaluate_degradation(db_session, now=later)
    assert len(third["cleared"]) == 1
    assert third["cleared"][0]["id"] == alert_id
    assert third["cleared"][0]["status"] == "cleared"
    assert get_active_degradation_alert(db_session, "netbanking") is None
    # Hysteresis: alert does not immediately re-trigger on the same evaluation.
    assert third["created"] == []
    alert_row = db_session.get(DegradationAlert, alert_id)
    assert alert_row is not None and alert_row.status == "cleared"
    assert verify_audit_chain(db_session)["verified"] is True


def test_degradation_switch_changes_strategy_and_audits(db_session: Session) -> None:
    cust = _customer(db_session)
    now = datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc)
    _add_attempts(
        db_session,
        cust,
        method="netbanking",
        tag="sbase",
        succeeded=47,
        failed=3,
        start=now - timedelta(minutes=180),
        end=now - timedelta(minutes=40),
    )
    _add_attempts(
        db_session,
        cust,
        method="netbanking",
        tag="scur",
        succeeded=24,
        failed=16,
        start=now - timedelta(minutes=29),
        end=now - timedelta(minutes=1),
    )
    assert len(evaluate_degradation(db_session, now=now)["created"]) == 1

    # New failed netbanking payment created at the same simulated time.
    txn = Transaction(
        payment_id="pay_deg_switch_1",
        order_id="order_deg_switch_1",
        customer_id=cust.id,
        amount_paise=120000,
        currency="INR",
        payment_status=PaymentStatus.FAILED.value,
        payment_method="netbanking",
        failure_code="GATEWAY_ERROR",
        failure_description="Simulated issuer timeout",
        failure_category="temporary_gateway_issue",
        attempt_number=1,
        source="synthetic_demo",
        is_synthetic=True,
        created_at=now,
        updated_at=now,
    )
    db_session.add(txn)
    db_session.commit()
    db_session.refresh(txn)

    choice = select_strategy(db_session, txn, ensure_diagnosis=False)
    assert choice.strategy_source == "degradation_switch"
    assert choice.action_type == "retry_recommendation"
    assert "alternate rail 'upi'" in choice.recommended_reason

    action = recommend_recovery(db_session, txn.id, now=now)
    assert action.action_type == "retry_recommendation"

    from app.models.audit_log import AuditLog
    from sqlalchemy import select

    switches = list(
        db_session.execute(
            select(AuditLog).where(AuditLog.event_type == "degradation_strategy_switch")
        ).scalars()
    )
    # One method-scope switch on alert creation plus one transaction-scope switch.
    assert len(switches) >= 2
    assert any(a.transaction_id == txn.id for a in switches)
    assert verify_audit_chain(db_session)["verified"] is True


def test_degradation_inject_status_and_manual_override(client: TestClient, db_session: Session) -> None:
    _customer(db_session)
    injected = client.post("/api/degradation/inject", json={"method": "netbanking"})
    assert injected.status_code == 200, injected.text
    body = injected.json()
    assert body["injected"]["simulated"] is True
    assert len(body["created"]) == 1
    alert_method = body["created"][0]["method"]
    assert alert_method == "netbanking"

    status = client.get("/api/degradation/status")
    assert status.status_code == 200
    status_body = status.json()
    assert status_body["enabled"] is True
    assert len(status_body["active_alerts"]) >= 1
    assert any(point["method"] == "netbanking" for point in status_body["series"])

    override = client.post(
        "/api/degradation/override",
        json={"action": "clear", "method": "netbanking", "reason": "Test manual override"},
    )
    assert override.status_code == 200, override.text
    assert override.json()["cleared_alert_ids"]
    assert get_active_degradation_alert(db_session, "netbanking") is None
    assert verify_audit_chain(db_session)["verified"] is True
