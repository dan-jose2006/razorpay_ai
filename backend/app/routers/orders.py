"""Order-level grouping endpoints.

An order is a payment obligation made of one or more payment attempts.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models.audit_log import AuditLog
from app.models.base import as_utc
from app.models.checkout_event import CheckoutEvent
from app.models.diagnosis import Diagnosis
from app.models.payment_link import PaymentLink
from app.models.recovery_action import RecoveryAction
from app.models.transaction import PaymentStatus, Transaction
from app.schemas.transaction import CustomerBrief, OrderDetail, TransactionOut
from app.security import AuthPrincipal, require_role
from app.services.metrics import build_obligations, is_at_risk_obligation

router = APIRouter(prefix="/orders", tags=["orders"])


@router.get("/{order_id}", response_model=OrderDetail)
def get_order(order_id: str, db: Session = Depends(get_db)) -> OrderDetail:
    attempts = list(
        db.execute(
            select(Transaction)
            .options(joinedload(Transaction.customer))
            .where(Transaction.order_id == order_id)
            .order_by(Transaction.created_at.asc(), Transaction.id.asc())
        )
        .scalars()
        .unique()
    )
    if not attempts:
        raise HTTPException(status_code=404, detail="Order not found")

    obligation = build_obligations(attempts)[0]
    latest = attempts[-1]
    first_attempt_at = min(as_utc(a.created_at) for a in attempts if a.created_at is not None)

    return OrderDetail(
        order_id=order_id,
        customer=CustomerBrief.model_validate(latest.customer),
        amount_paise=obligation.amount_paise,
        currency=latest.currency,
        attempts_count=len(attempts),
        latest_status=obligation.latest_status,
        first_attempt_at=first_attempt_at,
        latest_attempt_at=obligation.latest_created_at,
        at_risk=is_at_risk_obligation(obligation),
        recovered=obligation.recovered_at is not None,
        recovered_at=obligation.recovered_at,
        attempts=[TransactionOut.model_validate(a) for a in attempts],
    )


@router.get("/{order_id}/timeline")
def get_order_timeline(
    order_id: str,
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> dict:
    """Return verified-recovery proof timeline: detected -> diagnosed -> decided -> approved -> sent -> paid."""
    attempts = list(
        db.execute(
            select(Transaction)
            .where(Transaction.order_id == order_id)
            .order_by(Transaction.created_at.asc(), Transaction.id.asc())
        ).scalars()
    )
    if not attempts:
        raise HTTPException(status_code=404, detail="Order not found")

    txn_ids = [t.id for t in attempts]
    audits = list(
        db.execute(
            select(AuditLog)
            .where(AuditLog.transaction_id.in_(txn_ids))
            .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
        ).scalars()
    )
    diagnoses = list(
        db.execute(
            select(Diagnosis)
            .where(Diagnosis.transaction_id.in_(txn_ids))
            .order_by(Diagnosis.created_at.asc(), Diagnosis.id.asc())
        ).scalars()
    )
    actions = list(
        db.execute(
            select(RecoveryAction)
            .where(RecoveryAction.transaction_id.in_(txn_ids))
            .order_by(RecoveryAction.created_at.asc(), RecoveryAction.id.asc())
        ).scalars()
    )

    def _audit_for(event_types: tuple[str, ...]) -> int | None:
        match = next((a for a in audits if a.event_type in event_types), None)
        return match.id if match else None

    first_fail = next((t for t in attempts if t.payment_status == PaymentStatus.FAILED.value), attempts[0])
    diag = diagnoses[-1] if diagnoses else None
    action = actions[-1] if actions else None
    paid_txn = next(
        (
            t
            for t in attempts
            if t.payment_status == PaymentStatus.SUCCEEDED.value
            and (as_utc(t.created_at) or t.created_at) >= (as_utc(first_fail.created_at) or first_fail.created_at)
        ),
        None,
    )

    is_holdout = any(a.event_type == "holdout_assigned" for a in audits)
    reconciled = any(
        a.event_type in ("payment_link_synced", "razorpay_payment_synced")
        and isinstance(a.meta, dict)
        and a.meta.get("reconciliation") is True
        for a in audits
    )

    checkout_events = list(
        db.execute(
            select(CheckoutEvent)
            .where(CheckoutEvent.order_id == order_id)
            .order_by(CheckoutEvent.created_at.asc(), CheckoutEvent.id.asc())
        ).scalars()
    )
    payment_link = db.execute(
        select(PaymentLink)
        .where(PaymentLink.order_id == order_id)
        .order_by(PaymentLink.created_at.desc(), PaymentLink.id.desc())
        .limit(1)
    ).scalar_one_or_none()

    steps = [
        {
            "stage": "detected",
            "label": "Detected",
            "completed": True,
            "timestamp": as_utc(first_fail.created_at).isoformat() if first_fail.created_at else None,
            "amount_paise": first_fail.amount_paise,
            "detail": f"Failure {first_fail.failure_code or first_fail.failure_category or 'detected'} on {first_fail.payment_id}",
            "audit_log_id": _audit_for(("payment_failed", "holdout_assigned")),
        },
        {
            "stage": "diagnosed",
            "label": "Diagnosed",
            "completed": diag is not None or any(a.event_type == "agent_analysis" for a in audits),
            "timestamp": as_utc(diag.created_at).isoformat() if diag and diag.created_at else None,
            "amount_paise": first_fail.amount_paise,
            "detail": diag.diagnosis if diag else ("Holdout control group (no intervention)" if is_holdout else "Pending diagnosis"),
            "audit_log_id": _audit_for(("agent_analysis",)),
        },
        {
            "stage": "decided",
            "label": "Decided",
            "completed": action is not None,
            "timestamp": as_utc(action.created_at).isoformat() if action and action.created_at else None,
            "amount_paise": first_fail.amount_paise,
            "detail": f"{action.action_type} ({action.policy_result or 'evaluated'})" if action else "No intervention decided",
            "audit_log_id": _audit_for(("recovery_recommended", "policy_blocked")),
        },
        {
            "stage": "approved",
            "label": "Approved",
            "completed": bool(action and (action.approved_at is not None or action.action_status in ("approved", "completed"))),
            "timestamp": as_utc(action.approved_at).isoformat() if action and action.approved_at else None,
            "amount_paise": first_fail.amount_paise,
            "detail": f"Approved by {action.approved_by}" if action and action.approved_by else "Awaiting / auto-approved",
            "audit_log_id": _audit_for(("recovery_approved",)),
        },
        {
            "stage": "sent",
            "label": "Sent",
            "completed": bool(action and action.executed_at is not None),
            "timestamp": as_utc(action.executed_at).isoformat() if action and action.executed_at else None,
            "amount_paise": first_fail.amount_paise,
            "detail": action.outcome if action and action.outcome else "Not sent",
            "audit_log_id": _audit_for(("recovery_executed",)),
        },
        {
            "stage": "paid",
            "label": "Paid (Verified)",
            "completed": paid_txn is not None,
            "timestamp": as_utc(paid_txn.created_at).isoformat() if paid_txn and paid_txn.created_at else None,
            "amount_paise": paid_txn.amount_paise if paid_txn else first_fail.amount_paise,
            "detail": f"Verified capture on {paid_txn.payment_id}" if paid_txn else "Awaiting verified payment capture",
            "audit_log_id": _audit_for(("payment_link_paid", "workflow_stopped")),
        },
    ]

    # Abandoned-checkout entries in the order timeline.
    for ev in checkout_events:
        if ev.event_type == "checkout.opened":
            steps.append(
                {
                    "stage": "checkout_opened",
                    "label": "Checkout Opened",
                    "completed": True,
                    "timestamp": as_utc(ev.created_at).isoformat() if ev.created_at else None,
                    "amount_paise": ev.amount_paise,
                    "detail": f"Checkout session {ev.session_id} opened ({ev.channel}).",
                    "audit_log_id": None,
                }
            )
        elif ev.event_type == "checkout.method_selected":
            steps.append(
                {
                    "stage": "checkout_method_selected",
                    "label": "Method Selected",
                    "completed": True,
                    "timestamp": as_utc(ev.created_at).isoformat() if ev.created_at else None,
                    "amount_paise": ev.amount_paise,
                    "detail": f"Customer selected {ev.payment_method or 'a payment method'}.",
                    "audit_log_id": None,
                }
            )
        elif ev.event_type == "checkout.dropped":
            steps.append(
                {
                    "stage": "checkout_dropped",
                    "label": "Checkout Abandoned",
                    "completed": True,
                    "timestamp": as_utc(ev.created_at).isoformat() if ev.created_at else None,
                    "amount_paise": ev.amount_paise,
                    "detail": (
                        f"Dropped at {ev.drop_stage or 'checkout'} on {ev.payment_method or 'unknown'}. "
                        f"Intent {ev.intent_score if ev.intent_score is not None else 0:.2f}; "
                        f"fallback {ev.fallback_method or 'upi_intent'}; status {ev.recovery_status}"
                        + (f" (blocked: {ev.block_reason})" if ev.block_reason else "")
                        + (" [HOLDOUT]" if ev.holdout_group else "")
                        + (" [Simulated]" if ev.is_synthetic else "")
                    ),
                    "audit_log_id": _audit_for(
                        (
                            "checkout_recovery_scheduled",
                            "checkout_recovery_deferred",
                            "checkout_recovery_blocked",
                            "checkout_holdout_assigned",
                            "checkout_recovered_attributed",
                        )
                    ),
                }
            )

    if payment_link is not None:
        steps.append(
            {
                "stage": "payment_link",
                "label": "Payment Link",
                "completed": True,
                "timestamp": as_utc(payment_link.created_at).isoformat()
                if payment_link.created_at
                else None,
                "amount_paise": payment_link.amount_paise,
                "detail": (
                    f"{payment_link.short_url} | {payment_link.provider} | "
                    f"status {payment_link.status}"
                    + (" [Simulated mock link]" if payment_link.is_simulated else " [Razorpay Test Mode]")
                ),
                "audit_log_id": _audit_for(
                    ("payment_link_created", "payment_link_synced", "payment_link_paid")
                ),
            }
        )

    if reconciled and paid_txn is not None:
        for step in steps:
            if step["stage"] == "paid":
                step["detail"] = f"{step['detail']} (Reconciliation, not a signed webhook)"

    step_order = {
        "detected": 0,
        "checkout_opened": 1,
        "checkout_method_selected": 2,
        "checkout_dropped": 3,
        "diagnosed": 4,
        "decided": 5,
        "approved": 6,
        "payment_link": 7,
        "sent": 8,
        "paid": 9,
    }
    steps.sort(key=lambda s: (step_order.get(s["stage"], 99), s.get("timestamp") or ""))

    return {
        "order_id": order_id,
        "amount_paise": first_fail.amount_paise,
        "is_holdout": is_holdout,
        "verified_recovered": paid_txn is not None,
        "reconciliation": reconciled,
        "checkout_session": (
            {
                "session_id": checkout_events[-1].session_id,
                "drop_stage": checkout_events[-1].drop_stage,
                "recovery_status": checkout_events[-1].recovery_status,
                "holdout_group": bool(checkout_events[-1].holdout_group),
                "is_synthetic": bool(checkout_events[-1].is_synthetic),
            }
            if checkout_events
            else None
        ),
        "payment_link": (
            {
                "id": payment_link.id,
                "short_url": payment_link.short_url,
                "provider": payment_link.provider,
                "provider_link_id": payment_link.provider_link_id,
                "status": payment_link.status,
                "amount_paise": payment_link.amount_paise,
                "is_simulated": bool(payment_link.is_simulated),
                "created_at": as_utc(payment_link.created_at).isoformat()
                if payment_link.created_at
                else None,
            }
            if payment_link is not None
            else None
        ),
        "steps": steps,
    }
