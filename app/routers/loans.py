from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth import get_consumer, require_write
from app.database import get_db
from app.models import DimCustomer, FctLoanType2, Loan
from app.rate_limit import dynamic_limit, limiter
from app.schemas import LoanCreate, LoanListResponse, LoanResponse

router = APIRouter(prefix="/loans", tags=["loans"])


@router.post("/", response_model=LoanResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(dynamic_limit)
def create_loan(
    request: Request,
    loan: LoanCreate,
    db: Session = Depends(get_db),
    consumer: dict = Depends(require_write),
):
    """Create a new loan. Finance key only (can_write=True).

    Dual-writes to both the raw loans table and fct_loans_type2 so that
    GET /loans/ sees the new record immediately. risk_tier_at_origination
    is set to the customer's current tier (since the loan was just originated,
    origination tier = current tier by definition).

    Production note: synchronous dual-writes work here because loan volume is
    low and simplicity wins here. At scale, the preferred pattern is
    event-driven: POST writes to loans, publishes to SQS/Kafka, a consumer
    updates the mart asynchronously — the mart is then owned in one place (dbt).
    """
    dim = db.query(DimCustomer).filter(DimCustomer.customer_id == loan.customer_id).first()
    if not dim:
        raise HTTPException(
            status_code=404,
            detail=f"Customer {loan.customer_id} not found",
        )

    db_loan = Loan(**loan.model_dump())
    db.add(db_loan)
    db.flush()  # assigns loan_id without committing

    db.add(FctLoanType2(
        loan_id=db_loan.loan_id,
        customer_id=db_loan.customer_id,
        loan_type=db_loan.loan_type,
        principal_amount=db_loan.principal_amount,
        origination_date=db_loan.origination_date,
        status=db_loan.status,
        risk_tier_at_origination=dim.risk_tier,
        risk_tier_current=dim.risk_tier,
    ))

    db.commit()
    db.refresh(db_loan)
    return db_loan


@router.get("/{loan_id}", response_model=LoanResponse)
@limiter.limit(dynamic_limit)
def get_loan(
    request: Request,
    loan_id: int,
    db: Session = Depends(get_db),
    consumer: dict = Depends(get_consumer),
):
    """Get a single loan by ID (current state from raw table)."""
    loan = db.query(Loan).filter(Loan.loan_id == loan_id).first()
    if not loan:
        raise HTTPException(status_code=404, detail=f"Loan {loan_id} not found")
    return loan


@router.get("/", response_model=LoanListResponse)
@limiter.limit(dynamic_limit)
def list_loans(
    request: Request,
    loan_status: Optional[str] = None,
    risk_tier: Optional[str] = None,
    origination_from: Optional[date] = None,
    origination_to: Optional[date] = None,
    page: int = 1,
    page_size: int = 20,
    db: Session = Depends(get_db),
    consumer: dict = Depends(get_consumer),
):
    """List loans with optional filters and offset-based pagination.

    Reads from fct_loans_type2 (the mart) — includes risk_tier_at_origination.
    risk_tier filter matches risk_tier_at_origination.

    Production gap: offset pagination scans all skipped rows. For large tables
    (>100K loans), switch to cursor-based pagination keyed on loan_id.
    """
    page_size = min(page_size, 100)
    query = db.query(FctLoanType2)

    if loan_status:
        query = query.filter(FctLoanType2.status == loan_status)
    if risk_tier:
        query = query.filter(FctLoanType2.risk_tier_at_origination == risk_tier)
    if origination_from:
        query = query.filter(FctLoanType2.origination_date >= origination_from)
    if origination_to:
        query = query.filter(FctLoanType2.origination_date <= origination_to)

    total = query.count()
    items = query.offset((page - 1) * page_size).limit(page_size).all()

    return LoanListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        has_more=(page * page_size) < total,
    )
