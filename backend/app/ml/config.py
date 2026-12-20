"""Paths and fixed parameters for the ML engine."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from app.config import settings

BACKEND_DIR = Path(__file__).resolve().parents[2]

DATASET_VERSION = "recovery_synthetic_v1"
DATASET_FILE_NAME = f"dataset_{DATASET_VERSION}.csv"
MODEL_FILE_NAME = "recovery_model.joblib"
METADATA_FILE_NAME = "model_metadata.json"
CALIBRATION_PLOT_FILE_NAME = "calibration_curves.png"

DATASET_RNG_SEED = 20261218
MODEL_RNG_SEED = 20261218
TARGET_OBSERVATIONS = 7500
MIN_OBSERVATIONS = 5000
MAX_OBSERVATIONS = 10000
OBSERVATION_WINDOW_DAYS = 7
SIMULATION_DAYS = 240
SIMULATION_END = datetime(2026, 12, 16, 23, 0, tzinfo=timezone.utc)
MAX_STREAM_EVENTS = 60000
CUSTOMER_POOL_SIZE = 900


def artifact_dir() -> Path:
    """Directory that holds the dataset, model artifact and metadata."""
    configured = (settings.ml_artifact_dir or "").strip()
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute():
            path = BACKEND_DIR / path
        return path
    return BACKEND_DIR / "ml_artifacts"


def dataset_path() -> Path:
    return artifact_dir() / DATASET_FILE_NAME


def model_path() -> Path:
    return artifact_dir() / MODEL_FILE_NAME


def metadata_path() -> Path:
    return artifact_dir() / METADATA_FILE_NAME


def calibration_plot_path() -> Path:
    return artifact_dir() / CALIBRATION_PLOT_FILE_NAME
