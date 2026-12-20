"""Recovery strategy selector (Phase 5).

Chooses a strategy from the allowed list using stored evidence:
- the latest AI or deterministic diagnosis recommendation (validated against
  the allowed strategy list),
- the latest ML recovery probability and predicted strategy,
- deterministic rules as the safe fallback.

This module only recommends. The deterministic policy engine decides whether
the recommendation may proceed.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.diagnosis import _resolve_ml_context, run_diagnosis
from app.ai.recovery_reasoner import ALLOWED_RECOVERY_ACTIONS, deterministic_recommended_action
from app.ml.predictor import ModelPredictionError, ModelUnavailableError
from app.models.diagnosis import Diagnosis
from app.models.prediction import Prediction
from app.models.transaction import Transaction
from app.services.degradation_service import get_active_degradation_alert


@dataclass
class StrategyChoice:
    action_type: str
    recommended_reason: str
    strategy_source: str
    diagnosis_id: int | None
    prediction_id: int | None
    ml_recovery_probability: float | None
    ml_model_version: str | None


def _latest_diagnosis(db: Session, transaction_id: int) -> Diagnosis | None:
    return (
        db.execute(
            select(Diagnosis)
            .where(Diagnosis.transaction_id == transaction_id)
            .order_by(Diagnosis.created_at.desc(), Diagnosis.id.desc())
        )
        .scalars()
        .first()
    )


def _latest_prediction(db: Session, transaction_id: int) -> Prediction | None:
    return (
        db.execute(
            select(Prediction)
            .where(Prediction.transaction_id == transaction_id)
            .order_by(Prediction.created_at.desc(), Prediction.id.desc())
        )
        .scalars()
        .first()
    )


def select_strategy(
    db: Session,
    txn: Transaction,
    *,
    ensure_diagnosis: bool = True,
) -> StrategyChoice:
    """Return a valid recovery strategy for a failed transaction."""
    diagnosis = _latest_diagnosis(db, txn.id)
    if diagnosis is None and ensure_diagnosis:
        # Runs validated Groq reasoning or the labelled deterministic fallback.
        run_diagnosis(db, txn.id)
        diagnosis = _latest_diagnosis(db, txn.id)

    prediction = _latest_prediction(db, txn.id)
    ml_context = _resolve_ml_context(db, txn)
    if prediction is None:
        prediction = _latest_prediction(db, txn.id)

    probability = (
        prediction.recovery_probability
        if prediction is not None
        else ml_context.get("recovery_probability")
    )
    model_version = (
        prediction.model_version if prediction is not None else ml_context.get("model_version")
    )

    deterministic = deterministic_recommended_action(
        txn.failure_category,
        probability,
        txn.attempt_number,
    )

    chosen = deterministic
    source = "deterministic_rules"
    if diagnosis is not None and diagnosis.recommended_action in ALLOWED_RECOVERY_ACTIONS:
        chosen = diagnosis.recommended_action
        source = f"diagnosis:{diagnosis.provider}"
    elif prediction is not None and prediction.predicted_strategy in ALLOWED_RECOVERY_ACTIONS:
        chosen = prediction.predicted_strategy
        source = "ml_prediction"

    # Phase 2: an active degradation alert overrides automatic strategy choice
    # for affected methods (alternate-rail routing) until the rate recovers.
    alert = get_active_degradation_alert(db, txn.payment_method)
    if alert is not None:
        if alert.strategy_switch in ALLOWED_RECOVERY_ACTIONS:
            chosen = alert.strategy_switch
        source = "degradation_switch"

    parts = [f"Selected strategy '{chosen}' from {source}."]
    if alert is not None:
        parts.append(
            f"Degradation alert #{alert.id}: {alert.method} success rate dropped from "
            f"{alert.baseline_rate_pct:.1f}% to {alert.current_rate_pct:.1f}%. "
            f"Switching to alternate rail '{alert.alternate_rail}' via '{chosen}'."
        )
    if diagnosis is not None:
        parts.append(f"Diagnosis: {diagnosis.diagnosis}.")
    if probability is not None:
        parts.append(f"ML recovery probability: {float(probability):.4f}.")
    parts.append("Execution is controlled by the deterministic policy engine.")

    return StrategyChoice(
        action_type=chosen,
        recommended_reason=" ".join(parts)[:2000],
        strategy_source=source,
        diagnosis_id=diagnosis.id if diagnosis is not None else None,
        prediction_id=prediction.id if prediction is not None else None,
        ml_recovery_probability=probability,
        ml_model_version=model_version,
    )


__all__ = ["ModelPredictionError", "ModelUnavailableError", "StrategyChoice", "select_strategy"]
