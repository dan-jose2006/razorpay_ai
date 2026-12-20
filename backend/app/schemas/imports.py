"""CSV import response schemas."""

from datetime import datetime

from pydantic import BaseModel


class ImportRowError(BaseModel):
    row: int
    payment_id: str | None = None
    message: str


class ImportDuplicate(BaseModel):
    row: int
    payment_id: str
    reason: str


class ImportPreviewRow(BaseModel):
    row: int
    payment_id: str
    order_id: str
    customer_email: str
    customer_name: str | None
    amount_paise: int
    currency: str
    payment_status: str
    payment_method: str | None
    failure_code: str | None
    failure_category: str | None
    attempt_number: int
    created_at: datetime


class CsvImportResult(BaseModel):
    preview: bool
    total_rows: int
    valid_rows: int
    invalid_rows: int
    duplicate_rows: int
    imported_rows: int
    errors: list[ImportRowError]
    duplicates: list[ImportDuplicate]
    preview_rows: list[ImportPreviewRow]
