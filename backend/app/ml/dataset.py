"""Synthetic dataset generator for the recovery model.

Each row is one eligible failed payment *observation* at the moment of failure.
The data is clearly labelled (``source = "synthetic_ml_demo"``,
``is_synthetic = True``) and generated with a fixed RNG seed, so the dataset is
fully reproducible.

Target
------
``recovered_within_window``:
    1 = the failed payment was recovered (verified successful retry) within
        the 7-day observation window.
    0 = it was not recovered within the window.

Assumptions (documented in docs/ml_evaluation.md)
-------------------------------------------------
- 900 synthetic customers have a latent payment reliability drawn from
  Beta(5, 2). Higher reliability lowers the chance of a failure and raises the
  chance of recovery.
- A chronological stream of payment attempts is simulated over 240 days with
  no future data. Ordinary successes update customer history only.
- The stream continues until 7,500 failed observations are collected (default).
- Recovery probability follows a documented logistic data-generating process
  with effects for failure category, payment method, amount, attempt number,
  hour of day, day of week, previous failures, previous success rate and
  customer history, plus random noise.
- Customer history features are point-in-time: they only count attempts that
  happened before the failure timestamp. A recovered failure is added to the
  customer's success count only at its recovery time (via a pending queue).
- ``days_to_recovery`` and ``recovered_within_window`` are outcomes, not
  features, and are never used as model inputs.
"""

from __future__ import annotations

import heapq
import math
import random
from datetime import datetime, timedelta

import pandas as pd

from app.ml.config import (
    CUSTOMER_POOL_SIZE,
    DATASET_RNG_SEED,
    DATASET_VERSION,
    MAX_OBSERVATIONS,
    MAX_STREAM_EVENTS,
    MIN_OBSERVATIONS,
    OBSERVATION_WINDOW_DAYS,
    SIMULATION_DAYS,
    SIMULATION_END,
    TARGET_OBSERVATIONS,
)
from app.ml.features import (
    CATEGORICAL_FEATURES,
    IDENTIFIER_COLUMNS,
    MODEL_FEATURES,
    NUMERIC_FEATURES,
    POST_OUTCOME_COLUMNS,
    TARGET_COLUMN,
    smoothed_success_rate,
)

SOURCE = "synthetic_ml_demo"

# (method, weight)
METHOD_WEIGHTS: list[tuple[str, float]] = [
    ("upi", 0.48),
    ("card", 0.26),
    ("netbanking", 0.10),
    ("wallet", 0.08),
    ("emi", 0.04),
    ("paylater", 0.04),
]

# (failure category, weight)
CATEGORY_WEIGHTS: list[tuple[str, float]] = [
    ("payment_declined", 0.22),
    ("temporary_gateway_issue", 0.18),
    ("timeout", 0.16),
    ("customer_action_required", 0.15),
    ("authentication_failure", 0.14),
    ("unknown_failure", 0.15),
]

# (attempt number, weight)
ATTEMPT_WEIGHTS: list[tuple[int, float]] = [
    (1, 0.70),
    (2, 0.22),
    (3, 0.08),
]

AMOUNTS_PAISE = [
    9900, 14900, 19900, 24900, 29900, 49900, 79900, 99900,
    149900, 199900, 299900, 499900, 999900,
]

# Log-odds effects of the synthetic data-generating process.
_BASE_LOGIT = -0.10
_CATEGORY_EFFECTS = {
    "temporary_gateway_issue": 1.35,
    "timeout": 1.05,
    "customer_action_required": 0.25,
    "authentication_failure": -0.15,
    "payment_declined": -0.85,
    "unknown_failure": -0.95,
}
_METHOD_EFFECTS = {
    "upi": 0.30,
    "card": -0.10,
    "netbanking": -0.25,
    "wallet": -0.15,
    "emi": -0.10,
    "paylater": -0.05,
}

COLUMN_ORDER = (
    IDENTIFIER_COLUMNS[:4]
    + NUMERIC_FEATURES
    + CATEGORICAL_FEATURES
    + POST_OUTCOME_COLUMNS
    + ["source", "is_synthetic"]
)


def _sigmoid(value: float) -> float:
    return 1.0 / (1.0 + math.exp(-value))


def _weighted(rng: random.Random, pairs: list[tuple]) -> object:
    total = sum(weight for _, weight in pairs)
    threshold = rng.random() * total
    upto = 0.0
    for value, weight in pairs:
        upto += weight
        if threshold <= upto:
            return value
    return pairs[-1][0]


def _recovery_logit(
    *,
    category: str,
    method: str,
    amount_paise: int,
    attempt_number: int,
    hour: int,
    day_of_week: int,
    previous_failure_count: int,
    success_rate: float,
    history: int,
    reliability: float,
) -> float:
    logit = _BASE_LOGIT
    logit += _CATEGORY_EFFECTS.get(category, 0.0)
    logit += _METHOD_EFFECTS.get(method, 0.0)
    logit += -0.45 * math.log10(max(amount_paise, 1) / 49900.0)
    logit += -0.35 * (attempt_number - 1)
    logit += 0.20 * math.cos(2.0 * math.pi * (hour - 14) / 24.0)
    logit += 0.04 if day_of_week < 5 else -0.10
    logit += -0.06 * min(previous_failure_count, 10)
    logit += 1.40 * (success_rate - 0.5)
    logit += 0.06 * math.log1p(history)
    logit += 0.90 * (reliability - 0.7)
    return logit


def generate_synthetic_dataset(
    target_observations: int = TARGET_OBSERVATIONS,
    seed: int = DATASET_RNG_SEED,
) -> pd.DataFrame:
    """Generate the chronological synthetic failed-payment dataset."""
    if not MIN_OBSERVATIONS <= target_observations <= MAX_OBSERVATIONS:
        raise ValueError(
            f"target_observations must be between {MIN_OBSERVATIONS} and {MAX_OBSERVATIONS}"
        )

    rng = random.Random(seed)
    reliabilities = [rng.betavariate(5.0, 2.0) for _ in range(CUSTOMER_POOL_SIZE)]
    prior_attempts = [0] * CUSTOMER_POOL_SIZE
    prior_failures = [0] * CUSTOMER_POOL_SIZE
    prior_successes = [0] * CUSTOMER_POOL_SIZE
    pending_recoveries: list[tuple[datetime, int]] = []

    rows: list[dict] = []
    current_time = SIMULATION_END - timedelta(days=SIMULATION_DAYS)
    events = 0

    while len(rows) < target_observations and events < MAX_STREAM_EVENTS:
        current_time = current_time + timedelta(days=rng.uniform(0.002, 0.007))
        if current_time > SIMULATION_END:
            break
        events += 1

        # Apply recovered failures whose recovery time has arrived. This keeps
        # customer history strictly point-in-time.
        while pending_recoveries and pending_recoveries[0][0] <= current_time:
            _, resolved_customer = heapq.heappop(pending_recoveries)
            prior_attempts[resolved_customer] += 1
            prior_successes[resolved_customer] += 1

        customer = rng.randrange(CUSTOMER_POOL_SIZE)
        reliability = reliabilities[customer]
        method = str(_weighted(rng, METHOD_WEIGHTS))
        amount_paise = rng.choice(AMOUNTS_PAISE)

        fail_probability = 0.24 + 0.10 * (1.0 - reliability)
        if rng.random() >= fail_probability:
            # Ordinary successful attempt: history only, not a dataset row.
            prior_attempts[customer] += 1
            prior_successes[customer] += 1
            continue

        category = str(_weighted(rng, CATEGORY_WEIGHTS))
        attempt_number = int(_weighted(rng, ATTEMPT_WEIGHTS))
        hour = current_time.hour
        day_of_week = current_time.weekday()
        history = prior_attempts[customer]
        previous_failure_count = prior_failures[customer]
        success_rate = smoothed_success_rate(prior_successes[customer], history)

        logit = _recovery_logit(
            category=category,
            method=method,
            amount_paise=amount_paise,
            attempt_number=attempt_number,
            hour=hour,
            day_of_week=day_of_week,
            previous_failure_count=previous_failure_count,
            success_rate=success_rate,
            history=history,
            reliability=reliability,
        )
        logit += rng.gauss(0.0, 0.45)
        recovery_probability = _sigmoid(logit)
        recovered = 1 if rng.random() < recovery_probability else 0

        days_to_recovery: float | None = None
        if recovered:
            days_to_recovery = round(rng.triangular(0.05, 0.30, 6.95), 3)
            heapq.heappush(
                pending_recoveries,
                (current_time + timedelta(days=days_to_recovery), customer),
            )

        index = len(rows) + 1
        rows.append(
            {
                "observation_id": f"ml_obs_{index:06d}",
                "synthetic_payment_id": f"pay_ML{index:07d}",
                "customer_id": customer + 1,
                "failed_at": current_time.isoformat(),
                "amount_paise": int(amount_paise),
                "attempt_number": attempt_number,
                "hour_of_day": int(hour),
                "day_of_week": int(day_of_week),
                "previous_failure_count": int(previous_failure_count),
                "customer_previous_success_rate": float(success_rate),
                "customer_transaction_history": int(history),
                "payment_method": method,
                "failure_category": category,
                "days_to_recovery": days_to_recovery,
                TARGET_COLUMN: int(recovered),
                "source": SOURCE,
                "is_synthetic": True,
            }
        )

        # The current failure is part of history for later observations only.
        prior_attempts[customer] += 1
        prior_failures[customer] += 1

    if len(rows) < target_observations:
        raise RuntimeError(
            f"Simulation produced {len(rows)} observations, fewer than the requested "
            f"{target_observations}. Increase the simulation period."
        )

    return pd.DataFrame(rows, columns=list(COLUMN_ORDER))


__all__ = [
    "CATEGORICAL_FEATURES",
    "COLUMN_ORDER",
    "DATASET_VERSION",
    "MODEL_FEATURES",
    "NUMERIC_FEATURES",
    "OBSERVATION_WINDOW_DAYS",
    "SOURCE",
    "TARGET_COLUMN",
    "generate_synthetic_dataset",
]
