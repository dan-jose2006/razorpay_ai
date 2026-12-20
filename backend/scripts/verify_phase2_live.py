"""Live Phase 2 smoke test against a running backend.

Usage (from backend/):
    python scripts/verify_phase2_live.py

This script writes test records to the configured database. Run
``python -m app.seed --reset`` afterwards to restore clean demo data.
"""

from __future__ import annotations

import sys
import time
import uuid

import httpx

BASE = "http://127.0.0.1:8000/api"
client = httpx.Client(timeout=20.0)
run = uuid.uuid4().hex[:6]
failures = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global failures
    if not condition:
        failures += 1
    suffix = "" if condition or not detail else f" — {detail[:500]}"
    print(f"{'OK  ' if condition else 'FAIL'} {name}{suffix}")


# --- Health ---
res = client.get(f"{BASE}/health")
check("GET /api/health -> 200", res.status_code == 200, res.text)

# --- Create transaction + state validation ---
payment_id = f"pay_LIVE_{run}"
order_id = f"order_LIVE_{run}"
create_payload = {
    "payment_id": payment_id,
    "order_id": order_id,
    "customer_email": f"live.{run}@example.test",
    "customer_name": "Live Check",
    "amount_paise": 49900,
    "currency": "INR",
    "payment_status": "failed",
    "payment_method": "UPI",
    "failure_code": "gateway_error",
    "failure_description": "Gateway returned a temporary error",
    "attempt_number": 1,
}
res = client.post(f"{BASE}/transactions", json=create_payload)
check("POST /api/transactions -> 201", res.status_code == 201, res.text)
created = res.json() if res.status_code == 201 else {}
txn_id = created.get("id")
check(
    "created transaction classified deterministically",
    created.get("failure_category") == "temporary_gateway_issue"
    and created.get("failure_code") == "GATEWAY_ERROR"
    and created.get("failure_classified_at") is not None
    and created.get("payment_method") == "upi"
    and created.get("source") == "manual",
    str(created),
)

res = client.post(f"{BASE}/transactions", json=create_payload)
check("POST duplicate payment_id -> 409", res.status_code == 409, res.text)

res = client.patch(f"{BASE}/transactions/{txn_id}", json={"payment_status": "succeeded"})
check("PATCH failed -> succeeded blocked (409)", res.status_code == 409, res.text)

res = client.patch(f"{BASE}/transactions/{txn_id}", json={"payment_status": "cancelled"})
check(
    "PATCH failed -> cancelled allowed (200)",
    res.status_code == 200 and res.json().get("payment_status") == "cancelled",
    res.text,
)

res = client.get(f"{BASE}/orders/{order_id}")
order_body = res.json() if res.status_code == 200 else {}
check(
    "GET /api/orders/{order_id} groups attempts",
    res.status_code == 200 and order_body.get("attempts_count") == 1,
    res.text,
)

# --- CSV preview, import, duplicates, malformed rows ---
header = (
    "payment_id,order_id,customer_email,customer_name,amount,currency,"
    "payment_method,payment_status,failure_code,failure_description,attempt_number,created_at"
)
csv_text = "\n".join(
    [
        header,
        f"pay_LCSV_{run}_A,order_LCSV_{run}_A,alice@example.test,Alice,499.00,INR,Credit Card,captured,,,1,2026-12-10T10:00:00Z",
        f"pay_LCSV_{run}_B,order_LCSV_{run}_B,bob@example.test,Bob,abc,INR,upi,failed,,,1,2026-12-10T10:00:00Z",
        f"pay_LCSV_{run}_A,order_LCSV_{run}_C,carol@example.test,Carol,100.00,INR,upi,succeeded,,,1,2026-12-10T10:00:00Z",
    ]
) + "\n"
csv_bytes = csv_text.encode("utf-8")

res = client.post(
    f"{BASE}/transactions/import",
    params={"preview": "true"},
    files={"file": ("live.csv", csv_bytes, "text/csv")},
)
preview = res.json() if res.status_code == 200 else {}
check(
    "CSV preview -> 200 with 1 valid, 1 invalid, 1 duplicate, 0 imported",
    res.status_code == 200
    and preview.get("valid_rows") == 1
    and preview.get("invalid_rows") == 1
    and preview.get("duplicate_rows") == 1
    and preview.get("imported_rows") == 0,
    res.text,
)
res = client.get(f"{BASE}/transactions", params={"search": f"pay_LCSV_{run}_A"})
check("CSV preview wrote nothing", res.status_code == 200 and res.json().get("total") == 0, res.text)

res = client.post(
    f"{BASE}/transactions/import",
    params={"preview": "false"},
    files={"file": ("live.csv", csv_bytes, "text/csv")},
)
imported = res.json() if res.status_code == 200 else {}
check(
    "CSV import -> 1 imported, malformed row reported, duplicate reported",
    res.status_code == 200
    and imported.get("imported_rows") == 1
    and imported.get("invalid_rows") == 1
    and imported.get("duplicate_rows") == 1
    and len(imported.get("errors", [])) == 1
    and imported["errors"][0].get("row") == 3,
    res.text,
)

res = client.post(
    f"{BASE}/transactions/import",
    params={"preview": "false"},
    files={"file": ("live.csv", csv_bytes, "text/csv")},
)
reimported = res.json() if res.status_code == 200 else {}
check(
    "CSV re-import -> no duplicate inserts",
    res.status_code == 200
    and reimported.get("imported_rows") == 0
    and reimported.get("duplicate_rows") == 2
    and reimported.get("invalid_rows") == 1,
    res.text,
)

res = client.get(f"{BASE}/transactions", params={"search": f"pay_LCSV_{run}_A"})
csv_items = res.json().get("items", []) if res.status_code == 200 else []
check(
    "CSV imported transaction has source csv_import",
    len(csv_items) == 1
    and csv_items[0].get("source") == "csv_import"
    and csv_items[0].get("is_synthetic") is False
    and csv_items[0].get("payment_status") == "succeeded",
    str(csv_items),
)

# --- Webhook processing + duplicate ---
event_payload = {
    "id": f"evt_LIVE_{run}",
    "entity": "event",
    "event": "payment.failed",
    "payload": {
        "payment": {
            "entity": {
                "id": f"pay_LWH_{run}",
                "entity": "payment",
                "amount": 75000,
                "currency": "INR",
                "status": "failed",
                "order_id": f"order_LWH_{run}",
                "method": "upi",
                "error_code": "GATEWAY_ERROR",
                "error_description": "Temporary gateway failure",
                "email": "webhook.live@example.test",
                "created_at": int(time.time()) - 60,
            }
        }
    },
}
res = client.post(f"{BASE}/webhooks/razorpay", json=event_payload)
webhook_first = res.json() if res.status_code == 200 else {}
check(
    "webhook first delivery processed (mock mode, labelled synthetic)",
    res.status_code == 200
    and webhook_first.get("processing_status") == "processed"
    and webhook_first.get("duplicate") is False
    and webhook_first.get("signature_verified") is False
    and webhook_first.get("provider") == "razorpay_mock",
    res.text,
)
res = client.post(f"{BASE}/webhooks/razorpay", json=event_payload)
webhook_second = res.json() if res.status_code == 200 else {}
check(
    "webhook duplicate delivery ignored",
    res.status_code == 200
    and webhook_second.get("duplicate") is True
    and webhook_second.get("processing_status") == "processed",
    res.text,
)
webhook_txn_id = webhook_first.get("transaction_id")
res = client.get(f"{BASE}/transactions/{webhook_txn_id}")
detail = res.json() if res.status_code == 200 else {}
check(
    "webhook transaction detail + attempt history",
    res.status_code == 200
    and detail.get("source") == "razorpay_mock"
    and detail.get("is_synthetic") is True
    and detail.get("failure_category") == "temporary_gateway_issue"
    and len(detail.get("attempts", [])) == 1
    and detail.get("order", {}).get("attempts_count") == 1,
    res.text,
)

# --- List filters, sorting, facets ---
res = client.get(
    f"{BASE}/transactions",
    params={
        "failure_category": "temporary_gateway_issue",
        "status": "failed",
        "sort_by": "amount_paise",
        "sort_order": "desc",
        "page_size": 10,
    },
)
listing = res.json() if res.status_code == 200 else {}
amounts = [item["amount_paise"] for item in listing.get("items", [])]
check(
    "GET /api/transactions filter + sort",
    res.status_code == 200
    and listing.get("total", 0) > 0
    and all(item["failure_category"] == "temporary_gateway_issue" for item in listing.get("items", []))
    and amounts == sorted(amounts, reverse=True),
    res.text,
)
res = client.get(f"{BASE}/transactions", params={"date_from": "2026-12-10", "date_to": "2026-12-10"})
check("date filter accepts ISO dates", res.status_code == 200, res.text)
res = client.get(f"{BASE}/transactions/facets")
facets = res.json() if res.status_code == 200 else {}
check(
    "GET /api/transactions/facets includes new sources",
    res.status_code == 200
    and "manual" in facets.get("sources", [])
    and "razorpay_mock" in facets.get("sources", [])
    and "csv_import" in facets.get("sources", []),
    res.text,
)

print(f"\n{'ALL LIVE CHECKS PASSED' if failures == 0 else str(failures) + ' LIVE CHECK(S) FAILED'}")
sys.exit(1 if failures else 0)
