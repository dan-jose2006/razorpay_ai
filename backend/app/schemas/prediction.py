"""Prediction API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class PredictionResponse(BaseModel):
    prediction_id: int
    transaction_id: int
    recovery_probability: float = Field(ge=0.0, le=1.0)
    risk_category: Literal["low", "medium", "high"]
    model_version: str
    recommended_strategy: str
    prediction_timestamp: datetime
    feature_snapshot: dict[str, Any]
