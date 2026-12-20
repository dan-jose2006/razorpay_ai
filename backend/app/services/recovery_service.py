"""Agentic recovery service (Phase 5).

Flow
----
analyze -> recommend -> [policy gate] -> approve -> [policy gate] -> execute
                                                   \\-> cancel

- The recovery agent recommends a strategy and records it.
- The deterministic policy engine gates every action at recommendation,
  approval and execution time.
- A human approval is needed before any customer-facing action executes.
- Execution uses a clearly labelled simulated notification adapter.
- No execution changes payment status. Recovered revenue is counted only from
  a verified successful payment attempt.
- A verified success, cancellation, refund or customer opt-out stops open
  workflows for the order and writes audit logs.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.diagnosis import run_diagnosis
from app.config import settings
from app.integrations.notifications import (
    NotificationDeliveryError,
    NotificationMessage,
    get_notification_adapter,
)
from app.models.audit_log import AuditLog
from app.models.base import as_utc, utcnow
from app.models.recovery_action import (
    ACTIVE_STATUSES,
    ALL_ACTION_TYPES,
    RecoveryAction,
    RecoveryActionStatus,
)
from app.models.transaction import PaymentStatus, Transaction
from app.services import payment_link_service
from app.services.agent_state_service import is_agent_paused
from app.services.audit_service import record_audit
from app.services.degradation_service import get_active_degradation_alert
from app.services.payment_link_service import (
    PaymentLinkConflictError,
    PaymentLinkNotEligibleError,
    PaymentLinkNotFoundError,
    PaymentLinkProviderError,
)
from app.services.recovery_policy import (
    POLICY_ALLOWED,
    PolicyDecision,
    evaluate_policy,
)
from app.services.strategy_selector import StrategyChoice, select_strategy


class RecoveryNotFoundError(LookupError):
    """Recovery action or transaction does not exist."""


class RecoveryNotEligibleError(ValueError):
    """The transaction is not eligible for recovery."""


class RecoveryValidationError(ValueError):
    """Invalid input for a recovery operation."""


class RecoveryConflictError(RuntimeError):
    """The action cannot make this state change."""


class RecoveryPolicyBlockedError(RecoveryConflictError):
    """The policy engine blocked the action."""

    def __init__(self, decision: PolicyDecision) -> None:
        self.decision = decision
        detail = "; ".join(decision.reasons) or "Action blocked by policy."
        super().__init__(f"Policy blocked the action ({', '.join(decision.rule_codes)}): {detail}")


class RecoveryExecutionError(RuntimeError):
    """The action execution failed at the notification adapter."""


_OUTCOME_BY_ACTION = {
    "payment_reminder": "simulated_reminder_sent",
    "checkout_abandonment_recovery": "simulated_checkout_recovery_sent",
    "retry_recommendation": "simulated_retry_recommendation_sent",
    "customer_support_escalation": "simulated_support_escalation_sent",
}

_SUBJECT_BY_ACTION = {
    "payment_reminder": "Payment reminder for your order",
    "checkout_abandonment_recovery": "Complete your pending payment",
    "retry_recommendation": "You can retry your payment",
    "customer_support_escalation": "Payment support for your order",
}


def _now(now: datetime | None) -> datetime:
    return as_utc(now) or utcnow()


def _payment_link(txn: Transaction) -> str:
    token = hashlib.sha256(f"{txn.order_id}:{txn.payment_id}".encode("utf-8")).hexdigest()[:24]
    return f"https://checkout.recoverai.test/pay/{txn.order_id}?token={token}"


def _new_idempotency_key(txn_id: int, action_type: str) -> str:
    return f"rec-{txn_id}-{action_type}-{uuid.uuid4().hex[:12]}"


def get_recovery_action(db: Session, action_id: int) -> RecoveryAction:
    action = db.get(RecoveryAction, action_id)
    if action is None:
        raise RecoveryNotFoundError(f"Recovery action {action_id} not found")
    return action


def list_recovery_actions(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    transaction_id: int | None = None,
    action_type: str | None = None,
    action_status: str | None = None,
) -> tuple[list[RecoveryAction], int]:
    filters = []
    if transaction_id is not None:
        filters.append(RecoveryAction.transaction_id == transaction_id)
    if action_type is not None:
        filters.append(RecoveryAction.action_type == action_type)
    if action_status is not None:
        filters.append(RecoveryAction.action_status == action_status)

    count_stmt = select(func.count(RecoveryAction.id))
    stmt = select(RecoveryAction)
    for f in filters:
        count_stmt = count_stmt.where(f)
        stmt = stmt.where(f)
    total = int(db.execute(count_stmt).scalar_one())
    stmt = (
        stmt.order_by(RecoveryAction.created_at.desc(), RecoveryAction.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(db.execute(stmt).scalars())
    return items, total


def list_audit_logs(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    transaction_id: int | None = None,
    event_type: str | None = None,
    actor_type: str | None = None,
    policy_result: str | None = None,
) -> tuple[list[AuditLog], int]:
    filters = []
    if transaction_id is not None:
        filters.append(AuditLog.transaction_id == transaction_id)
    if event_type is not None:
        filters.append(AuditLog.event_type == event_type)
    if actor_type is not None:
        filters.append(AuditLog.actor_type == actor_type)
    if policy_result is not None:
        filters.append(AuditLog.policy_result == policy_result)

    count_stmt = select(func.count(AuditLog.id))
    stmt = select(AuditLog)
    for f in filters:
        count_stmt = count_stmt.where(f)
        stmt = stmt.where(f)
    total = int(db.execute(count_stmt).scalar_one())
    stmt = (
        stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(db.execute(stmt).scalars())
    return items, total


def stop_open_actions_for_order(
    db: Session,
    order_id: str,
    reason: str,
    *,
    exclude_action_id: int | None = None,
    now: datetime | None = None,
    commit: bool = False,
) -> list[int]:
    """Cancel all open workflows for an order and write audit logs."""
    timestamp = _now(now)
    stmt = (
        select(RecoveryAction)
        .join(Transaction, RecoveryAction.transaction_id == Transaction.id)
        .where(
            Transaction.order_id == order_id,
            RecoveryAction.action_status.in_(ACTIVE_STATUSES),
        )
    )
    if exclude_action_id is not None:
        stmt = stmt.where(RecoveryAction.id != exclude_action_id)
    open_actions = list(db.execute(stmt).scalars())
    stopped: list[int] = []
    for action in open_actions:
        previous = action.action_status
        action.action_status = RecoveryActionStatus.CANCELLED.value
        action.outcome = f"stopped: {reason}"[:255]
        action.completed_at = timestamp
        action.updated_at = timestamp
        record_audit(
            db,
            transaction_id=action.transaction_id,
            actor_type="system",
            event_type="workflow_stopped",
            previous_state=previous,
            new_state=RecoveryActionStatus.CANCELLED.value,
            decision_reason=f"Recovery workflow stopped: {reason}",
            policy_result="stopped",
            metadata={
                "recovery_action_id": action.id,
                "action_type": action.action_type,
                "reason": reason,
            },
            created_at=timestamp,
        )
        stopped.append(action.id)
    if commit and stopped:
        db.commit()
    return stopped


def sync_workflows_after_transaction_change(
    db: Session,
    txn: Transaction,
    previous_status: str | None,
    *,
    now: datetime | None = None,
) -> list[int]:
    """Stop open workflows when an order must no longer be recovered.

    Called after transaction create/update, CSV import and webhook sync.
    """
    reason: str | None = None
    if txn.payment_status == PaymentStatus.SUCCEEDED.value:
        reason = "payment_succeeded_verified"
    elif txn.payment_status == PaymentStatus.CANCELLED.value:
        reason = "transaction_cancelled"
    elif txn.payment_status == PaymentStatus.REFUNDED.value:
        reason = "transaction_refunded"
    elif txn.customer is not None and bool(txn.customer.opted_out):
        reason = "customer_opted_out"
    elif txn.payment_status != previous_status and txn.payment_status != PaymentStatus.FAILED.value:
        reason = None

    if reason is None:
        return []
    return stop_open_actions_for_order(db, txn.order_id, reason, now=now)


def analyze_transaction(
    db: Session,
    transaction_id: int,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run the full recovery agent analysis for one failed transaction."""
    txn = db.get(Transaction, transaction_id)
    if txn is None:
        raise RecoveryNotFoundError(f"Transaction {transaction_id} not found")
    if txn.payment_status != PaymentStatus.FAILED.value:
        raise RecoveryNotEligibleError(
            "Recovery analysis is only available for failed payment attempts. "
            f"Transaction {transaction_id} has status '{txn.payment_status}'."
        )
    if is_agent_paused(db):
        raise RecoveryConflictError(
            "Recovery agent is paused. Resume it before running analysis."
        )

    timestamp = _now(now)
    diagnosis_result = run_diagnosis(db, txn.id, now=timestamp)
    diagnosis = diagnosis_result.diagnosis
    choice = select_strategy(db, txn, ensure_diagnosis=False)
    decision = evaluate_policy(db, txn, choice.action_type)

    record_audit(
        db,
        transaction_id=txn.id,
        actor_type="agent",
        event_type="agent_analysis",
        previous_state=txn.payment_status,
        new_state=txn.payment_status,
        decision_reason=choice.recommended_reason,
        policy_result=decision.policy_result,
        metadata={
            "action_type": choice.action_type,
            "strategy_source": choice.strategy_source,
            "diagnosis_id": diagnosis.id,
            "diagnosis_provider": diagnosis.provider,
            "fallback_used": bool(diagnosis.fallback_used),
            "prediction_id": choice.prediction_id,
            "ml_recovery_probability": choice.ml_recovery_probability,
            "ml_model_version": choice.ml_model_version,
            "policy": decision.as_dict(),
        },
        created_at=timestamp,
    )
    if choice.strategy_source == "degradation_switch":
        alert = get_active_degradation_alert(db, txn.payment_method)
        record_audit(
            db,
            transaction_id=txn.id,
            actor_type="agent",
            event_type="degradation_strategy_switch",
            previous_state="default_strategy",
            new_state=choice.action_type,
            decision_reason=choice.recommended_reason,
            policy_result="switched",
            metadata={
                "alert_id": alert.id if alert else None,
                "method": txn.payment_method,
                "alternate_rail": alert.alternate_rail if alert else "upi",
                "strategy_switch": choice.action_type,
                "stage": "analysis",
            },
            created_at=timestamp,
        )
    db.commit()
    db.refresh(txn)

    return {
        "transaction_id": txn.id,
        "payment_id": txn.payment_id,
        "order_id": txn.order_id,
        "transaction_status": txn.payment_status,
        "payment_updated": False,
        "recommended_action": choice.action_type,
        "recommended_reason": choice.recommended_reason,
        "strategy_source": choice.strategy_source,
        "diagnosis": {
            "diagnosis_id": diagnosis.id,
            "provider": diagnosis.provider,
            "fallback_used": bool(diagnosis.fallback_used),
            "fallback_reason": diagnosis.fallback_reason,
            "confidence": diagnosis.confidence,
            "diagnosis": diagnosis.diagnosis,
            "recommended_action": diagnosis.recommended_action,
            "requires_human_approval": bool(diagnosis.requires_human_approval),
        },
        "ml": {
            "prediction_id": choice.prediction_id,
            "recovery_probability": choice.ml_recovery_probability,
            "model_version": choice.ml_model_version,
        },
        "policy": decision.as_dict(),
        "executed": False,
    }


def recommend_recovery(
    db: Session,
    transaction_id: int,
    *,
    action_type: str | None = None,
    actor_type: str = "agent",
    now: datetime | None = None,
) -> RecoveryAction:
    """Recommend a recovery action, store it and apply the policy gate."""
    txn = db.get(Transaction, transaction_id)
    if txn is None:
        raise RecoveryNotFoundError(f"Transaction {transaction_id} not found")
    if action_type is not None and action_type not in ALL_ACTION_TYPES:
        raise RecoveryValidationError(
            f"Action type '{action_type}' is not allowed. "
            f"Allowed actions: {', '.join(ALL_ACTION_TYPES)}."
        )
    if txn.payment_status != PaymentStatus.FAILED.value and action_type != "stop_recovery":
        raise RecoveryNotEligibleError(
            "Recovery recommendations are only available for failed payment attempts. "
            f"Transaction {transaction_id} has status '{txn.payment_status}'."
        )
    if is_agent_paused(db):
        raise RecoveryConflictError(
            "Recovery agent is paused. Resume it before creating new recommendations."
        )

    timestamp = _now(now)
    if action_type is None:
        choice: StrategyChoice = select_strategy(db, txn)
        chosen_type = choice.action_type
        reason = choice.recommended_reason
        strategy_source = choice.strategy_source
        diagnosis_id = choice.diagnosis_id
        prediction_id = choice.prediction_id
    else:
        chosen_type = action_type
        reason = f"Action '{chosen_type}' requested by {actor_type}."
        strategy_source = f"explicit:{actor_type}"
        diagnosis_id = None
        prediction_id = None

    decision = evaluate_policy(db, txn, chosen_type)

    if decision.blocked:
        status = RecoveryActionStatus.BLOCKED.value
        outcome = f"policy_blocked: {', '.join(decision.rule_codes)}"[:255]
    elif decision.requires_approval:
        status = RecoveryActionStatus.PENDING_APPROVAL.value
        outcome = "awaiting_approval"
    else:
        status = RecoveryActionStatus.APPROVED.value
        outcome = "auto_approved_by_policy"

    action = RecoveryAction(
        transaction_id=txn.id,
        action_type=chosen_type,
        action_status=status,
        recommended_reason=reason,
        scheduled_at=timestamp,
        outcome=outcome,
        idempotency_key=_new_idempotency_key(txn.id, chosen_type),
        policy_result=decision.policy_result,
        created_at=timestamp,
        updated_at=timestamp,
    )
    db.add(action)
    db.flush()

    event_type = "policy_blocked" if decision.blocked else "recovery_recommended"
    record_audit(
        db,
        transaction_id=txn.id,
        actor_type=actor_type,
        event_type=event_type,
        previous_state=None,
        new_state=status,
        decision_reason=("; ".join(decision.reasons) + " " + reason).strip(),
        policy_result=decision.policy_result,
        metadata={
            "recovery_action_id": action.id,
            "action_type": chosen_type,
            "strategy_source": strategy_source,
            "diagnosis_id": diagnosis_id,
            "prediction_id": prediction_id,
            "rule_codes": list(decision.rule_codes),
            "idempotency_key": action.idempotency_key,
        },
        created_at=timestamp,
    )
    if strategy_source == "degradation_switch":
        alert = get_active_degradation_alert(db, txn.payment_method)
        record_audit(
            db,
            transaction_id=txn.id,
            actor_type="agent",
            event_type="degradation_strategy_switch",
            previous_state="default_strategy",
            new_state=chosen_type,
            decision_reason=reason,
            policy_result="switched",
            metadata={
                "alert_id": alert.id if alert else None,
                "method": txn.payment_method,
                "alternate_rail": alert.alternate_rail if alert else "upi",
                "strategy_switch": chosen_type,
                "recovery_action_id": action.id,
                "stage": "recommendation",
            },
            created_at=timestamp,
        )
    db.commit()
    db.refresh(action)
    return action


def approve_recovery(
    db: Session,
    action_id: int,
    *,
    approver: str = "human_operator",
    note: str | None = None,
    actor_id: str | None = None,
    actor_role: str | None = None,
    now: datetime | None = None,
) -> RecoveryAction:
    """Approve a pending action after re-checking policy."""
    action = get_recovery_action(db, action_id)
    if action.action_status != RecoveryActionStatus.PENDING_APPROVAL.value:
        raise RecoveryConflictError(
            "Only actions with status 'pending_approval' can be approved. "
            f"Current status is '{action.action_status}'."
        )
    approver_clean = (approver or "").strip()
    if not approver_clean:
        raise RecoveryValidationError("Approver is required.")
    if len(approver_clean) > 80:
        raise RecoveryValidationError("Approver must be at most 80 characters.")
    note_clean = (note or "").strip() or None
    if note_clean is not None and len(note_clean) > 500:
        raise RecoveryValidationError("Approval note must be at most 500 characters.")

    timestamp = _now(now)
    txn = db.get(Transaction, action.transaction_id)
    if txn is None:
        raise RecoveryNotFoundError(f"Transaction {action.transaction_id} not found")
    decision = evaluate_policy(db, txn, action.action_type, exclude_action_id=action.id)
    if decision.blocked:
        previous = action.action_status
        action.action_status = RecoveryActionStatus.BLOCKED.value
        action.policy_result = decision.policy_result
        action.outcome = f"policy_blocked_on_approval: {', '.join(decision.rule_codes)}"[:255]
        action.updated_at = timestamp
        record_audit(
            db,
            transaction_id=txn.id,
            actor_type="policy_engine",
            event_type="policy_blocked",
            previous_state=previous,
            new_state=RecoveryActionStatus.BLOCKED.value,
            decision_reason="; ".join(decision.reasons),
            policy_result=decision.policy_result,
            metadata={
                "recovery_action_id": action.id,
                "action_type": action.action_type,
                "rule_codes": list(decision.rule_codes),
                "stage": "approval",
            },
            created_at=timestamp,
        )
        db.commit()
        raise RecoveryPolicyBlockedError(decision)

    previous = action.action_status
    action.action_status = RecoveryActionStatus.APPROVED.value
    action.approved_by = approver_clean
    action.approved_at = timestamp
    action.approval_note = note_clean
    action.policy_result = decision.policy_result
    action.outcome = "approved"
    action.updated_at = timestamp

    record_audit(
        db,
        transaction_id=txn.id,
        actor_type="human_operator",
        event_type="recovery_approved",
        previous_state=previous,
        new_state=RecoveryActionStatus.APPROVED.value,
        decision_reason=note_clean or f"Approved by {approver_clean}.",
        policy_result=decision.policy_result,
        metadata={
            "recovery_action_id": action.id,
            "action_type": action.action_type,
            "approved_by": approver_clean,
            "actor_id": actor_id or approver_clean,
            "actor_role": actor_role,
            "approval_note": note_clean,
        },
        created_at=timestamp,
    )
    # Phase 4: in Razorpay Test Mode, create the real rzp_test Payment Link
    # when the action is approved. Failures do not undo the approval; the
    # failure is audit-logged and execution can retry link creation.
    if settings.razorpay_configured:
        try:
            link = payment_link_service.create_payment_link(
                db,
                transaction_id=txn.id,
                recovery_action_id=action.id,
                description=f"Recovery payment for order {txn.order_id} ({action.action_type})",
                reuse_existing=True,
                source="recovery_approval",
                now=timestamp,
                commit=False,
            )
            record_audit(
                db,
                transaction_id=txn.id,
                actor_type="system",
                event_type="payment_link_created_on_approval",
                previous_state=previous,
                new_state=link.status,
                decision_reason=(
                    f"Razorpay Test Mode payment link {link.provider_link_id} created on approval."
                ),
                policy_result="created",
                metadata={
                    "recovery_action_id": action.id,
                    "payment_link_id": link.id,
                    "provider": link.provider,
                    "provider_link_id": link.provider_link_id,
                    "short_url": link.short_url,
                    "simulated": bool(link.is_simulated),
                },
                created_at=timestamp,
            )
        except Exception as exc:  # noqa: BLE001 - approval stays valid, failure is audited
            record_audit(
                db,
                transaction_id=txn.id,
                actor_type="system",
                event_type="payment_link_creation_failed",
                previous_state=previous,
                new_state="approved",
                decision_reason=f"Payment link creation on approval failed: {exc}",
                policy_result="failed",
                metadata={
                    "recovery_action_id": action.id,
                    "error_type": type(exc).__name__,
                },
                created_at=timestamp,
            )
    db.commit()
    db.refresh(action)
    return action


def execute_recovery(
    db: Session,
    action_id: int,
    *,
    actor: str = "system",
    actor_role: str | None = None,
    now: datetime | None = None,
) -> RecoveryAction:
    """Execute an approved action using the simulated notification adapter."""
    action = get_recovery_action(db, action_id)
    if action.action_status != RecoveryActionStatus.APPROVED.value:
        raise RecoveryConflictError(
            "Only approved actions can be executed. "
            f"Current status is '{action.action_status}'."
        )
    if is_agent_paused(db):
        raise RecoveryConflictError(
            "Recovery agent is paused. Resume it before executing recovery actions."
        )
    txn = db.get(Transaction, action.transaction_id)
    if txn is None:
        raise RecoveryNotFoundError(f"Transaction {action.transaction_id} not found")

    timestamp = _now(now)
    decision = evaluate_policy(db, txn, action.action_type, exclude_action_id=action.id)
    if decision.blocked:
        previous = action.action_status
        action.action_status = RecoveryActionStatus.BLOCKED.value
        action.policy_result = decision.policy_result
        action.outcome = f"policy_blocked_on_execute: {', '.join(decision.rule_codes)}"[:255]
        action.updated_at = timestamp
        record_audit(
            db,
            transaction_id=txn.id,
            actor_type="policy_engine",
            event_type="policy_blocked",
            previous_state=previous,
            new_state=RecoveryActionStatus.BLOCKED.value,
            decision_reason="; ".join(decision.reasons),
            policy_result=decision.policy_result,
            metadata={
                "recovery_action_id": action.id,
                "action_type": action.action_type,
                "rule_codes": list(decision.rule_codes),
                "stage": "execution",
            },
            created_at=timestamp,
        )
        db.commit()
        raise RecoveryPolicyBlockedError(decision)

    previous = action.action_status
    action.policy_result = decision.policy_result

    if action.action_type == "stop_recovery":
        stopped_ids = stop_open_actions_for_order(
            db,
            txn.order_id,
            "stop_recovery_executed",
            exclude_action_id=action.id,
            now=timestamp,
        )
        action.action_status = RecoveryActionStatus.COMPLETED.value
        action.executed_at = timestamp
        action.completed_at = timestamp
        action.outcome = "recovery_stopped"
        action.execution_result = {
            "action": "stop_recovery",
            "stopped_action_ids": stopped_ids,
            "payment_status_changed": False,
            "recovered_revenue_verified": False,
            "simulated": False,
        }
        action.updated_at = timestamp
        record_audit(
            db,
            transaction_id=txn.id,
            actor_type=actor,
            event_type="recovery_executed",
            previous_state=previous,
            new_state=RecoveryActionStatus.COMPLETED.value,
            decision_reason="Recovery workflow stopped. Payment status was not changed by this action.",
            policy_result=decision.policy_result,
            metadata={
                "recovery_action_id": action.id,
                "action_type": action.action_type,
                "stopped_action_ids": stopped_ids,
                "payment_status_changed": False,
            },
            created_at=timestamp,
        )
        db.commit()
        db.refresh(action)
        return action

    # Customer-facing actions use a secure payment link (Razorpay Test Mode
    # link when configured, or a clearly labelled mock link) and the simulated
    # notification adapter. They never change payment status and never trigger
    # a charge or live retry.
    try:
        link = payment_link_service.create_payment_link(
            db,
            transaction_id=txn.id,
            recovery_action_id=action.id,
            description=f"Recovery payment for order {txn.order_id} ({action.action_type})",
            reuse_existing=True,
            source=f"recovery:{action.action_type}",
            now=timestamp,
            commit=False,
        )
    except (
        PaymentLinkProviderError,
        PaymentLinkNotEligibleError,
        PaymentLinkNotFoundError,
        PaymentLinkConflictError,
    ) as exc:
        action.action_status = RecoveryActionStatus.FAILED.value
        action.completed_at = timestamp
        action.outcome = "payment_link_creation_failed"
        action.updated_at = timestamp
        action.execution_result = {
            "delivered": False,
            "error": str(exc),
            "payment_status_changed": False,
            "recovered_revenue_verified": False,
        }
        record_audit(
            db,
            transaction_id=txn.id,
            actor_type=actor,
            event_type="recovery_execution_failed",
            previous_state=previous,
            new_state=RecoveryActionStatus.FAILED.value,
            decision_reason=f"Payment link creation failed: {exc}",
            policy_result=decision.policy_result,
            metadata={
                "recovery_action_id": action.id,
                "action_type": action.action_type,
                "payment_status_changed": False,
            },
            created_at=timestamp,
        )
        db.commit()
        raise RecoveryExecutionError(
            "Payment link creation failed. Action marked as failed. "
            "Payment status was not changed."
        ) from exc

    payment_link = link.short_url
    link_metadata = {
        "payment_link_id": link.id,
        "payment_link_provider": link.provider,
        "payment_link_provider_id": link.provider_link_id,
        "payment_link_status": link.status,
        "payment_link_simulated": bool(link.is_simulated),
    }
    subject = _SUBJECT_BY_ACTION.get(action.action_type, "Payment update for your order")
    body = (
        f"Hello {txn.customer.name if txn.customer else 'Customer'}, "
        f"your payment for order {txn.order_id} (amount {txn.currency} "
        f"{txn.amount_paise / 100:.2f}) did not complete. "
        f"Use this secure payment link to continue: {payment_link} "
        "This message is a simulated notification for the RecoverAI demo."
    )
    message = NotificationMessage(
        transaction_id=txn.id,
        order_id=txn.order_id,
        action_type=action.action_type,
        recipient_email=txn.customer.email if txn.customer else "",
        recipient_name=txn.customer.name if txn.customer else "Customer",
        subject=subject,
        body=body,
        payment_link=payment_link,
    )

    adapter = get_notification_adapter()
    try:
        result = adapter.send(message)
    except NotificationDeliveryError as exc:
        action.action_status = RecoveryActionStatus.FAILED.value
        action.completed_at = timestamp
        action.outcome = "notification_delivery_failed"
        action.updated_at = timestamp
        action.execution_result = {
            "provider": getattr(adapter, "provider_name", "unknown"),
            "simulated": bool(getattr(adapter, "simulated", True)),
            "delivered": False,
            "error": str(exc),
            "payment_status_changed": False,
            "recovered_revenue_verified": False,
        }
        record_audit(
            db,
            transaction_id=txn.id,
            actor_type=actor,
            event_type="recovery_execution_failed",
            previous_state=previous,
            new_state=RecoveryActionStatus.FAILED.value,
            decision_reason=f"Notification delivery failed: {exc}",
            policy_result=decision.policy_result,
            metadata={
                "recovery_action_id": action.id,
                "action_type": action.action_type,
                "payment_status_changed": False,
            },
            created_at=timestamp,
        )
        db.commit()
        raise RecoveryExecutionError(
            "Notification delivery failed. Action marked as failed. "
            "Payment status was not changed."
        ) from exc

    action.executed_at = timestamp
    action.completed_at = timestamp
    action.action_status = RecoveryActionStatus.COMPLETED.value
    action.outcome = _OUTCOME_BY_ACTION.get(action.action_type, "simulated_notification_sent")
    action.execution_result = {
        "provider": result.provider,
        "channel": result.channel,
        "delivered": result.delivered,
        "message_id": result.message_id,
        "detail": result.detail,
        "simulated": True,
        "label": "SIMULATED_NOTIFICATION",
        "subject": subject,
        "payment_link": payment_link,
        **link_metadata,
        "payment_status_changed": False,
        "recovered_revenue_verified": False,
        "metadata": result.metadata,
    }
    action.updated_at = timestamp

    record_audit(
        db,
        transaction_id=txn.id,
        actor_type=actor,
        event_type="recovery_executed",
        previous_state=previous,
        new_state=RecoveryActionStatus.COMPLETED.value,
        decision_reason=(
            f"Simulated notification sent for action '{action.action_type}'. "
            "No payment status changed. Recovery is verified only by payment status."
        ),
        policy_result=decision.policy_result,
        metadata={
            "recovery_action_id": action.id,
            "action_type": action.action_type,
            "notification_provider": result.provider,
            "simulated": True,
            "message_id": result.message_id,
            "payment_link_id": link.id,
            "payment_link_provider": link.provider,
            "payment_link_short_url": link.short_url,
            "payment_status_changed": False,
            "actor_id": actor,
            "actor_role": actor_role,
        },
        created_at=timestamp,
    )
    db.commit()
    db.refresh(action)
    return action


def cancel_recovery(
    db: Session,
    action_id: int,
    *,
    reason: str | None = None,
    actor: str = "human_operator",
    actor_role: str | None = None,
    now: datetime | None = None,
) -> RecoveryAction:
    """Cancel a pending or approved action."""
    action = get_recovery_action(db, action_id)
    if action.action_status not in ACTIVE_STATUSES:
        raise RecoveryConflictError(
            "Only pending or approved actions can be cancelled. "
            f"Current status is '{action.action_status}'."
        )
    timestamp = _now(now)
    previous = action.action_status
    reason_clean = (reason or "").strip() or "operator request"
    if len(reason_clean) > 200:
        raise RecoveryValidationError("Cancellation reason must be at most 200 characters.")

    action.action_status = RecoveryActionStatus.CANCELLED.value
    action.outcome = f"cancelled: {reason_clean}"[:255]
    action.completed_at = timestamp
    action.updated_at = timestamp

    record_audit(
        db,
        transaction_id=action.transaction_id,
        actor_type=actor,
        event_type="recovery_cancelled",
        previous_state=previous,
        new_state=RecoveryActionStatus.CANCELLED.value,
        decision_reason=reason_clean,
        policy_result="cancelled",
        metadata={
            "recovery_action_id": action.id,
            "action_type": action.action_type,
            "actor_id": actor,
            "actor_role": actor_role,
        },
        created_at=timestamp,
    )
    db.commit()
    db.refresh(action)
    return action


def active_workflow_count(db: Session) -> int:
    """Count active recovery workflows for the dashboard metric."""
    return int(
        db.execute(
            select(func.count(RecoveryAction.id)).where(
                RecoveryAction.action_status.in_(ACTIVE_STATUSES)
            )
        ).scalar_one()
    )


__all__ = [
    "RecoveryConflictError",
    "RecoveryExecutionError",
    "RecoveryNotEligibleError",
    "RecoveryNotFoundError",
    "RecoveryPolicyBlockedError",
    "RecoveryValidationError",
    "active_workflow_count",
    "analyze_transaction",
    "approve_recovery",
    "cancel_recovery",
    "execute_recovery",
    "get_recovery_action",
    "list_audit_logs",
    "list_recovery_actions",
    "recommend_recovery",
    "stop_open_actions_for_order",
    "sync_workflows_after_transaction_change",
]
