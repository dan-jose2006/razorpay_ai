"""Live smoke test for the Phase 3 ML prediction API.

Usage (backend running on 127.0.0.1:8000, model trained with `python -m app.ml.train`):
    python scripts/verify_phase3_live.py

This script creates prediction rows in the development database. Re-seed after:
    python -m app.seed --reset
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "http://127.0.0.1:8000/api"
BACKEND_DIR = Path(__file__).resolve().parents[1]
METADATA_PATH = BACKEND_DIR / "ml_artifacts" / "model_metadata.json"
MODEL_FEATURES = {
    "amount_paise",
    "attempt_number",
    "hour_of_day",
    "day_of_week",
    "previous_failure_count",
    "customer_previous_success_rate",
    "customer_transaction_history",
    "payment_method",
    "failure_category",
}
STRATEGIES = {
    "payment_reminder",
    "checkout_abandonment_recovery",
    "retry_recommendation",
    "customer_support_escalation",
    "stop_recovery",
}

passed = 0
failed = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"OK   {name}")
    else:
        failed += 1
        print(f"FAIL {name} {detail}".rstrip())


def request(method: str, path: str) -> tuple[int, dict]:
    req = urllib.request.Request(API + path, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"raw": raw.decode(errors="replace")}
        return exc.code, parsed


def main() -> int:
    status, health = request("GET", "/health")
    check("health returns 200", status == 200, f"status={status}")
    check("health status is ok", health.get("status") == "ok", str(health))

    status, overview = request("GET", "/dashboard/overview")
    check("dashboard overview still works", status == 200 and overview.get("metrics", {}).get("total_transactions", 0) > 0)

    status, failed_list = request("GET", "/transactions?status=failed&page_size=5")
    failed_items = failed_list.get("items", [])
    check("failed transactions list works", status == 200 and len(failed_items) > 0)
    if not failed_items:
        print("\nNo failed transaction available to score.")
        return 1
    failed_txn = failed_items[0]

    status, succeeded_list = request("GET", "/transactions?status=succeeded&page_size=1")
    succeeded_items = succeeded_list.get("items", [])
    check("succeeded transactions list works", status == 200 and len(succeeded_items) > 0)

    status, detail = request("GET", f"/transactions/{failed_txn['id']}")
    check("Phase 2 transaction detail still works", status == 200 and "attempts" in detail)
    status, order = request("GET", f"/orders/{failed_txn['order_id']}")
    check("Phase 2 order endpoint still works", status == 200 and order.get("order_id") == failed_txn["order_id"])

    metadata = json.loads(METADATA_PATH.read_text(encoding="utf-8"))
    status, first = request("POST", f"/predictions/{failed_txn['id']}")
    check("prediction returns 200", status == 200, f"status={status} body={first}")
    if status == 200:
        probability = first.get("recovery_probability")
        check("probability is in [0, 1]", isinstance(probability, (int, float)) and 0.0 <= probability <= 1.0, str(probability))
        check("risk_category is valid", first.get("risk_category") in {"low", "medium", "high"}, str(first.get("risk_category")))
        check("model_version matches metadata", first.get("model_version") == metadata.get("model_version"), str(first.get("model_version")))
        check("recommended_strategy is valid", first.get("recommended_strategy") in STRATEGIES, str(first.get("recommended_strategy")))
        check("prediction_timestamp is present", bool(first.get("prediction_timestamp")))
        snapshot = first.get("feature_snapshot", {})
        check("feature snapshot contains all model features", set(snapshot.get("model_features", {})) == MODEL_FEATURES)
        check("feature snapshot contains no target", "recovered_within_window" not in snapshot.get("model_features", {}))
        check("prediction_id is present", isinstance(first.get("prediction_id"), int))

        status, second = request("POST", f"/predictions/{failed_txn['id']}")
        check("repeat prediction returns 200", status == 200)
        if status == 200:
            check("repeat prediction gives the same probability", second.get("recovery_probability") == probability)
            check("repeat prediction stores a new row", second.get("prediction_id") != first.get("prediction_id"))

    if succeeded_items:
        status, body = request("POST", f"/predictions/{succeeded_items[0]['id']}")
        check("non-failed transaction returns 409", status == 409, f"status={status} body={body}")
    status, body = request("POST", "/predictions/99999999")
    check("missing transaction returns 404", status == 404, f"status={status} body={body}")

    total = passed + failed
    print(f"\n{passed}/{total} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
