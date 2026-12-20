"""Recovery recommendation guardrails and deterministic fallback selection.

The Groq model may recommend a strategy, but only the allowed recovery actions
are accepted. A separate deterministic policy engine (Phase 5) decides whether
any recommended action may execute. Nothing in this module executes actions or
changes payment status.
"""

from __future__ import annotations

from app.ai.groq_client import GroqGuardrailError
from app.ai.schemas import GroqDiagnosisOutput
from app.ml.decision import STRATEGIES, recommend_strategy

ALLOWED_RECOVERY_ACTIONS: tuple[str, ...] = STRATEGIES

# Phrases that show the model acknowledged missing gateway evidence.
MISSING_EVIDENCE_PHRASES: tuple[str, ...] = (
    "no gateway",
    "no failure",
    "not provided",
    "missing",
    "unavailable",
    "no error code",
    "no error description",
    "not supplied",
    "absent",
)

# Claims the model must never make without verified payment data.
UNVERIFIED_SUCCESS_CLAIMS: tuple[str, ...] = (
    "payment succeeded",
    "payment has succeeded",
    "payment was successful",
    "payment was captured",
    "payment is captured",
    "payment was recovered",
    "payment is recovered",
    "payment recovered successfully",
)


def deterministic_recommended_action(
    failure_category: str | None,
    recovery_probability: float | None,
    attempt_number: int = 1,
) -> str:
    """Deterministic strategy suggestion used by the fallback diagnosis.

    If the ML probability is unavailable, a neutral 0.50 is used so the
    deterministic category and attempt rules still apply.
    """
    probability = 0.5 if recovery_probability is None else float(recovery_probability)
    action = recommend_strategy(failure_category, probability, attempt_number)
    return action if action in ALLOWED_RECOVERY_ACTIONS else "payment_reminder"


def validate_diagnosis_guardrails(
    output: GroqDiagnosisOutput,
    *,
    gateway_evidence_missing: bool,
) -> None:
    """Reject AI output that breaks safety or evidence rules.

    Raises ``GroqGuardrailError`` so the caller can use the labelled
    deterministic fallback instead.
    """
    if output.recommended_action not in ALLOWED_RECOVERY_ACTIONS:
        raise GroqGuardrailError("Recommended action is not in the allowed strategy list.")

    combined = " ".join([output.diagnosis, output.reasoning, *output.evidence]).lower()
    for claim in UNVERIFIED_SUCCESS_CLAIMS:
        if claim in combined:
            raise GroqGuardrailError(
                "AI output claimed an unverified payment success."
            )

    if gateway_evidence_missing:
        if output.confidence != "low":
            raise GroqGuardrailError(
                "Missing gateway evidence requires low confidence."
            )
        if not any(phrase in combined for phrase in MISSING_EVIDENCE_PHRASES):
            raise GroqGuardrailError(
                "AI output did not acknowledge missing gateway evidence."
            )


__all__ = [
    "ALLOWED_RECOVERY_ACTIONS",
    "MISSING_EVIDENCE_PHRASES",
    "UNVERIFIED_SUCCESS_CLAIMS",
    "deterministic_recommended_action",
    "validate_diagnosis_guardrails",
]
