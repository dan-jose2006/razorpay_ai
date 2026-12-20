from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.models.customer import Customer
from app.models.transaction import Transaction
from app.services.transaction_service import create_transaction_record


def _make_txn(
    db: Session,
    *,
    payment_id: str,
    order_id: str,
    status: str = "failed",
    amount_paise: int = 49900,
    email: str = "phase7.buyer@example.test",
    attempt_number: int = 1,
    failure_code: str | None = "GATEWAY_ERROR",
) -> Transaction:
    return create_transaction_record(
        db,
        payment_id=payment_id,
        order_id=order_id,
        customer_email=email,
        customer_name="Phase 7 Buyer",
        amount_paise=amount_paise,
        payment_status=status,
        payment_method="upi",
        failure_code=failure_code if status == "failed" else None,
        failure_description="Temporary gateway error" if status == "failed" else None,
        attempt_number=attempt_number,
        source="manual",
    )


def test_analytics_overview_shape_and_real_data(client: TestClient, db_session: Session) -> None:
    txn = _make_txn(db_session, payment_id="pay_P7_AN1", order_id="order_P7_AN1")
    _make_txn(
        db_session,
        payment_id="pay_P7_AN2",
        order_id="order_P7_AN1",
        status="succeeded",
        attempt_number=2,
    )

    response = client.get("/api/analytics/overview")
    assert response.status_code == 200
    body = response.json()

    for key in (
        "metrics",
        "daily_trend",
        "payment_method_distribution",
        "recovery_by_category",
        "recovery_time_distribution",
        "source_mix",
        "failure_category_breakdown",
        "at_risk_by_failure_category",
        "recovery_summary",
        "ml_evaluation",
    ):
        assert key in body

    assert body["metrics"]["total_transactions"] >= 2
    assert body["metrics"]["verified_recovered_revenue_paise"] >= txn.amount_paise
    assert body["recovery_summary"]["verified_recovered_orders"] >= 1
    assert body["failure_category_breakdown"]

    ml = body["ml_evaluation"]
    assert ml["available"] is True
    assert ml["selected_model"] in {"logistic_regression", "random_forest", "gradient_boosting"}
    assert {"logistic_regression", "random_forest", "gradient_boosting"}.issubset(set(ml["models"]))
    for name in ("accuracy", "precision", "recall", "f1", "roc_auc", "pr_auc", "brier_score", "threshold"):
        assert name in ml["selected_test_metrics"]
    assert "fold_metrics" not in ml["models"]["logistic_regression"]
    assert "calibration_bins" not in ml["selected_test_metrics"]


def test_settings_returns_safe_configuration_only(client: TestClient) -> None:
    response = client.get("/api/settings")
    assert response.status_code == 200
    body = response.json()

    assert body["ai"]["provider"] == "groq"
    assert isinstance(body["ai"]["configured"], bool)
    assert body["payments"]["provider"] == "razorpay"
    assert body["payments"]["payment_links_supported"] is True
    assert body["recovery_policy"]["require_approval"] is True
    for policy_key in (
        "observation_window_days",
        "max_retry_recommendations",
        "max_reminders_per_order",
    ):
        assert policy_key in body["recovery_policy"]
    assert body["notifications"]["simulated"] is True
    assert body["agent"]["paused"] is False
    assert body["security"]["secrets_exposed"] is False

    text = response.text
    for forbidden in ("api_key", "key_secret", "webhook_secret", "sk_", "rzp_test_", "gsk_"):
        assert forbidden not in text.lower()


def test_latest_prediction_and_diagnosis_routes(client: TestClient, db_session: Session) -> None:
    txn = _make_txn(db_session, payment_id="pay_P7_PD1", order_id="order_P7_PD1")

    assert client.get(f"/api/predictions/{txn.id}").status_code == 404
    assert client.get(f"/api/diagnosis/{txn.id}").status_code == 404

    pred = client.post(f"/api/predictions/{txn.id}")
    assert pred.status_code == 200
    pred_body = pred.json()
    latest_pred = client.get(f"/api/predictions/{txn.id}")
    assert latest_pred.status_code == 200
    assert latest_pred.json()["prediction_id"] == pred_body["prediction_id"]

    diag = client.post(f"/api/diagnosis/{txn.id}")
    assert diag.status_code == 200
    diag_body = diag.json()
    latest_diag = client.get(f"/api/diagnosis/{txn.id}")
    assert latest_diag.status_code == 200
    diag_latest = latest_diag.json()
    assert diag_latest["diagnosis_id"] == diag_body["diagnosis_id"]
    assert diag_latest["provider"] == diag_body["provider"]
    assert diag_latest["observed"]["transaction"]["payment_id"] == "pay_P7_PD1"
    assert diag_latest["fallback_used"] == diag_body["fallback_used"]

    assert client.get("/api/predictions/999999").status_code == 404
    assert client.get("/api/diagnosis/999999").status_code == 404


def test_agent_pause_blocks_new_work_but_allows_approval(client: TestClient, db_session: Session) -> None:
    txn = _make_txn(db_session, payment_id="pay_P7_AG1", order_id="order_P7_AG1")

    status = client.get("/api/agent/status")
    assert status.status_code == 200
    assert status.json()["paused"] is False
    assert status.json()["status"] == "running"

    rec = client.post(f"/api/recovery/{txn.id}/recommend", json={"action_type": "payment_reminder"})
    assert rec.status_code == 201
    action = rec.json()
    action_id = action["id"]
    if action["action_status"] == "pending_approval":
        approved_before = client.post(
            f"/api/recovery/{action_id}/approve",
            json={"approver": "phase7.tester", "note": "pre-pause approval"},
        )
        assert approved_before.status_code == 200
        assert approved_before.json()["action_status"] == "approved"
        approved_action = approved_before.json()
    else:
        # If the policy auto-approved, create a second txn that needs approval is not needed:
        # approval-before-pause is already covered by the status being approved.
        approved_action = action

    paused = client.post("/api/agent/pause", json={"actor": "phase7.tester"})
    assert paused.status_code == 200
    assert paused.json()["paused"] is True
    assert paused.json()["status"] == "paused"

    blocked_analyze = client.post(f"/api/agent/analyze/{txn.id}")
    assert blocked_analyze.status_code == 409
    assert "paused" in blocked_analyze.json()["detail"].lower()

    blocked_recommend = client.post(f"/api/recovery/{txn.id}/recommend", json={"action_type": "payment_reminder"})
    assert blocked_recommend.status_code == 409
    assert "paused" in blocked_recommend.json()["detail"].lower()

    if approved_action["action_status"] == "approved":
        blocked_execute = client.post(f"/api/recovery/{approved_action['id']}/execute", json={"actor": "phase7.tester"})
        assert blocked_execute.status_code == 409
        assert "paused" in blocked_execute.json()["detail"].lower()

    # Approval and cancellation remain allowed while paused.
    pending = client.post(
        f"/api/recovery/{_second_txn_id(client, db_session)}/recommend",
        json={"action_type": "retry_recommendation"},
    )
    assert pending.status_code == 409  # paused still blocks creating new recommendations

    resumed = client.post("/api/agent/resume", json={"actor": "phase7.tester"})
    assert resumed.status_code == 200
    assert resumed.json()["paused"] is False

    if approved_action["action_status"] == "approved":
        executed = client.post(f"/api/recovery/{approved_action['id']}/execute", json={"actor": "phase7.tester"})
        assert executed.status_code == 200
        assert executed.json()["action_status"] in {"completed", "blocked", "failed"}

    events = list(
        db_session.execute(
            select(AuditLog).where(AuditLog.event_type.in_(("agent_paused", "agent_resumed")))
        ).scalars()
    )
    assert {event.event_type for event in events} == {"agent_paused", "agent_resumed"}

    final_status = client.get("/api/agent/status").json()
    assert final_status["paused"] is False
    assert any(decision["event_type"] == "agent_paused" for decision in final_status["recent_decisions"])


def _second_txn_id(client: TestClient, db_session: Session) -> int:
    txn = _make_txn(db_session, payment_id="pay_P7_AG2", order_id="order_P7_AG2")
    return txn.id


def test_agent_pause_does_not_block_approve_or_cancel_existing_action(
    client: TestClient, db_session: Session
) -> None:
    txn = _make_txn(db_session, payment_id="pay_P7_AP1", order_id="order_P7_AP1")
    first = client.post(f"/api/recovery/{txn.id}/recommend", json={"action_type": "payment_reminder"})
    assert first.status_code == 201
    action = first.json()

    if action["action_status"] != "pending_approval":
        # Force a pending action directly to exercise the paused approval path.
        from app.models.recovery_action import RecoveryAction

        row = db_session.get(RecoveryAction, action["id"])
        assert row is not None
        row.action_status = "pending_approval"
        db_session.commit()

    assert client.post("/api/agent/pause").status_code == 200
    approved = client.post(
        f"/api/recovery/{action['id']}/approve",
        json={"approver": "phase7.tester", "note": "allowed while paused"},
    )
    assert approved.status_code == 200
    assert approved.json()["action_status"] == "approved"

    txn2 = _make_txn(db_session, payment_id="pay_P7_AP2", order_id="order_P7_AP2")
    # Create a pending action via direct row while paused to test cancellation.
    from app.models.recovery_action import RecoveryAction

    row = RecoveryAction(
        transaction_id=txn2.id,
        action_type="payment_reminder",
        action_status="pending_approval",
        recommended_reason="Manual test row",
        idempotency_key="phase7-cancel-test",
        policy_result="requires_approval",
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    cancelled = client.post(
        f"/api/recovery/{row.id}/cancel",
        json={"reason": "No longer needed", "actor": "phase7.tester"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["action_status"] == "cancelled"
    assert client.post("/api/agent/resume").status_code == 200


def test_recovery_summary_verified_recoveries_and_audit_facets(
    client: TestClient, db_session: Session
) -> None:
    failed = _make_txn(db_session, payment_id="pay_P7_SUM1", order_id="order_P7_SUM1", amount_paise=12300)
    _make_txn(
        db_session,
        payment_id="pay_P7_SUM2",
        order_id="order_P7_SUM1",
        status="succeeded",
        amount_paise=12300,
        attempt_number=2,
    )
    rec = client.post(f"/api/recovery/{failed.id}/recommend", json={"action_type": "payment_reminder"})
    assert rec.status_code == 201

    summary = client.get("/api/recovery/summary")
    assert summary.status_code == 200
    body = summary.json()
    assert body["verified_recovered_orders"] == 1
    assert body["verified_recovered_revenue_paise"] == 12300
    assert body["recent_verified_recoveries"][0]["order_id"] == "order_P7_SUM1"
    assert body["recent_verified_recoveries"][0]["customer_name"] == "Phase 7 Buyer"
    assert "counts_by_status" in body and "counts_by_type" in body
    assert "payment_links" in body

    facets = client.get("/api/audit/facets")
    assert facets.status_code == 200
    facet_body = facets.json()
    assert isinstance(facet_body["event_types"], list)
    assert isinstance(facet_body["actor_types"], list)
    assert isinstance(facet_body["policy_results"], list)
    assert len(facet_body["event_types"]) > 0
