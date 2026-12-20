"""Evaluation metrics for the recovery model."""

from __future__ import annotations

import numpy as np
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    log_loss,
    precision_score,
    recall_score,
    roc_auc_score,
)

CALIBRATION_BINS = 10
DEFAULT_THRESHOLD = 0.5


def compute_calibration(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    n_bins: int = CALIBRATION_BINS,
) -> dict:
    """Build uniform probability bins and compute expected calibration error."""
    y_true = np.asarray(y_true, dtype=int)
    y_prob = np.asarray(y_prob, dtype=float)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    total = len(y_true)
    bins: list[dict] = []
    ece = 0.0

    for index in range(n_bins):
        low, high = float(edges[index]), float(edges[index + 1])
        if index == n_bins - 1:
            mask = (y_prob >= low) & (y_prob <= high)
        else:
            mask = (y_prob >= low) & (y_prob < high)
        count = int(mask.sum())
        if count == 0:
            continue
        mean_predicted = float(y_prob[mask].mean())
        observed = float(y_true[mask].mean())
        bins.append(
            {
                "range": [round(low, 2), round(high, 2)],
                "count": count,
                "mean_predicted_probability": round(mean_predicted, 4),
                "observed_positive_rate": round(observed, 4),
            }
        )
        ece += (count / total) * abs(observed - mean_predicted)

    return {
        "n_bins": n_bins,
        "bins": bins,
        "expected_calibration_error": round(float(ece), 4),
    }


def evaluate_predictions(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    threshold: float = DEFAULT_THRESHOLD,
) -> dict:
    """Return the full evaluation report for one set of predictions."""
    y_true = np.asarray(y_true, dtype=int)
    y_prob = np.asarray(y_prob, dtype=float)
    y_pred = (y_prob >= threshold).astype(int)
    tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()

    return {
        "threshold": threshold,
        "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
        "precision": round(float(precision_score(y_true, y_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, y_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_true, y_pred, zero_division=0)), 4),
        "roc_auc": round(float(roc_auc_score(y_true, y_prob)), 4),
        "pr_auc": round(float(average_precision_score(y_true, y_prob)), 4),
        "confusion_matrix": {
            "true_negative": int(tn),
            "false_positive": int(fp),
            "false_negative": int(fn),
            "true_positive": int(tp),
        },
        "brier_score": round(float(brier_score_loss(y_true, y_prob)), 4),
        "log_loss": round(
            float(log_loss(y_true, np.clip(y_prob, 1e-6, 1.0 - 1e-6))), 4
        ),
        "calibration": compute_calibration(y_true, y_prob),
        "positive_rate": round(float(y_true.mean()), 4),
        "mean_predicted_probability": round(float(y_prob.mean()), 4),
    }
