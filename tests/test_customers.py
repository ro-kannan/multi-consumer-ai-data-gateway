from tests.conftest import UW_KEY


def test_get_customer_profile(client):
    """GET /customers/{id} returns current-state from dim_customers."""
    resp = client.get("/customers/1", headers={"X-API-Key": UW_KEY})
    assert resp.status_code == 200
    data = resp.json()
    assert data["customer_id"] == 1
    assert data["full_name"] == "Priya Sharma"
    assert data["risk_tier"] == "Standard"  # current tier after the change


def test_get_customer_not_found(client):
    """Non-existent customer ID returns 404."""
    resp = client.get("/customers/9999", headers={"X-API-Key": UW_KEY})
    assert resp.status_code == 404


def test_get_customer_loan_history_scd2(client):
    """GET /customers/{id}/loan-history returns full SCD2 history.

    Customer 1 has 2 rows: one historical (High-Risk, is_current=False)
    and one current (Standard, is_current=True). This proves the API
    correctly surfaces point-in-time tier history, not just the latest state.
    """
    resp = client.get("/customers/1/loan-history", headers={"X-API-Key": UW_KEY})
    assert resp.status_code == 200
    data = resp.json()

    assert data["customer_id"] == 1
    assert len(data["tier_history"]) == 2

    current = [h for h in data["tier_history"] if h["is_current"]]
    historical = [h for h in data["tier_history"] if not h["is_current"]]

    assert len(current) == 1
    assert current[0]["risk_tier"] == "Standard"
    assert current[0]["valid_to"] is None

    assert len(historical) == 1
    assert historical[0]["risk_tier"] == "High-Risk"
    assert historical[0]["valid_to"] is not None
