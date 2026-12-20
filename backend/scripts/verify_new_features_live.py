"""Live verification for the five new feature phases against a running API.

Run with the backend on http://127.0.0.1:8000. Re-seed afterwards:
    python scripts/verify_new_features_live.py
    python -m app.seed --reset
"""

from __future__ import annotations

import sys

import httpx

BASE = "http://127.0.0.1:8000/api"


def main() -> int:
    results: list[tuple[str, bool, str]] = []
    client = httpx.Client(timeout=60.0)

    def check(name: str, condition: bool, detail: str = "") -> None:
        results.append((name, condition, detail))

    health = client.get(f"{BASE}/health")
    check("health", health.status_code == 200, health.text[:80])
    mode = health.json()["payments"]["mode"]
    check("payment mode reported", mode in ("mock", "razorpay_test", "razorpay_live"), mode)

    # Phase 1: checkout abandonment
    checkout = client.get(f"{BASE}/checkout/summary")
    check("checkout summary", checkout.status_code == 200, str(checkout.status_code))
    cbody = checkout.json()
    check("synthetic checkout sessions seeded", cbody["total_dropped"] >= 6, str(cbody["total_dropped"]))
    check("checkout holdout tracked", cbody["holdout_count"] >= 1, str(cbody["holdout_count"]))
    timeline = client.get(f"{BASE}/orders/order_CHK_001/timeline")
    check("checkout timeline entries", timeline.status_code == 200 and bool(timeline.json()["steps"]), str(timeline.status_code))

    # Phase 2: degradation detector
    inject = client.post(f"{BASE}/degradation/inject", json={"method": "netbanking"})
    check("degradation inject", inject.status_code == 200, inject.text[:120])
    if inject.status_code == 200:
        check("degradation alert created", len(inject.json()["created"]) == 1, str(len(inject.json()["created"])))
    status = client.get(f"{BASE}/degradation/status")
    check("degradation status active alert", status.status_code == 200 and len(status.json()["active_alerts"]) >= 1, str(status.status_code))
    cleared = client.post(
        f"{BASE}/degradation/override",
        json={"action": "clear", "method": "netbanking", "reason": "live verify"},
    )
    check("degradation manual override", cleared.status_code == 200, cleared.text[:100])

    # Phase 3: simulated voice
    voice = client.get(f"{BASE}/voice/summary")
    check("voice summary simulated", voice.status_code == 200 and voice.json()["is_simulated"] is True, str(voice.status_code))
    target = voice.json()["sample_targets"][0]["transaction_id"] if voice.status_code == 200 and voice.json()["sample_targets"] else None
    if target is not None:
        script = client.get(f"{BASE}/voice/script", params={"transaction_id": target, "language": "hinglish"})
        check("voice script guardrails", script.status_code == 200 and script.json()["guardrails"]["compliant"] is True, str(script.status_code))

    # Phase 4/5: batch, PDF, audit chain
    batch = client.post(f"{BASE}/batch/run", json={"size": 500, "seed": 42, "holdout_rate": 0.1, "profile": "demo"})
    check("batch run", batch.status_code == 200, batch.text[:120])
    batch_id = None
    if batch.status_code == 200:
        bbody = batch.json()
        batch_id = bbody.get("id")
        check("batch incremental lift computed", bbody["incremental_recovery_lift_percent"] > 0, str(bbody["incremental_recovery_lift_percent"]))
        check("batch audit chain verified", bbody["audit_chain"]["verified"] is True, str(bbody["audit_chain"]))
    if batch_id is not None:
        pdf = client.get(f"{BASE}/batch/{batch_id}/pdf")
        check("pdf summary", pdf.status_code == 200 and pdf.content.startswith(b"%PDF-1.4"), str(pdf.status_code))
    audit = client.get(f"{BASE}/audit/verify")
    check("audit chain verify endpoint", audit.status_code == 200 and audit.json()["verified"] is True, audit.text[:120])

    passed = sum(1 for _, ok, _ in results if ok)
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name}  ({detail})")
    print(f"\n{passed}/{len(results)} checks passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
