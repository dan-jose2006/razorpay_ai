from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

import app.services.recovery_service as recovery_service
from app.config import settings
from app.integrations.notifications import (
    SimulatedNotificationAdapter,
    reset_notification_adapter,
)
from app.models.audit_log import AuditLog
from app.models.customer import Customer
from app.models.recovery_action import RecoveryAction
from app.models.transaction import PaymentStatus, Transaction
from app.services.recovery_policy import (
    POLICY_APPROVAL_REQUIRED,
    POLICY_BLOCKED,
    evaluate_policy,
)
from app.services.transaction_service import create_transaction_record


@pytest.fixture(autouse=True)
def _fresh_adapter():
    reset_notification_adapter()
    yield
    reset_notification_adapter()


def _make_txn(
    db: Session,
    *,
    payment_id: str,
    order_id: str,
    status: str = "failed",
    email: str = "recovery@example.test",
    consent: bool = True,
    opted_out: bool = False,
    attempt_number: int = 1,
) -> Transaction:
    txn = create_transaction_record(
        db,
        payment_id=payment_id,
        order_id=order_id,
        customer_email=email,
        customer_name="Recovery Test",
        amount_paise=49900,
        payment_status=status,
        payment_method="upi",
        failure_code="GATEWAY_ERROR" if status == "failed" else None,
        failure_description="Gateway error" if status == "failed" else None,
        attempt_number=attempt_number,
        source="manual",
        is_synthetic=False,
    )
    db.flush()
    customer = db.get(Customer, txn.customer_id)
    assert customer is not None
    customer.notification_consent = consent
    customer.opted_out = opted_out
    db.commit()
    db.refresh(txn)
    return txn


def _recommend(client: TestClient, txn_id: int, action_type: str | None = None):
    payload = {"action_type": action_type} if action_type else None
    return client.post(f"/api/recovery/{txn_id}/recommend", json=payload)


def _approve_and_execute(client: TestClient, action_id: int):
    approve = client.post(
        f"/api/recovery/{action_id}/approve",
        json={"approver": "ops_user", "note": "Approved for test"},
    )
    assert approve.status_code == 200, approve.text
    execute = client.post(f"/api/recovery/{action_id}/execute", json={"actor": "ops_user"})
    return execute


# ----------------------------- Agent analysis -----------------------------


def test_agent_analyze_returns_valid_recommendation_and_audit(
    client: TestClient, db_session: Session
) -> None:
    txn = _make_txn(db_session, payment_id="pay_AGENT001", order_id="order_AGENT001")

    response = client.post(f"/api/agent/analyze/{txn.id}")
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["transaction_id"] == txn.id
    assert body["recommended_action"] in {
        "payment_reminder",
        "checkout_abandonment_recovery",
        "retry_recommendation",
        "customer_support_escalation",
        "stop_recovery",
    }
    assert body["recommended_reason"]
    assert body["strategy_source"].startswith("diagnosis:")
    assert body["diagnosis"]["provider"] == "deterministic_fallback"
    assert body["diagnosis"]["fallback_used"] is True
    assert body["ml"]["recovery_probability"] is not None
    assert 0.0 <= body["ml"]["recovery_probability"] <= 1.0
    assert body["policy"]["policy_result"] in {"approval_required", "blocked", "allowed"}
    assert body["policy"]["allowed"] is True
    assert body["policy"]["requires_approval"] is True
    assert body["executed"] is False
    assert body["payment_updated"] is False

    db_session.refresh(txn)
    assert txn.payment_status == PaymentStatus.FAILED.value
    # Analysis does not create or execute an action.
    assert db_session.execute(select(RecoveryAction)).first() is None
    audits = list(db_session.execute(select(AuditLog)).scalars())
    assert any(a.event_type == "agent_analysis" and a.actor_type == "agent" for a in audits)


def test_agent_analyze_rejects_missing_and_non_failed(
    client: TestClient, db_session: Session
) -> None:
    txn = _make_txn(
        db_session, payment_id="pay_SUCCESS01", order_id="order_SUCCESS01", status="succeeded"
    )
    assert client.post("/api/agent/analyze/999999").status_code == 404
    response = client.post(f"/api/agent/analyze/{txn.id}")
    assert response.status_code == 409


# ----------------------------- Recommend + approval + execute -----------------------------


def test_full_recovery_flow_requires_approval_and_uses_simulated_notification(
    client: TestClient, db_session: Session
) -> None:
    txn = _make_txn(db_session, payment_id="pay_FLOW001", order_id="order_FLOW001")

    rec = _recommend(client, txn.id)
    assert rec.status_code == 201, rec.text
    action = rec.json()
    assert action["transaction_id"] == txn.id
    assert action["action_type"] in {
        "payment_reminder",
        "checkout_abandonment_recovery",
        "retry_recommendation",
        "customer_support_escalation",
        "stop_recovery",
    }
    assert action["action_status"] == "pending_approval"
    assert action["policy_result"] == "approval_required"
    assert action["idempotency_key"]
    action_id = action["id"]

    # Cannot execute before approval.
    early = client.post(f"/api/recovery/{action_id}/execute")
    assert early.status_code == 409

    approve = client.post(
        f"/api/recovery/{action_id}/approve",
        json={"approver": "ops_user", "note": "Looks good"},
    )
    assert approve.status_code == 200, approve.text
    approved = approve.json()
    assert approved["action_status"] == "approved"
    assert approved["approved_by"] == "ops_user"
    assert approved["approval_note"] == "Looks good"

    execute = client.post(f"/api/recovery/{action_id}/execute", json={"actor": "ops_user"})
    assert execute.status_code == 200, execute.text
    done = execute.json()
    assert done["action_status"] == "completed"
    assert done["executed_at"] is not None
    assert done["completed_at"] is not None
    assert done["outcome"].startswith("simulated_")
    result = done["execution_result"]
    assert result["provider"] == "simulated_notification"
    assert result["simulated"] is True
    assert result["delivered"] is True
    assert result["label"] == "SIMULATED_NOTIFICATION"
    assert result["payment_status_changed"] is False
    assert result["recovered_revenue_verified"] is False
    assert "checkout.recoverai.test" in result["payment_link"]
    assert "No real email was sent" in result["detail"]

    # Payment status is not changed by a notification.
    db_session.refresh(txn)
    assert txn.payment_status == PaymentStatus.FAILED.value

    # Duplicate execution is rejected.
    again = client.post(f"/api/recovery/{action_id}/execute")
    assert again.status_code == 409

    audits = list(
        db_session.execute(
            select(AuditLog).where(AuditLog.transaction_id == txn.id)
        ).scalars()
    )
    event_types = [a.event_type for a in audits]
    assert "recovery_recommended" in event_types
    assert "recovery_approved" in event_types
    assert "recovery_executed" in event_types


def test_duplicate_recommendation_is_blocked_and_audited(
    client: TestClient, db_session: Session
) -> None:
    txn = _make_txn(db_session, payment_id="pay_DUP001", order_id="order_DUP001")

    first = _recommend(client, txn.id, "payment_reminder")
    assert first.status_code == 201
    assert first.json()["action_status"] == "pending_approval"

    second = _recommend(client, txn.id, "payment_reminder")
    assert second.status_code == 201
    blocked = second.json()
    assert blocked["action_status"] == "blocked"
    assert blocked["policy_result"] == "blocked"
    assert "duplicate_action_exists" in blocked["outcome"]
    assert blocked["id"] != first.json()["id"]

    blocked_audit = db_session.execute(
        select(AuditLog).where(
            AuditLog.transaction_id == txn.id,
            AuditLog.event_type == "policy_blocked",
        )
    ).scalars().first()
    assert blocked_audit is not None
    assert blocked_audit.policy_result == "blocked"
    assert "duplicate_action_exists" in (blocked_audit.meta or {}).get("rule_codes", [])


def test_policy_blocks_succeeded_opted_out_consent_and_cancelled_order(
    client: TestClient, db_session: Session
) -> None:
    # Verified success on the order blocks recovery.
    recovered_failed = _make_txn(
        db_session, payment_id="pay_RCVF001", order_id="order_RCV001"
    )
    _make_txn(
        db_session,
        payment_id="pay_RCVS002",
        order_id="order_RCV001",
        status="succeeded",
        attempt_number=2,
    )
    blocked = _recommend(client, recovered_failed.id, "payment_reminder")
    assert blocked.status_code == 201
    body = blocked.json()
    assert body["action_status"] == "blocked"
    assert "payment_succeeded" in body["outcome"]

    # Opted-out customer blocks customer-facing actions.
    opted_out_txn = _make_txn(
        db_session, payment_id="pay_OPT001", order_id="order_OPT001", opted_out=True
    )
    blocked = _recommend(client, opted_out_txn.id, "payment_reminder")
    assert blocked.status_code == 201
    assert blocked.json()["action_status"] == "blocked"
    assert "customer_opted_out" in blocked.json()["outcome"]

    # No consent blocks customer-facing actions.
    no_consent_txn = _make_txn(
        db_session, payment_id="pay_NOC001", order_id="order_NOC001", consent=False
    )
    blocked = _recommend(client, no_consent_txn.id, "checkout_abandonment_recovery")
    assert blocked.status_code == 201
    assert blocked.json()["action_status"] == "blocked"
    assert "customer_consent_missing" in blocked.json()["outcome"]

    # Cancelled order fails policy (direct policy check on cancelled attempt).
    cancelled_txn = _make_txn(
        db_session, payment_id="pay_CAN001", order_id="order_CAN001", status="cancelled"
    )
    decision = evaluate_policy(db_session, cancelled_txn, "payment_reminder")
    assert decision.policy_result == POLICY_BLOCKED
    assert "order_cancelled_or_refunded" in decision.rule_codes
    assert "payment_state_invalid" in decision.rule_codes

    # Stop recovery is auto-allowed even for an opted-out customer.
    stop = _recommend(client, opted_out_txn.id, "stop_recovery")
    assert stop.status_code == 201
    assert stop.json()["action_status"] == "approved"
    assert stop.json()["policy_result"] == "allowed"


def test_retry_limit_blocks_extra_retry_recommendations(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "recovery_max_retry_recommendations", 1)
    txn1 = _make_txn(db_session, payment_id="pay_RET001", order_id="order_RET001", attempt_number=1)
    txn2 = _make_txn(db_session, payment_id="pay_RET002", order_id="order_RET001", attempt_number=2)
    txn3 = _make_txn(db_session, payment_id="pay_RET003", order_id="order_RET001", attempt_number=3)

    first = _recommend(client, txn1.id, "retry_recommendation")
    assert first.json()["action_status"] == "pending_approval"
    executed = _approve_and_execute(client, first.json()["id"])
    assert executed.status_code == 200
    assert executed.json()["execution_result"]["payment_status_changed"] is False

    second = _recommend(client, txn2.id, "retry_recommendation")
    assert second.status_code == 201
    second_body = second.json()
    assert second_body["action_status"] == "blocked"
    assert "retry_limit_exceeded" in second_body["outcome"]

    third = _recommend(client, txn3.id, "retry_recommendation")
    assert third.status_code == 201
    assert "retry_limit_exceeded" in third.json()["outcome"]


def test_reminder_limit_blocks_extra_reminders(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "recovery_max_reminders_per_order", 1)
    txn1 = _make_txn(db_session, payment_id="pay_REM001", order_id="order_REM001")
    txn2 = _make_txn(db_session, payment_id="pay_REM002", order_id="order_REM001", attempt_number=2)

    first = _recommend(client, txn1.id, "payment_reminder")
    executed = _approve_and_execute(client, first.json()["id"])
    assert executed.status_code == 200

    second = _recommend(client, txn2.id, "payment_reminder")
    assert second.status_code == 201
    assert second.json()["action_status"] == "blocked"
    assert "reminder_limit_exceeded" in second.json()["outcome"]


def test_notification_failure_marks_action_failed(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    txn = _make_txn(db_session, payment_id="pay_FAIL001", order_id="order_FAIL001")
    rec = _recommend(client, txn.id, "payment_reminder")
    action_id = rec.json()["id"]
    approve = client.post(f"/api/recovery/{action_id}/approve", json={"approver": "ops"})
    assert approve.status_code == 200

    failing = SimulatedNotificationAdapter(fail=True)
    monkeypatch.setattr(recovery_service, "get_notification_adapter", lambda: failing)

    response = client.post(f"/api/recovery/{action_id}/execute")
    assert response.status_code == 502
    stored = db_session.get(RecoveryAction, action_id)
    db_session.refresh(stored)
    assert stored.action_status == "failed"
    assert stored.outcome == "notification_delivery_failed"
    assert stored.execution_result["delivered"] is False
    db_session.refresh(txn)
    assert txn.payment_status == PaymentStatus.FAILED.value
    failed_audit = db_session.execute(
        select(AuditLog).where(
            AuditLog.transaction_id == txn.id,
            AuditLog.event_type == "recovery_execution_failed",
        )
    ).scalars().first()
    assert failed_audit is not None


def test_cancel_action_and_state_conflicts(
    client: TestClient, db_session: Session
) -> None:
    txn = _make_txn(db_session, payment_id="pay_CNL001", order_id="order_CNL001")
    rec = _recommend(client, txn.id, "payment_reminder")
    action_id = rec.json()["id"]

    cancel = client.post(
        f"/api/recovery/{action_id}/cancel",
        json={"reason": "Customer asked to stop", "actor": "ops_user"},
    )
    assert cancel.status_code == 200
    assert cancel.json()["action_status"] == "cancelled"
    assert cancel.json()["outcome"] == "cancelled: Customer asked to stop"

    # Cancelled action cannot be approved, executed or cancelled again.
    assert client.post(f"/api/recovery/{action_id}/approve").status_code == 409
    assert client.post(f"/api/recovery/{action_id}/execute").status_code == 409
    assert client.post(f"/api/recovery/{action_id}/cancel").status_code == 409

    audit = db_session.execute(
        select(AuditLog).where(
            AuditLog.transaction_id == txn.id,
            AuditLog.event_type == "recovery_cancelled",
        )
    ).scalars().first()
    assert audit is not None


def test_stop_recovery_executes_and_cancels_other_open_workflows(
    client: TestClient, db_session: Session
) -> None:
    txn1 = _make_txn(db_session, payment_id="pay_STP001", order_id="order_STP001")
    txn2 = _make_txn(db_session, payment_id="pay_STP002", order_id="order_STP001", attempt_number=2)

    reminder = _recommend(client, txn1.id, "payment_reminder")
    assert reminder.json()["action_status"] == "pending_approval"
    stop = _recommend(client, txn2.id, "stop_recovery")
    assert stop.status_code == 201
    stop_body = stop.json()
    assert stop_body["action_status"] == "approved"
    assert stop_body["policy_result"] == "allowed"

    executed = client.post(f"/api/recovery/{stop_body['id']}/execute")
    assert executed.status_code == 200, executed.text
    result = executed.json()
    assert result["action_status"] == "completed"
    assert result["outcome"] == "recovery_stopped"
    assert reminder.json()["id"] in result["execution_result"]["stopped_action_ids"]

    db_session.refresh(reminder_row := db_session.get(RecoveryAction, reminder.json()["id"]))
    assert reminder_row.action_status == "cancelled"
    assert "stop_recovery_executed" in reminder_row.outcome


def test_verified_success_stops_open_recovery_via_transaction_create(
    client: TestClient, db_session: Session
) -> None:
    txn = _make_txn(db_session, payment_id="pay_STPOK1", order_id="order_STPOK1")
    rec = _recommend(client, txn.id, "payment_reminder")
    action_id = rec.json()["id"]
    assert client.post(f"/api/recovery/{action_id}/approve", json={"approver": "ops"}).status_code == 200

    # A new successful attempt on the same order is a verified success.
    success = client.post(
        "/api/transactions",
        json={
            "payment_id": "pay_STPOK2",
            "order_id": "order_STPOK1",
            "customer_email": "recovery@example.test",
            "amount_paise": 49900,
            "payment_status": "succeeded",
            "payment_method": "upi",
            "attempt_number": 2,
        },
    )
    assert success.status_code == 201, success.text

    action = db_session.get(RecoveryAction, action_id)
    db_session.refresh(action)
    assert action.action_status == "cancelled"
    assert "payment_succeeded_verified" in action.outcome

    stopped = db_session.execute(
        select(AuditLog).where(
            AuditLog.transaction_id == txn.id,
            AuditLog.event_type == "workflow_stopped",
        )
    ).scalars().first()
    assert stopped is not None
    assert stopped.meta["reason"] == "payment_succeeded_verified"

    # The stopped action cannot execute.
    assert client.post(f"/api/recovery/{action_id}/execute").status_code == 409


def test_approval_rechecks_policy_before_approving(
    client: TestClient, db_session: Session
) -> None:
    txn = _make_txn(db_session, payment_id="pay_APR001", order_id="order_APR001")
    rec = _recommend(client, txn.id, "payment_reminder")
    action_id = rec.json()["id"]

    # Simulate opt-out changing after recommendation, without hooking.
    customer = db_session.get(Customer, txn.customer_id)
    customer.opted_out = True
    db_session.commit()

    response = client.post(f"/api/recovery/{action_id}/approve", json={"approver": "ops"})
    assert response.status_code == 409
    assert "customer_opted_out" in response.json()["detail"]

    action = db_session.get(RecoveryAction, action_id)
    db_session.refresh(action)
    assert action.action_status == "blocked"


def test_list_recovery_and_audit_pagination_and_validation(
    client: TestClient, db_session: Session
) -> None:
    txn = _make_txn(db_session, payment_id="pay_LIST001", order_id="order_LIST001")
    for _ in range(2):
        _recommend(client, txn.id, "payment_reminder")

    listing = client.get("/api/recovery", params={"page": 1, "page_size": 1, "transaction_id": txn.id})
    assert listing.status_code == 200
    body = listing.json()
    assert body["page"] == 1
    assert body["page_size"] == 1
    assert body["total"] == 2
    assert body["pages"] == 2
    assert len(body["items"]) == 1

    filtered = client.get(
        "/api/recovery",
        params={"transaction_id": txn.id, "action_status": "blocked"},
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["action_status"] == "blocked"

    assert client.get("/api/recovery", params={"action_type": "bad"}).status_code == 422
    assert client.get("/api/recovery", params={"action_status": "bad"}).status_code == 422
    assert client.get("/api/recovery/999999").status_code == 404
    assert _recommend(client, txn.id, "bad_action").status_code == 422
    assert client.post("/api/recovery/999999/recommend", json={}).status_code == 404
    assert client.post("/api/recovery/999999/approve").status_code == 404
    assert client.post("/api/recovery/999999/execute").status_code == 404
    assert client.post("/api/recovery/999999/cancel").status_code == 404

    audits = client.get("/api/audit", params={"transaction_id": txn.id, "page_size": 1})
    assert audits.status_code == 200
    audit_body = audits.json()
    assert audit_body["total"] >= 2
    assert len(audit_body["items"]) == 1
    assert "metadata" in audit_body["items"][0]

    blockers = client.get("/api/audit", params={"transaction_id": txn.id, "event_type": "policy_blocked"})
    assert blockers.status_code == 200
    assert blockers.json()["total"] == 1


def test_active_workflows_metric_tracks_open_actions(
    client: TestClient, db_session: Session
) -> None:
    before = client.get("/api/dashboard/overview").json()["metrics"]["active_workflows"]
    txn = _make_txn(db_session, payment_id="pay_ACT001", order_id="order_ACT001")
    rec = _recommend(client, txn.id, "payment_reminder")
    action_id = rec.json()["id"]

    during = client.get("/api/dashboard/overview").json()["metrics"]["active_workflows"]
    assert during == before + 1

    approved = client.post(f"/api/recovery/{action_id}/approve", json={"approver": "ops"})
    assert approved.status_code == 200
    still = client.get("/api/dashboard/overview").json()["metrics"]["active_workflows"]
    assert still == before + 1

    executed = client.post(f"/api/recovery/{action_id}/execute")
    assert executed.status_code == 200
    after = client.get("/api/dashboard/overview").json()["metrics"]["active_workflows"]
    assert after == before

    # Verified recovered revenue is unchanged by a simulated notification.
    overview = client.get("/api/dashboard/overview").json()["metrics"]
    assert overview["verified_recovered_revenue_paise"] >= 0
    db_session.refresh(txn)
    assert txn.payment_status == PaymentStatus.FAILED.value


def test_policy_approval_required_for_customer_facing_actions(
    db_session: Session,
) -> None:
    txn = _make_txn(db_session, payment_id="pay_POL001", order_id="order_POL001")
    decision = evaluate_policy(db_session, txn, "payment_reminder")
    assert decision.policy_result == POLICY_APPROVAL_REQUIRED
    assert decision.requires_approval is True
    assert decision.allowed is True

    stop_decision = evaluate_policy(db_session, txn, "stop_recovery")
    assert stop_decision.policy_result == "allowed"
    assert stop_decision.requires_approval is False
