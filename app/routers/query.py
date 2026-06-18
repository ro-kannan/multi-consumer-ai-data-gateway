import hashlib
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session  # also used for db.get_bind() in get_schema

from app.auth import get_consumer
from app.database import get_db
from app.rate_limit import dynamic_limit, limiter
from app.schemas import ColumnInfo, QueryRequest, QueryResponse, SchemaResponse, TableInfo

router = APIRouter(tags=["ai-serving"])
logger = logging.getLogger(__name__)

# Tables the API exposes. Anything not in this set is blocked from /query/validated
# and excluded from /schema — internal tables stay invisible.
QUERYABLE_TABLES = {
    "customers",
    "loans",
    "dim_customers",
    "dim_customers_history",
    "fct_loans_type2",
}

TABLE_DESCRIPTIONS = {
    "customers": "Raw customer records: name, email, city, risk tier, member since.",
    "loans": "Raw loan records: type, principal, origination date, status.",
    "dim_customers": "Current-state customer dimension. One row per active customer.",
    "dim_customers_history": (
        "Full SCD Type 2 tier history. Each row is one period the customer held a "
        "given risk tier. valid_to=NULL marks the current active row. Use this table "
        "for point-in-time joins, e.g. to find risk_tier as of a loan's origination_date."
    ),
    "fct_loans_type2": (
        "Loan fact table enriched with risk_tier_at_origination (the customer's tier "
        "at the time of origination, via SCD2 point-in-time join) and risk_tier_current."
    ),
}

# ── SQL validation ──────────────────────────────────────────────────────────

_DDL = re.compile(r'\b(CREATE|DROP|ALTER|TRUNCATE|GRANT|REVOKE)\b', re.IGNORECASE)
_WRITE = re.compile(r'\b(INSERT|UPDATE|DELETE|MERGE|REPLACE)\b', re.IGNORECASE)
_FROM_JOIN = re.compile(r'\b(?:FROM|JOIN)\s+(\w+)', re.IGNORECASE)
_LIMIT = re.compile(r'\bLIMIT\s+(\d+)', re.IGNORECASE)


def _extract_tables(sql: str) -> set[str]:
    """Extract table names referenced after FROM / JOIN keywords.

    Production gap: regex cannot resolve subquery aliases or CTEs that shadow
    table names. Use sqlglot (AST-based parser) for production-grade validation.
    """
    return {m.group(1).lower() for m in _FROM_JOIN.finditer(sql)}


def _enforce_limit(sql: str, max_limit: int) -> str:
    """Inject or downgrade LIMIT clause to cap result set size."""
    match = _LIMIT.search(sql)
    if match:
        existing = int(match.group(1))
        if existing > max_limit:
            return _LIMIT.sub(f'LIMIT {max_limit}', sql)
        return sql
    return f"{sql.rstrip(';')} LIMIT {max_limit}"


def _validate(sql: str, can_write: bool) -> str | None:
    """Return an error message if the SQL fails validation, else None."""
    if _DDL.search(sql):
        return "DDL statements are not permitted"
    if not can_write and _WRITE.search(sql):
        return "Write operations are not permitted for this key"
    blocked = _extract_tables(sql) - QUERYABLE_TABLES
    if blocked:
        return f"Access to table(s) not permitted: {', '.join(sorted(blocked))}"
    return None


# ── Endpoints ───────────────────────────────────────────────────────────────

@router.get("/schema", response_model=SchemaResponse)
@limiter.limit(dynamic_limit)
def get_schema(
    request: Request,
    db: Session = Depends(get_db),
    consumer: dict = Depends(get_consumer),
):
    """Return DB schema as structured JSON for LLM system prompts.

    Only exposes QUERYABLE_TABLES — internal tables stay hidden.
    Includes column names, types, nullability, and a plain-English description
    per table so the LLM understands semantics, not just structure.

    The downstream Text-to-SQL agent calls this endpoint at startup to build its
    system prompt: 'Here are the tables you can query and what they mean.'

    Uses inspect(db.get_bind()) so tests can override get_db and have schema
    inspection reflect the test engine rather than the app's module-level engine.
    """
    inspector = inspect(db.get_bind())
    existing_tables = set(inspector.get_table_names())

    tables = []
    for table_name in sorted(QUERYABLE_TABLES & existing_tables):
        cols = inspector.get_columns(table_name)
        tables.append(
            TableInfo(
                name=table_name,
                description=TABLE_DESCRIPTIONS.get(table_name, ""),
                columns=[
                    ColumnInfo(
                        name=c["name"],
                        type=str(c["type"]),
                        nullable=bool(c.get("nullable", True)),
                    )
                    for c in cols
                ],
            )
        )

    return SchemaResponse(tables=tables, generated_at=datetime.now(timezone.utc))


@router.post("/query/validated", response_model=QueryResponse)
@limiter.limit(dynamic_limit)
def run_validated_query(
    request: Request,
    body: QueryRequest,
    db: Session = Depends(get_db),
    consumer: dict = Depends(get_consumer),
):
    """Execute a SQL string after three-layer validation.

    Validation layers (in order):
      1. DDL block  — no CREATE / DROP / ALTER / TRUNCATE
      2. Write block — no INSERT / UPDATE / DELETE for read-only keys
      3. Table whitelist — only QUERYABLE_TABLES allowed

    Then: enforces a LIMIT cap, executes, logs the call, returns rows.

    This is the endpoint a Text-to-SQL agent calls to execute
    LLM-generated SQL safely. The agent generates; this endpoint decides
    whether it's allowed to run.

    Production gap: regex table extraction can be fooled by subquery aliases
    and CTEs. Replace with sqlglot AST parsing for production use.
    """
    sql = body.sql.strip()
    sql_hash = hashlib.md5(sql.encode()).hexdigest()[:12]

    error = _validate(sql, consumer.get("can_write", False))
    if error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=error)

    safe_sql = _enforce_limit(sql, body.limit)

    start = time.perf_counter()
    try:
        result = db.execute(text(safe_sql))
        rows: list[dict[str, Any]] = [dict(row._mapping) for row in result]
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Query execution failed: {exc}",
        )
    exec_ms = round((time.perf_counter() - start) * 1000, 2)

    masked_key = consumer.get("team", "unknown")
    logger.info(
        "validated_query team=%s sql_hash=%s rows=%d exec_ms=%.1f",
        masked_key, sql_hash, len(rows), exec_ms,
    )

    return QueryResponse(
        rows=rows,
        row_count=len(rows),
        execution_time_ms=exec_ms,
        truncated=len(rows) == body.limit,
        sql_hash=sql_hash,
    )
