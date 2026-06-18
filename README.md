# Lending Data API — AI-Ready Serving Layer

**Stack:** FastAPI · SQLAlchemy 2.0 · PostgreSQL · slowapi · pytest

A FastAPI service that acts as the sole data access layer over a lending PostgreSQL database — a pattern seen across industries (BFSI, healthcare, retail, HR) wherever multiple internal teams and AI agents need access to the same operational data with different permissions and rate limits.

**Problem:** Multiple consumers — underwriting, collections, finance, and an AI agent — all need access to the same loan data. A shared database connection cannot enforce per-team rate limits, restrict write access to a single team, or safely expose the schema to an LLM.

**Solution:** A single API gateway with API key auth per consumer, per-key rate limiting, read/write permission separation, a `/schema` endpoint that feeds LLM system prompts, and a validated SQL execution endpoint that lets AI agents query data without direct database access.

The API extends the SCD Type 2 data model from [scd-type2-lending](https://github.com/ro-kannan/scd-type2-lending) and is purpose-built to feed a Text-to-SQL agent and Slack bot downstream.

**Portfolio chain:**

```
scd-type2-lending (dbt SCD2 marts) → lending-data-api (this API) → text-to-sql-agent → slack-agent-bot
```

---

## Architecture

```mermaid
flowchart LR
    subgraph consumers["Consumer Teams"]
        UW["Underwriting\n100 req/min · read"]
        CO["Collections\n50 req/min · read"]
        FI["Finance\n30 req/min · read+write"]
        AG["AI Agent\n(Text-to-SQL)"]
    end

    subgraph api["FastAPI — Lending Data API"]
        AUTH["X-API-Key Auth\n+ Per-key Rate Limiter"]
        R1["/loans\nCRUD + filters"]
        R2["/customers\nProfile + SCD2 history"]
        R3["/portfolio/summary\nAggregate view"]
        R4["/schema\nLLM system prompt feed"]
        R5["/query/validated\nSafe SQL execution"]
    end

    subgraph db["PostgreSQL"]
        T1["customers\nraw"]
        T2["loans\nraw"]
        T3["dim_customers\ncurrent state"]
        T4["dim_customers_history\nSCD2 full history"]
        T5["fct_loans_type2\nenriched mart"]
    end

    consumers -->|"X-API-Key header"| AUTH
    AUTH --> R1 & R2 & R3 & R4 & R5
    R1 --> T2 & T5
    R2 --> T3 & T4
    R3 --> T5
    R4 -->|"introspect schema"| db
    R5 -->|"validated SQL"| db
```

---

## Endpoints

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/health` | None | Public health check |
| `POST` | `/loans/` | Finance key (write) | Create loan — dual-writes to `loans` + `fct_loans_type2` |
| `GET` | `/loans/` | Any key | List loans with filters (status, risk tier, date range) + pagination |
| `GET` | `/loans/{loan_id}` | Any key | Get single loan |
| `GET` | `/customers/{customer_id}` | Any key | Current customer profile from `dim_customers` |
| `GET` | `/customers/{customer_id}/loan-history` | Any key | Full SCD2 tier history from `dim_customers_history` |
| `GET` | `/portfolio/summary` | Any key | Aggregate view: loan counts by status, avg principal by risk tier |
| `GET` | `/schema` | Any key | DB schema as structured JSON — feed into LLM system prompts |
| `POST` | `/query/validated` | Any key | Execute SQL after 3-layer validation (for AI agents) |

---

## Key Design Decisions

**1. Per-consumer API keys, not one shared key**

Three teams get separate keys with distinct rate limits and permissions. Underwriting gets 100 req/min read-only; Finance gets 30 req/min with write access. A single shared key cannot enforce this boundary — if one team hammers the API, others are unaffected. The same principle applies to AI agents: the Text-to-SQL agent gets its own key, so its query volume is isolated from operational traffic.

*Production gap:* Keys are loaded from environment variables at startup. Production: AWS Secrets Manager or HashiCorp Vault — store keys encrypted at rest, support rotation without a service restart.

**2. `POST /loans/` dual-writes to raw table + mart**

When Finance creates a new loan, it writes to both `loans` (raw) and `fct_loans_type2` (mart) in a single transaction. `risk_tier_at_origination` is captured at creation time from `dim_customers` — because the tier is correct by definition at origination, no point-in-time join is needed. `GET /loans/` then reads from the mart immediately.

*Production gap:* Synchronous dual-writes work at low loan volume. At scale, the preferred pattern is event-driven: `POST /loans/` writes to the raw table and publishes to SQS or Kafka; a downstream consumer (or dbt Cloud job) updates the mart asynchronously. The mart is owned in one place.

**3. Analytical reads go to the mart, not the live table**

`GET /loans/` (with filters) and `GET /portfolio/summary` read from `fct_loans_type2`, not `loans`. This prevents Finance month-end reporting queries from competing with active loan origination. The mart carries `risk_tier_at_origination` — the historical tier at the time of each loan — which the raw table cannot answer without a SCD2 join.

*Production gap:* `/portfolio/summary` is recalculated on every call. Add Redis caching with a 15-minute TTL — this aggregate doesn't change on every loan event.

**4. `/schema` endpoint for LLM system prompt injection**

The downstream Text-to-SQL agent calls this endpoint at startup to build its system prompt: "here are the tables you can query and what each column means." The response includes column names, types, nullability, and a plain-English description per table. Only the five whitelisted tables are exposed — internal SQLAlchemy metadata tables stay hidden.

**5. `/query/validated` — 3-layer SQL safety for AI agents**

LLMs generate SQL; this endpoint decides whether it's allowed to run.

| Layer | What it blocks |
|-------|---------------|
| DDL block | `CREATE`, `DROP`, `ALTER`, `TRUNCATE`, `GRANT`, `REVOKE` |
| Write block | `INSERT`, `UPDATE`, `DELETE`, `MERGE` for read-only keys |
| Table whitelist | Any table not in the five allowed tables |

A `LIMIT` cap is enforced regardless of what the LLM requested. Every execution is logged with team name, SQL hash, row count, and execution time.

*Production gap:* Regex cannot resolve subquery aliases or CTEs that shadow table names. Replace with [sqlglot](https://github.com/tobymao/sqlglot) AST parsing for production-grade validation.

**6. In-memory rate limiting via slowapi**

Per-key rate limits are enforced by slowapi, which wraps fastapi. Bucket state is stored in process memory. Simplest possible implementation.

*Production gap:* In-memory buckets are lost on restart and don't work across multiple API instances. Production: Redis-backed storage (slowapi supports this with `slowapi.util.get_remote_address` + `limits[redis://...]`).

---

## Who Else Has This Problem

| Industry | Same Pattern |
|----------|-------------|
| **Insurance** | Claims data accessed by fraud, actuarial, and customer service — each needs different fields and rate limits |
| **Healthcare** | Patient record API serving clinical staff, billing, and AI diagnostic tools — HIPAA-compliant access control per consumer |
| **Retail / e-commerce** | Order data API feeding inventory, finance, and a recommendation agent — write access only for the order management system |
| **HR / HRIS** | Employee data API for payroll, IT provisioning, and an internal AI copilot — strong separation of read vs write consumers |

---

## Production Gaps Summary

| Gap | This project | Production alternative |
|-----|-------------|----------------------|
| Schema migrations | SQLAlchemy `create_all` on startup | Alembic versioned migrations |
| Secret management | Env vars at startup | AWS Secrets Manager / HashiCorp Vault with key rotation |
| Rate limit storage | In-process memory | Redis-backed slowapi storage |
| Dual-write pattern | Synchronous in-transaction | Event-driven (SQS/Kafka → async consumer → dbt) |
| Pagination | Offset-based | Cursor-based (keyed on `loan_id`) for tables >100K rows |
| SQL validation | Regex (`re`) | sqlglot AST parser |
| Portfolio summary | Computed per request | Redis cache with 15-min TTL |

---

## How to Run

### Option A — Docker Compose (recommended)

```bash
# 1. Copy env file and fill in values
cp .env.example .env

# 2. Start Postgres + API
docker compose up --build

# 3. Seed the database (runs inside the container where deps are already installed)
docker compose exec api python scripts/seed_db.py

# 4. Open Swagger UI
open http://localhost:8000/docs
```

### Option B — Local (without Docker)

```bash
# 1. Create virtual env
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. Start Postgres separately, then:
cp .env.example .env   # set DATABASE_URL to your local Postgres

# 3. Run the API
uvicorn app.main:app --reload

# 4. Seed
python scripts/seed_db.py
```

### Authenticate

All endpoints except `/health` require `X-API-Key` header. Use the values from your `.env`:

```bash
# Read endpoint (underwriting key)
curl -H "X-API-Key: $API_KEY_UNDERWRITING" http://localhost:8000/loans/?page_size=5

# Schema endpoint (any key)
curl -H "X-API-Key: $API_KEY_COLLECTIONS" http://localhost:8000/schema

# Validated SQL query
curl -X POST http://localhost:8000/query/validated \
  -H "X-API-Key: $API_KEY_UNDERWRITING" \
  -H "Content-Type: application/json" \
  -d '{"sql": "SELECT risk_tier_at_origination, COUNT(*) FROM fct_loans_type2 GROUP BY 1", "limit": 100}'
```

### Run Tests

```bash
pip install -r requirements.txt
pytest tests/ -v
```

Tests use SQLite in-memory via SQLAlchemy `StaticPool` — no Postgres required.

---

## Sample Output

**`GET /portfolio/summary`** — aggregate view across 150 seeded loans:

```json
{
  "total_loans": 150,
  "total_portfolio_value": "299184203.04",
  "by_status": {"active": 93, "closed": 49, "defaulted": 8},
  "avg_principal_by_tier": {
    "High-Risk": "1832441.36",
    "Premium": "1882002.85",
    "Standard": "2085798.53"
  }
}
```

**`POST /query/validated`** — risk tier breakdown via LLM-generated SQL:

```json
{
  "rows": [
    {"risk_tier_at_origination": "Standard", "cnt": 70},
    {"risk_tier_at_origination": "Premium",  "cnt": 63},
    {"risk_tier_at_origination": "High-Risk","cnt": 17}
  ],
  "row_count": 3,
  "execution_time_ms": 1.07,
  "truncated": false,
  "sql_hash": "cfedd059beba"
}
```

The `sql_hash` in the query response matches what appears in the application logs — every execution is traceable by team, hash, row count, and timing.

---

## Stats

- 9 endpoints across 4 routers
- 5 tables (2 raw + 3 mart/dimension)
- 3 consumer profiles with distinct rate limits and permissions
- 14 pytest tests
- 3-layer SQL validator on `/query/validated`
