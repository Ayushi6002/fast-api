"""Database-free unit tests for analytics_engine.py."""
from decimal import Decimal
import json
import pandas as pd
import pytest

from analytics_engine import EMP_COLS, PROJ_COLS, compute_analytics


def _df_emp(rows):
    return pd.DataFrame(rows, columns=EMP_COLS)


def _df_proj(rows):
    return pd.DataFrame(rows, columns=PROJ_COLS)


def test_empty_dataframes():
    res = compute_analytics(_df_emp([]), _df_proj([]))
    assert res["kpis"]["records_total"] == 0
    assert res["kpis"]["records_used"] == 0
    assert res["kpis"]["avg_salary_active"] is None
    assert res["kpis"]["utilization_pct"] is None
    assert res["departments"] == []
    assert res["salary_outliers"]["rows"] == []
    json.dumps(res)  # must be JSON-serializable


def test_cleaning_duplicates_placeholders_missing_and_invalid_salaries():
    emp_rows = [
        (1, "Alice", "it", Decimal("50000"), False),
        (2, "Alice", "IT", Decimal("50000"), True),   # duplicate: active wins
        (3, "Bob", "IT", 60000, True),
        (4, "  ", "test", None, True),                # breaks 3 rules, excluded once
        (5, "BadBool", "IT", True, True),             # bool salary rejected
        (6, "NegSal", "IT", -100, True),              # negative salary rejected
    ]
    res = compute_analytics(_df_emp(emp_rows), _df_proj([]))
    assert res["kpis"]["records_total"] == 6
    assert res["kpis"]["records_used"] == 2
    assert res["data_quality"]["excluded_count"] == 4
    issues = {i["rule"]: i["count"] for i in res["data_quality"]["issues"]}
    assert issues["Blank name or department"] == 1
    assert issues["Placeholder text"] == 1
    assert issues["Invalid or non-positive salary"] == 3
    assert issues["Duplicate record"] == 1
    assert res["departments"][0]["department"] == "IT"
    json.dumps(res)


def test_projects_utilization_and_outliers():
    emp_rows = [
        (1, "A", "AI/ML", 100000, True),
        (2, "B", "AI/ML", 100000, True),
        (3, "C", "AI/ML", 100000, True),
        (4, "D", "AI/ML", 250000, True),   # outlier
        (5, "E", "HR", 40000, False),      # inactive
    ]
    proj_rows = [
        (10, "P1", 1, True),
        (11, "P2", 1, True),
        (12, "P3", None, True),   # Not assigned
        (13, "P4", 5, True),      # On hold - needs reassignment
        (14, "P5", 999, True),    # Employee record missing
        (15, "P6", 2, False),     # Closed
    ]
    res = compute_analytics(_df_emp(emp_rows), _df_proj(proj_rows), overload_threshold=2)
    assert res["kpis"]["utilization_pct"] == 25.0
    assert res["kpis"]["bench_count"] == 3
    assert [w["name"] for w in res["workload"]["overloaded"]] == ["A"]
    assert [o["name"] for o in res["salary_outliers"]["rows"]] == ["D"]
    assert res["projects"]["by_status"]["Active"] == 2
    assert res["projects"]["by_status"]["Not assigned"] == 1
    assert res["projects"]["by_status"]["On hold - needs reassignment"] == 1
    assert res["projects"]["by_status"]["Employee record missing"] == 1
    assert res["projects"]["by_status"]["Closed"] == 1
    json.dumps(res)


def test_department_filter_and_unknown():
    emp_rows = [
        (1, "A", "AI/ML", 100000, True),
        (2, "B", "HR", 40000, True),
    ]
    res = compute_analytics(_df_emp(emp_rows), _df_proj([]), department_filter="ai/ml")
    assert res["departments"][0]["department"] == "AI/ML"
    # Company avg = 70000; (100000 - 70000) / 70000 * 100 = 42.9%
    assert res["departments"][0]["vs_company_avg_pct"] == 42.9

    with pytest.raises(ValueError, match="Department not found"):
        compute_analytics(_df_emp(emp_rows), _df_proj([]), department_filter="Unknown")
