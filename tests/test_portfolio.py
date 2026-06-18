from tests.conftest import UW_KEY


def test_portfolio_summary_structure(client):
    """GET /portfolio/summary returns all expected aggregate fields."""
    resp = client.get("/portfolio/summary", headers={"X-API-Key": UW_KEY})
    assert resp.status_code == 200
    data = resp.json()

    assert "total_loans" in data
    assert "total_portfolio_value" in data
    assert "by_status" in data
    assert "avg_principal_by_tier" in data
    assert "generated_at" in data

    assert data["total_loans"] >= 3
    assert float(data["total_portfolio_value"]) > 0
    assert "active" in data["by_status"]
    assert "closed" in data["by_status"]
