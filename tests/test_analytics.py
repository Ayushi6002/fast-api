"""Tests for analytics.py and /analytics/* endpoints."""
from decimal import Decimal
import psycopg
import pytest
from fastapi import HTTPException

from analytics import _compute_analytics
from conftest import sql


def test_analytics_requires_auth(client):
    assert client.get("/analytics/summary").status_code == 401
    assert client.get("/analytics/department/IT").status_code == 401


def test_analytics_empty_db(client, headers):
    assert sql("SELECT COUNT(*) FROM employees")[0][0] == 0
    assert sql("SELECT COUNT(*) FROM project")[0][0] == 0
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
    # Non-positive salary is rejected at DB level by salary_minimum_check (salary >= 1000);
    # see test_compute_analytics_hand_computed_rules for non-positive salary cleaning coverage.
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
        ('Alice', 'IT', 60000, FALSE)
        """
    )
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
    assert kpis["records_total"] == 8
    assert kpis["records_used"] == 5
    assert kpis["active"] == 4
    assert kpis["deactivated"] == 1
    assert kpis["utilization_pct"] == 25.0
    assert kpis["bench_count"] == 3
    assert data["data_quality"]["excluded_count"] == 3

    assert len(data["workload"]["overloaded"]) == 1
    assert data["workload"]["overloaded"][0]["name"] == "Bob"
    assert data["projects"]["by_status"]["Active"] == 3
    assert data["projects"]["by_status"]["Closed"] == 1
    assert data["projects"]["by_status"]["Not assigned"] == 1
    assert data["projects"]["by_status"]["On hold - needs reassignment"] == 1
    assert len(data["projects"]["needs_attention"]) == 2


def test_analytics_department_endpoint(client, headers):
    sql("INSERT INTO employees (name, department, salary, is_active) VALUES ('Alice', 'Engineering', 90000, TRUE)")
    r_ok = client.get("/analytics/department/engineering", headers=headers)
    assert r_ok.status_code == 200
    assert r_ok.json()["kpis"]["active"] == 1

    r_404 = client.get("/analytics/department/NonExistent", headers=headers)
    assert r_404.status_code == 404


def test_analytics_overload_threshold_validation(client, headers):
    assert client.get("/analytics/summary?overload_threshold=1", headers=headers).status_code == 422
    assert client.get("/analytics/summary?overload_threshold=2", headers=headers).status_code == 200
    assert client.get("/analytics/summary?overload_threshold=20", headers=headers).status_code == 200
    assert client.get("/analytics/summary?overload_threshold=21", headers=headers).status_code == 422


def test_compute_analytics_hand_computed_rules():
    emp_rows = [
        (1, "Alice", "it", Decimal("50000"), False),
        (2, "Alice", "IT", Decimal("50000"), True),   # duplicate: active wins over id=1
        (3, "Bob", "IT", 52000, True),
        (4, "Carol", "IT", 54000, True),
        (5, "Dave", "IT", 200000, True),              # IQR outlier
        (6, "  ", "test", None, True),                # breaks 3 rules, excluded once
    ]
    proj_rows = [
        (10, "Alpha", 2, True),
        (11, "Beta", 2, True),
    ]
    res = _compute_analytics(emp_rows, proj_rows, overload_threshold=2)
    assert res["kpis"]["records_total"] == 6
    assert res["kpis"]["records_used"] == 4
    assert res["data_quality"]["excluded_count"] == 2
    issues = {i["rule"]: i["count"] for i in res["data_quality"]["issues"]}
    assert issues["Blank name or department"] == 1
    assert issues["Placeholder text"] == 1
    assert issues["Invalid or non-positive salary"] == 1
    assert issues["Duplicate record"] == 1
    assert res["departments"][0]["department"] == "IT"
    assert [o["name"] for o in res["salary_outliers"]["rows"]] == ["Dave"]
    assert [w["name"] for w in res["workload"]["overloaded"]] == ["Alice"]

    with pytest.raises(HTTPException) as exc:
        _compute_analytics(emp_rows, proj_rows, 3, department_filter="Unknown")
    assert exc.value.status_code == 404


def test_department_slash_and_vs_company_avg():
    # Company: AI/ML (4 emps: 100k, 100k, 100k, 100k -> avg 100,000)
    #          HR    (2 emps: 40k, 40k -> avg 40,000)
    # Full company avg = (4*100000 + 2*40000) / 6 = 480000 / 6 = 80,000
    # vs_company_avg_pct for AI/ML = (100000 - 80000) / 80000 * 100 = 25.0%
    emp_rows = [
        (1, "A", "AI/ML", 100000, True),
        (2, "B", "AI/ML", 100000, True),
        (3, "C", "AI/ML", 100000, True),
        (4, "D", "AI/ML", 100000, True),
        (5, "E", "HR", 40000, True),
        (6, "F", "HR", 40000, True),
    ]
    res = _compute_analytics(emp_rows, [], 3, department_filter="AI/ML")
    assert res["departments"][0]["department"] == "AI/ML"
    assert res["departments"][0]["vs_company_avg_pct"] == 25.0


def test_department_slash_route(client, headers):
    sql("INSERT INTO employees (name, department, salary, is_active) VALUES ('A', 'AI/ML', 100000, TRUE)")
    r_ok = client.get("/analytics/department/AI%2FML", headers=headers)
    assert r_ok.status_code == 200
    assert r_ok.json()["departments"][0]["department"] == "AI/ML"

    r_404 = client.get("/analytics/department/Nope", headers=headers)
    assert r_404.status_code == 404
    assert r_404.json()["detail"] == "Department not found"


def test_db_rejects_salary_below_minimum():
    with pytest.raises(psycopg.errors.CheckViolation):
        sql("INSERT INTO employees (name, department, salary, is_active) VALUES ('BadSal', 'IT', 0, TRUE)")
