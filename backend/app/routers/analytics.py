"""Analytics overview endpoint (Phase 7)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.analytics_service import build_analytics_overview

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/overview")
def analytics_overview(db: Session = Depends(get_db)) -> dict:
    """Revenue, failure and recovery analytics plus real ML evaluation metrics."""
    return build_analytics_overview(db)
