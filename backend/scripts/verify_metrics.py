"""Independently verify dashboard metrics against raw SQL.

Usage (backend running on 127.0.0.1:8000):
    python scripts/verify_metrics.py

Works with the SQLite fallback database only. Exits non-zero on mismatch.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import urllib.request
from pathlib import Path

DB_PATH = Path(__file__).resolve().parents[1] / "recoverai.db"
API_URL = "http://127.0.0.1:8000/api/dashboard/overview"
WINDOW_DAYS = 7


def raw_sql_metrics() -> dict:
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    total_attempts = cur.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    total_orders = cur.execute("SELECT COUNT(DISTINCT order_id) FROM transactions").fetchone()[0]

    latest_cte = """
    WITH ranked AS (
      SELECT t.*,
             ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY created_at DESC, id DESC) AS rn,
             MAX(CASE WHEN payment_status = 'succeeded' THEN 1 ELSE 0 END) OVER (PARTITION BY order_id) AS has_succ
      FROM transactions t
    )
    """
    at_risk = cur.execute(
        latest_cte
        + "SELECT COALESCE(SUM(amount_paise), 0) FROM ranked WHERE rn = 1 AND has_succ = 0 "
        "AND payment_status IN ('failed', 'pending', 'created')"
    ).fetchone()[0]
    at_risk_orders = cur.execute(
        latest_cte
        + "SELECT COUNT(*) FROM ranked WHERE rn = 1 AND has_succ = 0 "
        "AND payment_status IN ('failed', 'pending', 'created')"
    ).fetchone()[0]

    orders = cur.execute(
        """
        SELECT t.order_id,
               (SELECT amount_paise FROM transactions t2 WHERE t2.order_id = t.order_id
                ORDER BY created_at DESC, id DESC LIMIT 1) AS latest_amount,
               MIN(CASE WHEN payment_status = 'failed' THEN created_at END) AS first_fail,
               MIN(CASE WHEN payment_status = 'succeeded' THEN created_at END) AS first_succ
        FROM transactions t
        GROUP BY t.order_id
        """
    ).fetchall()

    recovered_amount = 0
    recovered_in_window = 0
    expired_failures = 0
    unresolved = 0
    for _order_id, latest_amount, first_fail, first_succ in orders:
        recovered = first_fail is not None and first_succ is not None and first_succ >= first_fail
        if recovered:
            recovered_amount += latest_amount
        if first_fail is None:
            continue
        age_days = cur.execute(
            "SELECT julianday('now') - julianday(?)", (first_fail,)
        ).fetchone()[0]
        if recovered:
            delta_days = cur.execute(
                "SELECT julianday(?) - julianday(?)", (first_succ, first_fail)
            ).fetchone()[0]
            if delta_days <= WINDOW_DAYS:
                recovered_in_window += 1
            else:
                expired_failures += 1
        elif age_days > WINDOW_DAYS:
            expired_failures += 1
        else:
            unresolved += 1

    completed = recovered_in_window + expired_failures
    recovery_rate = round(recovered_in_window / completed * 100, 2) if completed else 0.0
    con.close()
    return {
        "total_transactions": total_attempts,
        "total_orders": total_orders,
        "revenue_at_risk_paise": at_risk,
        "at_risk_orders": at_risk_orders,
        "verified_recovered_revenue_paise": recovered_amount,
        "recovered_in_window_orders": recovered_in_window,
        "completed_failed_orders": completed,
        "unresolved_failed_orders": unresolved,
        "recovery_rate_percent": recovery_rate,
    }


def main() -> int:
    with urllib.request.urlopen(API_URL, timeout=10) as response:
        api = json.load(response)["metrics"]
    sql = raw_sql_metrics()

    mismatches = 0
    for key, expected in sql.items():
        actual = api[key]
        match = abs(actual - expected) < 1e-6 if isinstance(expected, float) else actual == expected
        print(f"{'OK  ' if match else 'FAIL'} {key}: api={actual} sql={expected}")
        mismatches += 0 if match else 1

    print(f"\n{'ALL MATCH' if mismatches == 0 else str(mismatches) + ' MISMATCH(ES)'}")
    return 1 if mismatches else 0


if __name__ == "__main__":
    sys.exit(main())
