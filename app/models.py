from sqlalchemy import Boolean, Column, Date, DateTime, Integer, Numeric, String

from app.database import Base


class Customer(Base):
    __tablename__ = "customers"

    customer_id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(200), nullable=False)
    email = Column(String(200), nullable=False)
    city = Column(String(100))
    risk_tier = Column(String(50), nullable=False)  # Standard | Premium | High-Risk
    member_since = Column(Date)
    updated_at = Column(DateTime(timezone=True))


class Loan(Base):
    __tablename__ = "loans"

    loan_id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(Integer, nullable=False)
    loan_type = Column(String(50))   # Personal | SMB | Home | Auto
    principal_amount = Column(Numeric(14, 2))
    origination_date = Column(Date)
    status = Column(String(50))      # active | closed | defaulted


class DimCustomer(Base):
    """Current-state customer dimension. One row per active customer."""
    __tablename__ = "dim_customers"

    customer_id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(200))
    email = Column(String(200))
    city = Column(String(100))
    risk_tier = Column(String(50))
    member_since = Column(Date)
    valid_from = Column(DateTime(timezone=True))


class DimCustomerHistory(Base):
    """Full SCD Type 2 history. valid_to=NULL marks the current row."""
    __tablename__ = "dim_customers_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    customer_id = Column(Integer, nullable=False, index=True)
    full_name = Column(String(200))
    email = Column(String(200))
    city = Column(String(100))
    risk_tier = Column(String(50))
    member_since = Column(Date)
    valid_from = Column(DateTime(timezone=True))
    valid_to = Column(DateTime(timezone=True), nullable=True)
    is_current = Column(Boolean, default=True)


class FctLoanType2(Base):
    """Loan fact table with point-in-time risk tier at origination."""
    __tablename__ = "fct_loans_type2"

    loan_id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(Integer, nullable=False, index=True)
    loan_type = Column(String(50))
    principal_amount = Column(Numeric(14, 2))
    origination_date = Column(Date)
    status = Column(String(50))
    risk_tier_at_origination = Column(String(50))
    risk_tier_current = Column(String(50))
