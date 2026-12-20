"""Live smoke test for the Phase 4 AI diagnosis API.

Usage (backend running on 127.0.0.1:8000):
    python scripts/verify_phase4_live.py

Without GROQ_API_KEY/GROQ_MODEL the endpoint returns a clearly labelled
deterministic fallback. With credentials configured it may return Groq output.
This script mutates the development database. Re-seed after:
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


def request(method: str, path: str) -> tuple[int, dict, str]:
    req = urllib.request.Request(API + path, method=method)
    try:
        with urllib.request.urlopen(req, timeout=40) as response:
            raw = response.read().decode("utf-8")
            return response.status, json.loads(raw), raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"raw": raw}
        return exc.code, parsed, raw


def main() -> int:
    status, health, health_raw = request("GET", "/health")
    check("health returns 200", status == 200, f"status={status}")
    ai_status = health.get("ai", {})
    check("health reports AI availability", "availability" in ai_status and bool(ai_status.get("provider")))
    check(
        "health exposes no secret values",
        all(key not in health_raw.lower() for key in ("api_key", "key_secret", "webhook_secret", "password")),
    )
    groq_configured = bool(ai_status.get("configured"))

    status, failed_list, _ = request("GET", "/transactions?status=failed&page_size=5")
    failed_items = failed_list.get("items", [])
    check("failed transactions list works", status == 200 and len(failed_items) > 0)
    if not failed_items:
        print("\nNo failed transaction available to diagnose.")
        return 1
    failed_txn = failed_items[0]

    status, prediction, _ = request("POST", f"/predictions/{failed_txn['id']}")
    check("Phase 3 prediction still works", status == 200 and "recovery_probability" in prediction)

    status, body, raw = request("POST", f"/diagnosis/{failed_txn['id']}")
    check("diagnosis returns 200", status == 200, f"status={status} body={raw[:300]}")
    if status == 200:
        check("diagnosis_id is present", isinstance(body.get("diagnosis_id"), int))
        check("provider is labelled", body.get("provider") in {"groq", "deterministic_fallback"}, str(body.get("provider")))
        check("fallback flag is boolean", isinstance(body.get("fallback_used"), bool))
        check("confidence is valid", body.get("confidence") in {"low", "medium", "high"})
        check("recommended_action is valid", body.get("recommended_action") in STRATEGIES)
        check("evidence is a non-empty list", isinstance(body.get("evidence"), list) and len(body["evidence"]) > 0)
        check("reasoning is present", bool(body.get("reasoning")))
        check("requires_human_approval is boolean", isinstance(body.get("requires_human_approval"), bool))
        check("observed transaction evidence is present", body.get("observed", {}).get("transaction", {}).get("payment_id") == failed_txn["payment_id"])
        check("ML probability is included", body.get("ml_recovery_probability") is not None and 0.0 <= body["ml_recovery_probability"] <= 1.0)
        if body.get("fallback_used"):
            check("fallback is clearly labelled", body.get("provider") == "deterministic_fallback" and body.get("model_name") is None and bool(body.get("fallback_reason")))
        else:
            check("Groq output is labelled with provider and model", body.get("provider") == "groq" and bool(body.get("model_name")))
        if not groq_configured:
            check("unconfigured Groq uses fallback", body.get("fallback_used") is True and body.get("fallback_reason") == "not_configured")
        check("diagnosis contains no secrets", "api_key" not in raw.lower() and "key_secret" not in raw.lower())

    status, succeeded_list, _ = request("GET", "/transactions?status=succeeded&page_size=1")
    succeeded_items = succeeded_list.get("items", [])
    if succeeded_items:
        status, body2, _ = request("POST", f"/diagnosis/{succeeded_items[0]['id']}")
        check("non-failed transaction returns 409", status == 409, f"status={status} body={body2}")
    status, body2, _ = request("POST", "/diagnosis/99999999")
    check("missing transaction returns 404", status == 404, f"status={status} body={body2}")

    status, overview, _ = request("GET", "/dashboard/overview")
    check("dashboard overview still works", status == 200 and overview.get("metrics", {}).get("total_transactions", 0) > 0)

    total = passed + failed
    print(f"\n{passed}/{total} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
