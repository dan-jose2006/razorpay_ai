"""AI diagnosis endpoint (Phase 4)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.diagnosis import (
    DiagnosisNotEligibleError,
    DiagnosisNotFoundError,
    collect_observed_evidence,
    run_diagnosis,
)
from app.models.diagnosis import Diagnosis
from app.models.transaction import Transaction
from app.database import get_db
from app.schemas.diagnosis import DiagnosisResponse, ObservedContext

router = APIRouter(prefix="/diagnosis", tags=["diagnosis"])


@router.post("/{transaction_id}", response_model=DiagnosisResponse)
def create_diagnosis(
    transaction_id: int,
    db: Session = Depends(get_db),
) -> DiagnosisResponse:
    """Diagnose a failed payment using evidence-grounded Groq reasoning.

    Returns HTTP 404 for an unknown transaction and 409 when the transaction
    is not a failed payment. When Groq is not configured or unavailable, the
    response is a clearly labelled deterministic fallback (provider
    ``deterministic_fallback``, ``fallback_used`` true).
    """
    try:
        result = run_diagnosis(db, transaction_id)
    except DiagnosisNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Transaction not found") from exc
    except DiagnosisNotEligibleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    row = result.diagnosis
    return DiagnosisResponse(
        diagnosis_id=row.id,
        transaction_id=row.transaction_id,
        provider=row.provider,
        model_name=row.model_name,
        fallback_used=row.fallback_used,
        fallback_reason=row.fallback_reason,
        diagnosis=row.diagnosis,
        evidence=list(row.evidence or []),
        confidence=row.confidence,
        recommended_action=row.recommended_action,
        reasoning=row.reasoning,
        requires_human_approval=row.requires_human_approval,
        ml_recovery_probability=row.ml_recovery_probability,
        ml_model_version=row.ml_model_version,
        created_at=row.created_at,
        observed=ObservedContext(**result.observed),
    )


@router.get("/{transaction_id}", response_model=DiagnosisResponse)
def get_latest_diagnosis(
    transaction_id: int,
    db: Session = Depends(get_db),
) -> DiagnosisResponse:
    """Return the latest stored diagnosis for a transaction (404 when none)."""
    txn = db.get(Transaction, transaction_id)
    if txn is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    row = (
        db.execute(
            select(Diagnosis)
            .where(Diagnosis.transaction_id == transaction_id)
            .order_by(Diagnosis.created_at.desc(), Diagnosis.id.desc())
        )
        .scalars()
        .first()
    )
    if row is None:
        raise HTTPException(
            status_code=404, detail="No diagnosis found for this transaction"
        )
    snapshot = row.input_snapshot or {}
    observed = snapshot.get("observed") if isinstance(snapshot, dict) else None
    if not isinstance(observed, dict) or "transaction" not in observed:
        observed = collect_observed_evidence(db, txn)
    return DiagnosisResponse(
        diagnosis_id=row.id,
        transaction_id=row.transaction_id,
        provider=row.provider,
        model_name=row.model_name,
        fallback_used=row.fallback_used,
        fallback_reason=row.fallback_reason,
        diagnosis=row.diagnosis,
        evidence=list(row.evidence or []),
        confidence=row.confidence,
        recommended_action=row.recommended_action,
        reasoning=row.reasoning,
        requires_human_approval=row.requires_human_approval,
        ml_recovery_probability=row.ml_recovery_probability,
        ml_model_version=row.ml_model_version,
        created_at=row.created_at,
        observed=ObservedContext(**observed),
    )
