"""Checkout abandonment ingestion, scoring, delayed recovery, and holdout attribution."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.ml.checkout_scorer import score_checkout_abandonment
from app.models.base import as_utc, utcnow
from app.models.checkout_event import CheckoutEvent
from app.models.customer import Customer
from app.models.recovery_action import RecoveryAction, RecoveryActionStatus
from app.models.transaction import FailureCategory, PaymentStatus, Transaction
from app.services.agent_state_service import is_agent_paused
from app.services.audit_service import record_audit
from app.services.compliance import IST, is_within_allowed_hours_ist, render_compliant_message
from app.services.recovery_policy import POLICY_BLOCKED, evaluate_policy
from app.services.redaction import mask_email


class CheckoutSignatureError(ValueError):
    """Raised when checkout webhook signature verification fails."""


class CheckoutPayloadError(ValueError):
    """Raised when checkout webhook payload is invalid JSON or missing required fields."""


@dataclass(frozen=True)
class CheckoutIngestionOutcome:
    event: CheckoutEvent
    duplicate: bool
    signature_verified: bool
    recovery_status: str
    message: str


def verify_checkout_signature(raw_body: bytes, signature: str | None) -> bool:
    """Verify HMAC-SHA256 signature on raw checkout webhook body."""
    secret = (settings.razorpay_webhook_secret or "").strip()
    if not secret:
        # Allow unsigned local/mock testing when no webhook secret is configured,
        # unless a signature header was explicitly supplied (never silently accept bad sigs).
        if signature:
            raise CheckoutSignatureError("Webhook secret is not configured to verify signature.")
        return False
    if not signature:
        raise CheckoutSignatureError("Missing x-razorpay-signature / x-checkout-signature header.")
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.strip()):
        raise CheckoutSignatureError("Invalid checkout webhook signature.")
    return True


def _next_ist_window_start(ref: datetime) -> datetime:
    ref_utc = as_utc(ref) or utcnow()
    ist_dt = ref_utc.astimezone(IST)
    start_hour = settings.recovery_quiet_hours_start_ist
    candidate = ist_dt.replace(hour=start_hour, minute=5, second=0, microsecond=0)
    if ist_dt.hour >= start_hour:
        candidate = candidate + timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def _deterministic_holdout(session_id: str, ratio: float | None = None) -> bool:
    r = settings.checkout_holdout_ratio if ratio is None else ratio
    if r <= 0.0:
        return False
    if r >= 1.0:
        return True
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    bucket = int(digest[:8], 16) / 0xFFFFFFFF
    return bucket < r


def _resolve_customer(db: Session, payload: dict[str, Any]) -> Customer | None:
    customer_id = payload.get("customer_id")
    if isinstance(customer_id, int):
        c = db.get(Customer, customer_id)
        if c is not None:
            return c
    email = payload.get("customer_email")
    if isinstance(email, str) and email.strip():
        masked = mask_email(email.strip())
        existing = db.execute(select(Customer).where(Customer.email == masked)).scalar_one_or_none()
        if existing is not None:
            return existing
        c = Customer(
            name=str(payload.get("customer_name") or "Checkout Customer")[:120],
            email=masked,
            notification_consent=bool(payload.get("notification_consent", True)),
            opted_out=bool(payload.get("opted_out", False)),
        )
        db.add(c)
        db.flush()
        return c
    # Fall back to first customer if available
    return db.execute(select(Customer).order_by(Customer.id.asc()).limit(1)).scalar_one_or_none()


def ingest_checkout_event(
    db: Session,
    *,
    raw_body: bytes,
    signature: str | None = None,
    header_event_id: str | None = None,
    now: datetime | None = None,
) -> CheckoutIngestionOutcome:
    """Verify, deduplicate, score, and schedule bounded checkout abandonment recovery."""
    sig_verified = verify_checkout_signature(raw_body, signature)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise CheckoutPayloadError("Invalid JSON payload.") from exc
    if not isinstance(payload, dict):
        raise CheckoutPayloadError("Checkout payload must be a JSON object.")

    event_type = str(payload.get("event_type") or "").strip()
    if event_type not in ("checkout.opened", "checkout.method_selected", "checkout.dropped"):
        raise CheckoutPayloadError(
            "event_type must be one of: checkout.opened, checkout.method_selected, checkout.dropped"
        )

    session_id = str(payload.get("session_id") or "").strip()
    order_id = str(payload.get("order_id") or "").strip()
    if not session_id or not order_id:
        raise CheckoutPayloadError("session_id and order_id are required.")

    provider_event_id = (
        str(header_event_id or payload.get("provider_event_id") or "").strip() or None
    )
    if provider_event_id:
        existing = db.execute(
            select(CheckoutEvent).where(CheckoutEvent.provider_event_id == provider_event_id)
        ).scalar_one_or_none()
        if existing is not None:
            return CheckoutIngestionOutcome(
                event=existing,
                duplicate=True,
                signature_verified=sig_verified,
                recovery_status=existing.recovery_status,
                message="Duplicate checkout event ignored (replay protection).",
            )

    ref_now = as_utc(now) or utcnow()
    amount_paise = max(0, int(payload.get("amount_paise") or 0))
    payment_method = str(payload.get("payment_method") or "upi").strip().lower()
    drop_stage = str(payload.get("drop_stage") or "").strip().lower() or None
    channel = str(payload.get("channel") or "whatsapp").strip().lower()
    if channel not in ("whatsapp", "sms"):
        channel = "whatsapp"
    language = str(payload.get("language") or "hinglish").strip().lower()
    if language not in ("en", "hi", "hinglish"):
        language = "hinglish"
    is_synthetic = bool(payload.get("is_synthetic", True))
    customer = _resolve_customer(db, payload)

    if event_type != "checkout.dropped":
        row = CheckoutEvent(
            session_id=session_id,
            order_id=order_id,
            customer_id=customer.id if customer else None,
            event_type=event_type,
            payment_method=payment_method,
            drop_stage=drop_stage,
            amount_paise=amount_paise,
            currency=str(payload.get("currency") or "INR"),
            recovery_status="tracking",
            channel=channel,
            language=language,
            provider_event_id=provider_event_id,
            is_synthetic=is_synthetic,
            created_at=ref_now,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return CheckoutIngestionOutcome(
            event=row,
            duplicate=False,
            signature_verified=sig_verified,
            recovery_status="tracking",
            message=f"Recorded {event_type} for session {session_id}.",
        )

    # checkout.dropped -> link/create Transaction so it appears in Transactions timeline
    txn = db.execute(
        select(Transaction)
        .where(Transaction.order_id == order_id)
        .order_by(Transaction.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if txn is None and customer is not None:
        txn = Transaction(
            payment_id=f"pay_CHK_{session_id[:18]}",
            order_id=order_id,
            customer_id=customer.id,
            amount_paise=amount_paise or 149900,
            currency=str(payload.get("currency") or "INR"),
            payment_method=payment_method,
            payment_status=PaymentStatus.FAILED.value,
            attempt_number=1,
            failure_code="CHECKOUT_ABANDONED",
            failure_description=f"Checkout dropped at stage: {drop_stage or 'method_selection'}",
            failure_category=FailureCategory.CUSTOMER_ACTION_REQUIRED.value,
            failure_classified_at=ref_now,
            scenario="checkout_abandonment",
            source="synthetic_demo" if is_synthetic else "webhook",
            is_synthetic=is_synthetic,
            created_at=ref_now,
        )
        db.add(txn)
        db.flush()

    had_method = bool(
        db.execute(
            select(CheckoutEvent.id).where(
                CheckoutEvent.session_id == session_id,
                CheckoutEvent.event_type == "checkout.method_selected",
            )
        ).scalar_one_or_none()
    ) or bool(payload.get("payment_method"))

    score = score_checkout_abandonment(
        drop_stage=drop_stage,
        payment_method=payment_method,
        amount_paise=amount_paise or (txn.amount_paise if txn else 0),
        had_method_selected=had_method,
    )

    explicit_holdout = payload.get("holdout_group")
    is_holdout = (
        bool(explicit_holdout)
        if explicit_holdout is not None
        else _deterministic_holdout(session_id)
    )

    delay_minutes = max(
        0,
        int(
            payload.get("delay_minutes")
            if payload.get("delay_minutes") is not None
            else settings.checkout_recovery_delay_minutes
        ),
    )
    target_send_at = ref_now + timedelta(minutes=delay_minutes)

    recovery_status = "scheduled"
    block_reason: str | None = None
    message_preview: str | None = None

    if is_holdout:
        recovery_status = "holdout"
        record_audit(
            db,
            transaction_id=txn.id if txn else None,
            actor_type="system",
            event_type="checkout_holdout_assigned",
            previous_state="checkout_dropped",
            new_state="holdout",
            decision_reason="Session assigned to checkout abandonment control/holdout group; no intervention sent.",
            policy_result="holdout",
            metadata={
                "session_id": session_id,
                "order_id": order_id,
                "drop_stage": drop_stage,
                "intent_score": score.intent_score,
            },
            created_at=ref_now,
        )
    elif is_agent_paused(db):
        recovery_status = "blocked"
        block_reason = "kill_switch_active"
        record_audit(
            db,
            transaction_id=txn.id if txn else None,
            actor_type="policy_engine",
            event_type="checkout_recovery_blocked",
            previous_state="checkout_dropped",
            new_state="blocked",
            decision_reason="Global kill switch is active; checkout recovery halted.",
            policy_result=POLICY_BLOCKED,
            metadata={"session_id": session_id, "order_id": order_id, "rule": "kill_switch_active"},
            created_at=ref_now,
        )
    elif customer is not None and customer.opted_out:
        recovery_status = "blocked"
        block_reason = "customer_opted_out"
        record_audit(
            db,
            transaction_id=txn.id if txn else None,
            actor_type="policy_engine",
            event_type="checkout_recovery_blocked",
            previous_state="checkout_dropped",
            new_state="blocked",
            decision_reason="Customer has opted out / DND; no checkout recovery contact allowed.",
            policy_result=POLICY_BLOCKED,
            metadata={"session_id": session_id, "order_id": order_id, "rule": "customer_opted_out"},
            created_at=ref_now,
        )
    elif txn is not None:
        decision = evaluate_policy(
            db,
            txn,
            "checkout_abandonment_recovery",
            now=target_send_at,
            enforce_quiet_hours=False,
        )
        if decision.blocked:
            recovery_status = "blocked"
            block_reason = ",".join(decision.rule_codes)
            record_audit(
                db,
                transaction_id=txn.id,
                actor_type="policy_engine",
                event_type="checkout_recovery_blocked",
                previous_state="checkout_dropped",
                new_state="blocked",
                decision_reason="; ".join(decision.reasons),
                policy_result=POLICY_BLOCKED,
                metadata={
                    "session_id": session_id,
                    "order_id": order_id,
                    "rule_codes": decision.rule_codes,
                },
                created_at=ref_now,
            )
        else:
            if not is_within_allowed_hours_ist(target_send_at):
                target_send_at = _next_ist_window_start(target_send_at)
                recovery_status = "deferred_quiet_hours"
                block_reason = "quiet_hours_ist_deferred"

            cust_name = customer.name if customer else "Customer"
            rupees = (amount_paise or txn.amount_paise) / 100.0
            _, body = render_compliant_message(
                action_type="checkout_abandonment_recovery",
                language=language,
                customer_name=cust_name,
                order_id=order_id,
                amount_display=f"INR {rupees:,.2f}",
                payment_link=f"https://rzp.io/i/{order_id}?preferred={score.fallback_method}",
            )
            message_preview = f"[{channel.upper()} | Fallback: {score.fallback_method}] {body}"

            action_status = (
                RecoveryActionStatus.PENDING_APPROVAL.value
                if decision.requires_approval
                else RecoveryActionStatus.APPROVED.value
            )
            action = RecoveryAction(
                transaction_id=txn.id,
                action_type="checkout_abandonment_recovery",
                action_status=action_status,
                recommended_reason=(
                    f"{score.rationale} Scheduled +{delay_minutes}m via {channel} "
                    f"with fallback {score.fallback_method}."
                ),
                scheduled_at=target_send_at,
                outcome=(
                    "awaiting_approval" if decision.requires_approval else "auto_approved_by_policy"
                ),
                idempotency_key=f"checkout-{session_id}-{uuid.uuid4().hex[:12]}",
                policy_result=decision.policy_result,
                created_at=ref_now,
                updated_at=ref_now,
            )
            db.add(action)
            db.flush()

            record_audit(
                db,
                transaction_id=txn.id,
                actor_type="agent",
                event_type=(
                    "checkout_recovery_deferred"
                    if recovery_status == "deferred_quiet_hours"
                    else "checkout_recovery_scheduled"
                ),
                previous_state="checkout_dropped",
                new_state=recovery_status,
                decision_reason=(
                    f"Intent score {score.intent_score:.2f} ({score.drop_reason_category}); "
                    f"scheduled {channel} link with {score.fallback_method} fallback."
                ),
                policy_result=decision.policy_result,
                metadata={
                    "session_id": session_id,
                    "order_id": order_id,
                    "drop_stage": drop_stage,
                    "intent_score": score.intent_score,
                    "fallback_method": score.fallback_method,
                    "scheduled_send_at": target_send_at.isoformat(),
                    "recovery_action_id": action.id,
                },
                created_at=ref_now,
            )

    event_row = CheckoutEvent(
        session_id=session_id,
        order_id=order_id,
        customer_id=customer.id if customer else None,
        transaction_id=txn.id if txn else None,
        event_type=event_type,
        payment_method=payment_method,
        drop_stage=drop_stage,
        amount_paise=amount_paise or (txn.amount_paise if txn else 0),
        currency=str(payload.get("currency") or "INR"),
        intent_score=score.intent_score,
        drop_reason_category=score.drop_reason_category,
        recommended_strategy=score.recommended_strategy,
        fallback_method=score.fallback_method,
        holdout_group=is_holdout,
        recovery_status=recovery_status,
        scheduled_send_at=target_send_at if recovery_status in ("scheduled", "deferred_quiet_hours") else None,
        channel=channel,
        language=language,
        block_reason=block_reason,
        message_preview=message_preview,
        provider_event_id=provider_event_id,
        is_synthetic=is_synthetic,
        created_at=ref_now,
    )
    db.add(event_row)
    db.commit()
    db.refresh(event_row)

    return CheckoutIngestionOutcome(
        event=event_row,
        duplicate=False,
        signature_verified=sig_verified,
        recovery_status=recovery_status,
        message=f"Checkout drop-off scored ({score.intent_score:.2f}) -> {recovery_status}.",
    )


def mark_checkout_recovered_for_order(
    db: Session,
    order_id: str,
    *,
    paid_at: datetime | None = None,
    commit: bool = True,
) -> int:
    """Attribute confirmed payment success back to eligible checkout.dropped events within window.

    Only confirmed payment success inside the attribution window counts.
    Holdout sessions are never attributed to the intervention.
    """
    ref = as_utc(paid_at) or utcnow()
    window_start = ref - timedelta(days=settings.recovery_observation_window_days)
    rows = list(
        db.execute(
            select(CheckoutEvent).where(
                CheckoutEvent.order_id == order_id,
                CheckoutEvent.event_type == "checkout.dropped",
                CheckoutEvent.recovery_status.in_(("scheduled", "sent", "deferred_quiet_hours")),
            )
        ).scalars()
    )
    updated = 0
    for row in rows:
        created = as_utc(row.created_at) or ref
        if created >= window_start:
            previous = row.recovery_status
            row.recovery_status = "recovered"
            updated += 1
            record_audit(
                db,
                transaction_id=row.transaction_id,
                actor_type="system",
                event_type="checkout_recovered_attributed",
                previous_state=previous,
                new_state="recovered",
                decision_reason=(
                    f"Confirmed payment success attributed to checkout session {row.session_id} "
                    "inside the attribution window."
                ),
                policy_result="attributed",
                metadata={
                    "session_id": row.session_id,
                    "order_id": order_id,
                    "holdout_group": bool(row.holdout_group),
                    "attribution_window_days": settings.recovery_observation_window_days,
                },
                created_at=ref,
            )
    if updated and commit:
        db.commit()
    elif updated:
        db.flush()
    return updated


def ensure_synthetic_checkout_events(db: Session) -> int:
    """Seed realistic synthetic checkout abandonment sessions if none exist yet."""
    existing = db.execute(select(func.count(CheckoutEvent.id))).scalar_one()
    if existing and existing > 0:
        return 0

    customers = list(db.execute(select(Customer).order_by(Customer.id.asc()).limit(10)).scalars())
    if not customers:
        return 0

    # Fixed daytime IST timestamp (11:30 IST = 06:00 UTC) so seeded scheduled items aren't all quiet-hours blocked
    base_time = datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)
    samples = [
        ("chk_sess_001", "order_CHK_001", "card", "3ds", 249900, "whatsapp", "hinglish", False, "recovered"),
        ("chk_sess_002", "order_CHK_002", "upi", "upi_collect", 129900, "whatsapp", "en", False, "recovered"),
        ("chk_sess_003", "order_CHK_003", "card", "otp", 349900, "sms", "hinglish", False, "scheduled"),
        ("chk_sess_004", "order_CHK_004", "netbanking", "bank_redirect", 489900, "whatsapp", "hi", False, "recovered"),
        ("chk_sess_005", "order_CHK_005", "upi", "upi_collect", 89900, "whatsapp", "hinglish", True, "holdout"),
        ("chk_sess_006", "order_CHK_006", "card", "3ds", 199900, "sms", "en", False, "sent"),
    ]

    created_count = 0
    for idx, (sess, ord_id, method, stage, amt, chan, lang, holdout, target_status) in enumerate(samples):
        cust = customers[idx % len(customers)]
        t_open = base_time + timedelta(minutes=idx * 17)
        score = score_checkout_abandonment(
            drop_stage=stage,
            payment_method=method,
            amount_paise=amt,
            had_method_selected=True,
        )
        txn = Transaction(
            payment_id=f"pay_{sess}",
            order_id=ord_id,
            customer_id=cust.id,
            amount_paise=amt,
            currency="INR",
            payment_method=method,
            payment_status=(
                PaymentStatus.SUCCEEDED.value if target_status == "recovered" else PaymentStatus.FAILED.value
            ),
            attempt_number=1,
            failure_code="CHECKOUT_ABANDONED",
            failure_description=f"Synthetic checkout dropped at {stage}",
            failure_category=FailureCategory.CUSTOMER_ACTION_REQUIRED.value,
            failure_classified_at=t_open,
            scenario="checkout_abandonment",
            source="synthetic_demo",
            is_synthetic=True,
            created_at=t_open,
        )
        db.add(txn)
        db.flush()

        db.add(
            CheckoutEvent(
                session_id=sess,
                order_id=ord_id,
                customer_id=cust.id,
                transaction_id=txn.id,
                event_type="checkout.opened",
                amount_paise=amt,
                recovery_status="tracking",
                provider_event_id=f"evt_{sess}_open",
                is_synthetic=True,
                created_at=t_open,
            )
        )
        db.add(
            CheckoutEvent(
                session_id=sess,
                order_id=ord_id,
                customer_id=cust.id,
                transaction_id=txn.id,
                event_type="checkout.method_selected",
                payment_method=method,
                amount_paise=amt,
                recovery_status="tracking",
                provider_event_id=f"evt_{sess}_method",
                is_synthetic=True,
                created_at=t_open + timedelta(seconds=25),
            )
        )
        db.add(
            CheckoutEvent(
                session_id=sess,
                order_id=ord_id,
                customer_id=cust.id,
                transaction_id=txn.id,
                event_type="checkout.dropped",
                payment_method=method,
                drop_stage=stage,
                amount_paise=amt,
                intent_score=score.intent_score,
                drop_reason_category=score.drop_reason_category,
                recommended_strategy=score.recommended_strategy,
                fallback_method=score.fallback_method,
                holdout_group=holdout,
                recovery_status=target_status,
                scheduled_send_at=t_open + timedelta(minutes=15),
                channel=chan,
                language=lang,
                provider_event_id=f"evt_{sess}_drop",
                is_synthetic=True,
                created_at=t_open + timedelta(seconds=55),
            )
        )
        created_count += 1

    db.commit()
    return created_count


def get_checkout_scenario_summary(db: Session) -> dict[str, Any]:
    """Live DB summary of checkout abandonment & holdout attribution."""
    ensure_synthetic_checkout_events(db)
    drops = list(
        db.execute(
            select(CheckoutEvent)
            .where(CheckoutEvent.event_type == "checkout.dropped")
            .order_by(CheckoutEvent.created_at.desc(), CheckoutEvent.id.desc())
        ).scalars()
    )
    treated = [d for d in drops if not d.holdout_group]
    holdout = [d for d in drops if d.holdout_group]
    treated_recovered = [d for d in treated if d.recovery_status == "recovered"]
    holdout_recovered = [d for d in holdout if d.recovery_status == "recovered"]

    by_stage: dict[str, int] = {}
    for d in drops:
        key = d.drop_stage or "method_selection"
        by_stage[key] = by_stage.get(key, 0) + 1

    return {
        "total_dropped": len(drops),
        "treated_count": len(treated),
        "holdout_count": len(holdout),
        "treated_recovered_count": len(treated_recovered),
        "holdout_recovered_count": len(holdout_recovered),
        "treated_recovered_paise": sum(d.amount_paise for d in treated_recovered),
        "at_risk_paise": sum(d.amount_paise for d in drops if d.recovery_status != "recovered"),
        "treated_recovery_rate_pct": round((len(treated_recovered) / len(treated) * 100.0), 1) if treated else 0.0,
        "holdout_recovery_rate_pct": round((len(holdout_recovered) / len(holdout) * 100.0), 1) if holdout else 0.0,
        "delay_minutes": settings.checkout_recovery_delay_minutes,
        "is_simulated": any(d.is_synthetic for d in drops),
        "stages": [{"stage": k, "count": v} for k, v in sorted(by_stage.items())],
        "recent_sessions": [
            {
                "id": d.id,
                "session_id": d.session_id,
                "order_id": d.order_id,
                "transaction_id": d.transaction_id,
                "payment_method": d.payment_method,
                "drop_stage": d.drop_stage,
                "amount_paise": d.amount_paise,
                "intent_score": d.intent_score,
                "drop_reason_category": d.drop_reason_category,
                "fallback_method": d.fallback_method,
                "holdout_group": d.holdout_group,
                "recovery_status": d.recovery_status,
                "channel": d.channel,
                "language": d.language,
                "block_reason": d.block_reason,
                "is_synthetic": d.is_synthetic,
                "created_at": d.created_at.isoformat() if d.created_at else None,
            }
            for d in drops[:10]
        ],
    }
