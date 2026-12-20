"""Batch simulation, safety demo, scenarios, and promise-to-pay endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.batch_run import BatchRun, PromiseToPay
from app.models.recovery_action import RecoveryAction
from app.models.transaction import PaymentStatus, Transaction
from app.security import AuthPrincipal, require_role
from app.services.batch_service import (
    SCENARIO_LABELS,
    execute_batch_simulation,
    export_batch_csv,
    run_safety_demo,
)
from app.services.checkout_service import get_checkout_scenario_summary
from app.services.pdf_report import build_batch_pdf
from app.services.voice_service import get_voice_summary

router = APIRouter(tags=["batch_and_scenarios"])


class BatchRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: int = Field(default=500, ge=10, le=2000)
    seed: int = Field(default=42, ge=1, le=999999)
    holdout_rate: float = Field(default=0.10, ge=0.0, le=0.5)
    profile: Literal["demo", "strict"] = "demo"


class PromiseUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["pending", "kept", "broken"]


@router.post("/batch/run")
def start_batch_run(
    payload: BatchRunRequest | None = None,
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("operator")),
) -> dict:
    req = payload or BatchRunRequest()
    report = execute_batch_simulation(
        db,
        size=req.size,
        seed=req.seed,
        holdout_rate=req.holdout_rate,
        profile=req.profile,
        persist_run=True,
    )
    report.pop("csv_rows", None)
    return report


@router.get("/batch/latest")
def get_latest_batch(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> dict:
    row = db.execute(select(BatchRun).order_by(BatchRun.id.desc()).limit(1)).scalar_one_or_none()
    if row is None:
        return {"available": False, "batch": None}
    return {
        "available": True,
        "batch": {
            "id": row.id,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            **(row.report_json or {}),
        },
    }


@router.get("/batch/{batch_id}/export")
def export_batch(
    batch_id: int,
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> StreamingResponse:
    row = db.get(BatchRun, batch_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Batch run not found")
    csv_text = export_batch_csv(row)
    return StreamingResponse(
        iter([csv_text]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=recoverai_batch_{batch_id}.csv"},
    )


@router.get("/batch/{batch_id}/pdf")
def export_batch_pdf(
    batch_id: int,
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> Response:
    """One-click PDF executive summary for a persisted batch run."""
    row = db.get(BatchRun, batch_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Batch run not found")
    pdf_bytes = build_batch_pdf(row)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename=recoverai_batch_{batch_id}_summary.pdf'
        },
    )


@router.post("/batch/safety-demo")
def trigger_safety_demo(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("operator")),
) -> dict:
    checks = run_safety_demo(db)
    return {"checks": checks}


@router.get("/scenarios/summary")
def get_scenarios_summary(
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("viewer")),
) -> dict:
    """Real DB aggregations for the 4 active scenarios + promise-to-pay + 2 roadmap items."""
    # 1. Payment degradation by method (success vs failure rates)
    method_rows = db.execute(
        select(
            Transaction.payment_method,
            Transaction.payment_status,
            func.count(Transaction.id),
        )
        .group_by(Transaction.payment_method, Transaction.payment_status)
    ).all()
    method_stats: dict[str, dict[str, int]] = {}
    for method, status_val, cnt in method_rows:
        m_key = method or "unknown"
        bucket = method_stats.setdefault(m_key, {"total": 0, "succeeded": 0, "failed": 0})
        bucket["total"] += int(cnt)
        if status_val == PaymentStatus.SUCCEEDED.value:
            bucket["succeeded"] += int(cnt)
        elif status_val == PaymentStatus.FAILED.value:
            bucket["failed"] += int(cnt)

    degradation = []
    for m_key, counts in sorted(method_stats.items()):
        rate = round((counts["succeeded"] / counts["total"]) * 100, 1) if counts["total"] else 0.0
        degradation.append(
            {
                "method": m_key,
                "total": counts["total"],
                "succeeded": counts["succeeded"],
                "failed": counts["failed"],
                "success_rate_percent": rate,
            }
        )

    # 2. Failed subscription + mandate retry sequencer schedule (from real retry_recommendation / mandate_retry actions)
    sub_txns = list(
        db.execute(
            select(Transaction)
            .where(Transaction.scenario.in_(["failed_subscription", "mandate_retry"]))
            .order_by(Transaction.id.desc())
            .limit(8)
        ).scalars()
    )
    mandate_schedule = [
        {
            "step": 1,
            "window": "T + 1h",
            "action": "Soft retry / UPI AutoPay re-attempt",
            "stop_rule": "Stop on success or hard decline",
        },
        {
            "step": 2,
            "window": "T + 24h",
            "action": "Hinglish/English payment link reminder",
            "stop_rule": "Max 1 contact / 24h; honour STOP/DND",
        },
        {
            "step": 3,
            "window": "T + 72h",
            "action": "Final retry or human escalation",
            "stop_rule": "Max 3 attempts / transaction; 7d window",
        },
    ]

    # 3. B2B overdue receivables escalation ladder
    b2b_txns = list(
        db.execute(
            select(Transaction)
            .where(Transaction.scenario == "b2b_receivables")
            .order_by(Transaction.id.desc())
            .limit(8)
        ).scalars()
    )
    b2b_invoices = []
    for t in b2b_txns:
        has_action = db.execute(
            select(RecoveryAction.action_status)
            .where(RecoveryAction.transaction_id == t.id)
            .order_by(RecoveryAction.id.desc())
            .limit(1)
        ).scalar_one_or_none()
        rung = (
            "Paid"
            if t.payment_status == PaymentStatus.SUCCEEDED.value
            else "Promise-to-pay"
            if has_action == "completed"
            else "Payment link"
            if has_action in ("pending_approval", "approved")
            else "Gentle reminder"
        )
        b2b_invoices.append(
            {
                "transaction_id": t.id,
                "order_id": t.order_id,
                "amount_paise": t.amount_paise,
                "status": t.payment_status,
                "current_rung": rung,
            }
        )

    # 4. Promise-to-pay tracker
    promises = list(
        db.execute(select(PromiseToPay).order_by(PromiseToPay.id.desc()).limit(20)).scalars()
    )

    # Scenario counts
    scen_rows = db.execute(
        select(Transaction.scenario, func.count(Transaction.id), func.coalesce(func.sum(Transaction.amount_paise), 0))
        .where(Transaction.scenario.is_not(None))
        .group_by(Transaction.scenario)
    ).all()
    scenario_counts = [
        {
            "scenario": s,
            "label": SCENARIO_LABELS.get(s, s),
            "count": int(c),
            "amount_paise": int(amt),
        }
        for s, c, amt in scen_rows
    ]

    return {
        "scenario_counts": scenario_counts,
        "checkout_abandonment": get_checkout_scenario_summary(db),
        "payment_degradation": {
            "methods": degradation,
            "root_cause": "Issuer & gateway timeouts concentrated on netbanking/UPI peak hours",
            "chosen_action": "retry_recommendation",
        },
        "mandate_sequencer": {
            "schedule": mandate_schedule,
            "recent_cases": [
                {
                    "transaction_id": t.id,
                    "order_id": t.order_id,
                    "amount_paise": t.amount_paise,
                    "status": t.payment_status,
                    "failure_code": t.failure_code,
                }
                for t in sub_txns
            ],
        },
        "b2b_receivables": {
            "ladder": ["Gentle reminder", "Payment link", "Promise-to-pay", "Human escalation"],
            "invoices": b2b_invoices,
        },
        "promises_to_pay": [
            {
                "id": p.id,
                "order_id": p.order_id,
                "transaction_id": p.transaction_id,
                "customer_name": p.customer_name,
                "amount_paise": p.amount_paise,
                "due_date": p.due_date.isoformat() if p.due_date else None,
                "status": p.status,
                "next_follow_up_at": p.next_follow_up_at.isoformat() if p.next_follow_up_at else None,
                "note": p.note,
            }
            for p in promises
        ],
        "voice_recovery": get_voice_summary(db),
        "roadmap": [],
    }


@router.patch("/promises/{promise_id}")
def update_promise_status(
    promise_id: int,
    payload: PromiseUpdateRequest,
    db: Session = Depends(get_db),
    _principal: AuthPrincipal = Depends(require_role("operator")),
) -> dict:
    row = db.get(PromiseToPay, promise_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Promise not found")
    row.status = payload.status
    db.commit()
    db.refresh(row)
    return {"id": row.id, "status": row.status}
