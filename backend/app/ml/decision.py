"""Deterministic post-processing of model output.

These rules turn a recovery probability into a risk category and a suggested
strategy. They contain no AI. Phase 5 will route every action through the
deterministic policy engine before anything executes.
"""

from __future__ import annotations

from app.ml.features import RISK_CATEGORIES, RISK_THRESHOLDS

STRATEGIES = (
    "payment_reminder",
    "checkout_abandonment_recovery",
    "retry_recommendation",
    "customer_support_escalation",
    "stop_recovery",
)


def classify_risk(recovery_probability: float) -> str:
    """Map recovery probability to revenue risk.

    ``low`` risk means the payment is very likely to be recovered.
    ``high`` risk means the payment is unlikely to be recovered.
    """
    if recovery_probability >= RISK_THRESHOLDS["low"]:
        return "low"
    if recovery_probability >= RISK_THRESHOLDS["medium"]:
        return "medium"
    return "high"


def recommend_strategy(
    failure_category: str | None,
    recovery_probability: float,
    attempt_number: int = 1,
) -> str:
    """Return a deterministic strategy suggestion for a failed payment.

    This is a recommendation only. It is not executed here.
    """
    category = (failure_category or "unknown_failure").strip().lower()
    probability = float(recovery_probability)

    if category == "authentication_failure":
        return "customer_support_escalation"
    if category == "customer_action_required":
        return "payment_reminder"
    if category in {"temporary_gateway_issue", "timeout"}:
        if probability >= 0.50 and attempt_number < 3:
            return "retry_recommendation"
        return "payment_reminder"
    if category == "payment_declined":
        if probability >= RISK_THRESHOLDS["medium"]:
            return "payment_reminder"
        return "customer_support_escalation"
    return "payment_reminder"


__all__ = ["RISK_CATEGORIES", "STRATEGIES", "classify_risk", "recommend_strategy"]
