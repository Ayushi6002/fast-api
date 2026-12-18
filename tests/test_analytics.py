"""Tests for /analytics/summary endpoint."""
from conftest import sql


def test_analytics_requires_auth(client):
    assert client.get("/analytics/summary").status_code == 401


def test_analytics_empty_db(client, headers):
    r = client.get("/analytics/summary", headers=headers)
    assert r.status_code == 200
    data = r.json()
    kpis = data["kpis"]
    assert kpis["records_total"] == 0
    assert kpis["records_used"] == 0
    assert kpis["active"] == 0
    assert kpis["avg_salary_active"] is None
    assert kpis["utilization_pct"] is None
    assert data["departments"] == []
    assert data["salary_outliers"]["rows"] == []


def test_analytics_cleaning_and_kpis(client, headers):
    # Insert raw rows directly to test cleaning rules
    sql(
        """
        INSERT INTO employees (name, department, salary, is_active) VALUES
        ('Alice', 'it', 60000, TRUE),
        ('Bob', 'IT', 80000, TRUE),
        ('Charlie', 'IT', 70000, TRUE),
        ('Dave', 'HR', 50000, TRUE),
        ('Eve', 'HR', 50000, FALSE),
        ('test', 'IT', 40000, TRUE),
        ('  ', 'IT', 40000, TRUE),
        ('BadSal', 'IT', 0, TRUE),
        ('Alice', 'IT', 60000, FALSE)
        """
    )
    # Assign 3 open projects to Bob (id=2), 1 closed to Alice (id=1), 1 unassigned, 1 missing emp
    sql(
        """
        INSERT INTO project (proj_name, emp_id, is_active) VALUES
        ('P1', 2, TRUE),
        ('P2', 2, TRUE),
        ('P3', 2, TRUE),
        ('P4', 1, FALSE),
        ('P5', NULL, TRUE),
        ('P6', 5, TRUE)
        """
    )

    r = client.get("/analytics/summary?overload_threshold=3", headers=headers)
    assert r.status_code == 200
    data = r.json()

    kpis = data["kpis"]
    assert kpis["records_total"] == 9
    assert kpis["records_used"] == 5
    assert kpis["active"] == 4
    assert kpis["deactivated"] == 1
    assert kpis["utilization_pct"] == 25.0  # only Bob (1/4) has open projects
    assert kpis["bench_count"] == 3

    assert len(data["workload"]["overloaded"]) == 1
    assert data["workload"]["overloaded"][0]["name"] == "Bob"
    assert data["projects"]["by_status"]["Active"] == 3
    assert data["projects"]["by_status"]["Closed"] == 1
    assert data["projects"]["by_status"]["Not assigned"] == 1
    assert data["projects"]["by_status"]["On hold - needs reassignment"] == 1
    assert len(data["projects"]["needs_attention"]) == 2


def test_analytics_overload_threshold_validation(client, headers):
    assert client.get("/analytics/summary?overload_threshold=1", headers=headers).status_code == 422
    assert client.get("/analytics/summary?overload_threshold=21", headers=headers).status_code == 422
