from tests.conftest import FIN_KEY, UW_KEY


def test_create_loan_success(client):
    """Finance key creates a loan; new record immediately visible in GET /loans/."""
    resp = client.post(
        "/loans/",
        headers={"X-API-Key": FIN_KEY},
        json={
            "customer_id": 2,
            "loan_type": "Personal",
            "principal_amount": "120000",
            "origination_date": "2024-03-01",
        },
    )
    assert resp.status_code == 201
    new_loan_id = resp.json()["loan_id"]
    assert resp.json()["loan_type"] == "Personal"
    assert resp.json()["status"] == "active"

    # Verify new loan appears in the mart (GET /loans/ reads fct_loans_type2)
    list_resp = client.get("/loans/", headers={"X-API-Key": FIN_KEY})
    assert list_resp.status_code == 200
    loan_ids = [item["loan_id"] for item in list_resp.json()["items"]]
    assert new_loan_id in loan_ids


def test_create_loan_read_only_key_rejected(client):
    """Read-only keys (underwriting) cannot POST to /loans/."""
    resp = client.post(
        "/loans/",
        headers={"X-API-Key": UW_KEY},
        json={
            "customer_id": 1,
            "loan_type": "SMB",
            "principal_amount": "500000",
            "origination_date": "2024-03-01",
        },
    )
    assert resp.status_code == 403


def test_get_loan_by_id(client):
    """GET /loans/{id} returns correct loan details from the raw table."""
    resp = client.get("/loans/1", headers={"X-API-Key": UW_KEY})
    assert resp.status_code == 200
    data = resp.json()
    assert data["loan_id"] == 1
    assert data["customer_id"] == 1
    assert data["loan_type"] == "Personal"


def test_get_loan_not_found(client):
    """Non-existent loan ID returns 404."""
    resp = client.get("/loans/9999", headers={"X-API-Key": UW_KEY})
    assert resp.status_code == 404


def test_list_loans_filtered_by_status(client):
    """GET /loans/?loan_status=active returns only active loans with pagination fields."""
    resp = client.get("/loans/?loan_status=active", headers={"X-API-Key": UW_KEY})
    assert resp.status_code == 200
    data = resp.json()
    assert "items" in data
    assert "total" in data
    assert "has_more" in data
    assert "page" in data
    for item in data["items"]:
        assert item["status"] == "active"
