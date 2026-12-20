"""Dashboard endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.dashboard import DashboardOverviewResponse
from app.services.metrics import compute_overview

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/overview", response_model=DashboardOverviewResponse)
def dashboard_overview(
    db: Session = Depends(get_db),
    window_days: int | None = Query(default=None, ge=1, le=90),
) -> DashboardOverviewResponse:
    data = compute_overview(db, window_days=window_days)
    return DashboardOverviewResponse(**data)
