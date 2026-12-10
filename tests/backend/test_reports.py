"""
Tests for reports API endpoints (quarterly performance and monthly trends).
"""
import pytest

from main import orders


def expected_quarter(order_date: str) -> str:
    """Mirror the server's quarter key, e.g. '2025-05-03T...' -> 'Q2-2025'."""
    year = order_date[:4]
    month = int(order_date[5:7])
    return f"Q{(month - 1) // 3 + 1}-{year}"


class TestReportsEndpoints:
    """Test suite for reports endpoints."""

    def test_quarterly_totals_match_raw_orders(self, client):
        """Quarterly order counts and revenue should equal a manual sum over raw orders."""
        response = client.get("/api/reports/quarterly")
        assert response.status_code == 200

        expected = {}
        for order in orders:
            q = expected_quarter(order["order_date"])
            bucket = expected.setdefault(q, {"orders": 0, "revenue": 0.0})
            bucket["orders"] += 1
            bucket["revenue"] += order["total_value"]

        data = response.json()
        assert {row["quarter"] for row in data} == set(expected)
        for row in data:
            assert row["total_orders"] == expected[row["quarter"]]["orders"]
            assert abs(row["total_revenue"] - expected[row["quarter"]]["revenue"]) < 0.01

    def test_quarterly_sorted_chronologically(self, client):
        """Quarters must be ordered by year then quarter number, not by string."""
        data = client.get("/api/reports/quarterly").json()
        keys = [(row["quarter"][-4:], int(row["quarter"][1])) for row in data]
        assert keys == sorted(keys)

    def test_quarterly_warehouse_filter(self, client):
        """Warehouse filter restricts the quarterly totals to that warehouse's orders."""
        warehouse = orders[0]["warehouse"]
        data = client.get(f"/api/reports/quarterly?warehouse={warehouse}").json()

        expected_count = sum(1 for o in orders if o["warehouse"] == warehouse)
        assert sum(row["total_orders"] for row in data) == expected_count

    def test_quarterly_month_filter(self, client):
        """Selecting a single month leaves only that month's orders in the quarterly table."""
        data = client.get("/api/reports/quarterly?month=2025-01").json()

        assert [row["quarter"] for row in data] == ["Q1-2025"]
        expected_count = sum(1 for o in orders if o["order_date"].startswith("2025-01"))
        assert data[0]["total_orders"] == expected_count

    def test_monthly_trends_match_raw_orders(self, client):
        """Monthly order counts and revenue should equal a manual sum over raw orders."""
        response = client.get("/api/reports/monthly-trends")
        assert response.status_code == 200

        expected = {}
        for order in orders:
            ym = order["order_date"][:7]
            bucket = expected.setdefault(ym, {"orders": 0, "revenue": 0.0})
            bucket["orders"] += 1
            bucket["revenue"] += order["total_value"]

        data = response.json()
        assert [row["month"] for row in data] == sorted(expected)
        for row in data:
            assert row["order_count"] == expected[row["month"]]["orders"]
            assert abs(row["revenue"] - expected[row["month"]]["revenue"]) < 0.01

    def test_monthly_trends_status_filter(self, client):
        """Status filter limits monthly order counts to orders with that status."""
        data = client.get("/api/reports/monthly-trends?status=Delivered").json()

        expected_count = sum(1 for o in orders if o["status"].lower() == "delivered")
        assert sum(row["order_count"] for row in data) == expected_count

    def test_monthly_trends_month_filter(self, client):
        """Month filter returns only the selected month."""
        data = client.get("/api/reports/monthly-trends?month=2025-02").json()

        assert all(row["month"] == "2025-02" for row in data)
