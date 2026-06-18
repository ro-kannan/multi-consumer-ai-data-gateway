from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional

from pydantic import BaseModel


# ── Loans ──────────────────────────────────────────────────────────────────

class LoanCreate(BaseModel):
    customer_id: int
    loan_type: str          # Personal | SMB | Home | Auto
    principal_amount: Decimal
    origination_date: date
    status: str = "active"


class LoanResponse(BaseModel):
    loan_id: int
    customer_id: int
    loan_type: str
    principal_amount: Decimal
    origination_date: date
    status: str

    model_config = {"from_attributes": True}


class LoanListResponse(BaseModel):
    items: list[LoanResponse]
    total: int
    page: int
    page_size: int
    has_more: bool


# ── Customers ──────────────────────────────────────────────────────────────

class CustomerProfile(BaseModel):
    customer_id: int
    full_name: str
    email: str
    city: str
    risk_tier: str
    member_since: date
    valid_from: datetime

    model_config = {"from_attributes": True}


class TierHistoryRecord(BaseModel):
    risk_tier: str
    valid_from: datetime
    valid_to: Optional[datetime]
    is_current: bool

    model_config = {"from_attributes": True}


class CustomerLoanHistory(BaseModel):
    customer_id: int
    full_name: str
    tier_history: list[TierHistoryRecord]


# ── Portfolio ──────────────────────────────────────────────────────────────

class PortfolioSummary(BaseModel):
    total_loans: int
    total_portfolio_value: Decimal
    by_status: dict[str, int]
    avg_principal_by_tier: dict[str, Decimal]
    generated_at: datetime


# ── Schema introspection ────────────────────────────────────────────────────

class ColumnInfo(BaseModel):
    name: str
    type: str
    nullable: bool


class TableInfo(BaseModel):
    name: str
    description: str
    columns: list[ColumnInfo]


class SchemaResponse(BaseModel):
    tables: list[TableInfo]
    generated_at: datetime


# ── Validated query ─────────────────────────────────────────────────────────

class QueryRequest(BaseModel):
    sql: str
    limit: int = 100    # max rows returned; enforced server-side


class QueryResponse(BaseModel):
    rows: list[dict[str, Any]]
    row_count: int
    execution_time_ms: float
    truncated: bool     # True if result was capped at limit
    sql_hash: str       # MD5 of the submitted SQL — appears in audit logs
