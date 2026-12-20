"""Evidence-grounded payment failure diagnosis (Phase 4).

The diagnosis service:
1. Loads the failed transaction and verifies eligibility.
2. Resolves the ML recovery probability (reusing or creating a prediction).
3. Collects observed evidence: gateway metadata, same-order attempts, customer
   history and preferences. Customer email and name are never sent to Groq.
4. Calls Groq through the centralized client with a constrained prompt.
5. Validates the structured output with Pydantic plus safety guardrails.
6. Falls back to a deterministic diagnosis when Groq is not configured,
   unavailable or returns invalid output. The fallback is always clearly
   labelled and never claims Groq generated it.
7. Persists the diagnosis with an input snapshot.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.ai import groq_client as groq_module
from app.ai.groq_client import GroqClientError
from app.ai.prompt_templates import build_diagnosis_prompts
from app.ai.recovery_reasoner import (
    deterministic_recommended_action,
    validate_diagnosis_guardrails,
)
from app.ai.schemas import GroqDiagnosisOutput
from app.ml.predictor import ModelPredictionError, ModelUnavailableError
from app.models.base import as_utc, utcnow
from app.models.diagnosis import Diagnosis
from app.models.prediction import Prediction
from app.models.transaction import PaymentStatus, Transaction
from app.services.failure import classify_failure
from app.services.prediction_service import build_features_for_transaction, predict_for_transaction
from app.services.redaction import sanitize_untrusted_text

logger = logging.getLogger("recoverai.ai")

PROVIDER_GROQ = "groq"
PROVIDER_FALLBACK = "deterministic_fallback"
PROMPT_VERSION = "diagnosis_v1"
MAX_PROMPT_PREVIOUS_ATTEMPTS = 10

_CATEGORY_DIAGNOSIS = {
    "temporary_gateway_issue": "Possible temporary gateway or processor issue",
    "timeout": "Payment attempt likely timed out before completion",
    "payment_declined": "Payment was declined by the bank or payment instrument",
    "customer_action_required": "Customer action was required to complete the payment",
    "authentication_failure": "Customer authentication did not complete",
    "unknown_failure": "Payment failure cause is not clear from the available gateway metadata",
}

_CATEGORY_REASONING = {
    "temporary_gateway_issue": (
        "The deterministic failure classification is temporary_gateway_issue. "
        "Retrying or sending a reminder may help, but execution is controlled by "
        "the deterministic policy engine."
    ),
    "timeout": (
        "The deterministic failure classification is timeout. The payment attempt "
        "may not have reached a final result. Execution of any follow-up is "
        "controlled by the deterministic policy engine."
    ),
    "payment_declined": (
        "The deterministic failure classification is payment_declined. A customer "
        "reminder or support follow-up may help; the policy engine decides what "
        "may run."
    ),
    "customer_action_required": (
        "The deterministic failure classification is customer_action_required. "
        "The customer may need to complete an action; the policy engine decides "
        "what may run."
    ),
    "authentication_failure": (
        "The deterministic failure classification is authentication_failure. "
        "Customer authentication did not complete; the policy engine decides what "
        "may run."
    ),
    "unknown_failure": (
        "The failure code alone does not confirm the cause. Missing gateway "
        "evidence is recorded and the policy engine decides what may run."
    ),
}


class DiagnosisNotFoundError(LookupError):
    """The transaction does not exist."""


class DiagnosisNotEligibleError(ValueError):
    """The transaction is not an eligible failed payment."""


@dataclass
class DiagnosisResult:
    diagnosis: Diagnosis
    observed: dict[str, Any]
    ml_context: dict[str, Any]


def _resolve_ml_context(db: Session, txn: Transaction) -> dict[str, Any]:
    """Use the latest stored prediction, or create one from the real model."""
    latest = (
        db.execute(
            select(Prediction)
            .where(Prediction.transaction_id == txn.id)
            .order_by(Prediction.created_at.desc(), Prediction.id.desc())
        )
        .scalars()
        .first()
    )
    if latest is None:
        try:
            latest = predict_for_transaction(db, txn.id)
        except ModelUnavailableError:
            return {
                "available": False,
                "recovery_probability": None,
                "risk_category": None,
                "model_version": None,
                "prediction_id": None,
                "note": "ML model is unavailable; no recovery probability was used.",
            }
        except ModelPredictionError:
            return {
                "available": False,
                "recovery_probability": None,
                "risk_category": None,
                "model_version": None,
                "prediction_id": None,
                "note": "ML prediction failed; no recovery probability was used.",
            }
    return {
        "available": True,
        "recovery_probability": latest.recovery_probability,
        "risk_category": latest.risk_category,
        "model_version": latest.model_version,
        "prediction_id": latest.id,
        "note": None,
    }


def collect_observed_evidence(db: Session, txn: Transaction) -> dict[str, Any]:
    """Collect gateway-observed facts and history for a failed transaction."""
    failed_at = as_utc(txn.created_at) or utcnow()
    built = build_features_for_transaction(db, txn)
    customer = txn.customer

    previous_attempts = list(
        db.execute(
            select(Transaction)
            .where(
                Transaction.order_id == txn.order_id,
                or_(
                    Transaction.created_at < txn.created_at,
                    and_(
                        Transaction.created_at == txn.created_at,
                        Transaction.id < txn.id,
                    ),
                ),
            )
            .order_by(Transaction.created_at.asc(), Transaction.id.asc())
        ).scalars()
    )

    deterministic_category = txn.failure_category
    if not deterministic_category:
        deterministic_category = classify_failure(txn.failure_code).value

    gateway_reason_present = bool(txn.failure_code or txn.failure_description)
    classified_at = as_utc(txn.failure_classified_at)

    observed = {
        "transaction": {
            "payment_id": txn.payment_id,
            "order_id": txn.order_id,
            "amount_paise": int(txn.amount_paise),
            "currency": txn.currency,
            "payment_method": txn.payment_method,
            "payment_status": txn.payment_status,
            "attempt_number": int(txn.attempt_number),
            "failure_code": txn.failure_code,
            "failure_description": sanitize_untrusted_text(txn.failure_description) if txn.failure_description else None,
            "failure_category": deterministic_category,
            "failure_classified_at": classified_at.isoformat() if classified_at else None,
            "failed_at": failed_at.isoformat(),
            "source": txn.source,
            "is_synthetic": bool(txn.is_synthetic),
            "gateway_failure_reason_present": gateway_reason_present,
        },
        "previous_attempts": [
            {
                "payment_id": attempt.payment_id,
                "attempt_number": int(attempt.attempt_number),
                "payment_status": attempt.payment_status,
                "payment_method": attempt.payment_method,
                "failure_code": attempt.failure_code,
                "failure_category": attempt.failure_category,
                "created_at": (
                    as_utc(attempt.created_at).isoformat()
                    if as_utc(attempt.created_at)
                    else None
                ),
            }
            for attempt in previous_attempts
        ],
        "customer_history": {
            "notification_consent": bool(customer.notification_consent),
            "opted_out": bool(customer.opted_out),
            "earlier_attempts": int(built["context"]["earlier_attempts_counted"]),
            "earlier_successes": int(built["context"]["earlier_successes"]),
            "earlier_failures": int(built["context"]["earlier_failures"]),
            "previous_success_rate": float(
                built["features"]["customer_previous_success_rate"]
            ),
        },
    }
    return observed


def _build_prompt_payload(
    observed: dict[str, Any],
    ml_context: dict[str, Any],
) -> dict[str, Any]:
    txn = observed["transaction"]
    attempts = observed["previous_attempts"]
    return {
        "subject": {
            "payment_id": txn["payment_id"],
            "order_id": txn["order_id"],
            "amount_paise": txn["amount_paise"],
            "currency": txn["currency"],
            "payment_method": txn["payment_method"],
            "payment_status": txn["payment_status"],
            "attempt_number": txn["attempt_number"],
            "gateway_failure_code": txn["failure_code"],
            "gateway_failure_description": txn["failure_description"],
            "failure_category_deterministic": txn["failure_category"],
            "failed_at": txn["failed_at"],
            "source": txn["source"],
            "is_synthetic": txn["is_synthetic"],
        },
        "previous_attempts_same_order": attempts[-MAX_PROMPT_PREVIOUS_ATTEMPTS:],
        "previous_attempts_total": len(attempts),
        "customer_history": observed["customer_history"],
        "ml_context": ml_context,
        "gateway_evidence_missing": not txn["gateway_failure_reason_present"],
    }


def _deterministic_diagnosis(
    observed: dict[str, Any],
    ml_context: dict[str, Any],
    fallback_reason: str,
) -> dict[str, Any]:
    """Build a deterministic, clearly labelled fallback diagnosis."""
    txn = observed["transaction"]
    category = txn["failure_category"] or "unknown_failure"
    gateway_missing = not txn["gateway_failure_reason_present"]

    evidence: list[str] = []
    if gateway_missing:
        evidence.append("No gateway failure code or description was provided.")
    else:
        if txn["failure_code"]:
            evidence.append(f"Gateway failure code observed: {txn['failure_code']}")
        if txn["failure_description"]:
            evidence.append(
                f"Gateway failure description observed: {txn['failure_description']}"
            )
        if txn["failure_code"] and not txn["failure_description"]:
            evidence.append("No gateway failure description was provided.")
    evidence.append(f"Deterministic failure classification: {category}")
    evidence.append(
        f"Payment method: {txn['payment_method'] or 'unknown'}; attempt number: {txn['attempt_number']}"
    )
    if ml_context["available"] and ml_context["recovery_probability"] is not None:
        evidence.append(
            "ML recovery probability: "
            f"{ml_context['recovery_probability']:.4f} "
            f"({ml_context['model_version']})"
        )
    else:
        evidence.append("ML recovery probability unavailable.")

    if gateway_missing or category == "unknown_failure":
        confidence = "low"
    else:
        confidence = "medium"

    recommended_action = deterministic_recommended_action(
        category,
        ml_context["recovery_probability"],
        txn["attempt_number"],
    )
    reasoning = (
        f"{_CATEGORY_REASONING.get(category, _CATEGORY_REASONING['unknown_failure'])} "
        f"This diagnosis was generated by deterministic rules because the AI provider "
        f"was not used (reason: {fallback_reason})."
    )
    return {
        "diagnosis": _CATEGORY_DIAGNOSIS.get(category, _CATEGORY_DIAGNOSIS["unknown_failure"]),
        "evidence": evidence,
        "confidence": confidence,
        "recommended_action": recommended_action,
        "reasoning": reasoning,
        "requires_human_approval": True,
        "provider": PROVIDER_FALLBACK,
        "model_name": None,
        "fallback_used": True,
        "fallback_reason": fallback_reason,
    }


def run_diagnosis(
    db: Session,
    transaction_id: int,
    now: datetime | None = None,
) -> DiagnosisResult:
    """Produce and store a diagnosis for one failed payment attempt."""
    txn = db.get(Transaction, transaction_id)
    if txn is None:
        raise DiagnosisNotFoundError(f"Transaction {transaction_id} not found")
    if txn.payment_status != PaymentStatus.FAILED.value:
        raise DiagnosisNotEligibleError(
            "Diagnosis is only available for failed payment attempts. "
            f"Transaction {transaction_id} has status '{txn.payment_status}'."
        )

    ml_context = _resolve_ml_context(db, txn)
    observed = collect_observed_evidence(db, txn)
    prompt_payload = _build_prompt_payload(observed, ml_context)
    gateway_missing = not observed["transaction"]["gateway_failure_reason_present"]

    client = groq_module.get_groq_client()
    ai_output: GroqDiagnosisOutput | None = None
    provider = PROVIDER_FALLBACK
    model_name: str | None = None
    fallback_reason: str | None = None

    if not client.is_configured():
        fallback_reason = "not_configured"
    else:
        system_prompt, user_prompt = build_diagnosis_prompts(prompt_payload)
        try:
            result = client.generate_structured(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                schema=GroqDiagnosisOutput,
            )
            validate_diagnosis_guardrails(
                result.output, gateway_evidence_missing=gateway_missing
            )
            ai_output = result.output
            provider = result.provider
            model_name = result.model_name
            fallback_reason = None
        except GroqClientError as exc:
            fallback_reason = exc.code
            logger.warning(
                "Diagnosis fallback used transaction_id=%s reason=%s",
                txn.id,
                fallback_reason,
            )
        except Exception:
            fallback_reason = "provider_error"
            logger.exception(
                "Unexpected error during Groq diagnosis; using deterministic fallback transaction_id=%s",
                txn.id,
            )

    if ai_output is not None:
        diagnosis_text = ai_output.diagnosis
        evidence = list(ai_output.evidence)
        confidence = ai_output.confidence
        recommended_action = ai_output.recommended_action
        reasoning = ai_output.reasoning
        requires_human_approval = bool(ai_output.requires_human_approval)
        fallback_used = False
    else:
        fallback = _deterministic_diagnosis(
            observed, ml_context, fallback_reason or "provider_unreachable"
        )
        diagnosis_text = fallback["diagnosis"]
        evidence = fallback["evidence"]
        confidence = fallback["confidence"]
        recommended_action = fallback["recommended_action"]
        reasoning = fallback["reasoning"]
        requires_human_approval = fallback["requires_human_approval"]
        fallback_used = True
        provider = fallback["provider"]
        model_name = fallback["model_name"]
        fallback_reason = fallback["fallback_reason"]

    timestamp = as_utc(now) or utcnow()
    row = Diagnosis(
        transaction_id=txn.id,
        provider=provider,
        model_name=model_name,
        diagnosis=diagnosis_text,
        evidence=evidence,
        confidence=confidence,
        recommended_action=recommended_action,
        reasoning=reasoning,
        requires_human_approval=requires_human_approval,
        fallback_used=fallback_used,
        fallback_reason=fallback_reason,
        ml_recovery_probability=ml_context["recovery_probability"],
        ml_model_version=ml_context["model_version"],
        input_snapshot={
            "observed": observed,
            "ml_context": ml_context,
            "prompt_version": PROMPT_VERSION,
            "fallback_reason": fallback_reason,
        },
        created_at=timestamp,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    logger.info(
        "Diagnosis stored diagnosis_id=%s transaction_id=%s provider=%s fallback=%s",
        row.id,
        row.transaction_id,
        row.provider,
        row.fallback_used,
    )
    return DiagnosisResult(diagnosis=row, observed=observed, ml_context=ml_context)


__all__ = [
    "DiagnosisNotFoundError",
    "DiagnosisNotEligibleError",
    "DiagnosisResult",
    "PROVIDER_FALLBACK",
    "PROVIDER_GROQ",
    "collect_observed_evidence",
    "run_diagnosis",
]
