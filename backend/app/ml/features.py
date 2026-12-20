"""Feature definitions shared by dataset generation, training and serving.

Only information available at the moment of a failed payment is a model
feature. Post-outcome columns (``recovered_within_window``,
``days_to_recovery``) are never model inputs.
"""

from __future__ import annotations

from app.models.transaction import FailureCategory

NUMERIC_FEATURES = [
    "amount_paise",
    "attempt_number",
    "hour_of_day",
    "day_of_week",
    "previous_failure_count",
    "customer_previous_success_rate",
    "customer_transaction_history",
]
CATEGORICAL_FEATURES = ["payment_method", "failure_category"]
MODEL_FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES

TARGET_COLUMN = "recovered_within_window"
OBSERVATION_WINDOW_DAYS = 7

# Columns stored in the dataset for identifiers, context or outcome tracking.
# They must never be fed to the model.
IDENTIFIER_COLUMNS = [
    "observation_id",
    "synthetic_payment_id",
    "customer_id",
    "failed_at",
    "source",
    "is_synthetic",
]
POST_OUTCOME_COLUMNS = ["days_to_recovery", TARGET_COLUMN]

# Deterministic post-processing of model probabilities (not AI).
# risk_category describes the risk that the failed payment will NOT be
# recovered: high probability -> low risk.
RISK_THRESHOLDS = {"low": 0.70, "medium": 0.40}
RISK_CATEGORIES = ("low", "medium", "high")

KNOWN_METHODS = ("upi", "card", "netbanking", "wallet", "emi", "paylater")
KNOWN_FAILURE_CATEGORIES = tuple(category.value for category in FailureCategory)

# Neutral prior for customers with no earlier attempts (Laplace smoothing).
SUCCESS_RATE_PRIOR = 0.5


def smoothed_success_rate(successes: int, attempts: int) -> float:
    """Laplace-smoothed previous success rate: (successes + 1) / (attempts + 2)."""
    return round((successes + 1.0) / (attempts + 2.0), 6)
