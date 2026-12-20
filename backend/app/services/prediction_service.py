"""Prediction orchestration: leakage-safe features, inference and persistence."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.ml import predictor as predictor_module
from app.ml.decision import classify_risk, recommend_strategy
from app.ml.features import (
    KNOWN_FAILURE_CATEGORIES,
    KNOWN_METHODS,
    OBSERVATION_WINDOW_DAYS,
    smoothed_success_rate,
)
from app.models.base import as_utc, utcnow
from app.models.prediction import Prediction
from app.models.transaction import PaymentStatus, Transaction


class PredictionNotFoundError(LookupError):
    """The transaction does not exist."""


class PredictionNotEligibleError(ValueError):
    """The transaction is not an eligible failed payment."""


def build_features_for_transaction(db: Session, txn: Transaction) -> dict[str, Any]:
    """Build model features using only data available up to the failure time.

    Customer history counts only attempts strictly earlier than this
    transaction (ordered by ``created_at``, then ``id``). Later attempts and
    the outcome of this failure are never used.
    """
    failed_at = as_utc(txn.created_at) or utcnow()

    earlier_attempts = list(
        db.execute(
            select(Transaction).where(
                Transaction.customer_id == txn.customer_id,
                or_(
                    Transaction.created_at < txn.created_at,
                    and_(
                        Transaction.created_at == txn.created_at,
                        Transaction.id < txn.id,
                    ),
                ),
            )
        ).scalars()
    )
    history = len(earlier_attempts)
    successes = sum(
        1 for attempt in earlier_attempts if attempt.payment_status == PaymentStatus.SUCCEEDED.value
    )
    previous_failures = sum(
        1 for attempt in earlier_attempts if attempt.payment_status == PaymentStatus.FAILED.value
    )

    method = txn.payment_method if txn.payment_method in KNOWN_METHODS else "unknown"
    category = (
        txn.failure_category
        if txn.failure_category in KNOWN_FAILURE_CATEGORIES
        else "unknown_failure"
    )

    features = {
        "amount_paise": int(txn.amount_paise),
        "attempt_number": int(txn.attempt_number),
        "hour_of_day": int(failed_at.hour),
        "day_of_week": int(failed_at.weekday()),
        "previous_failure_count": int(previous_failures),
        "customer_previous_success_rate": smoothed_success_rate(successes, history),
        "customer_transaction_history": int(history),
        "payment_method": method,
        "failure_category": category,
    }
    context = {
        "payment_id": txn.payment_id,
        "order_id": txn.order_id,
        "customer_id": txn.customer_id,
        "failed_at": failed_at.isoformat(),
        "transaction_status": txn.payment_status,
        "earlier_attempts_counted": history,
        "earlier_successes": successes,
        "earlier_failures": previous_failures,
        "observation_window_days": OBSERVATION_WINDOW_DAYS,
    }
    return {"features": features, "context": context}


def predict_for_transaction(
    db: Session,
    transaction_id: int,
    now: datetime | None = None,
) -> Prediction:
    """Score one failed transaction with the saved model and store the result."""
    txn = db.get(Transaction, transaction_id)
    if txn is None:
        raise PredictionNotFoundError(f"Transaction {transaction_id} not found")
    if txn.payment_status != PaymentStatus.FAILED.value:
        raise PredictionNotEligibleError(
            "Predictions are only available for failed payment attempts. "
            f"Transaction {transaction_id} has status '{txn.payment_status}'."
        )

    # Raises ModelUnavailableError when the artifact is missing or invalid.
    predictor = predictor_module.get_predictor()

    built = build_features_for_transaction(db, txn)
    raw_probability = predictor.predict_probability(built["features"])
    recovery_probability = round(float(raw_probability), 6)
    risk_category = classify_risk(recovery_probability)
    recommended_strategy = recommend_strategy(
        built["features"]["failure_category"],
        recovery_probability,
        built["features"]["attempt_number"],
    )

    timestamp = as_utc(now) or utcnow()
    failed_at = as_utc(txn.created_at)
    time_since_failure_hours = (
        round(max(0.0, (timestamp - failed_at).total_seconds() / 3600.0), 2)
        if failed_at is not None
        else None
    )
    snapshot = {
        "model_features": built["features"],
        "context": {
            **built["context"],
            "time_since_failure_hours": time_since_failure_hours,
            "transaction_source": txn.source,
            "is_synthetic": bool(txn.is_synthetic),
        },
    }

    prediction = Prediction(
        transaction_id=txn.id,
        recovery_probability=recovery_probability,
        risk_category=risk_category,
        predicted_strategy=recommended_strategy,
        model_version=predictor.model_version,
        feature_snapshot=snapshot,
        created_at=timestamp,
    )
    db.add(prediction)
    db.commit()
    db.refresh(prediction)
    return prediction
