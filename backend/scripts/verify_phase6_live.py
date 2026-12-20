"""Live smoke test for the Phase 6 Razorpay Test Mode API.

Usage (backend running on 127.0.0.1:8000):
    python scripts/verify_phase6_live.py

Without Razorpay credentials the backend uses the labelled mock adapter.
With Test Mode credentials it uses the real Razorpay Test Mode API.
This script mutates the development database. Re-seed after:
    python -m app.seed --reset
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

API = "http://127.0.0.1:8000/api"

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
    status, health, health_raw = request("GET", "/health")
    check("health returns 200", status == 200, f"status={status}")
    payments = health.get("payments", {})
    mode = payments.get("mode")
    check("payments mode is labelled", mode in {"mock", "razorpay_test", "razorpay_live"}, str(mode))
    check("health reports Test Mode fields", "test_mode" in payments and "payment_links_supported" in payments)
    check(
        "health exposes no secret values",
        all(key not in health_raw.lower() for key in ("key_secret", "webhook_secret", "password")),
    )
    mock_mode = mode == "mock"

    status, failed_list, _ = request("GET", "/transactions?status=failed&page_size=10")
    failed_items = failed_list.get("items", [])
    check("failed transactions available", status == 200 and len(failed_items) >= 2)
    if len(failed_items) < 2:
        print("\nNot enough failed transactions for the smoke test.")
        return 1
    txn_a, txn_b = failed_items[0], failed_items[1]

    # ---- Payment link create / duplicate / list / sync / cancel ----
    status, link_a, raw = request("POST", "/payment-links", {"transaction_id": txn_a["id"]})
    check("payment link create returns 201", status == 201, f"status={status} body={raw[:300]}")
    if status == 201:
        check("payment link is labelled with provider", link_a.get("provider") in {"razorpay", "razorpay_mock"}, str(link_a.get("provider")))
        if mock_mode:
            check("mock payment link is clearly simulated", link_a.get("is_simulated") is True and link_a.get("provider") == "razorpay_mock")
        else:
            check("Razorpay Test Mode link is not simulated", link_a.get("is_simulated") is False and link_a.get("provider") == "razorpay")
        check("payment link has amount and URL", link_a.get("amount_paise") == txn_a["amount_paise"] and bool(link_a.get("short_url")))

        status, dup, _ = request("POST", "/payment-links", {"transaction_id": txn_a["id"]})
        check("duplicate open payment link is rejected", status == 409, f"status={status}")

        status, listing, _ = request("GET", f"/payment-links?transaction_id={txn_a['id']}")
        check("payment link list works", status == 200 and listing.get("total") == 1)

        status, detail, _ = request("GET", f"/payment-links/{link_a['id']}")
        check("payment link detail works", status == 200 and detail.get("id") == link_a["id"])

        status, sync_link, raw = request("POST", f"/payment-links/{link_a['id']}/sync")
        check("payment link sync returns 200", status == 200, f"status={status} body={raw[:300]}")

        status, cancelled, raw = request("POST", f"/payment-links/{link_a['id']}/cancel", {"actor": "smoke_test"})
        check("payment link cancel returns 200", status == 200 and cancelled.get("status") == "cancelled", f"status={status} body={raw[:300]}")

    # ---- Payment link paid webhook (mock path when no webhook secret) ----
    status, link_b, raw = request("POST", "/payment-links", {"transaction_id": txn_b["id"]})
    check("second payment link create returns 201", status == 201, f"status={status} body={raw[:300]}")
    if status == 201:
        new_payment_id = f"pay_LIVE{int(time.time())}"
        webhook_payload = {
            "id": f"evt_LIVE_LINK_{int(time.time())}",
            "entity": "event",
            "event": "payment_link.paid",
            "payload": {
                "payment_link": {
                    "entity": {
                        "id": link_b["provider_link_id"],
                        "entity": "payment_link",
                        "reference_id": txn_b["order_id"],
                        "status": "paid",
                    }
                },
                "payment": {
                    "entity": {
                        "id": new_payment_id,
                        "entity": "payment",
                        "amount": txn_b["amount_paise"],
                        "currency": "INR",
                        "status": "captured",
                        "order_id": txn_b["order_id"],
                        "method": "upi",
                        "email": "smoke.buyer@example.test",
                        "created_at": int(time.time()),
                    }
                },
            },
        }
        status, wh, raw = request("POST", "/webhooks/razorpay", webhook_payload)
        check(
            "payment_link.paid webhook is processed",
            status == 200 and wh.get("processing_status") == "processed" and wh.get("payment_link_id") == link_b["provider_link_id"],
            f"status={status} body={raw[:300]}",
        )
        if wh.get("signature_verified") is False:
            check("unsigned webhook uses labelled mock path", wh.get("provider") == "razorpay_mock")
        else:
            check("signed webhook is verified", wh.get("provider") == "razorpay" and wh.get("signature_verified") is True)

        status, order, _ = request("GET", f"/orders/{txn_b['order_id']}")
        check("webhook verifies the new successful payment attempt", status == 200 and order.get("recovered") is True)
        status, link_after, _ = request("GET", f"/payment-links/{link_b['id']}")
        check("payment link is marked paid", status == 200 and link_after.get("status") == "paid" and link_after.get("payment_id") == new_payment_id)

        status, dup_wh, _ = request("POST", "/webhooks/razorpay", webhook_payload)
        check(
            "duplicate payment_link.paid webhook is ignored",
            status == 200 and dup_wh.get("duplicate") is True,
            f"status={status} body={dup_wh}",
        )

        status, again_link, _ = request("POST", "/payment-links", {"transaction_id": txn_b["id"]})
        check("no new link for a recovered order", status == 409, f"status={status}")

    # ---- Single transaction sync ----
    status, sync_one, raw = request("POST", f"/payments/{txn_a['id']}/sync")
    check("single payment sync returns 200", status == 200, f"status={status} body={raw[:300]}")
    if status == 200:
        if mock_mode:
            check("mock sync changes no status", sync_one.get("applied") is False and sync_one.get("verified") is False and sync_one.get("mode") == "mock")
        else:
            check("Test Mode sync is verified", sync_one.get("verified") is True and sync_one.get("mode") == "razorpay_test")
            check("sync reports authoritative provider status", sync_one.get("provider_status") is not None)

    # ---- Full sync ----
    status, full, raw = request("POST", "/payments/sync", {"count": 10})
    check("full sync returns 200", status == 200, f"status={status} body={raw[:300]}")
    if status == 200:
        if mock_mode:
            check("mock full sync reports missing credentials", full.get("configured") is False and full.get("fetched") == 0 and full.get("applied") is False)
        else:
            check("Test Mode full sync applied", full.get("configured") is True and full.get("applied") is True)

    # ---- Validation and audit ----
    status, _, _ = request("POST", "/payment-links", {})
    check("payment link without target returns 422", status == 422, f"status={status}")
    status, _, _ = request("GET", "/payment-links/99999999")
    check("missing payment link returns 404", status == 404, f"status={status}")
    status, _, _ = request("POST", "/payments/sync", {"count": 0})
    check("invalid sync count returns 422", status == 422, f"status={status}")
    status, _, _ = request("POST", "/payments/99999999/sync")
    check("sync on missing transaction returns 404", status == 404, f"status={status}")

    status, audit, _ = request("GET", f"/audit?transaction_id={txn_a['id']}&page_size=50")
    events_a = {item.get("event_type") for item in audit.get("items", [])} if status == 200 else set()
    check("audit contains payment link events", status == 200 and "payment_link_created" in events_a, str(events_a))
    check("audit contains sync skip/events", bool(events_a & {"rakorpay_sync_skipped", "razorpay_sync_skipped", "razorpay_payment_synced", "payment_link_synced"}), str(events_a))

    status, overview, _ = request("GET", "/dashboard/overview")
    check("dashboard overview still works", status == 200 and overview.get("metrics", {}).get("total_transactions", 0) > 0)

    total = passed + failed
    print(f"\n{passed}/{total} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
