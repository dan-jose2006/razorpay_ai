"""CSV transaction import with preview, row-level validation and deduplication.

CSV rules
---------
Required columns: payment_id, order_id, customer_email, amount, payment_status.
Optional columns: customer_name, currency, payment_method, attempt_number,
failure_code, failure_description, created_at.

- ``amount`` is in rupees (for example ``499.00``) and is stored as integer
  paise. At most two decimal places are allowed.
- ``currency`` defaults to INR. Only INR is supported.
- ``payment_status`` and ``payment_method`` accept common aliases and are
  normalized (for example ``captured`` -> ``succeeded``, ``Credit Card`` ->
  ``card``).
- ``created_at`` accepts ISO-8601. Naive values are treated as UTC.
- Duplicate payment IDs (inside the file or already in the database) are
  reported in ``duplicates`` and are not inserted twice.
- Malformed rows are reported in ``errors`` with row number and reason. Valid
  rows are still imported; nothing is dropped silently.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.base import as_utc, utcnow
from app.models.transaction import FailureCategory, PaymentStatus, Transaction, TransactionSource
from app.services.failure import classify_failure, normalize_code
from app.services.normalization import normalize_payment_method, normalize_payment_status
from app.services.recovery_service import sync_workflows_after_transaction_change
from app.services.transaction_service import (
    MAX_AMOUNT_PAISE,
    classify_failure_fields,
    create_transaction_record,
)

REQUIRED_COLUMNS: tuple[str, ...] = (
    "payment_id",
    "order_id",
    "customer_email",
    "amount",
    "payment_status",
)
OPTIONAL_COLUMNS: tuple[str, ...] = (
    "customer_name",
    "currency",
    "payment_method",
    "attempt_number",
    "failure_code",
    "failure_description",
    "created_at",
)

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000
PREVIEW_LIMIT = 50

_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_FAILURE_CODE_RE = re.compile(r"^[A-Za-z0-9_\-\.]{1,64}$")
_MAX_AMOUNT_RUPEES = Decimal(MAX_AMOUNT_PAISE) / Decimal(100)


class CsvImportFileError(ValueError):
    """File-level CSV error (cannot process any row)."""


@dataclass
class RawRow:
    row_number: int
    values: dict[str, str] | None
    length_error: str | None = None


@dataclass
class ParsedRow:
    row_number: int
    payment_id: str
    order_id: str
    customer_email: str
    customer_name: str | None
    amount_paise: int
    currency: str
    payment_status: str
    payment_method: str | None
    failure_code: str | None
    failure_description: str | None
    failure_category: str | None
    attempt_number: int
    created_at: datetime

    def preview(self) -> dict:
        return {
            "row": self.row_number,
            "payment_id": self.payment_id,
            "order_id": self.order_id,
            "customer_email": self.customer_email,
            "customer_name": self.customer_name,
            "amount_paise": self.amount_paise,
            "currency": self.currency,
            "payment_status": self.payment_status,
            "payment_method": self.payment_method,
            "failure_code": self.failure_code,
            "failure_category": self.failure_category,
            "attempt_number": self.attempt_number,
            "created_at": self.created_at,
        }


def _read_raw_rows(raw_bytes: bytes) -> list[RawRow]:
    if len(raw_bytes) > MAX_FILE_BYTES:
        raise CsvImportFileError(
            f"CSV file is too large ({len(raw_bytes)} bytes). Maximum size is {MAX_FILE_BYTES} bytes."
        )
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvImportFileError("CSV file must be UTF-8 encoded text.") from exc
    if not text.strip():
        raise CsvImportFileError("CSV file is empty.")

    reader = csv.reader(io.StringIO(text))
    try:
        raw_header = next(reader)
    except StopIteration as exc:
        raise CsvImportFileError("CSV file is empty.") from exc

    headers = [h.strip().lower() for h in raw_header]
    if not any(headers):
        raise CsvImportFileError("CSV header row is empty.")
    if len(set(headers)) != len(headers):
        duplicates = sorted({h for h in headers if headers.count(h) > 1})
        raise CsvImportFileError(f"CSV header contains duplicate columns: {', '.join(duplicates)}.")
    missing = [column for column in REQUIRED_COLUMNS if column not in headers]
    if missing:
        raise CsvImportFileError(
            f"Missing required column(s): {', '.join(missing)}. "
            f"Required columns: {', '.join(REQUIRED_COLUMNS)}."
        )

    rows: list[RawRow] = []
    for cells in reader:
        row_number = reader.line_num
        if not any(cell.strip() for cell in cells):
            continue  # ignore completely blank lines
        if len(cells) != len(headers):
            # Allow harmless extra empty cells at the end of a row.
            if len(cells) > len(headers) and all(not c.strip() for c in cells[len(headers):]):
                cells = cells[: len(headers)]
            else:
                rows.append(
                    RawRow(
                        row_number=row_number,
                        values=None,
                        length_error=(
                            f"Row has {len(cells)} column(s) but the header has {len(headers)}."
                        ),
                    )
                )
                continue
        rows.append(RawRow(row_number=row_number, values=dict(zip(headers, cells))))

    if not rows:
        raise CsvImportFileError("CSV file has no data rows.")
    if len(rows) > MAX_ROWS:
        raise CsvImportFileError(f"CSV file has {len(rows)} data rows. Maximum is {MAX_ROWS} rows.")
    return rows


def _parse_amount(value: str) -> int:
    text = value.strip().replace(",", "").replace("₹", "").replace(" ", "")
    if not text:
        raise ValueError("amount is required")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"amount '{value.strip()}' is not a valid number") from exc
    if not amount.is_finite():
        raise ValueError(f"amount '{value.strip()}' is not a valid number")
    if amount <= 0:
        raise ValueError("amount must be greater than 0")
    if amount > _MAX_AMOUNT_RUPEES:
        raise ValueError("amount is too large")
    quantized = amount.quantize(Decimal("0.01"))
    if quantized != amount:
        raise ValueError(f"amount '{value.strip()}' has more than 2 decimal places")
    paise = int(quantized * 100)
    if paise <= 0 or paise > MAX_AMOUNT_PAISE:
        raise ValueError("amount must be greater than 0 and within the allowed limit")
    return paise


def _parse_created_at(value: str, now: datetime) -> datetime:
    text = value.strip()
    if not text:
        return now
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"created_at '{value.strip()}' is not a valid ISO-8601 datetime") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    else:
        parsed = parsed.astimezone(timezone.utc)
    if parsed > now + timedelta(minutes=5):
        raise ValueError("created_at cannot be in the future")
    return parsed


def _parse_row(raw: RawRow, now: datetime) -> tuple[ParsedRow | None, str | None]:
    if raw.length_error is not None or raw.values is None:
        return None, raw.length_error or "Malformed row"
    values = {key: (value or "").strip() for key, value in raw.values.items()}
    errors: list[str] = []

    payment_id = values.get("payment_id", "")
    if not payment_id:
        errors.append("payment_id is required")
    elif not _ID_RE.match(payment_id):
        errors.append("payment_id must be 1-64 characters using letters, numbers, '_' or '-'")

    order_id = values.get("order_id", "")
    if not order_id:
        errors.append("order_id is required")
    elif not _ID_RE.match(order_id):
        errors.append("order_id must be 1-64 characters using letters, numbers, '_' or '-'")

    customer_email = values.get("customer_email", "").lower()
    if not customer_email:
        errors.append("customer_email is required")
    elif len(customer_email) > 255 or not _EMAIL_RE.match(customer_email):
        errors.append(f"customer_email '{values.get('customer_email', '')}' is not a valid email address")

    customer_name = values.get("customer_name") or None
    if customer_name is not None and len(customer_name) > 120:
        errors.append("customer_name must be at most 120 characters")

    amount_paise = 0
    try:
        amount_paise = _parse_amount(values.get("amount", ""))
    except ValueError as exc:
        errors.append(str(exc))

    currency = (values.get("currency") or "INR").upper()
    if currency != "INR":
        errors.append(f"currency '{currency}' is not supported; only INR is supported")

    payment_status = ""
    try:
        payment_status = normalize_payment_status(values.get("payment_status", ""))
    except ValueError as exc:
        errors.append(str(exc))

    payment_method: str | None = None
    try:
        payment_method = normalize_payment_method(values.get("payment_method") or None, strict=True)
    except ValueError as exc:
        errors.append(str(exc))

    attempt_text = values.get("attempt_number") or "1"
    attempt_number = 1
    try:
        attempt_number = int(attempt_text)
        if attempt_number < 1 or attempt_number > 100:
            raise ValueError
    except ValueError:
        errors.append("attempt_number must be an integer between 1 and 100")
        attempt_number = 1

    failure_code = normalize_code(values.get("failure_code") or None)
    if failure_code is not None and not _FAILURE_CODE_RE.match(failure_code):
        errors.append("failure_code must be at most 64 characters using letters, numbers, '_', '-' or '.'")

    failure_description = values.get("failure_description") or None
    if failure_description is not None and len(failure_description) > 255:
        errors.append("failure_description must be at most 255 characters")

    if payment_status and payment_status != PaymentStatus.FAILED.value and (
        failure_code is not None or failure_description is not None
    ):
        errors.append("failure_code and failure_description are only allowed when payment_status is failed")

    created_at = now
    try:
        created_at = _parse_created_at(values.get("created_at") or "", now)
    except ValueError as exc:
        errors.append(str(exc))

    if errors:
        return None, "; ".join(errors)

    failure_category: str | None = None
    if payment_status == PaymentStatus.FAILED.value:
        failure_category = classify_failure(failure_code).value

    return (
        ParsedRow(
            row_number=raw.row_number,
            payment_id=payment_id,
            order_id=order_id,
            customer_email=customer_email,
            customer_name=customer_name,
            amount_paise=amount_paise,
            currency=currency,
            payment_status=payment_status,
            payment_method=payment_method,
            failure_code=failure_code,
            failure_description=failure_description,
            failure_category=failure_category,
            attempt_number=attempt_number,
            created_at=created_at,
        ),
        None,
    )


def _existing_payment_ids(db: Session, payment_ids: list[str]) -> set[str]:
    existing: set[str] = set()
    chunk_size = 400
    for start in range(0, len(payment_ids), chunk_size):
        chunk = payment_ids[start : start + chunk_size]
        if not chunk:
            continue
        rows = db.execute(
            select(Transaction.payment_id).where(Transaction.payment_id.in_(chunk))
        ).scalars()
        existing.update(rows)
    return existing


def import_csv_transactions(db: Session, raw_bytes: bytes, *, preview: bool = False) -> dict:
    now = utcnow()
    raw_rows = _read_raw_rows(raw_bytes)

    errors: list[dict] = []
    duplicates: list[dict] = []
    candidates: list[ParsedRow] = []
    seen_in_file: dict[str, int] = {}

    for raw in raw_rows:
        parsed, error = _parse_row(raw, now)
        if error is not None or parsed is None:
            raw_payment_id = None
            if raw.values is not None:
                raw_payment_id = raw.values.get("payment_id") or None
            errors.append(
                {
                    "row": raw.row_number,
                    "payment_id": raw_payment_id,
                    "message": error or "Malformed row",
                }
            )
            continue

        if parsed.payment_id in seen_in_file:
            duplicates.append(
                {
                    "row": parsed.row_number,
                    "payment_id": parsed.payment_id,
                    "reason": f"Duplicate payment_id in CSV (first seen on row {seen_in_file[parsed.payment_id]})",
                }
            )
            continue
        seen_in_file[parsed.payment_id] = parsed.row_number
        candidates.append(parsed)

    existing_ids = _existing_payment_ids(db, [row.payment_id for row in candidates])
    final_candidates: list[ParsedRow] = []
    for candidate in candidates:
        if candidate.payment_id in existing_ids:
            duplicates.append(
                {
                    "row": candidate.row_number,
                    "payment_id": candidate.payment_id,
                    "reason": "payment_id already exists in the database",
                }
            )
            continue
        final_candidates.append(candidate)

    imported_rows = 0
    preview_rows: list[dict] = []
    if preview:
        preview_rows = [row.preview() for row in final_candidates[:PREVIEW_LIMIT]]
    else:
        for candidate in final_candidates:
            txn = create_transaction_record(
                db,
                payment_id=candidate.payment_id,
                order_id=candidate.order_id,
                customer_email=candidate.customer_email,
                customer_name=candidate.customer_name,
                amount_paise=candidate.amount_paise,
                currency=candidate.currency,
                payment_status=candidate.payment_status,
                payment_method=candidate.payment_method,
                failure_code=candidate.failure_code,
                failure_description=candidate.failure_description,
                attempt_number=candidate.attempt_number,
                created_at=candidate.created_at,
                source=TransactionSource.CSV_IMPORT.value,
                is_synthetic=False,
            )
            sync_workflows_after_transaction_change(db, txn, None, now=now)
        db.commit()
        imported_rows = len(final_candidates)

    return {
        "preview": preview,
        "total_rows": len(raw_rows),
        "valid_rows": len(final_candidates),
        "invalid_rows": len(errors),
        "duplicate_rows": len(duplicates),
        "imported_rows": imported_rows,
        "errors": errors,
        "duplicates": duplicates,
        "preview_rows": preview_rows,
    }


__all__ = [
    "CsvImportFileError",
    "OPTIONAL_COLUMNS",
    "REQUIRED_COLUMNS",
    "classify_failure_fields",
    "import_csv_transactions",
]
