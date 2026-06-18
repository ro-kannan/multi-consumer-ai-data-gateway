"""
Tests for /schema and /query/validated — the AI-serving endpoints.

The SQL validator has three blocking layers tested explicitly:
  1. DDL block
  2. Disallowed table block
  3. Write block for read-only keys

These are the guardrails that make it safe for a Text-to-SQL agent to
call this endpoint with generated SQL.
"""

from tests.conftest import FIN_KEY, UW_KEY


def test_schema_endpoint_returns_tables(client):
    """GET /schema returns table metadata that an LLM can use as a system prompt."""
    resp = client.get("/schema", headers={"X-API-Key": UW_KEY})
    assert resp.status_code == 200
    data = resp.json()

    assert "tables" in data
    assert "generated_at" in data

    table_names = [t["name"] for t in data["tables"]]
    assert "customers" in table_names
    assert "dim_customers_history" in table_names

    # Each table has name, description, and columns
    for table in data["tables"]:
        assert "name" in table
        assert "description" in table
        assert "columns" in table
        assert len(table["columns"]) > 0


def test_query_validated_select_success(client):
    """Valid SELECT on an allowed table returns rows and metadata."""
    resp = client.post(
        "/query/validated",
        headers={"X-API-Key": UW_KEY},
        json={"sql": "SELECT customer_id, full_name FROM customers", "limit": 10},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "rows" in data
    assert "row_count" in data
    assert "execution_time_ms" in data
    assert "sql_hash" in data
    assert data["row_count"] <= 10
    assert data["row_count"] >= 2  # at least our 2 seeded customers


def test_query_validated_blocks_ddl(client):
    """DDL statements are blocked regardless of key type."""
    resp = client.post(
        "/query/validated",
        headers={"X-API-Key": FIN_KEY},  # even the write key cannot run DDL
        json={"sql": "DROP TABLE customers", "limit": 10},
    )
    assert resp.status_code == 400
    assert "DDL" in resp.json()["detail"]


def test_query_validated_blocks_disallowed_table(client):
    """Queries against tables not in the whitelist are rejected."""
    resp = client.post(
        "/query/validated",
        headers={"X-API-Key": UW_KEY},
        json={"sql": "SELECT * FROM sqlite_master", "limit": 10},
    )
    assert resp.status_code == 400
    assert "not permitted" in resp.json()["detail"]


def test_query_validated_blocks_write_for_readonly_key(client):
    """Read-only keys cannot execute write statements via /query/validated."""
    resp = client.post(
        "/query/validated",
        headers={"X-API-Key": UW_KEY},
        json={"sql": "DELETE FROM loans WHERE loan_id = 1", "limit": 10},
    )
    assert resp.status_code == 400
    assert "Write" in resp.json()["detail"]
