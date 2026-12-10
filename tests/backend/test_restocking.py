"""
Tests for restocking order endpoints.
"""
import pytest


# Known test data from server/data/demand_forecasts.json:
#   WDG-001: unit_cost 18.5, lead_time_days 10
#   VLV-506: unit_cost 64.0, lead_time_days 18
#   NOPE-000 does not exist
WDG_UNIT_COST = 18.5
VLV_UNIT_COST = 64.0


def _order_payload(budget=5000, items=None):
    """Build a request body; defaults to 100 x WDG-001 and 10 x VLV-506 (total 2490.00)."""
    if items is None:
        items = [
            {"sku": "WDG-001", "quantity": 100},
            {"sku": "VLV-506", "quantity": 10},
        ]
    return {"budget": budget, "items": items}


class TestRestockingOrderEndpoints:
    """Test suite for restocking order endpoints."""

    def test_create_restocking_order(self, client):
        """Test submitting a valid restocking order returns 201 with the created order."""
        response = client.post("/api/restocking-orders", json=_order_payload())
        assert response.status_code == 201

        data = response.json()
        assert data["status"] == "Submitted"
        assert data["order_number"].startswith("RST-")
        assert len(data["items"]) == 2

    def test_order_totals_use_server_prices(self, client):
        """Test line and order totals are computed from forecast prices, not client input."""
        payload = _order_payload()
        # Client tries to supply its own unit cost; the server must ignore it
        payload["items"][0]["unit_cost"] = 0.01

        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 201

        data = response.json()
        lines = {line["sku"]: line for line in data["items"]}
        assert lines["WDG-001"]["unit_cost"] == pytest.approx(WDG_UNIT_COST, abs=0.01)
        assert lines["WDG-001"]["line_total"] == pytest.approx(WDG_UNIT_COST * 100, abs=0.01)
        assert data["total_cost"] == pytest.approx(WDG_UNIT_COST * 100 + VLV_UNIT_COST * 10, abs=0.01)

    def test_lead_time_is_longest_item_lead_time(self, client):
        """Test the order lead time is the max item lead time, and expected delivery follows from it."""
        response = client.post("/api/restocking-orders", json=_order_payload())
        data = response.json()

        # VLV-506 (18 days) is slower than WDG-001 (10 days)
        assert data["lead_time_days"] == 18

        from datetime import datetime
        order_date = datetime.fromisoformat(data["order_date"])
        expected = datetime.fromisoformat(data["expected_delivery"])
        assert (expected - order_date).days == 18

    def test_order_at_exact_budget_is_accepted(self, client):
        """Test a total equal to the budget is allowed (only strictly larger totals are rejected)."""
        response = client.post(
            "/api/restocking-orders",
            json=_order_payload(budget=WDG_UNIT_COST * 100 + VLV_UNIT_COST * 10),
        )
        assert response.status_code == 201

    def test_over_budget_order_rejected(self, client):
        """Test an order whose total exceeds the budget returns 422."""
        response = client.post("/api/restocking-orders", json=_order_payload(budget=100))
        assert response.status_code == 422
        assert "exceeds budget" in response.json()["detail"]

    def test_unknown_sku_rejected(self, client):
        """Test an SKU with no forecast returns 422."""
        payload = _order_payload(items=[{"sku": "NOPE-000", "quantity": 1}])
        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 422
        assert "NOPE-000" in response.json()["detail"]

    def test_duplicate_sku_rejected(self, client):
        """Test repeating a SKU is rejected, so spend is not double-counted against the budget."""
        payload = _order_payload(items=[
            {"sku": "WDG-001", "quantity": 1},
            {"sku": "WDG-001", "quantity": 1},
        ])
        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 422

    @pytest.mark.parametrize("quantity", [0, -5])
    def test_non_positive_quantity_rejected(self, client, quantity):
        """Test quantities of zero or less fail Pydantic validation with 422."""
        payload = _order_payload(items=[{"sku": "WDG-001", "quantity": quantity}])
        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 422

    def test_empty_items_rejected(self, client):
        """Test an order with no items fails validation."""
        response = client.post("/api/restocking-orders", json=_order_payload(items=[]))
        assert response.status_code == 422

    def test_negative_budget_rejected(self, client):
        """Test a negative budget fails validation."""
        response = client.post("/api/restocking-orders", json=_order_payload(budget=-1))
        assert response.status_code == 422

    def test_list_returns_newest_first(self, client):
        """Test GET lists submitted orders with the most recent first."""
        first = client.post("/api/restocking-orders", json=_order_payload()).json()
        second = client.post(
            "/api/restocking-orders",
            json=_order_payload(items=[{"sku": "GSK-203", "quantity": 5}]),
        ).json()

        response = client.get("/api/restocking-orders")
        assert response.status_code == 200
        ids = [order["id"] for order in response.json()]
        assert ids.index(second["id"]) < ids.index(first["id"])

    def test_orders_list_unchanged_by_restocking(self, client):
        """Test restocking orders do not leak into the seeded orders dataset or dashboard totals."""
        before = len(client.get("/api/orders").json())
        client.post("/api/restocking-orders", json=_order_payload())
        after = len(client.get("/api/orders").json())
        assert before == after

    def test_restocking_state_isolated_between_tests(self, client):
        """Test the autouse fixture resets the list, so this test sees an empty list."""
        assert client.get("/api/restocking-orders").json() == []
