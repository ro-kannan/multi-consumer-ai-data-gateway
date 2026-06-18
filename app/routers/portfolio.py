from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth import get_consumer
from app.database import get_db
from app.models import FctLoanType2
from app.rate_limit import dynamic_limit, limiter
from app.schemas import PortfolioSummary

router = APIRouter(prefix="/portfolio", tags=["portfolio"])


@router.get("/summary", response_model=PortfolioSummary)
@limiter.limit(dynamic_limit)
def get_portfolio_summary(
    request: Request,
    db: Session = Depends(get_db),
    consumer: dict = Depends(get_consumer),
):
    """Aggregate portfolio view: loan counts by status, avg principal by risk tier.

    Reads from fct_loans_type2 (mart) — analytical queries stay on the mart,
    not the live operational table. This prevents month-end Finance reports
    from competing with active loan processing.

    Production gap: add Redis caching with a 15-minute TTL. This aggregate
    doesn't need to be recalculated on every API call.
    """
    # Counts by loan status
    status_rows = (
        db.query(FctLoanType2.status, func.count(FctLoanType2.loan_id))
        .group_by(FctLoanType2.status)
        .all()
    )
    by_status = {row[0]: row[1] for row in status_rows}

    # Avg principal by risk tier at origination
    tier_rows = (
        db.query(
            FctLoanType2.risk_tier_at_origination,
            func.avg(FctLoanType2.principal_amount),
        )
        .group_by(FctLoanType2.risk_tier_at_origination)
        .all()
    )
    avg_principal_by_tier = {
        row[0]: Decimal(str(round(row[1], 2))) for row in tier_rows
    }

    total_loans = db.query(func.count(FctLoanType2.loan_id)).scalar()
    total_value = db.query(func.sum(FctLoanType2.principal_amount)).scalar() or Decimal("0")

    return PortfolioSummary(
        total_loans=total_loans,
        total_portfolio_value=Decimal(str(round(total_value, 2))),
        by_status=by_status,
        avg_principal_by_tier=avg_principal_by_tier,
        generated_at=datetime.now(timezone.utc),
    )
