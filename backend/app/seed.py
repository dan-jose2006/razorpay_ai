"""Synthetic demo data generator.

All records created here are clearly labelled as synthetic:
``source = "synthetic_demo"`` and ``is_synthetic = True``.

Assumptions (kept intentionally simple and reproducible, seed=20261217):
- 220 synthetic customers, ~520 orders spread over the last 30 days.
- ~66% of orders succeed on the first attempt.
- ~11% fail once and succeed on a retry within the 7-day observation window
  (verified recoveries).
- ~10% remain pending, ~10.5% stay failed (some with a second failed attempt),
  ~1.5% are cancelled and ~1% are refunded after a success.
- Amounts are realistic INR order values stored as integer paise.
"""

from __future__ import annotations

import argparse
import random
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.audit_log import AuditLog
from app.models.base import utcnow
from app.models.batch_run import BatchRun, PromiseToPay
from app.models.checkout_event import CheckoutEvent
from app.models.customer import Customer
from app.models.payment_link import PaymentLink
from app.models.phase_features import DegradationAlert, VoiceCall
from app.models.recovery_action import RecoveryAction
from app.models.transaction import PaymentStatus, Transaction, TransactionSource
from app.models.webhook_event import WebhookEvent
from app.services.checkout_service import ensure_synthetic_checkout_events
from app.services.failure import classify_failure, default_description

RNG_SEED = 20261217
TARGET_ORDERS = 520

FIRST_NAMES = [
    "Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Sai", "Reyansh", "Ayaan", "Krishna", "Ishaan",
    "Ananya", "Diya", "Aadhya", "Saanvi", "Myra", "Anika", "Navya", "Kiara", "Ira", "Riya",
    "Rohan", "Karan", "Meera", "Priya", "Neha", "Rahul", "Nikhil", "Pooja", "Sneha", "Vikram",
]
LAST_NAMES = [
    "Sharma", "Patel", "Reddy", "Nair", "Iyer", "Gupta", "Singh", "Mehta", "Kulkarni", "Desai",
    "Joshi", "Rao", "Menon", "Kapoor", "Bansal", "Chopra", "Verma", "Yadav", "Mishra", "Pillai",
]

# (method, weight)
METHOD_WEIGHTS = [("upi", 0.52), ("card", 0.28), ("netbanking", 0.12), ("wallet", 0.08)]

AMOUNTS_PAISE = [
    9900, 14900, 19900, 24900, 29900, 49900, 79900, 99900,
    149900, 199900, 299900, 499900, 999900,
]

# (gateway failure code or None, weight)
FAILURE_CODES = [
    ("GATEWAY_ERROR", 0.18),
    ("TIMEOUT", 0.14),
    ("CARD_DECLINED", 0.16),
    ("AUTHENTICATION_ERROR", 0.10),
    ("UPI_COLLECT_EXPIRED", 0.12),
    ("CUSTOMER_ACTION_REQUIRED", 0.08),
    ("SERVER_ERROR", 0.08),
    ("INSUFFICIENT_FUNDS", 0.06),
    (None, 0.08),
]


def _weighted(rng: random.Random, pairs: list[tuple[str, float]]) -> str:
    total = sum(w for _, w in pairs)
    threshold = rng.random() * total
    upto = 0.0
    for value, weight in pairs:
        upto += weight
        if threshold <= upto:
            return value
    return pairs[-1][0]


def generate_synthetic_data(rng_seed: int = RNG_SEED, now: datetime | None = None) -> dict:
    """Return customers and transactions (not yet persisted)."""
    rng = random.Random(rng_seed)
    now = now or utcnow()

    customers: list[Customer] = []
    for i in range(220):
        first = FIRST_NAMES[i % len(FIRST_NAMES)]
        last = LAST_NAMES[(i // len(FIRST_NAMES) + i * 7) % len(LAST_NAMES)]
        customers.append(
            Customer(
                name=f"{first} {last}",
                email=f"customer{i + 1:03d}@example.test",
                notification_consent=rng.random() > 0.08,
                opted_out=rng.random() < 0.06,
                created_at=now - timedelta(days=rng.uniform(35, 90)),
                updated_at=now - timedelta(days=rng.uniform(1, 35)),
            )
        )

    transactions: list[Transaction] = []
    payment_counter = 0

    def add_attempt(
        order_id: str,
        customer: Customer,
        amount_paise: int,
        method: str,
        status: PaymentStatus,
        attempt_number: int,
        created_at: datetime,
        failure_code: str | None = None,
    ) -> Transaction:
        nonlocal payment_counter
        payment_counter += 1
        code = failure_code if status == PaymentStatus.FAILED else None
        description = (
            default_description(code) if code else ("Gateway returned no failure description" if status == PaymentStatus.FAILED else None)
        )
        txn = Transaction(
            payment_id=f"pay_SYN{payment_counter:06d}{rng.randrange(16**6):06x}",
            order_id=order_id,
            customer=customer,
            customer_id=customer.id,  # replaced after flush
            amount_paise=amount_paise,
            currency="INR",
            payment_status=status.value,
            payment_method=method,
            failure_code=code,
            failure_description=description,
            failure_category=classify_failure(code).value if status == PaymentStatus.FAILED else None,
            failure_classified_at=created_at if status == PaymentStatus.FAILED else None,
            attempt_number=attempt_number,
            source=TransactionSource.SYNTHETIC_DEMO.value,
            is_synthetic=True,
            created_at=created_at,
            updated_at=created_at,
        )
        transactions.append(txn)
        return txn

    ceiling = now - timedelta(minutes=2)

    def later(base: datetime, min_hours: float, max_hours: float) -> datetime:
        candidate = base + timedelta(hours=rng.uniform(min_hours, max_hours))
        return min(candidate, ceiling)

    for order_index in range(1, TARGET_ORDERS + 1):
        customer = rng.choice(customers)
        amount_paise = rng.choice(AMOUNTS_PAISE)
        method = _weighted(rng, METHOD_WEIGHTS)
        order_id = f"order_SYN{order_index:05d}"
        created_at = now - timedelta(days=rng.uniform(0.08, 29.8))
        roll = rng.random()

        if roll < 0.66:
            # Ordinary success on first attempt
            add_attempt(order_id, customer, amount_paise, method, PaymentStatus.SUCCEEDED, 1, created_at)
        elif roll < 0.77:
            # Failed, then recovered on a later attempt
            code = _weighted(rng, FAILURE_CODES)
            add_attempt(order_id, customer, amount_paise, method, PaymentStatus.FAILED, 1, created_at, code)
            recovered_at = later(created_at, 2, 110)
            if recovered_at <= created_at:
                recovered_at = min(created_at + timedelta(minutes=30), ceiling)
            add_attempt(order_id, customer, amount_paise, method, PaymentStatus.SUCCEEDED, 2, recovered_at)
        elif roll < 0.87:
            # Pending / awaiting customer action
            if rng.random() < 0.5:
                add_attempt(order_id, customer, amount_paise, method, PaymentStatus.PENDING, 1, created_at)
            else:
                code = _weighted(rng, FAILURE_CODES)
                add_attempt(order_id, customer, amount_paise, method, PaymentStatus.FAILED, 1, created_at, code)
                retry_at = later(created_at, 1, 8)
                if retry_at <= created_at:
                    retry_at = min(created_at + timedelta(minutes=20), ceiling)
                add_attempt(order_id, customer, amount_paise, method, PaymentStatus.PENDING, 2, retry_at)
        elif roll < 0.975:
            # Failed, possibly a second failed attempt
            code = _weighted(rng, FAILURE_CODES)
            add_attempt(order_id, customer, amount_paise, method, PaymentStatus.FAILED, 1, created_at, code)
            if rng.random() < 0.55:
                retry_at = later(created_at, 1, 20)
                if retry_at > created_at:
                    code2 = _weighted(rng, FAILURE_CODES)
                    add_attempt(order_id, customer, amount_paise, method, PaymentStatus.FAILED, 2, retry_at, code2)
        elif roll < 0.99:
            # Cancelled before payment
            add_attempt(order_id, customer, amount_paise, method, PaymentStatus.CANCELLED, 1, created_at)
        else:
            # Succeeded, then refunded
            add_attempt(order_id, customer, amount_paise, method, PaymentStatus.SUCCEEDED, 1, created_at)
            refund_at = later(created_at, 4, 48)
            if refund_at <= created_at:
                refund_at = min(created_at + timedelta(hours=1), ceiling)
            add_attempt(order_id, customer, amount_paise, method, PaymentStatus.REFUNDED, 2, refund_at)

    return {"customers": customers, "transactions": transactions}


def seed_if_empty(db: Session) -> dict:
    existing = int(db.execute(select(func.count(Transaction.id))).scalar_one())
    if existing > 0:
        return {"seeded": False, "reason": f"{existing} transactions already exist"}
    return _persist(db)


def seed_database(db: Session, force: bool = False) -> dict:
    if force:
        db.execute(delete(AuditLog))
        db.execute(delete(PaymentLink))
        db.execute(delete(PromiseToPay))
        db.execute(delete(RecoveryAction))
        db.execute(delete(CheckoutEvent))
        db.execute(delete(VoiceCall))
        db.execute(delete(DegradationAlert))
        db.execute(delete(BatchRun))
        db.execute(delete(Transaction))
        db.execute(delete(Customer))
        db.execute(delete(WebhookEvent))
        db.commit()
    else:
        existing = int(db.execute(select(func.count(Transaction.id))).scalar_one())
        if existing > 0:
            return {"seeded": False, "reason": f"{existing} transactions already exist"}
    return _persist(db)


def _persist(db: Session) -> dict:
    data = generate_synthetic_data()
    db.add_all(data["customers"])
    db.flush()  # assign customer IDs
    for txn in data["transactions"]:
        txn.customer_id = txn.customer.id
    db.add_all(data["transactions"])
    db.commit()
    checkout_sessions = ensure_synthetic_checkout_events(db)
    return {
        "seeded": True,
        "customers": len(data["customers"]),
        "orders": int(db.execute(select(func.count(func.distinct(Transaction.order_id)))).scalar_one()),
        "transactions": int(db.execute(select(func.count(Transaction.id))).scalar_one()),
        "checkout_sessions": checkout_sessions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed synthetic demo transactions")
    parser.add_argument("--reset", action="store_true", help="Delete existing demo data first")
    args = parser.parse_args()
    with SessionLocal() as db:
        result = seed_database(db, force=args.reset)
    print(result)


if __name__ == "__main__":
    main()
