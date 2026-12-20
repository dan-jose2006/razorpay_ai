"""Train, compare, evaluate and persist the recovery-probability model.

Usage (from the backend directory):
    python -m app.ml.train
    python -m app.ml.train --rows 8000

Steps:
1. Generate the clearly labelled synthetic dataset (deterministic seed).
2. Split chronologically: first 80% train, last 20% test.
3. Compare Logistic Regression, Random Forest and Gradient Boosting with
   TimeSeriesSplit cross-validation on the training split only.
4. Fit each candidate on the full training split and evaluate on the held-out
   test split (accuracy, precision, recall, F1, ROC-AUC, PR-AUC, confusion
   matrix, calibration, Brier score, log loss).
5. Select the model by highest mean CV PR-AUC (tie-break: CV ROC-AUC).
6. Save the selected pipeline with Joblib and record metadata.
"""

from __future__ import annotations

import argparse
import json
import platform
from datetime import datetime, timezone
from typing import Any

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.base import clone
from sklearn.model_selection import TimeSeriesSplit

from app.ml import config as ml_config
from app.ml.dataset import generate_synthetic_dataset
from app.ml.evaluation import evaluate_predictions
from app.ml.features import (
    CATEGORICAL_FEATURES,
    IDENTIFIER_COLUMNS,
    MODEL_FEATURES,
    NUMERIC_FEATURES,
    OBSERVATION_WINDOW_DAYS,
    POST_OUTCOME_COLUMNS,
    RISK_THRESHOLDS,
    TARGET_COLUMN,
)
from app.ml.pipeline import MODEL_DISPLAY_NAMES, build_candidate_pipelines

TEST_FRACTION = 0.2
CV_SPLITS = 5


def _chronological_split(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    ordered = df.sort_values(["failed_at", "observation_id"], kind="mergesort").reset_index(drop=True)
    split_index = int(len(ordered) * (1.0 - TEST_FRACTION))
    if split_index <= 0 or split_index >= len(ordered):
        raise ValueError("Dataset is too small for a chronological split")
    train_df = ordered.iloc[:split_index].reset_index(drop=True)
    test_df = ordered.iloc[split_index:].reset_index(drop=True)
    return train_df, test_df


def _save_calibration_plot(model_reports: dict[str, dict]) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axis = plt.subplots(figsize=(7, 6))
    for name, report in model_reports.items():
        bins = report["test"]["calibration"]["bins"]
        if not bins:
            continue
        x = [b["mean_predicted_probability"] for b in bins]
        y = [b["observed_positive_rate"] for b in bins]
        axis.plot(x, y, marker="o", linewidth=1.5, label=MODEL_DISPLAY_NAMES[name])
    axis.plot([0, 1], [0, 1], linestyle="--", color="grey", label="Perfect calibration")
    axis.set_xlim(0, 1)
    axis.set_ylim(0, 1)
    axis.set_xlabel("Mean predicted recovery probability")
    axis.set_ylabel("Observed recovery rate")
    axis.set_title("Calibration on chronological test split")
    axis.grid(alpha=0.25)
    axis.legend()
    fig.tight_layout()
    path = ml_config.calibration_plot_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=140)
    plt.close(fig)


def train_and_save(rows: int = ml_config.TARGET_OBSERVATIONS) -> dict[str, Any]:
    """Train all candidates, persist the selected pipeline and metadata."""
    artifact_dir = ml_config.artifact_dir()
    artifact_dir.mkdir(parents=True, exist_ok=True)

    dataset = generate_synthetic_dataset(target_observations=rows)
    dataset_file = ml_config.dataset_path()
    dataset.to_csv(dataset_file, index=False)

    train_df, test_df = _chronological_split(dataset)
    y_train = train_df[TARGET_COLUMN].astype(int).to_numpy()
    y_test = test_df[TARGET_COLUMN].astype(int).to_numpy()
    if len(set(y_train)) < 2 or len(set(y_test)) < 2:
        raise RuntimeError("Both classes must be present in the train and test splits")

    x_train = train_df[MODEL_FEATURES]
    x_test = test_df[MODEL_FEATURES]

    candidates = build_candidate_pipelines()
    cv_splitter = TimeSeriesSplit(n_splits=CV_SPLITS)
    cv_summaries: dict[str, dict] = {}
    test_reports: dict[str, dict] = {}
    fitted_pipelines: dict[str, Any] = {}
    model_reports: dict[str, dict] = {}

    for name, template in candidates.items():
        fold_reports: list[dict] = []
        for fold_index, (fit_idx, val_idx) in enumerate(cv_splitter.split(x_train), start=1):
            fold_pipeline = clone(template)
            fold_pipeline.fit(x_train.iloc[fit_idx], y_train[fit_idx])
            val_proba = fold_pipeline.predict_proba(x_train.iloc[val_idx])[:, 1]
            fold_metrics = evaluate_predictions(y_train[val_idx], val_proba)
            fold_reports.append(
                {
                    "fold": fold_index,
                    "train_rows": int(len(fit_idx)),
                    "validation_rows": int(len(val_idx)),
                    "pr_auc": fold_metrics["pr_auc"],
                    "roc_auc": fold_metrics["roc_auc"],
                    "brier_score": fold_metrics["brier_score"],
                }
            )

        cv_summaries[name] = {
            "pr_auc_mean": round(float(np.mean([f["pr_auc"] for f in fold_reports])), 4),
            "pr_auc_std": round(float(np.std([f["pr_auc"] for f in fold_reports])), 4),
            "roc_auc_mean": round(float(np.mean([f["roc_auc"] for f in fold_reports])), 4),
            "roc_auc_std": round(float(np.std([f["roc_auc"] for f in fold_reports])), 4),
            "brier_score_mean": round(float(np.mean([f["brier_score"] for f in fold_reports])), 4),
            "folds": fold_reports,
        }

        pipeline = clone(template)
        pipeline.fit(x_train, y_train)
        test_proba = pipeline.predict_proba(x_test)[:, 1]
        test_reports[name] = evaluate_predictions(y_test, test_proba)
        fitted_pipelines[name] = pipeline
        model_reports[name] = {
            "display_name": MODEL_DISPLAY_NAMES[name],
            "cv": cv_summaries[name],
            "test": test_reports[name],
        }

    # Model selection uses cross-validation on the training split only. The
    # held-out chronological test split is never used to choose the model.
    selected_name = max(
        candidates,
        key=lambda name: (
            cv_summaries[name]["pr_auc_mean"],
            cv_summaries[name]["roc_auc_mean"],
        ),
    )
    selected_pipeline = fitted_pipelines[selected_name]
    model_version = f"{selected_name}-v1"

    model_file = ml_config.model_path()
    joblib.dump(selected_pipeline, model_file)

    _save_calibration_plot(model_reports)

    training_date = datetime.now(timezone.utc)
    metadata: dict[str, Any] = {
        "model_version": model_version,
        "model_name": selected_name,
        "display_name": MODEL_DISPLAY_NAMES[selected_name],
        "training_date": training_date.isoformat(),
        "dataset_version": ml_config.DATASET_VERSION,
        "dataset_file": dataset_file.name,
        "dataset_rows": int(len(dataset)),
        "dataset_positive_rate": round(float(dataset[TARGET_COLUMN].mean()), 4),
        "dataset_date_range": {
            "start": str(dataset["failed_at"].min()),
            "end": str(dataset["failed_at"].max()),
        },
        "dataset_seed": ml_config.DATASET_RNG_SEED,
        "dataset_source": "synthetic_ml_demo",
        "synthetic_data": True,
        "target": {
            "name": TARGET_COLUMN,
            "definition": (
                "1 if an eligible failed payment is recovered (verified successful retry) "
                f"within the {OBSERVATION_WINDOW_DAYS}-day observation window, else 0."
            ),
            "observation_window_days": OBSERVATION_WINDOW_DAYS,
        },
        "feature_list": {
            "numeric": NUMERIC_FEATURES,
            "categorical": CATEGORICAL_FEATURES,
            "excluded_from_model": IDENTIFIER_COLUMNS + POST_OUTCOME_COLUMNS,
        },
        "split": {
            "method": (
                "chronological holdout (first 80% train, last 20% test by failed_at); "
                f"TimeSeriesSplit(n_splits={CV_SPLITS}) on the training split for model comparison"
            ),
            "train_rows": int(len(train_df)),
            "test_rows": int(len(test_df)),
            "train_date_range": {
                "start": str(train_df["failed_at"].min()),
                "end": str(train_df["failed_at"].max()),
            },
            "test_date_range": {
                "start": str(test_df["failed_at"].min()),
                "end": str(test_df["failed_at"].max()),
            },
            "test_fraction": TEST_FRACTION,
        },
        "preprocessing": {
            "numeric": "median imputation; StandardScaler for Logistic Regression only",
            "categorical": "constant imputation ('unknown'); OneHotEncoder(handle_unknown='ignore')",
            "fit_on": "training split only",
        },
        "selection": {
            "criterion": (
                "highest mean cross-validation PR-AUC; tie-break mean CV ROC-AUC "
                "(accuracy is not used for selection)"
            ),
            "selected_model": selected_name,
        },
        "risk_thresholds": RISK_THRESHOLDS,
        "models": model_reports,
        "selected_model": selected_name,
        "selected_cv_metrics": cv_summaries[selected_name],
        "selected_test_metrics": test_reports[selected_name],
        "calibration_plot": ml_config.CALIBRATION_PLOT_FILE_NAME,
        "artifact_file": ml_config.MODEL_FILE_NAME,
        "environment": {
            "python": platform.python_version(),
            "scikit_learn": sklearn.__version__,
            "pandas": pd.__version__,
            "numpy": np.__version__,
            "joblib": joblib.__version__,
        },
        "notes": [
            (
                "Trained on clearly labelled synthetic data (source=synthetic_ml_demo, "
                "is_synthetic=True). These metrics do not establish performance on real "
                "Razorpay payment data."
            ),
            (
                "time_since_failure is not a model feature because elapsed time is zero "
                "at the failure event; it is recorded in prediction snapshots as context."
            ),
            (
                "The saved artifact is the selected pipeline fitted on the training split; "
                "the reported test metrics match this artifact."
            ),
        ],
    }

    metadata_file = ml_config.metadata_path()
    metadata_file.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description="Train and save the RecoverAI recovery model")
    parser.add_argument(
        "--rows",
        type=int,
        default=ml_config.TARGET_OBSERVATIONS,
        help=f"Synthetic observations to generate ({ml_config.MIN_OBSERVATIONS}-{ml_config.MAX_OBSERVATIONS})",
    )
    args = parser.parse_args()
    if not ml_config.MIN_OBSERVATIONS <= args.rows <= ml_config.MAX_OBSERVATIONS:
        parser.error(
            f"--rows must be between {ml_config.MIN_OBSERVATIONS} and {ml_config.MAX_OBSERVATIONS}"
        )

    metadata = train_and_save(rows=args.rows)
    summary = {
        "model_version": metadata["model_version"],
        "selected_model": metadata["selected_model"],
        "dataset_version": metadata["dataset_version"],
        "dataset_rows": metadata["dataset_rows"],
        "train_rows": metadata["split"]["train_rows"],
        "test_rows": metadata["split"]["test_rows"],
        "positive_rate": metadata["dataset_positive_rate"],
        "model_comparison": {
            name: {
                "cv_pr_auc": report["cv"]["pr_auc_mean"],
                "cv_roc_auc": report["cv"]["roc_auc_mean"],
                "test_pr_auc": report["test"]["pr_auc"],
                "test_roc_auc": report["test"]["roc_auc"],
                "test_accuracy": report["test"]["accuracy"],
                "test_f1": report["test"]["f1"],
            }
            for name, report in metadata["models"].items()
        },
        "selected_test_metrics": {
            key: metadata["selected_test_metrics"][key]
            for key in (
                "accuracy",
                "precision",
                "recall",
                "f1",
                "roc_auc",
                "pr_auc",
                "brier_score",
                "log_loss",
                "confusion_matrix",
            )
        },
        "calibration_ece": metadata["selected_test_metrics"]["calibration"][
            "expected_calibration_error"
        ],
        "artifact": str(ml_config.model_path()),
        "metadata": str(ml_config.metadata_path()),
        "dataset": str(ml_config.dataset_path()),
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
