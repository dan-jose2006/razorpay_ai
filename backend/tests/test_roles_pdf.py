"""Phase 5 tests: operator/admin role enforcement, audit actors, and PDF report."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.audit_log import AuditLog
from app.models.batch_run import BatchRun
from app.models.customer import Customer
from app.models.transaction import PaymentStatus, Transaction
from app.services.audit_service import verify_audit_chain
from app.services.batch_service import execute_batch_simulation

OPERATOR_HEADERS = {"X-API-Key": "tok-op"}
ADMIN_HEADERS = {"X-API-Key": "tok-admin"}
VIEWER_HEADERS = {"X-API-Key": "tok-view"}


@pytest.fixture()
def rbac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(
        settings,
        "api_keys",
        "tok-op:operator:ops_actor,tok-admin:admin:admin_actor,tok-view:viewer:view_actor",
    )


def _failed_txn(db: Session, tag: str = "rbac") -> Transaction:
    cust = Customer(
        name="Role Tester",
        email=f"role.{tag}@example.test",
        notification_consent=True,
        opted_out=False,
    )
    db.add(cust)
    db.flush()
    txn = Transaction(
        payment_id=f"pay_{tag}_1",
        order_id=f"order_{tag}_1",
        customer_id=cust.id,
        amount_paise=120000,
        currency="INR",
        payment_status=PaymentStatus.FAILED.value,
        payment_method="upi",
        failure_code="GATEWAY_ERROR",
        failure_description="Temporary gateway issue",
        failure_category="temporary_gateway_issue",
        attempt_number=1,
        source="synthetic_demo",
        is_synthetic=True,
        created_at=datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc),
    )
    db.add(txn)
    db.commit()
    db.refresh(txn)
    return txn


def test_rbac_kill_switch_admin_only(client: TestClient, db_session: Session, rbac) -> None:
    # No credentials -> 401.
    assert client.post("/api/agent/pause", json={"actor": "x"}).status_code == 401
    # Viewer and operator cannot change the kill switch.
    assert (
        client.post("/api/agent/pause", json={"actor": "x"}, headers=VIEWER_HEADERS).status_code
        == 403
    )
    op = client.post("/api/agent/pause", json={"actor": "spoofed"}, headers=OPERATOR_HEADERS)
    assert op.status_code == 403
    # Admin can pause; actor is recorded in the audit log.
    admin = client.post("/api/agent/pause", json={"actor": "spoofed"}, headers=ADMIN_HEADERS)
    assert admin.status_code == 200, admin.text
    assert admin.json()["paused"] is True
    audit = (
        db_session.execute(
            select(AuditLog)
            .where(AuditLog.event_type == "agent_paused")
            .order_by(AuditLog.id.desc())
            .limit(1)
        )
        .scalars()
        .first()
    )
    assert audit is not None
    assert audit.meta["actor_id"] == "admin_actor"
    assert audit.meta["actor_role"] == "admin"
    # Resume so other tests are unaffected.
    resume = client.post("/api/agent/resume", json={}, headers=ADMIN_HEADERS)
    assert resume.status_code == 200
    assert verify_audit_chain(db_session)["verified"] is True


def test_rbac_policy_settings_admin_only_and_audited(
    client: TestClient, db_session: Session, rbac, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_cap = settings.recovery_daily_contact_cap
    original_budget = settings.recovery_daily_budget_cap_paise
    try:
        # Operator cannot change budgets or policy.
        denied = client.patch(
            "/api/settings/policy",
            json={"recovery_daily_contact_cap": 25},
            headers=OPERATOR_HEADERS,
        )
        assert denied.status_code == 403
        # Secret/key fields are rejected even for admins.
        key_attempt = client.patch(
            "/api/settings/policy",
            json={"razorpay_key_secret": "nope"},
            headers=ADMIN_HEADERS,
        )
        assert key_attempt.status_code == 422
        # Admin can change policy; the actor is audit-logged.
        ok = client.patch(
            "/api/settings/policy",
            json={"recovery_daily_contact_cap": 321, "recovery_daily_budget_cap_paise": 1234567},
            headers=ADMIN_HEADERS,
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["updated"]["recovery_daily_contact_cap"] == 321
        assert settings.recovery_daily_contact_cap == 321
        audit = (
            db_session.execute(
                select(AuditLog)
                .where(AuditLog.event_type == "policy_settings_updated")
                .order_by(AuditLog.id.desc())
                .limit(1)
            )
            .scalars()
            .first()
        )
        assert audit is not None
        assert audit.meta["actor_id"] == "admin_actor"
        assert audit.meta["actor_role"] == "admin"
        assert audit.meta["changes"]["recovery_daily_contact_cap"] == {
            "from": original_cap,
            "to": 321,
        }
        # Settings GET reports the caller's role.
        got = client.get("/api/settings", headers=OPERATOR_HEADERS)
        assert got.status_code == 200
        assert got.json()["current_actor"] == {"actor_id": "ops_actor", "role": "operator"}
        assert verify_audit_chain(db_session)["verified"] is True
    finally:
        settings.recovery_daily_contact_cap = original_cap
        settings.recovery_daily_budget_cap_paise = original_budget


def test_rbac_degradation_override_admin_only(
    client: TestClient, db_session: Session, rbac
) -> None:
    denied = client.post(
        "/api/degradation/override",
        json={"action": "pause_detection", "reason": "operator tries"},
        headers=OPERATOR_HEADERS,
    )
    assert denied.status_code == 403
    original = settings.degradation_enabled
    try:
        ok = client.post(
            "/api/degradation/override",
            json={"action": "pause_detection", "reason": "maintenance"},
            headers=ADMIN_HEADERS,
        )
        assert ok.status_code == 200, ok.text
        assert settings.degradation_enabled is False
        audit = (
            db_session.execute(
                select(AuditLog)
                .where(AuditLog.event_type == "degradation_override")
                .order_by(AuditLog.id.desc())
                .limit(1)
            )
            .scalars()
            .first()
        )
        assert audit is not None
        assert audit.meta["actor_id"] == "admin_actor"
        resume = client.post(
            "/api/degradation/override",
            json={"action": "resume_detection", "reason": "demo"},
            headers=ADMIN_HEADERS,
        )
        assert resume.status_code == 200
        assert settings.degradation_enabled is True
    finally:
        settings.degradation_enabled = original


def test_rbac_approval_records_authenticated_actor(
    client: TestClient, db_session: Session, rbac
) -> None:
    txn = _failed_txn(db_session, tag="approval")
    rec = client.post(
        f"/api/recovery/{txn.id}/recommend",
        json={"action_type": "payment_reminder"},
        headers=OPERATOR_HEADERS,
    )
    assert rec.status_code == 201, rec.text
    action_id = rec.json()["id"]
    # Viewer cannot approve.
    assert (
        client.post(
            f"/api/recovery/{action_id}/approve",
            json={"approver": "viewer"},
            headers=VIEWER_HEADERS,
        ).status_code
        == 403
    )
    # Operator approves; supplied approver is ignored when auth is enabled.
    approved = client.post(
        f"/api/recovery/{action_id}/approve",
        json={"approver": "spoofed_user", "note": "ok"},
        headers=OPERATOR_HEADERS,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["approved_by"] == "ops_actor"
    audit = (
        db_session.execute(
            select(AuditLog)
            .where(
                AuditLog.event_type == "recovery_approved",
                AuditLog.transaction_id == txn.id,
            )
            .order_by(AuditLog.id.desc())
            .limit(1)
        )
        .scalars()
        .first()
    )
    assert audit is not None
    assert audit.meta["actor_id"] == "ops_actor"
    assert audit.meta["actor_role"] == "operator"
    assert audit.meta["approved_by"] == "ops_actor"
    assert verify_audit_chain(db_session)["verified"] is True


def test_batch_pdf_executive_summary_smoke(client: TestClient, db_session: Session) -> None:
    report = execute_batch_simulation(db_session, size=40, seed=7, persist_run=True)
    batch_id = report["id"]
    assert db_session.get(BatchRun, batch_id) is not None

    resp = client.get(f"/api/batch/{batch_id}/pdf")
    assert resp.status_code == 200, resp.text[:300]
    assert resp.headers["content-type"].startswith("application/pdf")
    assert "recoverai_batch_" in resp.headers["content-disposition"]
    body = resp.content
    assert body.startswith(b"%PDF-1.4")
    assert b"%%EOF" in body
    assert b"RecoverAI - Batch Executive Summary" in body
    assert b"Batch configuration" in body
    assert b"Holdout vs treated" in body
    assert b"Wilson CI" in body
    assert b"Incremental lift" in body
    assert b"Net recovered after contact cost" in body
    assert b"Cost per recovered rupee" in body
    assert b"Contacts per recovery" in body
    assert b"Stopping rules and blocks" in body
    assert b"Audit chain verification" in body
    assert b"Simulated data disclaimer" in body

    assert client.get("/api/batch/999999/pdf").status_code == 404
