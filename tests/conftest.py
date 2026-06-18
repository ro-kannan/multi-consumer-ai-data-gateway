"""
Shared fixtures for all tests.

Environment variables are set here at module load time — before any app
import — so pydantic-settings picks up the test values instead of requiring
a real .env file.

Database: in-memory SQLite via StaticPool. StaticPool routes every connection
through one underlying connection, so the test session and the app's get_db()
dependency both see the same data. Without StaticPool, each SQLite :memory:
connection is isolated, and the app would see an empty database.
"""

import os
from datetime import date, datetime, timezone
from decimal import Decimal

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("API_KEY_UNDERWRITING", "test-uw-key")
os.environ.setdefault("API_KEY_COLLECTIONS", "test-col-key")
os.environ.setdefault("API_KEY_FINANCE", "test-fin-key")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import Customer, DimCustomer, DimCustomerHistory, FctLoanType2, Loan

engine_test = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine_test)

# Change date for the SCD2 story: Customer 1 was High-Risk before this, Standard after.
TIER_CHANGE_DT = datetime(2023, 6, 1, tzinfo=timezone.utc)

# API keys used in test requests — match the env vars set above.
UW_KEY  = "test-uw-key"   # underwriting — read-only
COL_KEY = "test-col-key"  # collections  — read-only
FIN_KEY = "test-fin-key"  # finance       — read + write


@pytest.fixture(scope="session", autouse=True)
def setup_database():
    """Create tables and insert test data once for the entire session."""
    Base.metadata.create_all(bind=engine_test)

    now = datetime.now(timezone.utc)
    with TestingSessionLocal() as session:
        # ── Raw customers ────────────────────────────────────────────────
        # Customer 1: started High-Risk, changed to Standard on TIER_CHANGE_DT
        session.add(Customer(
            customer_id=1, full_name="Priya Sharma", email="priya@test.com",
            city="Mumbai", risk_tier="Standard",
            member_since=date(2022, 1, 1), updated_at=now,
        ))
        # Customer 2: always Standard, no tier change
        session.add(Customer(
            customer_id=2, full_name="Rahul Mehta", email="rahul@test.com",
            city="Delhi", risk_tier="Standard",
            member_since=date(2021, 6, 15), updated_at=now,
        ))

        # ── dim_customers (current-state mart) ──────────────────────────
        session.add(DimCustomer(
            customer_id=1, full_name="Priya Sharma", email="priya@test.com",
            city="Mumbai", risk_tier="Standard",
            member_since=date(2022, 1, 1), valid_from=TIER_CHANGE_DT,
        ))
        session.add(DimCustomer(
            customer_id=2, full_name="Rahul Mehta", email="rahul@test.com",
            city="Delhi", risk_tier="Standard",
            member_since=date(2021, 6, 15),
            valid_from=datetime(2021, 6, 15, tzinfo=timezone.utc),
        ))

        # ── dim_customers_history (SCD2) ─────────────────────────────────
        # Customer 1 — 2 rows (tier change documented)
        session.add(DimCustomerHistory(
            customer_id=1, full_name="Priya Sharma", email="priya@test.com",
            city="Mumbai", risk_tier="High-Risk", member_since=date(2022, 1, 1),
            valid_from=datetime(2022, 1, 1, tzinfo=timezone.utc),
            valid_to=TIER_CHANGE_DT, is_current=False,
        ))
        session.add(DimCustomerHistory(
            customer_id=1, full_name="Priya Sharma", email="priya@test.com",
            city="Mumbai", risk_tier="Standard", member_since=date(2022, 1, 1),
            valid_from=TIER_CHANGE_DT, valid_to=None, is_current=True,
        ))
        # Customer 2 — 1 row (no tier change)
        session.add(DimCustomerHistory(
            customer_id=2, full_name="Rahul Mehta", email="rahul@test.com",
            city="Delhi", risk_tier="Standard", member_since=date(2021, 6, 15),
            valid_from=datetime(2021, 6, 15, tzinfo=timezone.utc),
            valid_to=None, is_current=True,
        ))

        # ── Raw loans ────────────────────────────────────────────────────
        # Loan 1: originated BEFORE tier change → at_origination = High-Risk
        session.add(Loan(
            loan_id=1, customer_id=1, loan_type="Personal",
            principal_amount=Decimal("250000"), origination_date=date(2022, 3, 1),
            status="active",
        ))
        # Loan 2: originated AFTER tier change → at_origination = Standard
        session.add(Loan(
            loan_id=2, customer_id=1, loan_type="Home",
            principal_amount=Decimal("4500000"), origination_date=date(2023, 9, 1),
            status="active",
        ))
        # Loan 3: customer 2, no tier change
        session.add(Loan(
            loan_id=3, customer_id=2, loan_type="Auto",
            principal_amount=Decimal("800000"), origination_date=date(2023, 1, 1),
            status="closed",
        ))

        # ── fct_loans_type2 (enriched mart) ─────────────────────────────
        session.add(FctLoanType2(
            loan_id=1, customer_id=1, loan_type="Personal",
            principal_amount=Decimal("250000"), origination_date=date(2022, 3, 1),
            status="active",
            risk_tier_at_origination="High-Risk",  # before the change
            risk_tier_current="Standard",
        ))
        session.add(FctLoanType2(
            loan_id=2, customer_id=1, loan_type="Home",
            principal_amount=Decimal("4500000"), origination_date=date(2023, 9, 1),
            status="active",
            risk_tier_at_origination="Standard",   # after the change
            risk_tier_current="Standard",
        ))
        session.add(FctLoanType2(
            loan_id=3, customer_id=2, loan_type="Auto",
            principal_amount=Decimal("800000"), origination_date=date(2023, 1, 1),
            status="closed",
            risk_tier_at_origination="Standard",
            risk_tier_current="Standard",
        ))

        session.commit()

    yield

    Base.metadata.drop_all(bind=engine_test)


@pytest.fixture(scope="session")
def client(setup_database):
    """TestClient with get_db overridden to use the in-memory SQLite session."""
    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
