"""Simulated voice recovery (Phase 3).

Every call is simulated. Scripts are generated from pre-approved templates in
English, Hindi and Hinglish with strict compliance guardrails:
- mandatory identity/purpose disclosure,
- explicit opt-out instruction,
- no threats, pressure or legal-action language,
- call-window enforcement (08:00-19:00 IST),
- maximum call attempts per order,
- all stopping rules from the deterministic policy engine.

Outcomes feed existing systems: promise_captured creates a Promise-to-Pay
record, opted_out sets the customer opt-out flag and stops open workflows.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.base import as_utc, utcnow
from app.models.batch_run import PromiseToPay
from app.models.customer import Customer
from app.models.phase_features import VoiceCall
from app.models.transaction import PaymentStatus, Transaction
from app.services.agent_state_service import is_agent_paused
from app.services.audit_service import record_audit
from app.services.compliance import SUPPORTED_LANGUAGES, is_within_allowed_hours_ist
from app.services.recovery_policy import evaluate_policy
from app.services.recovery_service import stop_open_actions_for_order

MERCHANT = "RecoverAI Merchant"
SUPPORT_LINE = "support@recoverai.example"

VALID_OUTCOMES = ("answered", "promise_captured", "opted_out", "voicemail", "no_answer")
_CALL_DURATIONS = {
    "answered": 95,
    "promise_captured": 140,
    "opted_out": 60,
    "voicemail": 25,
    "no_answer": 0,
}

PROHIBITED_TERMS = (
    "threat",
    "legal action",
    "police",
    "arrest",
    "warrant",
    "court case",
    "seize",
    "penalty",
    "shame",
    "embarrass",
    "harass",
    "last chance",
    "consequences",
    "you must pay",
    "otherwise we",
)

# Pre-approved, non-coercive templates. Each includes identity/purpose
# disclosure and an explicit opt-out instruction.
VOICE_TEMPLATES: dict[str, str] = {
    "en": (
        "Hello {customer_name}, this is an automated payment reminder from {merchant}. "
        "I am calling about order {order_id} for {amount}, which is still unpaid. "
        "You can complete the payment safely using the payment link sent to you. "
        "To stop all calls, press 9 or say STOP at any time. "
        "For help, contact {support}. "
        "This call is a simulated demo call for RecoverAI."
    ),
    "hi": (
        "नमस्ते {customer_name}, यह {merchant} की ओर से एक स्वचालित भुगतान अनुस्मारक कॉल है। "
        "मैं आपके ऑर्डर {order_id} ({amount}) के बारे में कॉल कर रहा हूँ, जिसका भुगतान अभी बाकी है। "
        "कृपया भेजे गए सुरक्षित पेमेंट लिंक से भुगतान पूरा करें। "
        "सभी कॉल बंद करने के लिए 9 दबाएँ या STOP कहें। "
        "सहायता के लिए {support} पर संपर्क करें। "
        "यह कॉल RecoverAI डेमो के लिए सिम्युलेटेड है।"
    ),
    "hinglish": (
        "Namaste {customer_name}, yeh {merchant} se ek automated payment reminder call hai. "
        "Main aapke order {order_id} ({amount}) ke baare mein call kar raha hoon, "
        "jiska payment abhi pending hai. Aap bheje gaye payment link se safely payment "
        "complete kar sakte hain. Sabhi calls band karne ke liye 9 dabayein ya STOP bolein. "
        "Help ke liye {support} par contact karein. "
        "Yeh call RecoverAI demo ke liye simulated hai."
    ),
}

_DISCLOSURE_BY_LANG = {
    "en": "automated payment reminder",
    "hi": "स्वचालित भुगतान अनुस्मारक",
    "hinglish": "automated payment reminder",
}
_PURPOSE_BY_LANG = {
    "en": "order",
    "hi": "ऑर्डर",
    "hinglish": "order",
}


class VoiceValidationError(ValueError):
    """Invalid voice call request."""


class VoiceNotFoundError(LookupError):
    """Transaction not found."""


def validate_voice_script(
    script: str,
    *,
    language: str = "en",
    merchant: str = MERCHANT,
    order_id: str | None = None,
) -> dict[str, Any]:
    """Check a voice script against the compliance guardrails."""
    text = script or ""
    lower = text.lower()
    issues: list[str] = []

    disclosure_token = _DISCLOSURE_BY_LANG.get(language, "automated payment reminder")
    disclosure_present = disclosure_token.lower() in lower and merchant.lower() in lower
    if not disclosure_present:
        issues.append("missing_identity_or_purpose_disclosure")

    opt_out_present = "stop" in lower and ("9" in text or "opt out" in lower or "band" in lower or "बंद" in text)
    if not opt_out_present:
        issues.append("missing_opt_out_instruction")

    if "payment" not in lower and "भुगतान" not in text:
        issues.append("missing_payment_purpose")
    if order_id and order_id.lower() not in lower:
        issues.append("missing_order_reference")

    prohibited_found = [term for term in PROHIBITED_TERMS if term in lower]
    if prohibited_found:
        issues.append("prohibited_pressure_language")
    if re.search(r"\b(pay now or|or else)\b", lower):
        prohibited_found.append("or else")
        issues.append("prohibited_pressure_language")

    if len(text) > settings.voice_max_script_chars:
        issues.append("script_too_long")

    return {
        "compliant": len(issues) == 0,
        "required_disclosure_present": disclosure_present,
        "opt_out_present": opt_out_present,
        "prohibited_terms_found": prohibited_found,
        "issues": issues,
        "language": language,
    }


def generate_voice_script(txn: Transaction, language: str = "hinglish") -> dict[str, Any]:
    """Generate a compliant voice script for a failed transaction."""
    lang = language if language in SUPPORTED_LANGUAGES else "hinglish"
    customer_name = (txn.customer.name if txn.customer else "Customer").split("@")[0][:40]
    amount_display = f"INR {txn.amount_paise / 100:,.2f}"
    script = VOICE_TEMPLATES[lang].format(
        customer_name=customer_name,
        merchant=MERCHANT,
        order_id=txn.order_id,
        amount=amount_display,
        support=SUPPORT_LINE,
    )
    check = validate_voice_script(
        script, language=lang, merchant=MERCHANT, order_id=txn.order_id
    )
    return {
        "transaction_id": txn.id,
        "order_id": txn.order_id,
        "language": lang,
        "script": script,
        "guardrails": check,
        "is_simulated": True,
        "label": "SIMULATED_VOICE_SCRIPT",
    }


def _voice_calls_for_customer_since(db: Session, customer_id: int, since: datetime) -> int:
    return int(
        db.execute(
            select(func.count(VoiceCall.id)).where(
                VoiceCall.customer_id == customer_id,
                VoiceCall.created_at >= since,
            )
        ).scalar_one()
    )


def _call_dict(call: VoiceCall) -> dict[str, Any]:
    return {
        "id": call.id,
        "transaction_id": call.transaction_id,
        "order_id": call.order_id,
        "customer_id": call.customer_id,
        "language": call.language,
        "script_text": call.script_text,
        "outcome": call.outcome,
        "attempt_number": call.attempt_number,
        "duration_seconds": call.duration_seconds,
        "provider": call.provider,
        "is_synthetic": bool(call.is_synthetic),
        "promise_id": call.promise_id,
        "detail": call.detail,
        "created_at": as_utc(call.created_at).isoformat() if call.created_at else None,
    }


def simulate_voice_call(
    db: Session,
    transaction_id: int,
    *,
    outcome: str = "answered",
    language: str = "hinglish",
    confirm_high_value: bool = False,
    actor_id: str = "human_operator",
    actor_role: str = "operator",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run one simulated voice call through policy, compliance and call guards."""
    if outcome not in VALID_OUTCOMES:
        raise VoiceValidationError(
            f"outcome must be one of: {', '.join(VALID_OUTCOMES)}"
        )
    txn = db.get(Transaction, transaction_id)
    if txn is None:
        raise VoiceNotFoundError(f"Transaction {transaction_id} not found")
    if txn.payment_status != PaymentStatus.FAILED.value:
        raise VoiceValidationError(
            "Voice recovery is only available for failed payment attempts. "
            f"Transaction {transaction_id} has status '{txn.payment_status}'."
        )

    ref_now = as_utc(now) or utcnow()
    lang = language if language in SUPPORTED_LANGUAGES else "hinglish"

    rule_codes: list[str] = []
    reasons: list[str] = []

    def block(code: str, reason: str) -> None:
        if code not in rule_codes:
            rule_codes.append(code)
            reasons.append(reason)

    if is_agent_paused(db):
        block("kill_switch_active", "Global kill switch is active; voice calls are halted.")

    # Deterministic policy gate (retry caps, opt-out/consent, frequency caps,
    # quiet hours, hard declines, duplicates, budget caps).
    decision = evaluate_policy(
        db, txn, "payment_reminder", now=ref_now, enforce_quiet_hours=True
    )
    if decision.blocked:
        for code, reason in zip(decision.rule_codes, decision.reasons):
            block(code, reason)

    if not is_within_allowed_hours_ist(ref_now):
        block(
            "outside_allowed_hours_ist",
            "Calls are allowed only between 08:00 and 19:00 IST.",
        )

    prior_calls = int(
        db.execute(
            select(func.count(VoiceCall.id)).where(VoiceCall.order_id == txn.order_id)
        ).scalar_one()
    )
    if prior_calls >= settings.voice_max_attempts_per_order:
        block(
            "voice_max_attempts_exceeded",
            f"Maximum {settings.voice_max_attempts_per_order} call attempts per order reached.",
        )

    # Voice calls also count toward customer frequency caps.
    customer = txn.customer
    if customer is not None:
        calls_24h = _voice_calls_for_customer_since(
            db, customer.id, ref_now - timedelta(hours=24)
        )
        if calls_24h >= settings.recovery_max_contacts_per_customer_24h:
            block(
                "customer_24h_contact_cap_exceeded",
                "Customer 24-hour outbound contact limit reached.",
            )
        calls_30d = _voice_calls_for_customer_since(
            db, customer.id, ref_now - timedelta(days=30)
        )
        if calls_30d >= settings.recovery_max_contacts_per_customer_30d:
            block(
                "customer_30d_contact_cap_exceeded",
                "Customer 30-day outbound contact limit reached.",
            )

    high_value = txn.amount_paise > settings.recovery_auto_action_amount_limit_paise
    if high_value and not confirm_high_value:
        block(
            "human_approval_required",
            "High-value transaction requires explicit operator approval for a voice call.",
        )

    script = generate_voice_script(txn, lang)
    if not script["guardrails"]["compliant"]:
        block(
            "voice_script_non_compliant",
            "Voice script failed compliance guardrails: "
            + ", ".join(script["guardrails"]["issues"]),
        )

    if rule_codes:
        record_audit(
            db,
            transaction_id=txn.id,
            actor_type="policy_engine",
            event_type="voice_call_blocked",
            previous_state="voice_requested",
            new_state="blocked",
            decision_reason="; ".join(reasons),
            policy_result="blocked",
            metadata={
                "rule_codes": rule_codes,
                "outcome": outcome,
                "language": lang,
                "simulated": True,
                "actor_id": actor_id,
                "actor_role": actor_role,
            },
            created_at=ref_now,
        )
        db.commit()
        return {
            "status": "blocked",
            "block_reason": ",".join(rule_codes),
            "rule_codes": rule_codes,
            "reasons": reasons,
            "attempted_outcome": outcome,
            "language": lang,
            "script": script["script"],
            "guardrails": script["guardrails"],
            "is_simulated": True,
            "promise": None,
            "call": None,
        }

    call = VoiceCall(
        transaction_id=txn.id,
        order_id=txn.order_id,
        customer_id=customer.id if customer else None,
        language=lang,
        script_text=script["script"],
        outcome=outcome,
        attempt_number=prior_calls + 1,
        duration_seconds=_CALL_DURATIONS.get(outcome, 0),
        provider="simulated_voice",
        is_synthetic=True,
        detail=f"Simulated call outcome: {outcome}",
        created_at=ref_now,
    )
    db.add(call)
    db.flush()

    promise_out: dict[str, Any] | None = None
    if outcome == "promise_captured":
        promise = PromiseToPay(
            order_id=txn.order_id,
            transaction_id=txn.id,
            customer_name=customer.name if customer else "Customer",
            amount_paise=txn.amount_paise,
            due_date=ref_now + timedelta(days=3),
            status="pending",
            next_follow_up_at=ref_now + timedelta(days=1),
            note=(
                f"Promise captured via SIMULATED voice call (call #{call.id}, "
                f"language {lang})."
            ),
            created_at=ref_now,
        )
        db.add(promise)
        db.flush()
        call.promise_id = promise.id
        promise_out = {
            "id": promise.id,
            "order_id": promise.order_id,
            "status": promise.status,
            "due_date": promise.due_date.isoformat(),
            "amount_paise": promise.amount_paise,
        }

    stopped_ids: list[int] = []
    if outcome == "opted_out" and customer is not None:
        customer.opted_out = True
        customer.notification_consent = False
        stopped_ids = stop_open_actions_for_order(
            db, txn.order_id, "customer_opted_out_voice", now=ref_now
        )

    record_audit(
        db,
        transaction_id=txn.id,
        actor_type="human_operator",
        event_type="voice_call_simulated",
        previous_state="voice_requested",
        new_state=outcome,
        decision_reason=(
            f"SIMULATED voice call ({lang}) outcome '{outcome}'. "
            "No real call was placed. Simulated outcome is labelled."
        ),
        policy_result=decision.policy_result,
        metadata={
            "voice_call_id": call.id,
            "outcome": outcome,
            "language": lang,
            "attempt_number": call.attempt_number,
            "simulated": True,
            "provider": "simulated_voice",
            "promise_id": call.promise_id,
            "opted_out": outcome == "opted_out",
            "stopped_action_ids": stopped_ids,
            "actor_id": actor_id,
            "actor_role": actor_role,
            "high_value_confirmed": bool(high_value and confirm_high_value),
        },
        created_at=ref_now,
    )
    db.commit()
    db.refresh(call)

    return {
        "status": "simulated",
        "block_reason": None,
        "rule_codes": [],
        "reasons": [],
        "attempted_outcome": outcome,
        "language": lang,
        "script": script["script"],
        "guardrails": script["guardrails"],
        "is_simulated": True,
        "promise": promise_out,
        "call": _call_dict(call),
    }


def get_voice_summary(db: Session) -> dict[str, Any]:
    """Voice scenario summary: counts, recent simulated calls, sample targets."""
    outcome_rows = db.execute(
        select(VoiceCall.outcome, func.count(VoiceCall.id)).group_by(VoiceCall.outcome)
    ).all()
    outcome_counts = {outcome: 0 for outcome in VALID_OUTCOMES}
    for outcome, count in outcome_rows:
        outcome_counts[outcome] = int(count)

    calls = list(
        db.execute(
            select(VoiceCall)
            .order_by(VoiceCall.created_at.desc(), VoiceCall.id.desc())
            .limit(15)
        ).scalars()
    )

    failed_txns = list(
        db.execute(
            select(Transaction)
            .where(Transaction.payment_status == PaymentStatus.FAILED.value)
            .order_by(Transaction.id.desc())
            .limit(8)
        ).scalars()
    )

    return {
        "is_simulated": True,
        "provider": "simulated_voice",
        "disclaimer": (
            "All voice calls and outcomes on this page are SIMULATED. No real call, "
            "voice provider or customer contact is used."
        ),
        "languages": list(SUPPORTED_LANGUAGES),
        "outcomes": list(VALID_OUTCOMES),
        "max_attempts_per_order": settings.voice_max_attempts_per_order,
        "call_window_ist": (
            f"{settings.recovery_quiet_hours_start_ist:02d}:00-"
            f"{settings.recovery_quiet_hours_end_ist:02d}:00 IST"
        ),
        "outcome_counts": outcome_counts,
        "total_calls": sum(outcome_counts.values()),
        "promises_captured": outcome_counts.get("promise_captured", 0),
        "opted_out_count": outcome_counts.get("opted_out", 0),
        "recent_calls": [_call_dict(c) for c in calls],
        "sample_targets": [
            {
                "transaction_id": t.id,
                "order_id": t.order_id,
                "amount_paise": t.amount_paise,
                "payment_method": t.payment_method,
                "customer_name": t.customer.name if t.customer else "Customer",
                "failure_category": t.failure_category,
            }
            for t in failed_txns
        ],
    }


__all__ = [
    "PROHIBITED_TERMS",
    "VALID_OUTCOMES",
    "VOICE_TEMPLATES",
    "VoiceNotFoundError",
    "VoiceValidationError",
    "generate_voice_script",
    "get_voice_summary",
    "simulate_voice_call",
    "validate_voice_script",
]
