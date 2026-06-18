import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.database import Base, engine
from app.rate_limit import limiter
from app.routers import customers, loans, portfolio, query

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Create DB tables on startup (idempotent — skips existing tables).

    Production gap: use Alembic migrations instead of create_all.
    create_all won't ALTER existing tables when models change — Alembic
    generates versioned, reversible migration scripts for schema evolution.
    """
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="Lending Data API — AI-Ready Serving Layer",
    description=(
        "FastAPI service that is the sole gateway to the lending PostgreSQL database. "
        "API key auth per consumer team, per-team rate limiting, and a validated SQL "
        "execution endpoint designed for LLM agents (Text-to-SQL, Slack bot). "
        "Portfolio chain: scd-type2-lending (dbt marts) → this API → text-to-sql-agent → slack-agent-bot."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

# Attach slowapi — middleware intercepts every request; handler converts
# RateLimitExceeded into a clean 429 JSON response.
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

app.include_router(loans.router)
app.include_router(customers.router)
app.include_router(portfolio.router)
app.include_router(query.router)


@app.get("/health", tags=["ops"])
def health():
    """Public health check — no auth required. Used by docker-compose healthcheck."""
    return {"status": "ok"}
