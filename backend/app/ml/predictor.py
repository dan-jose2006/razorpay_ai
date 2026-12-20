"""Load the persisted pipeline and serve genuine ML predictions (Phase 3).

If the artifact is missing or invalid, the predictor raises
``ModelUnavailableError``. It never returns a made-up probability.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from app.ml import config as ml_config
from app.ml.decision import classify_risk, recommend_strategy
from app.ml.features import CATEGORICAL_FEATURES, NUMERIC_FEATURES


class ModelUnavailableError(RuntimeError):
    """Raised when the saved model artifact or metadata cannot be used."""


class ModelPredictionError(RuntimeError):
    """Raised when a loaded model fails to produce a valid probability."""


@dataclass(frozen=True)
class RecoveryPredictor:
    pipeline: Any
    metadata: dict[str, Any]

    @property
    def model_version(self) -> str:
        return str(self.metadata["model_version"])

    @property
    def numeric_features(self) -> list[str]:
        return list(self.metadata["feature_list"]["numeric"])

    @property
    def categorical_features(self) -> list[str]:
        return list(self.metadata["feature_list"]["categorical"])

    def predict_probability(self, features: dict[str, Any]) -> float:
        """Return P(recovered within the observation window) for one observation."""
        columns = self.numeric_features + self.categorical_features
        missing = [column for column in columns if column not in features]
        if missing:
            raise ModelPredictionError(
                f"Missing model feature(s): {', '.join(missing)}"
            )
        frame = pd.DataFrame(
            {column: [features[column]] for column in columns},
            columns=columns,
        )
        try:
            probabilities = self.pipeline.predict_proba(frame)
        except Exception as exc:  # pragma: no cover - defensive guard
            raise ModelPredictionError("The model failed to score the transaction.") from exc
        if probabilities.ndim != 2 or probabilities.shape[1] != 2:
            raise ModelPredictionError("The model returned an unexpected probability shape.")
        value = float(probabilities[0, 1])
        if not np.isfinite(value) or not 0.0 <= value <= 1.0:
            raise ModelPredictionError("The model returned an invalid probability.")
        return value


_cached_predictor: RecoveryPredictor | None = None
_cache_lock = threading.Lock()


def reset_predictor_cache() -> None:
    """Clear the cached predictor (used by tests and after retraining)."""
    global _cached_predictor
    with _cache_lock:
        _cached_predictor = None


def load_predictor_from(model_file: Path, metadata_file: Path) -> RecoveryPredictor:
    if not model_file.is_file() or not metadata_file.is_file():
        raise ModelUnavailableError(
            "Prediction model is unavailable. Train it with `python -m app.ml.train`."
        )
    try:
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
        pipeline = joblib.load(model_file)
    except Exception as exc:
        raise ModelUnavailableError(
            "Prediction model artifact could not be loaded. Retrain it with `python -m app.ml.train`."
        ) from exc

    feature_list = metadata.get("feature_list") or {}
    if (
        feature_list.get("numeric") != NUMERIC_FEATURES
        or feature_list.get("categorical") != CATEGORICAL_FEATURES
        or not metadata.get("model_version")
    ):
        raise ModelUnavailableError(
            "Prediction model metadata does not match the serving feature schema. Retrain the model."
        )
    if not hasattr(pipeline, "predict_proba"):
        raise ModelUnavailableError(
            "Prediction model artifact is not a valid classifier pipeline. Retrain the model."
        )
    return RecoveryPredictor(pipeline=pipeline, metadata=metadata)


def get_predictor() -> RecoveryPredictor:
    """Return the cached predictor, loading the artifact on first use."""
    global _cached_predictor
    with _cache_lock:
        if _cached_predictor is not None:
            return _cached_predictor
        predictor = load_predictor_from(ml_config.model_path(), ml_config.metadata_path())
        _cached_predictor = predictor
        return predictor


__all__ = [
    "ModelPredictionError",
    "ModelUnavailableError",
    "RecoveryPredictor",
    "classify_risk",
    "get_predictor",
    "load_predictor_from",
    "recommend_strategy",
    "reset_predictor_cache",
]
