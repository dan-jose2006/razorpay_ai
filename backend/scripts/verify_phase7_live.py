"""Phase 7 live smoke check against a running backend on 127.0.0.1:8000.

This script changes data (it creates a prediction, diagnosis, recovery action
and audit events). Run `python -m app.seed --reset` afterwards to restore the
demo dataset.
"""

from __future__ import annotations

import sys

import httpx

BASE = "http://127.0.0.1:8000/api"
passed = 0
failed = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"PASS  {name}")
    else:
        failed += 1
        print(f"FAIL  {name} {detail}")


def main() -> int:
    client = httpx.Client(timeout=60.0)

    overview = client.get(f"{BASE}/dashboard/overview")
    analytics = client.get(f"{BASE}/analytics/overview")
    check("analytics/overview 200", analytics.status_code == 200, str(analytics.status_code))
    a = analytics.json()
    check(
        "analytics metrics match dashboard",
        overview.status_code == 200 and a["metrics"] == overview.json()["metrics"],
    )
    ml = a["ml_evaluation"]
    check("ml evaluation available", ml.get("available") is True)
    check(
        "ml model comparison present",
        {"logistic_regression", "random_forest", "gradient_boosting"}.issubset(set(ml.get("models", {}))),
    )
    check("ml selected test pr_auc present", isinstance(ml["selected_test_metrics"].get("pr_auc"), (int, float)))
    check("failure category breakdown present", len(a["failure_category_breakdown"]) > 0)
    check("recovery summary present", "recent_verified_recoveries" in a["recovery_summary"])

    settings = client.get(f"{BASE}/settings")
    check("settings 200", settings.status_code == 200, str(settings.status_code))
    s = settings.json()
    check("settings ai/payments/policy present", all(k in s for k in ("ai", "payments", "recovery_policy", "notifications", "agent", "security")))
    lowered = settings.text.lower()
    check(
        "settings exposes no secrets",
        all(token not in lowered for token in ("sk_", "gsk_", "rzp_test_", "key_secret", "webhook_secret")),
    )
    check("notifications simulated", s["notifications"]["simulated"] is True)

    # Ensure running state first.
    status = client.get(f"{BASE}/agent/status")
    check("agent status 200", status.status_code == 200, str(status.status_code))
    if status.json().get("paused"):
        client.post(f"{BASE}/agent/resume", json={"actor": "phase7.smoke"})

    txns = client.get(f"{BASE}/transactions", params={"status": "failed", "page_size": 1})
    check("failed transaction available", txns.status_code == 200 and len(txns.json()["items"]) > 0)
    txn_id = txns.json()["items"][0]["id"]

    latest_pred = client.get(f"{BASE}/predictions/{txn_id}")
    check("GET latest prediction route works", latest_pred.status_code in (200, 404), str(latest_pred.status_code))
    pred = client.post(f"{BASE}/predictions/{txn_id}")
    check("POST prediction 200", pred.status_code == 200, pred.text[:200])
    latest_pred = client.get(f"{BASE}/predictions/{txn_id}")
    check(
        "GET latest prediction matches stored id",
        latest_pred.status_code == 200 and latest_pred.json()["prediction_id"] == pred.json()["prediction_id"],
    )

    latest_diag = client.get(f"{BASE}/diagnosis/{txn_id}")
    check("GET latest diagnosis route works", latest_diag.status_code in (200, 404), str(latest_diag.status_code))
    diag = client.post(f"{BASE}/diagnosis/{txn_id}")
    check("POST diagnosis 200", diag.status_code == 200, diag.text[:200])
    latest_diag = client.get(f"{BASE}/diagnosis/{txn_id}")
    check(
        "GET latest diagnosis matches stored id",
        latest_diag.status_code == 200 and latest_diag.json()["diagnosis_id"] == diag.json()["diagnosis_id"],
    )

    pause = client.post(f"{BASE}/agent/pause", json={"actor": "phase7.smoke"})
    check("pause agent 200", pause.status_code == 200 and pause.json()["paused"] is True)
    blocked = client.post(f"{BASE}/agent/analyze/{txn_id}")
    check("analyze blocked while paused (409)", blocked.status_code == 409, str(blocked.status_code))
    rec_blocked = client.post(f"{BASE}/recovery/{txn_id}/recommend", json={"action_type": "payment_reminder"})
    check("recommendation blocked while paused (409)", rec_blocked.status_code == 409, str(rec_blocked.status_code))
    facets_paused = client.get(f"{BASE}/audit/facets")
    check(
        "audit facets include agent_paused",
        facets_paused.status_code == 200 and "agent_paused" in facets_paused.json()["event_types"],
    )
    resume = client.post(f"{BASE}/agent/resume", json={"actor": "phase7.smoke"})
    check("resume agent 200", resume.status_code == 200 and resume.json()["paused"] is False)

    rec = client.post(f"{BASE}/recovery/{txn_id}/recommend", json={"action_type": "payment_reminder"})
    check("recommend recovery 201", rec.status_code == 201, rec.text[:200])
    action = rec.json()
    action_id = action["id"]
    if action["action_status"] == "pending_approval":
        approved = client.post(
            f"{BASE}/recovery/{action_id}/approve",
            json={"approver": "phase7.smoke", "note": "smoke test approval"},
        )
        check("approve action 200", approved.status_code == 200, approved.text[:200])
    if action["action_status"] in ("pending_approval", "approved"):
        executed = client.post(f"{BASE}/recovery/{action_id}/execute", json={"actor": "phase7.smoke"})
        check("execute action 200", executed.status_code == 200, executed.text[:200])
        if executed.status_code == 200:
            check("executed action completed or blocked", executed.json()["action_status"] in ("completed", "blocked"))

    summary = client.get(f"{BASE}/recovery/summary")
    check("recovery summary 200", summary.status_code == 200, str(summary.status_code))
    check("verified recoveries list present", len(summary.json()["recent_verified_recoveries"]) > 0)
    check(
        "recovery action counts consistent",
        sum(summary.json()["counts_by_type"].values()) >= 1
        and summary.json()["completed_actions"] >= 0,
    )

    audit = client.get(f"{BASE}/audit", params={"event_type": "agent_paused", "page_size": 5})
    check("audit pause event query works", audit.status_code == 200 and audit.json()["total"] >= 1)
    facets = client.get(f"{BASE}/audit/facets")
    check(
        "audit facets populated",
        facets.status_code == 200
        and len(facets.json()["event_types"]) >= 3
        and len(facets.json()["actor_types"]) >= 1,
    )

    print(f"\nPhase 7 live check: {passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
