"""Transaction management endpoints.

Phase 1 endpoints are preserved. Phase 2 adds creation, state-validated
updates, sorting, failure-category and date filters, facets, CSV import and
order-level summary in the detail response.
"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.security import AuthPrincipal, require_role
from app.models.base import as_utc
from app.models.customer import Customer
from app.models.transaction import FailureCategory, PaymentStatus, Transaction, TransactionSource
from app.schemas.imports import CsvImportResult
from app.schemas.transaction import (
    OrderSummary,
    TransactionCreate,
    TransactionDetail,
    TransactionFacets,
    TransactionListResponse,
    TransactionOut,
    TransactionUpdate,
)
from app.services.csv_import import (
    MAX_FILE_BYTES,
    CsvImportFileError,
    import_csv_transactions,
)
from app.services.metrics import build_obligations, is_at_risk_obligation
from app.services.normalization import SUPPORTED_METHODS, SUPPORTED_STATUSES
from app.services.recovery_service import sync_workflows_after_transaction_change
from app.services.status_machine import InvalidStatusTransition
from app.services.transaction_service import (
    TransactionRuleError,
    apply_status_update,
    create_transaction_record,
)

router = APIRouter(prefix="/transactions", tags=["transactions"])

_ALLOWED_STATUSES = set(SUPPORTED_STATUSES)
_ALLOWED_METHODS = set(SUPPORTED_METHODS)
_ALLOWED_SOURCES = {source.value for source in TransactionSource}
_ALLOWED_CATEGORIES = {category.value for category in FailureCategory}

SORT_COLUMNS = {
    "created_at": Transaction.created_at,
    "amount_paise": Transaction.amount_paise,
    "payment_status": Transaction.payment_status,
    "payment_method": Transaction.payment_method,
    "failure_category": Transaction.failure_category,
    "payment_id": Transaction.payment_id,
}
SortBy = Literal[
    "created_at",
    "amount_paise",
    "payment_status",
    "payment_method",
    "failure_category",
    "payment_id",
]
SortOrder = Literal["asc", "desc"]


def _load_attempts(db: Session, order_id: str, *, chronological: bool = False) -> list[Transaction]:
    order_clause = (
        (Transaction.created_at.asc(), Transaction.id.asc())
        if chronological
        else (Transaction.attempt_number.asc(), Transaction.created_at.asc(), Transaction.id.asc())
    )
    return list(
        db.execute(
            select(Transaction)
            .options(joinedload(Transaction.customer))
            .where(Transaction.order_id == order_id)
            .order_by(*order_clause)
        )
        .scalars()
        .unique()
    )


def _build_detail(db: Session, txn: Transaction) -> TransactionDetail:
    attempts = _load_attempts(db, txn.order_id, chronological=True)
    obligations = build_obligations(attempts)
    obligation = obligations[0]
    first_attempt_at = min(as_utc(a.created_at) for a in attempts if a.created_at is not None)
    order_summary = OrderSummary(
        order_id=txn.order_id,
        attempts_count=len(attempts),
        first_attempt_at=first_attempt_at,
        latest_attempt_at=obligation.latest_created_at,
        latest_status=obligation.latest_status,
        at_risk=is_at_risk_obligation(obligation),
        recovered=obligation.recovered_at is not None,
        recovered_at=obligation.recovered_at,
    )
    base = TransactionOut.model_validate(txn)
    return TransactionDetail(
        **base.model_dump(),
        order=order_summary,
        attempts=[TransactionOut.model_validate(a) for a in attempts],
    )


@router.get("", response_model=TransactionListResponse)
def list_transactions(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    search: str | None = Query(default=None, max_length=120),
    status: str | None = Query(default=None),
    method: str | None = Query(default=None),
    source: str | None = Query(default=None),
    scenario: str | None = Query(default=None, max_length=40),
    failure_category: str | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    sort_by: SortBy = Query(default="created_at"),
    sort_order: SortOrder = Query(default="desc"),
) -> TransactionListResponse:
    if status is not None and status not in _ALLOWED_STATUSES:
        raise HTTPException(status_code=422, detail="Invalid payment status")
    if method is not None and method not in _ALLOWED_METHODS:
        raise HTTPException(status_code=422, detail="Invalid payment method")
    if source is not None and source not in _ALLOWED_SOURCES:
        raise HTTPException(status_code=422, detail="Invalid source")
    if failure_category is not None and failure_category not in _ALLOWED_CATEGORIES:
        raise HTTPException(status_code=422, detail="Invalid failure category")
    if date_from is not None and date_to is not None and date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from must be on or before date_to")

    stmt = select(Transaction).join(Customer, Transaction.customer_id == Customer.id)
    count_stmt = select(func.count(Transaction.id)).join(
        Customer, Transaction.customer_id == Customer.id
    )

    filters = []
    if search and search.strip():
        term = f"%{search.strip()}%"
        filters.append(
            or_(
                Transaction.payment_id.ilike(term),
                Transaction.order_id.ilike(term),
                Customer.name.ilike(term),
                Customer.email.ilike(term),
            )
        )
    if status:
        filters.append(Transaction.payment_status == status)
    if method:
        filters.append(Transaction.payment_method == method)
    if source:
        filters.append(Transaction.source == source)
    if scenario:
        filters.append(Transaction.scenario == scenario)
    if failure_category:
        filters.append(Transaction.failure_category == failure_category)
    if date_from is not None:
        start_dt = datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        filters.append(Transaction.created_at >= start_dt)
    if date_to is not None:
        end_dt = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=timezone.utc)
        filters.append(Transaction.created_at < end_dt)

    for f in filters:
        stmt = stmt.where(f)
        count_stmt = count_stmt.where(f)

    total = int(db.execute(count_stmt).scalar_one())
    sort_column = SORT_COLUMNS[sort_by]
    primary_order = sort_column.asc() if sort_order == "asc" else sort_column.desc()
    secondary_order = Transaction.id.asc() if sort_order == "asc" else Transaction.id.desc()
    stmt = (
        stmt.options(joinedload(Transaction.customer))
        .order_by(primary_order, secondary_order)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(db.execute(stmt).scalars().unique())

    return TransactionListResponse(
        items=[TransactionOut.model_validate(t) for t in items],
        total=total,
        page=page,
        page_size=page_size,
        pages=math.ceil(total / page_size) if total else 0,
    )


@router.post("", response_model=TransactionOut, status_code=status.HTTP_201_CREATED)
def create_transaction(payload: TransactionCreate, db: Session = Depends(get_db)) -> TransactionOut:
    existing = db.execute(
        select(Transaction.id).where(Transaction.payment_id == payload.payment_id)
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Transaction with payment_id '{payload.payment_id}' already exists",
        )
    try:
        txn = create_transaction_record(
            db,
            payment_id=payload.payment_id,
            order_id=payload.order_id,
            customer_email=payload.customer_email,
            customer_name=payload.customer_name,
            amount_paise=payload.amount_paise,
            currency=payload.currency,
            payment_status=payload.payment_status,
            payment_method=payload.payment_method,
            failure_code=payload.failure_code,
            failure_description=payload.failure_description,
            attempt_number=payload.attempt_number,
            created_at=payload.created_at,
            source=TransactionSource.MANUAL.value,
            is_synthetic=False,
            commit=True,
        )
    except TransactionRuleError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Transaction with payment_id '{payload.payment_id}' already exists",
        ) from exc
    sync_workflows_after_transaction_change(db, txn, None)
    db.commit()
    db.refresh(txn)
    return TransactionOut.model_validate(txn)


@router.get("/facets", response_model=TransactionFacets)
def transaction_facets(db: Session = Depends(get_db)) -> TransactionFacets:
    statuses = sorted(db.execute(select(Transaction.payment_status).distinct()).scalars().all())
    methods = sorted(
        m
        for m in db.execute(
            select(Transaction.payment_method).where(Transaction.payment_method.is_not(None)).distinct()
        )
        .scalars()
        .all()
        if m
    )
    categories = sorted(
        c
        for c in db.execute(
            select(Transaction.failure_category)
            .where(Transaction.failure_category.is_not(None))
            .distinct()
        )
        .scalars()
        .all()
        if c
    )
    sources = sorted(db.execute(select(Transaction.source).distinct()).scalars().all())
    total, min_created, max_created = db.execute(
        select(
            func.count(Transaction.id),
            func.min(Transaction.created_at),
            func.max(Transaction.created_at),
        )
    ).one()
    return TransactionFacets(
        statuses=statuses,
        methods=methods,
        failure_categories=categories,
        sources=sources,
        min_created_at=as_utc(min_created),
        max_created_at=as_utc(max_created),
        total=int(total),
    )


@router.post("/import", response_model=CsvImportResult)
async def import_transactions(
    preview: bool = Query(default=True, description="Validate and preview without writing"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> CsvImportResult:
    raw = await file.read(MAX_FILE_BYTES + 1)
    try:
        result = import_csv_transactions(db, raw, preview=preview)
    except CsvImportFileError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        db.rollback()
        raise
    return CsvImportResult(**result)


@router.get("/{transaction_id}", response_model=TransactionDetail)
def get_transaction(transaction_id: int, db: Session = Depends(get_db)) -> TransactionDetail:
    txn = db.get(Transaction, transaction_id)
    if txn is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return _build_detail(db, txn)


@router.patch("/{transaction_id}", response_model=TransactionOut)
def update_transaction(
    transaction_id: int,
    payload: TransactionUpdate,
    db: Session = Depends(get_db),
) -> TransactionOut:
    txn = db.get(Transaction, transaction_id)
    if txn is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    previous_status = txn.payment_status
    try:
        apply_status_update(
            txn,
            payload.payment_status,
            failure_code=payload.failure_code,
            failure_description=payload.failure_description,
        )
    except InvalidStatusTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TransactionRuleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    sync_workflows_after_transaction_change(db, txn, previous_status)
    db.commit()
    db.refresh(txn)
    return TransactionOut.model_validate(txn)
