from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.auth import get_consumer
from app.database import get_db
from app.models import DimCustomer, DimCustomerHistory
from app.rate_limit import dynamic_limit, limiter
from app.schemas import CustomerLoanHistory, CustomerProfile, TierHistoryRecord

router = APIRouter(prefix="/customers", tags=["customers"])


@router.get("/{customer_id}", response_model=CustomerProfile)
@limiter.limit(dynamic_limit)
def get_customer(
    request: Request,
    customer_id: int,
    db: Session = Depends(get_db),
    consumer: dict = Depends(get_consumer),
):
    """Get current customer profile from the dim_customers mart (current-state only)."""
    customer = db.query(DimCustomer).filter(DimCustomer.customer_id == customer_id).first()
    if not customer:
        raise HTTPException(status_code=404, detail=f"Customer {customer_id} not found")
    return customer


@router.get("/{customer_id}/loan-history", response_model=CustomerLoanHistory)
@limiter.limit(dynamic_limit)
def get_customer_loan_history(
    request: Request,
    customer_id: int,
    db: Session = Depends(get_db),
    consumer: dict = Depends(get_consumer),
):
    """Return full SCD Type 2 tier history for a customer.

    Reads dim_customers_history — the snapshot table built by dbt in the
    upstream SCD2 lending model. Each row represents one period the customer
    held a given risk tier. is_current=True / valid_to=NULL marks the active row.

    This is the endpoint the Text-to-SQL agent uses to answer questions
    like 'what was this customer's risk tier when loan 42 was originated?'
    """
    history = (
        db.query(DimCustomerHistory)
        .filter(DimCustomerHistory.customer_id == customer_id)
        .order_by(DimCustomerHistory.valid_from)
        .all()
    )
    if not history:
        raise HTTPException(status_code=404, detail=f"Customer {customer_id} not found")

    current = history[-1]
    return CustomerLoanHistory(
        customer_id=customer_id,
        full_name=current.full_name,
        tier_history=[
            TierHistoryRecord(
                risk_tier=h.risk_tier,
                valid_from=h.valid_from,
                valid_to=h.valid_to,
                is_current=h.is_current,
            )
            for h in history
        ],
    )
