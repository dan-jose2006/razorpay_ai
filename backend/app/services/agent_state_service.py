"""Agent pause/resume state and control status (Phase 7)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.agent_state import AgentState
from app.models.audit_log import AuditLog
from app.models.base import as_utc, utcnow
from app.models.recovery_action import ACTIVE_STATUSES, RecoveryAction
from app.models.transaction import PaymentStatus, Transaction
from app.services.audit_service import record_audit

_CONTROL_EVENTS = (
    "agent_analysis",
    "recovery_recommended",
    "policy_blocked",
    "recovery_approved",
    "recovery_executed",
    "recovery_execution_failed",
    "recovery_cancelled",
    "workflow_stopped",
    "agent_paused",
    "agent_resumed",
)


def get_agent_state(db: Session) -> AgentState:
    """Return the singleton agent state row, creating it if needed."""
    row = db.get(AgentState, 1)
    if row is not None:
        return row
    row = AgentState(id=1, paused=False, updated_at=utcnow())
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        row = db.get(AgentState, 1)
        if row is None:
            raise
        return row
    db.refresh(row)
    return row


def is_agent_paused(db: Session) -> bool:
    return bool(get_agent_state(db).paused)


def set_agent_paused(
    db: Session,
    paused: bool,
    *,
    actor: str = "human_operator",
    actor_role: str | None = None,
    now: datetime | None = None,
) -> AgentState:
    """Pause or resume the recovery agent and write an audit log entry."""
    state = get_agent_state(db)
    timestamp = as_utc(now) or utcnow()
    if bool(state.paused) != bool(paused):
        previous = "paused" if state.paused else "running"
        new = "paused" if paused else "running"
        state.paused = bool(paused)
        state.updated_at = timestamp
        record_audit(
            db,
            transaction_id=None,
            actor_type="human_operator",
            event_type="agent_paused" if paused else "agent_resumed",
            previous_state=previous,
            new_state=new,
            decision_reason=(
                "Recovery agent paused. New analyses, recommendations and executions are blocked."
                if paused
                else "Recovery agent resumed. New analyses, recommendations and executions are allowed."
            ),
            policy_result="allowed",
            metadata={
                "paused": bool(paused),
                "actor": actor,
                "actor_id": actor,
                "actor_role": actor_role,
            },
            created_at=timestamp,
        )
        db.commit()
        db.refresh(state)
    return state


def build_agent_status(db: Session) -> dict[str, Any]:
    """Return agent status counts and recent decisions for the control page."""
    state = get_agent_state(db)
    rows = db.execute(
        select(RecoveryAction.action_status, func.count(RecoveryAction.id)).group_by(
            RecoveryAction.action_status
        )
    ).all()
    status_counts = {status: int(count) for status, count in rows}
    type_rows = db.execute(
        select(RecoveryAction.action_type, func.count(RecoveryAction.id)).group_by(
            RecoveryAction.action_type
        )
    ).all()
    type_counts = {action_type: int(count) for action_type, count in type_rows}

    pending_approvals = status_counts.get("pending_approval", 0)
    approved = status_counts.get("approved", 0)
    active_workflows = int(
        db.execute(
            select(func.count(RecoveryAction.id)).where(
                RecoveryAction.action_status.in_(ACTIVE_STATUSES)
            )
        ).scalar_one()
    )
    recent_decisions = list(
        db.execute(
            select(AuditLog)
            .where(AuditLog.event_type.in_(_CONTROL_EVENTS))
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(20)
        ).scalars()
    )

    # Workflow stage counts for live agent activity
    recovered_orders_count = int(
        db.execute(
            select(func.count(func.distinct(Transaction.order_id))).where(
                Transaction.payment_status == PaymentStatus.SUCCEEDED.value,
                Transaction.attempt_number > 1,
            )
        ).scalar_one()
    )
    workflow_stages = {
        "queued": status_counts.get("pending_approval", 0) + status_counts.get("approved", 0),
        "awaiting_approval": pending_approvals,
        "executing": approved,
        "waiting_for_payment": status_counts.get("completed", 0),
        "recovered": recovered_orders_count,
        "stopped": status_counts.get("blocked", 0) + status_counts.get("cancelled", 0) + status_counts.get("failed", 0),
    }

    return {
        "paused": bool(state.paused),
        "status": "paused" if state.paused else "running",
        "updated_at": as_utc(state.updated_at),
        "active_workflows": active_workflows,
        "pending_approvals": pending_approvals,
        "approved_actions": approved,
        "proposed_actions": active_workflows,
        "blocked_actions": status_counts.get("blocked", 0),
        "executed_actions": status_counts.get("completed", 0),
        "failed_actions": status_counts.get("failed", 0),
        "cancelled_actions": status_counts.get("cancelled", 0),
        "total_actions": sum(status_counts.values()),
        "status_counts": status_counts,
        "action_type_counts": type_counts,
        "workflow_stages": workflow_stages,
        "recent_decisions": [
            {
                "id": row.id,
                "transaction_id": row.transaction_id,
                "actor_type": row.actor_type,
                "event_type": row.event_type,
                "previous_state": row.previous_state,
                "new_state": row.new_state,
                "decision_reason": row.decision_reason,
                "policy_result": row.policy_result,
                "metadata": row.meta or {},
                "created_at": as_utc(row.created_at),
            }
            for row in recent_decisions
        ],
    }


__all__ = [
    "build_agent_status",
    "get_agent_state",
    "is_agent_paused",
    "set_agent_paused",
]
