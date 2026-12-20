"""ML prediction endpoints (Phase 3)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.ml.predictor import ModelPredictionError, ModelUnavailableError
from app.models.prediction import Prediction
from app.models.transaction import Transaction
from app.schemas.prediction import PredictionResponse
from app.services.prediction_service import (
    PredictionNotEligibleError,
    PredictionNotFoundError,
    predict_for_transaction,
)

router = APIRouter(prefix="/predictions", tags=["predictions"])


@router.post("/{transaction_id}", response_model=PredictionResponse)
def create_prediction(
    transaction_id: int,
    db: Session = Depends(get_db),
) -> PredictionResponse:
    """Predict recovery probability for a failed payment attempt.

    Returns HTTP 404 for an unknown transaction, 409 when the transaction is
    not a failed payment, and 503 when the saved model is unavailable.
    """
    try:
        prediction = predict_for_transaction(db, transaction_id)
    except PredictionNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Transaction not found") from exc
    except PredictionNotEligibleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ModelUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ModelPredictionError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=(
                "Prediction could not be completed because the model failed to "
                "produce a valid output."
            ),
        ) from exc

    return PredictionResponse(
        prediction_id=prediction.id,
        transaction_id=prediction.transaction_id,
        recovery_probability=prediction.recovery_probability,
        risk_category=prediction.risk_category,
        model_version=prediction.model_version,
        recommended_strategy=prediction.predicted_strategy,
        prediction_timestamp=prediction.created_at,
        feature_snapshot=prediction.feature_snapshot,
    )


@router.get("/{transaction_id}", response_model=PredictionResponse)
def get_latest_prediction(
    transaction_id: int,
    db: Session = Depends(get_db),
) -> PredictionResponse:
    """Return the latest stored prediction for a transaction (404 when none)."""
    if db.get(Transaction, transaction_id) is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    prediction = (
        db.execute(
            select(Prediction)
            .where(Prediction.transaction_id == transaction_id)
            .order_by(Prediction.created_at.desc(), Prediction.id.desc())
        )
        .scalars()
        .first()
    )
    if prediction is None:
        raise HTTPException(
            status_code=404, detail="No prediction found for this transaction"
        )
    return PredictionResponse(
        prediction_id=prediction.id,
        transaction_id=prediction.transaction_id,
        recovery_probability=prediction.recovery_probability,
        risk_category=prediction.risk_category,
        model_version=prediction.model_version,
        recommended_strategy=prediction.predicted_strategy,
        prediction_timestamp=prediction.created_at,
        feature_snapshot=prediction.feature_snapshot,
    )
