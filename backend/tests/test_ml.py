from __future__ import annotations

import json
from datetime import timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ml import config as ml_config
from app.ml import predictor as predictor_module
from app.ml.dataset import generate_synthetic_dataset
from app.ml.decision import STRATEGIES
from app.ml.features import (
    CATEGORICAL_FEATURES,
    IDENTIFIER_COLUMNS,
    MODEL_FEATURES,
    NUMERIC_FEATURES,
    POST_OUTCOME_COLUMNS,
    TARGET_COLUMN,
)
from app.ml.predictor import ModelPredictionError
from app.models.base import utcnow
from app.models.customer import Customer
from app.models.prediction import Prediction
from app.models.transaction import PaymentStatus, Transaction
from app.seed import seed_database


def _failed_transaction(db: Session):
    return (
        db.execute(
            select(Transaction)
            .where(Transaction.payment_status == PaymentStatus.FAILED.value)
            .order_by(Transaction.id)
        )
        .scalars()
        .first()
    )


# ----------------------------- Dataset / leakage -----------------------------


def test_synthetic_dataset_is_labelled_deterministic_and_leakage_free() -> None:
    df = generate_synthetic_dataset(target_observations=5200)
    assert len(df) == 5200
    assert (df["is_synthetic"] == True).all()  # noqa: E712
    assert (df["source"] == "synthetic_ml_demo").all()
    assert set(df[TARGET_COLUMN].unique()) == {0, 1}
    assert not df[MODEL_FEATURES].isna().any().any()
    assert df["customer_previous_success_rate"].between(0.0, 1.0).all()

    again = generate_synthetic_dataset(target_observations=5200)
    pd.testing.assert_frame_equal(df, again)

    # Target and post-outcome columns are never model features.
    assert TARGET_COLUMN not in MODEL_FEATURES
    for column in POST_OUTCOME_COLUMNS + IDENTIFIER_COLUMNS:
        assert column not in MODEL_FEATURES
    assert "time_since_failure" not in MODEL_FEATURES

    # History features are point-in-time: previous_failure_count equals the
    # number of earlier failed observations for the same customer, never more.
    ordered = df.sort_values(["failed_at", "observation_id"]).reset_index(drop=True)
    prior_failed_observations = ordered.groupby("customer_id").cumcount()
    assert (ordered["previous_failure_count"] == prior_failed_observations).all()
    assert (ordered["customer_transaction_history"] >= ordered["previous_failure_count"]).all()
    # With no earlier attempts the Laplace-smoothed success rate is the 0.5 prior.
    no_history = ordered[ordered["customer_transaction_history"] == 0]
    assert len(no_history) > 0
    assert (no_history["customer_previous_success_rate"] == 0.5).all()
    assert (ordered["customer_transaction_history"] > 0).sum() > 2500

    # Outcome tracking column: only recovered rows have days inside the window.
    recovered = df[df[TARGET_COLUMN] == 1]
    assert recovered["days_to_recovery"].between(0.0, 7.0).all()
    assert df[df[TARGET_COLUMN] == 0]["days_to_recovery"].isna().all()


def test_dataset_size_bounds_are_enforced() -> None:
    with pytest.raises(ValueError):
        generate_synthetic_dataset(target_observations=1200)
    with pytest.raises(ValueError):
        generate_synthetic_dataset(target_observations=12000)


# ----------------------------- Artifact / metadata -----------------------------


def test_saved_pipeline_and_metadata_are_complete() -> None:
    model_file = ml_config.model_path()
    metadata_file = ml_config.metadata_path()
    assert model_file.is_file(), "Run `python -m app.ml.train` first"
    assert metadata_file.is_file(), "Run `python -m app.ml.train` first"
    assert ml_config.dataset_path().is_file()

    metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
    assert metadata["model_version"]
    assert metadata["training_date"]
    assert metadata["dataset_version"] == ml_config.DATASET_VERSION
    assert 5000 <= metadata["dataset_rows"] <= 10000
    assert metadata["feature_list"]["numeric"] == NUMERIC_FEATURES
    assert metadata["feature_list"]["categorical"] == CATEGORICAL_FEATURES

    for name in ("logistic_regression", "random_forest", "gradient_boosting"):
        assert name in metadata["models"]
        report = metadata["models"][name]["test"]
        for key in (
            "accuracy",
            "precision",
            "recall",
            "f1",
            "roc_auc",
            "pr_auc",
            "confusion_matrix",
            "calibration",
            "brier_score",
        ):
            assert key in report
        assert report["calibration"]["bins"]
        assert "pr_auc_mean" in metadata["models"][name]["cv"]

    selected = metadata["selected_model"]
    assert selected in metadata["models"]
    assert metadata["model_version"].startswith(selected)
    assert metadata["selected_test_metrics"]["pr_auc"] == metadata["models"][selected]["test"]["pr_auc"]

    # Loading the saved pipeline produces a valid probability.
    predictor = predictor_module.load_predictor_from(model_file, metadata_file)
    row = generate_synthetic_dataset(target_observations=5000).iloc[0]
    probability = predictor.predict_probability(row[MODEL_FEATURES].to_dict())
    assert 0.0 <= probability <= 1.0
    assert predictor.model_version == metadata["model_version"]


# ----------------------------- Prediction API -----------------------------


def test_prediction_endpoint_persists_real_model_prediction(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    failed = _failed_transaction(db_session)
    assert failed is not None

    response = client.post(f"/api/predictions/{failed.id}")
    assert response.status_code == 200
    body = response.json()

    metadata = json.loads(ml_config.metadata_path().read_text(encoding="utf-8"))
    assert body["transaction_id"] == failed.id
    assert 0.0 <= body["recovery_probability"] <= 1.0
    assert body["risk_category"] in {"low", "medium", "high"}
    assert body["model_version"] == metadata["model_version"]
    assert body["recommended_strategy"] in STRATEGIES
    assert body["prediction_timestamp"]
    assert set(body["feature_snapshot"]["model_features"]) == set(MODEL_FEATURES)

    stored = list(
        db_session.execute(
            select(Prediction).where(Prediction.transaction_id == failed.id)
        ).scalars()
    )
    assert len(stored) == 1
    assert stored[0].recovery_probability == body["recovery_probability"]
    assert stored[0].model_version == metadata["model_version"]
    assert stored[0].feature_snapshot["model_features"] == body["feature_snapshot"]["model_features"]

    # Same input gives the same probability; a new prediction row is stored.
    again = client.post(f"/api/predictions/{failed.id}")
    assert again.status_code == 200
    again_body = again.json()
    assert again_body["recovery_probability"] == body["recovery_probability"]
    assert again_body["risk_category"] == body["risk_category"]
    assert again_body["prediction_id"] != body["prediction_id"]


def test_prediction_endpoint_rejects_missing_and_non_failed(
    client: TestClient, db_session: Session
) -> None:
    seed_database(db_session)
    succeeded = (
        db_session.execute(
            select(Transaction)
            .where(Transaction.payment_status == PaymentStatus.SUCCEEDED.value)
            .order_by(Transaction.id)
        )
        .scalars()
        .first()
    )
    assert succeeded is not None

    missing = client.post("/api/predictions/999999")
    assert missing.status_code == 404

    not_eligible = client.post(f"/api/predictions/{succeeded.id}")
    assert not_eligible.status_code == 409
    assert "failed" in not_eligible.json()["detail"].lower()
    assert db_session.execute(select(Prediction)).first() is None


def test_prediction_endpoint_returns_503_when_model_unavailable(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    seed_database(db_session)
    failed = _failed_transaction(db_session)
    assert failed is not None

    monkeypatch.setattr(ml_config, "model_path", lambda: tmp_path / "missing.joblib")
    monkeypatch.setattr(ml_config, "metadata_path", lambda: tmp_path / "missing.json")
    predictor_module.reset_predictor_cache()
    try:
        response = client.post(f"/api/predictions/{failed.id}")
        assert response.status_code == 503
        assert "unavailable" in response.json()["detail"].lower()
        assert db_session.execute(select(Prediction)).first() is None
    finally:
        predictor_module.reset_predictor_cache()


def test_prediction_endpoint_does_not_fabricate_on_model_error(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_database(db_session)
    failed = _failed_transaction(db_session)
    assert failed is not None

    class BrokenPredictor:
        model_version = "broken-v1"

        def predict_probability(self, features: dict) -> float:
            raise ModelPredictionError("simulated model failure")

    monkeypatch.setattr(predictor_module, "get_predictor", lambda: BrokenPredictor())
    response = client.post(f"/api/predictions/{failed.id}")
    assert response.status_code == 500
    assert "could not be completed" in response.json()["detail"].lower()
    assert db_session.execute(select(Prediction)).first() is None


def test_feature_snapshot_uses_only_earlier_customer_transactions(
    client: TestClient, db_session: Session
) -> None:
    customer = Customer(
        name="History User",
        email="history@example.test",
        notification_consent=True,
        opted_out=False,
    )
    db_session.add(customer)
    db_session.flush()

    now = utcnow()

    def make_txn(
        *,
        payment_id: str,
        order_id: str,
        status: PaymentStatus,
        created_at,
        amount_paise: int = 50000,
        method: str = "upi",
        failure_code: str | None = None,
        failure_category: str | None = None,
    ) -> Transaction:
        return Transaction(
            payment_id=payment_id,
            order_id=order_id,
            customer_id=customer.id,
            amount_paise=amount_paise,
            currency="INR",
            payment_status=status.value,
            payment_method=method,
            failure_code=failure_code,
            failure_description="test failure" if failure_code else None,
            failure_category=failure_category,
            attempt_number=1,
            source="manual",
            is_synthetic=False,
            created_at=created_at,
            updated_at=created_at,
        )

    earlier_failure = make_txn(
        payment_id="pay_H1",
        order_id="order_H1",
        status=PaymentStatus.FAILED,
        created_at=now - timedelta(days=3),
        failure_code="GATEWAY_ERROR",
        failure_category="temporary_gateway_issue",
    )
    earlier_success = make_txn(
        payment_id="pay_H2",
        order_id="order_H2",
        status=PaymentStatus.SUCCEEDED,
        created_at=now - timedelta(days=2),
        method="card",
    )
    current = make_txn(
        payment_id="pay_H3",
        order_id="order_H3",
        status=PaymentStatus.FAILED,
        created_at=now - timedelta(hours=1),
        amount_paise=99900,
        method="card",
        failure_code="TIMEOUT",
        failure_category="timeout",
    )
    # A later attempt must not influence features of the current failure.
    later_success = make_txn(
        payment_id="pay_H4",
        order_id="order_H3",
        status=PaymentStatus.SUCCEEDED,
        created_at=now + timedelta(hours=1),
        amount_paise=99900,
        method="card",
    )
    db_session.add_all([earlier_failure, earlier_success, current, later_success])
    db_session.commit()

    response = client.post(f"/api/predictions/{current.id}")
    assert response.status_code == 200
    features = response.json()["feature_snapshot"]["model_features"]
    assert features["customer_transaction_history"] == 2
    assert features["previous_failure_count"] == 1
    assert features["customer_previous_success_rate"] == 0.5
    assert features["amount_paise"] == 99900
    assert features["attempt_number"] == 1
    assert features["payment_method"] == "card"
    assert features["failure_category"] == "timeout"
    assert features["hour_of_day"] == current.created_at.hour
    assert features["day_of_week"] == current.created_at.weekday()
