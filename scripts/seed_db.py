"""
Seed script for the Lending Data API.

Reuses the same Faker patterns and distributions as the upstream SCD2 lending
data model. Key addition: builds the three mart tables that dbt snapshots +
models produce in the upstream project, here done directly in Python so
the API has realistic data without running dbt.

Tables populated:
  customers              — raw (50 rows)
  dim_customers_history  — SCD2 history (60 rows: 10 customers × 2 + 40 × 1)
  dim_customers          — current-state mart (50 rows)
  loans                  — raw (150 rows)
  fct_loans_type2        — enriched mart with risk_tier_at_origination (150 rows)

Usage:
  # With docker-compose running:
  docker compose exec api python scripts/seed_db.py

  # Or locally (DATABASE_URL must be set):
  DATABASE_URL=postgresql://... python scripts/seed_db.py
"""

import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from faker import Faker
from sqlalchemy import text
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.database import Base, engine
from app.models import Customer, DimCustomer, DimCustomerHistory, FctLoanType2, Loan

fake = Faker("en_IN")
random.seed(42)
Faker.seed(42)

TIERS = ["Standard", "Premium", "High-Risk"]
TIER_WEIGHTS = [50, 30, 20]
CITIES = [
    "Mumbai", "Delhi", "Bangalore", "Chennai", "Hyderabad",
    "Pune", "Kolkata", "Ahmedabad", "Surat", "Jaipur",
]
LOAN_TYPES = ["Personal", "SMB", "Home", "Auto"]
LOAN_TYPE_WEIGHTS = [40, 20, 25, 15]
PRINCIPAL_RANGES = {
    "Personal": (50_000,    500_000),
    "SMB":      (500_000,  5_000_000),
    "Home":     (2_000_000, 10_000_000),
    "Auto":     (300_000,  1_500_000),
}
STATUSES = ["active", "closed", "defaulted"]
STATUS_WEIGHTS = [60, 30, 10]

now = datetime.now(timezone.utc)


# ── Data generation ─────────────────────────────────────────────────────────

def _generate_customers() -> list[Customer]:
    customers = []
    for i in range(1, 51):
        member_since = fake.date_between(start_date="-4y", end_date="-18m")
        tier = random.choices(TIERS, weights=TIER_WEIGHTS)[0]
        updated_at = fake.date_time_between(
            start_date=datetime.combine(member_since, datetime.min.time()),
            end_date=now - timedelta(days=90),
        ).replace(tzinfo=timezone.utc)
        customers.append(Customer(
            customer_id=i,
            full_name=fake.name(),
            email=fake.email(),
            city=random.choice(CITIES),
            risk_tier=tier,
            member_since=member_since,
            updated_at=updated_at,
        ))
    return customers


def _plan_tier_changes(customers: list[Customer]) -> dict[int, dict]:
    """Tier-change pattern: 5 High-Risk→Standard, 5 Standard→Premium.

    Change date is set 6–12 months after member_since so some loans pre-date
    the change and some post-date it — this makes risk_tier_at_origination
    genuinely differ from risk_tier_current for those customers.
    """
    high_risk = [c for c in customers if c.risk_tier == "High-Risk"][:5]
    standard  = [c for c in customers if c.risk_tier == "Standard"][:5]

    changes: dict[int, dict] = {}
    for c in high_risk:
        base = datetime.combine(c.member_since, datetime.min.time()).replace(tzinfo=timezone.utc)
        changes[c.customer_id] = {
            "old_tier":  "High-Risk",
            "new_tier":  "Standard",
            "change_dt": base + timedelta(days=random.randint(180, 365)),
        }
    for c in standard:
        base = datetime.combine(c.member_since, datetime.min.time()).replace(tzinfo=timezone.utc)
        changes[c.customer_id] = {
            "old_tier":  "Standard",
            "new_tier":  "Premium",
            "change_dt": base + timedelta(days=random.randint(180, 365)),
        }
    return changes


# ── Mart builders ────────────────────────────────────────────────────────────

def _build_history(
    customers: list[Customer],
    changes: dict[int, dict],
) -> list[DimCustomerHistory]:
    """Build SCD2 history rows — replicates what dbt snapshot produces in the upstream lending model.

    Customers with a tier change get 2 rows:
      row 1: old tier,  valid_from=member_since,  valid_to=change_dt,  is_current=False
      row 2: new tier,  valid_from=change_dt,     valid_to=NULL,       is_current=True

    All other customers get 1 row (valid_to=NULL, is_current=True).
    """
    rows = []
    for c in customers:
        base = datetime.combine(c.member_since, datetime.min.time()).replace(tzinfo=timezone.utc)
        if c.customer_id in changes:
            ch = changes[c.customer_id]
            rows.append(DimCustomerHistory(
                customer_id=c.customer_id, full_name=c.full_name,
                email=c.email, city=c.city, risk_tier=ch["old_tier"],
                member_since=c.member_since, valid_from=base,
                valid_to=ch["change_dt"], is_current=False,
            ))
            rows.append(DimCustomerHistory(
                customer_id=c.customer_id, full_name=c.full_name,
                email=c.email, city=c.city, risk_tier=ch["new_tier"],
                member_since=c.member_since, valid_from=ch["change_dt"],
                valid_to=None, is_current=True,
            ))
        else:
            rows.append(DimCustomerHistory(
                customer_id=c.customer_id, full_name=c.full_name,
                email=c.email, city=c.city, risk_tier=c.risk_tier,
                member_since=c.member_since, valid_from=base,
                valid_to=None, is_current=True,
            ))
    return rows


def _build_dim_customers(
    customers: list[Customer],
    changes: dict[int, dict],
) -> list[DimCustomer]:
    """Current-state dimension — one row per customer with their current tier."""
    rows = []
    for c in customers:
        base = datetime.combine(c.member_since, datetime.min.time()).replace(tzinfo=timezone.utc)
        if c.customer_id in changes:
            ch = changes[c.customer_id]
            rows.append(DimCustomer(
                customer_id=c.customer_id, full_name=c.full_name,
                email=c.email, city=c.city, risk_tier=ch["new_tier"],
                member_since=c.member_since, valid_from=ch["change_dt"],
            ))
        else:
            rows.append(DimCustomer(
                customer_id=c.customer_id, full_name=c.full_name,
                email=c.email, city=c.city, risk_tier=c.risk_tier,
                member_since=c.member_since, valid_from=base,
            ))
    return rows


def _tier_at(customer_id: int, as_of: datetime, changes: dict, customers: list[Customer]) -> str:
    """Point-in-time tier lookup — the same logic as a SCD2 BETWEEN join in SQL.

    If the customer has a recorded tier change and the loan originates after
    that change, use the new tier. Otherwise use the original tier.
    This is what makes risk_tier_at_origination meaningful.
    """
    if customer_id in changes:
        ch = changes[customer_id]
        return ch["new_tier"] if as_of >= ch["change_dt"] else ch["old_tier"]
    return next(c.risk_tier for c in customers if c.customer_id == customer_id)


def _generate_loans(
    customers: list[Customer],
    changes: dict[int, dict],
) -> tuple[list[Loan], list[FctLoanType2]]:
    customer_ids = [c.customer_id for c in customers]
    current_tier = {
        c.customer_id: changes[c.customer_id]["new_tier"] if c.customer_id in changes else c.risk_tier
        for c in customers
    }

    loans, fct = [], []
    for i in range(1, 151):
        cid = random.choice(customer_ids)
        loan_type = random.choices(LOAN_TYPES, weights=LOAN_TYPE_WEIGHTS)[0]
        lo, hi = PRINCIPAL_RANGES[loan_type]
        principal = round(random.uniform(lo, hi), 2)
        orig_date = fake.date_between(start_date="-2y", end_date="-1d")
        status = random.choices(STATUSES, weights=STATUS_WEIGHTS)[0]

        loans.append(Loan(
            loan_id=i, customer_id=cid, loan_type=loan_type,
            principal_amount=principal, origination_date=orig_date, status=status,
        ))

        orig_dt = datetime.combine(orig_date, datetime.min.time()).replace(tzinfo=timezone.utc)
        fct.append(FctLoanType2(
            loan_id=i, customer_id=cid, loan_type=loan_type,
            principal_amount=principal, origination_date=orig_date, status=status,
            risk_tier_at_origination=_tier_at(cid, orig_dt, changes, customers),
            risk_tier_current=current_tier[cid],
        ))

    return loans, fct


# ── Entry point ──────────────────────────────────────────────────────────────

def main() -> None:
    print("Dropping and recreating all tables...")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    print("Generating customers...")
    customers = _generate_customers()
    changes   = _plan_tier_changes(customers)
    print(f"  {len(customers)} customers, {len(changes)} with tier changes")

    print("Building mart tables (SCD2 history, dim, fact)...")
    history       = _build_history(customers, changes)
    dim_customers = _build_dim_customers(customers, changes)
    loans, fct    = _generate_loans(customers, changes)

    print("Writing to PostgreSQL...")
    with Session(engine) as session:
        session.bulk_save_objects(customers)
        session.bulk_save_objects(history)
        session.bulk_save_objects(dim_customers)
        session.bulk_save_objects(loans)
        session.bulk_save_objects(fct)
        session.commit()

        # Rows were inserted with explicit PKs, which bypasses PostgreSQL sequences.
        # Reset each sequence to max(id) so the API's auto-increment doesn't collide.
        for seq_sql in [
            "SELECT setval('customers_customer_id_seq', (SELECT MAX(customer_id) FROM customers))",
            "SELECT setval('dim_customers_customer_id_seq', (SELECT MAX(customer_id) FROM dim_customers))",
            "SELECT setval('loans_loan_id_seq', (SELECT MAX(loan_id) FROM loans))",
            "SELECT setval('fct_loans_type2_loan_id_seq', (SELECT MAX(loan_id) FROM fct_loans_type2))",
        ]:
            session.execute(text(seq_sql))
        session.commit()

    tier_change_loans = sum(
        1 for f in fct if f.risk_tier_at_origination != f.risk_tier_current
    )

    print("\n── Seed complete ──────────────────────────────────────────────")
    print(f"  customers              {len(customers):>4} rows")
    print(f"  dim_customers_history  {len(history):>4} rows  ({len(changes)} customers × 2 + {len(customers)-len(changes)} × 1)")
    print(f"  dim_customers          {len(dim_customers):>4} rows")
    print(f"  loans                  {len(loans):>4} rows")
    print(f"  fct_loans_type2        {len(fct):>4} rows  ({tier_change_loans} where origination tier ≠ current tier)")
    print("\n  Start the API:   docker compose up --build")
    print("  Swagger UI:      http://localhost:8000/docs")


if __name__ == "__main__":
    main()
