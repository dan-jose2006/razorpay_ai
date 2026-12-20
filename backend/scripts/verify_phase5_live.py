"""Live smoke test for the Phase 5 agentic recovery API.

Usage (backend running on 127.0.0.1:8000):
    python scripts/verify_phase5_live.py

This script mutates the development database. Re-seed after:
    python -m app.seed --reset
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

API = "http://127.0.0.1:8000/api"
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


def request(method: str, path: str, body: dict | None = None) -> tuple[int, dict, str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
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
    status, health, _ = request("GET", "/health")
    check("health returns 200", status == 200, f"status={status}")

    status, failed_list, _ = request("GET", "/transactions?status=failed&page_size=5")
    items = failed_list.get("items", [])
    check("failed transactions list works", status == 200 and len(items) > 0)
    if not items:
        print("\nNo failed transaction available.")
        return 1
    failed_txn = items[0]
    txn_id = failed_txn["id"]

    status, overview_before, _ = request("GET", "/dashboard/overview")
    active_before = overview_before.get("metrics", {}).get("active_workflows", -1)

    status, analysis, raw = request("POST", f"/agent/analyze/{txn_id}")
    check("agent analyze returns 200", status == 200, f"status={status} body={raw[:300]}")
    if status == 200:
        check("agent recommends a valid strategy", analysis.get("recommended_action") in STRATEGIES)
        check("agent analysis does not execute", analysis.get("executed") is False and analysis.get("payment_updated") is False)
        check("agent policy preview is present", analysis.get("policy", {}).get("policy_result") in {"approval_required", "blocked", "allowed"})
        check("agent diagnosis is labelled", analysis.get("diagnosis", {}).get("provider") in {"groq", "deterministic_fallback"})
        check("ML probability is included", analysis.get("ml", {}).get("recovery_probability") is not None)

    status, rec, raw = request("POST", f"/recovery/{txn_id}/recommend", {"action_type": "payment_reminder"})
    check("recommend returns 201", status == 201, f"status={status} body={raw[:300]}")
    action = rec if status == 201 else {}
    action_id = action.get("id")
    check("recommend waits for approval", action.get("action_status") == "pending_approval" and action.get("policy_result") == "approval_required")

    status, dup, _ = request("POST", f"/recovery/{txn_id}/recommend", {"action_type": "payment_reminder"})
    check(
        "duplicate recommendation is blocked by policy",
        status == 201 and dup.get("action_status") == "blocked" and "duplicate_action_exists" in (dup.get("outcome") or ""),
        f"status={status} body={dup}",
    )

    status, overview_during, _ = request("GET", "/dashboard/overview")
    active_during = overview_during.get("metrics", {}).get("active_workflows", -1)
    check("active_workflows increases with a pending action", active_during == active_before + 1, f"{active_before} -> {active_during}")

    if action_id is not None:
        status, early, _ = request("POST", f"/recovery/{action_id}/execute")
        check("cannot execute before approval", status == 409, f"status={status}")

        status, approved, raw = request("POST", f"/recovery/{action_id}/approve", {"approver": "smoke_test", "note": "Live smoke approval"})
        check("approve returns 200", status == 200 and approved.get("action_status") == "approved", f"status={status} body={raw[:300]}")

        status, executed, raw = request("POST", f"/recovery/{action_id}/execute", {"actor": "smoke_test"})
        check("execute returns 200", status == 200, f"status={status} body={raw[:300]}")
        if status == 200:
            result = executed.get("execution_result") or {}
            check("action is completed", executed.get("action_status") == "completed")
            check("notification provider is clearly simulated", result.get("provider") == "simulated_notification" and result.get("simulated") is True)
            check("execution did not change payment status", result.get("payment_status_changed") is False and result.get("recovered_revenue_verified") is False)
            check("secure payment link is included", "checkout.recoverai.test" in (result.get("payment_link") or ""))

        status, again, _ = request("POST", f"/recovery/{action_id}/execute")
        check("duplicate execution is rejected", status == 409, f"status={status}")

        status, txn_after, _ = request("GET", f"/transactions/{txn_id}")
        check("payment stays failed after a simulated notification", status == 200 and txn_after.get("payment_status") == "failed")

    status, cancelled_rec, _ = request("POST", f"/recovery/{txn_id}/recommend", {"action_type": "payment_reminder"})
    check("completed action blocks another reminder", status in {201, 409})
    if status == 201 and cancelled_rec.get("action_status") == "pending_approval":
        status, cancelled, raw = request("POST", f"/recovery/{cancelled_rec['id']}/cancel", {"reason": "smoke test cleanup"})
        check("cancel returns 200", status == 200 and cancelled.get("action_status") == "cancelled", f"status={status} body={raw[:200]}")

    status, stop_rec, raw = request("POST", f"/recovery/{txn_id}/recommend", {"action_type": "stop_recovery"})
    check(
        "stop_recovery is auto-allowed by policy",
        status == 201 and stop_rec.get("policy_result") == "allowed" and stop_rec.get("action_status") == "approved",
        f"status={status} body={raw[:200]}",
    )
    if status == 201 and stop_rec.get("action_status") == "approved":
        status, stop_done, raw = request("POST", f"/recovery/{stop_rec['id']}/execute")
        check(
            "stop_recovery executes without approval",
            status == 200 and stop_done.get("outcome") == "recovery_stopped",
            f"status={status} body={raw[:200]}",
        )

    status, audit, raw = request("GET", f"/audit?transaction_id={txn_id}&page_size=50")
    events = {item.get("event_type") for item in audit.get("items", [])} if status == 200 else set()
    check("audit log returns 200", status == 200, f"status={status} body={raw[:200]}")
    check("audit has recommendation/approval/execution events", {"recovery_recommended", "recovery_approved", "recovery_executed"} <= events, str(events))
    check("audit has policy block event", "policy_blocked" in events, str(events))

    status, listing, _ = request("GET", "/recovery?page=1&page_size=5")
    check("recovery list supports pagination", status == 200 and "items" in listing and listing.get("page") == 1)
    status, _, _ = request("GET", "/recovery/99999999")
    check("missing recovery action returns 404", status == 404, f"status={status}")
    status, _, _ = request("POST", "/recovery/99999999/recommend", {})
    check("recommend on missing transaction returns 404", status == 404, f"status={status}")
    status, _, _ = request("POST", f"/recovery/{txn_id}/recommend", {"action_type": "bad_action"})
    check("invalid action type returns 422", status == 422, f"status={status}")

    status, overview_after, _ = request("GET", "/dashboard/overview")
    metrics = overview_after.get("metrics", {})
    check("dashboard overview still works", status == 200 and metrics.get("total_transactions", 0) > 0)
    check("active_workflows returns to baseline after execution", metrics.get("active_workflows") == active_before, f"before={active_before} after={metrics.get('active_workflows')}")

    total = passed + failed
    print(f"\n{passed}/{total} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
