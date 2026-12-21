"""Tests for Slice S1: Executive Command Center service, endpoint, guards, and pure rules."""
from datetime import date, timedelta
from decimal import Decimal
import json
import re

import psycopg
import pytest

from conftest import connect, sql
import executive
import main
import portfolio_config
from project_metrics import (
    calculate_utilization,
    classify_budget_state,
    classify_project_health,
    classify_spend_state,
)

MONEY_RE = re.compile(r"^-?\d+\.\d{2}$")


def _assert_no_floats(obj, path="$"):
    assert not isinstance(obj, float), f"Found float at {path}: {obj!r}"
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _assert_no_floats(v, f"{path}[{i}]")


def _assert_no_sensitive_data(body: dict, forbidden_values: list[str] | None = None):
    raw = json.dumps(body).lower()
    for forbidden_key in ("salary", "email", "password_hash", "access_token", "bearer"):
        assert forbidden_key not in raw, f"Sensitive term {forbidden_key!r} leaked in response"
    for val in forbidden_values or []:
        if val:
            assert val.lower() not in raw, f"Forbidden value {val!r} leaked in response"


def _create_project(client, headers, name: str, emp_id: int | None = None, is_active: bool = True) -> int:
    r = client.post("/projects", headers=headers, json={"proj_name": name, "emp_id": emp_id, "is_active": is_active})
    assert r.status_code == 200
    return r.json()["project_id"]


def _create_plan(client, headers, proj_id: int, **kwargs):
    payload = {"proj_id": proj_id, **kwargs}
    r = client.post("/portfolio/plans", headers=headers, json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _create_employee(client, headers, name: str, dept: str = "IT", salary: int = 60000) -> int:
    r = client.post("/employees", headers=headers, json={"name": name, "department": dept, "salary": salary})
    assert r.status_code == 200
    return r.json()["employee_id"]


def _table_counts() -> dict[str, int]:
    tables = (
        "employees",
        "project",
        "project_plans",
        "project_expenses",
        "project_milestones",
        "project_assignments",
        "project_deadline_changes",
        "project_risks",
    )
    return {t: sql(f"SELECT COUNT(*) FROM {t}")[0][0] for t in tables}


# ------------------------------------------------------------------
# Pure function tests
# ------------------------------------------------------------------


def test_classify_project_health_rules():
    as_of = date(2026, 6, 15)

    assert classify_project_health(None, None, as_of, 0, 0, None, None, None, None, None)["health"] == "Not planned"
    assert classify_project_health("Completed", date(2026, 1, 1), as_of, 0, 1, None, None, None, None, None)["health"] == "Completed"
    assert classify_project_health("Cancelled", date(2026, 1, 1), as_of, 0, 1, None, None, None, None, None)["health"] == "Cancelled"
    assert classify_project_health("On Hold", date(2026, 1, 1), as_of, 0, 1, None, None, None, None, None)["health"] == "On Hold"

    # Delayed: past deadline or overdue milestone
    assert classify_project_health("Active", date(2026, 6, 14), as_of, 2, 0, Decimal("1000"), Decimal("50"), Decimal("1.0"), Decimal("1.0"), Decimal("1000"))["health"] == "Delayed"
    assert classify_project_health("Active", date(2026, 6, 15), as_of, 2, 1, Decimal("1000"), Decimal("50"), Decimal("1.0"), Decimal("1.0"), Decimal("1000"))["health"] == "Delayed"

    # At Risk: CPI/SPI < 0.95, utilization >= 85%, EAC > BAC, unresolved high risk
    assert classify_project_health("Active", date(2026, 7, 1), as_of, 2, 0, Decimal("1000"), Decimal("50"), Decimal("0.949"), Decimal("1.0"), Decimal("1000"))["health"] == "At Risk"
    assert classify_project_health("Active", date(2026, 7, 1), as_of, 2, 0, Decimal("1000"), Decimal("50"), Decimal("1.0"), Decimal("0.949"), Decimal("1000"))["health"] == "At Risk"
    assert classify_project_health("Active", date(2026, 7, 1), as_of, 2, 0, Decimal("1000"), Decimal("85.00"), Decimal("1.0"), Decimal("1.0"), Decimal("1000"))["health"] == "At Risk"
    assert classify_project_health("Active", date(2026, 7, 1), as_of, 2, 0, Decimal("1000"), Decimal("50"), Decimal("1.0"), Decimal("1.0"), Decimal("1000.01"))["health"] == "At Risk"
    assert classify_project_health("Active", date(2026, 7, 1), as_of, 2, 0, Decimal("1000"), Decimal("50"), Decimal("1.0"), Decimal("1.0"), Decimal("1000"), unresolved_high_risk_count=1)["health"] == "At Risk"

    # Not enough data: never On Track when milestones or budget missing
    assert classify_project_health("Active", date(2026, 7, 1), as_of, 0, 0, Decimal("1000"), None, None, None, None)["health"] == "Not enough data"
    assert classify_project_health("Active", date(2026, 7, 1), as_of, 2, 0, None, None, None, None, None)["health"] == "Not enough data"

    # On Track: data exists and no warning triggers
    assert classify_project_health("Active", date(2026, 6, 15), as_of, 2, 0, Decimal("1000"), Decimal("84.99"), Decimal("0.950"), Decimal("0.950"), Decimal("1000"))["health"] == "On Track"


def test_spend_budget_and_utilization_helpers():
    assert classify_spend_state(False, False, None) == "Not configured"
    assert classify_spend_state(True, False, None) == "Not reported"
    assert classify_spend_state(True, True, Decimal("0.00")) == "Confirmed zero"
    assert classify_spend_state(True, True, Decimal("10.00")) == "Recorded"

    assert classify_budget_state(None, None, None) == "Not configured"
    assert classify_budget_state(Decimal("100"), None, None) == "Not reported"
    assert classify_budget_state(Decimal("100"), Decimal("100.01"), Decimal("100.01")) == "Over budget"
    assert classify_budget_state(Decimal("100"), Decimal("85.00"), Decimal("85.00")) == "Approaching budget"
    assert classify_budget_state(Decimal("100"), Decimal("84.99"), Decimal("84.99")) == "Within budget"

    u_empty = calculate_utilization(100, 0)
    assert u_empty["utilization_ratio"] is None
    assert u_empty["utilization_pct"] is None
    assert u_empty["fte"] == Decimal("1.00")

    u = calculate_utilization(250, 4)
    assert u["fte"] == Decimal("2.50")
    assert u["utilization_ratio"] == Decimal("0.63")
    assert u["utilization_pct"] == Decimal("62.50")


# ------------------------------------------------------------------
# Auth, validation, empty DB, read-only & security tests
# ------------------------------------------------------------------


def test_executive_auth_role_and_validation(client, headers, monkeypatch):
    assert client.get("/executive/summary").status_code == 401
    assert client.get("/executive/summary", headers={"Authorization": "Bearer bad-token"}).status_code == 401
    assert client.get("/executive/summary?as_of=not-a-date", headers=headers).status_code == 422

    monkeypatch.setattr(portfolio_config, "MANAGEMENT_ROLES", frozenset({"admin"}))
    assert client.get("/executive/summary", headers=headers).status_code == 403


def test_executive_empty_database(client, headers):
    r = client.get("/executive/summary?as_of=2026-06-15", headers=headers)
    assert r.status_code == 200
    body = r.json()
    _assert_no_floats(body)
    _assert_no_sensitive_data(body, ["tester@example.com"])

    assert body["company_overview"]["total_projects"] == 0
    assert body["financial_overview"]["total_approved_budget"] == "0.00"
    assert body["financial_overview"]["total_actual_expenditure"] == "0.00"
    assert body["workforce_overview"]["utilization_pct"] is None
    assert body["management_alerts"] == []
    assert len(body["executive_insights"]) == 1
    assert "No projects" in body["executive_insights"][0]["statement"]


def test_executive_read_only_connection_and_no_side_effects(client, headers, employee_id):
    pid = _create_project(client, headers, "RO Project", emp_id=employee_id)
    _create_plan(client, headers, pid, status="Active", bac="100000.00", current_end_date="2026-07-01")
    before = _table_counts()

    r = client.get("/executive/summary?as_of=2026-06-15", headers=headers)
    assert r.status_code == 200
    assert _table_counts() == before

    # Attempt INSERT on the same connection used by compute_executive_summary
    with connect() as conn:
        executive.compute_executive_summary(conn, date(2026, 6, 15))
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO project (proj_name, is_active) VALUES (%s, TRUE)",
                    ("Should Fail",),
                )


# ------------------------------------------------------------------
# Core business semantics: spend states, soft delete, fan-out, as_of
# ------------------------------------------------------------------


def test_distinct_spend_states_and_soft_delete_excluded(client, headers):
    p_unplanned = _create_project(client, headers, "Unplanned Proj")
    p_not_reported = _create_project(client, headers, "No Tracking Proj")
    p_zero = _create_project(client, headers, "Confirmed Zero Proj")
    p_recorded = _create_project(client, headers, "Recorded Spend Proj")

    _create_plan(client, headers, p_not_reported, status="Active", bac="100000.00")
    _create_plan(client, headers, p_zero, status="Active", bac="100000.00")
    _create_plan(client, headers, p_recorded, status="Active", bac="100000.00")

    r_zero = client.post(f"/portfolio/plans/{p_zero}/cost-tracking/confirm-no-spend", headers=headers)
    assert r_zero.status_code == 200

    e1 = client.post(
        f"/portfolio/plans/{p_recorded}/expenses",
        headers=headers,
        json={"amount": "25000.50", "expense_date": "2026-06-01", "category": "Hardware", "description": "Server"},
    )
    e2 = client.post(
        f"/portfolio/plans/{p_recorded}/expenses",
        headers=headers,
        json={"amount": "99999.99", "expense_date": "2026-06-02", "category": "Other", "description": "Duplicate"},
    )
    assert e1.status_code == 201 and e2.status_code == 201
    # Soft-delete e2 — must be excluded
    assert client.delete(f"/portfolio/plans/{p_recorded}/expenses/{e2.json()['expense_id']}", headers=headers).status_code == 200

    r = client.get("/executive/summary?as_of=2026-06-15", headers=headers)
    assert r.status_code == 200
    body = r.json()
    _assert_no_floats(body)

    by_id = {p["proj_id"]: p for p in body["projects"]}
    assert by_id[p_unplanned]["spend_state"] == "Not configured"
    assert by_id[p_unplanned]["budget_state"] == "Not configured"
    assert by_id[p_unplanned]["actual_cost"] is None

    assert by_id[p_not_reported]["spend_state"] == "Not reported"
    assert by_id[p_not_reported]["budget_state"] == "Not reported"
    assert by_id[p_not_reported]["actual_cost"] is None

    assert by_id[p_zero]["spend_state"] == "Confirmed zero"
    assert by_id[p_zero]["budget_state"] == "Within budget"
    assert by_id[p_zero]["actual_cost"] == "0.00"

    assert by_id[p_recorded]["spend_state"] == "Recorded"
    assert by_id[p_recorded]["actual_cost"] == "25000.50"
    assert MONEY_RE.match(by_id[p_recorded]["actual_cost"])

    # Verify consistency with /portfolio/summary
    pf = client.get("/portfolio/summary", headers=headers).json()["overview"]
    fin = body["financial_overview"]
    assert fin["total_approved_budget"] == pf["total_approved_budget"]
    assert fin["total_actual_expenditure"] == pf["total_actual_expenditure"]
    assert fin["over_budget_count"] == pf["over_budget_count"]
    assert fin["cost_tracking_not_started_count"] == pf["cost_tracking_not_started_count"]
    assert fin["confirmed_zero_spend_count"] == pf["confirmed_zero_spend_count"]
    assert fin["recorded_spend_count"] == pf["recorded_spend_count"]


def test_fan_out_does_not_multiply_totals(client, headers):
    e1 = _create_employee(client, headers, "Dev A")
    e2 = _create_employee(client, headers, "Dev B")
    e3 = _create_employee(client, headers, "Dev C")

    pid = _create_project(client, headers, "FanOut Test", emp_id=e1)
    _create_plan(
        client,
        headers,
        pid,
        status="Active",
        bac="100000.00",
        required_headcount=4,
        planned_start_date="2026-06-01",
        original_end_date="2026-07-15",
    )

    # 3 expenses summing to 30000.00
    for amt in ("10000.00", "12500.25", "7499.75"):
        r = client.post(
            f"/portfolio/plans/{pid}/expenses",
            headers=headers,
            json={"amount": amt, "expense_date": "2026-06-05", "category": "Software & Licenses", "description": "Lic"},
        )
        assert r.status_code == 201

    # 3 assignments (total allocation 200% = 2.00 FTE)
    for eid, alloc in ((e1, 100), (e2, 50), (e3, 50)):
        sql(
            "INSERT INTO project_assignments (proj_id, employee_id, role, allocation_pct) VALUES (%s, %s, %s, %s)",
            (pid, eid, "Engineer", alloc),
        )

    # 3 milestones
    for i in range(3):
        r = client.post(
            f"/portfolio/plans/{pid}/milestones",
            headers=headers,
            json={
                "title": f"MS {i+1}",
                "status": "In Progress",
                "weight": "1.00",
                "planned_start": "2026-06-01",
                "planned_end": "2026-07-10",
                "completion_pct": "50.00",
            },
        )
        assert r.status_code == 201

    r = client.get("/executive/summary?as_of=2026-06-15", headers=headers)
    assert r.status_code == 200
    body = r.json()
    _assert_no_floats(body)
    _assert_no_sensitive_data(body)

    p = body["projects"][0]
    assert p["actual_cost"] == "30000.00"
    assert p["expense_count"] == 3
    assert p["assigned_employee_count"] == 3
    assert p["assignment_count"] == 3
    assert p["fte"] == "2.00"
    assert p["staffing_gap"] == 1
    assert p["milestone_count"] == 3
    assert body["financial_overview"]["total_actual_expenditure"] == "30000.00"
    assert body["workforce_overview"]["utilization_pct"] == "66.67"


def test_as_of_boundary_dates_and_deadline_windows(client, headers):
    as_of = date(2026, 6, 15)
    p_late = _create_project(client, headers, "Late")
    p_today = _create_project(client, headers, "Due Today")
    p_7 = _create_project(client, headers, "Due 7")
    p_15 = _create_project(client, headers, "Due 15")
    p_30 = _create_project(client, headers, "Due 30")
    p_31 = _create_project(client, headers, "Due 31")

    for pid, offset in ((p_late, -1), (p_today, 0), (p_7, 7), (p_15, 15), (p_30, 30), (p_31, 31)):
        _create_plan(
            client,
            headers,
            pid,
            status="Active",
            bac="50000.00",
            current_end_date=(as_of + timedelta(days=offset)).isoformat(),
        )

    r = client.get(f"/executive/summary?as_of={as_of.isoformat()}", headers=headers)
    assert r.status_code == 200
    body = r.json()
    _assert_no_floats(body)

    due = body["delivery_overview"]["deadlines_due"]
    assert due["overdue_projects"] == 1
    assert due["next_7_days"] == 2  # today + day 7
    assert due["next_15_days"] == 3  # today + day 7 + day 15
    assert due["next_30_days"] == 4  # today + day 7 + day 15 + day 30

    by_id = {p["proj_id"]: p for p in body["projects"]}
    assert by_id[p_late]["health"] == "Delayed"
    assert by_id[p_today]["health"] == "Not enough data"  # due today is not overdue, no milestones


def test_constant_query_count_5_vs_50_projects(client, headers, monkeypatch):
    def count_queries(n_projects: int) -> int:
        # Insert n_projects directly with plans, expenses, milestones
        with connect() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    for i in range(n_projects):
                        cur.execute(
                            "INSERT INTO project (proj_name, is_active) VALUES (%s, TRUE) RETURNING proj_id",
                            (f"QProj {n_projects}-{i}",),
                        )
                        pid = cur.fetchone()[0]
                        cur.execute(
                            """
                            INSERT INTO project_plans (proj_id, status, bac, cost_tracking_started, current_end_date)
                            VALUES (%s, 'Active', 10000.00, TRUE, '2026-07-01')
                            """,
                            (pid,),
                        )
                        cur.execute(
                            """
                            INSERT INTO project_milestones (proj_id, title, status, weight, planned_start, planned_end, completion_pct)
                            VALUES (%s, 'M1', 'In Progress', 1.00, '2026-06-01', '2026-07-01', 25.00)
                            """,
                            (pid,),
                        )

        statement_count = 0

        class CountingCursor:
            def __init__(self, inner):
                self._inner = inner

            def execute(self, *args, **kwargs):
                nonlocal statement_count
                statement_count += 1
                return self._inner.execute(*args, **kwargs)

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def __enter__(self):
                self._inner.__enter__()
                return self

            def __exit__(self, *args):
                return self._inner.__exit__(*args)

        class CountingConn:
            def __init__(self, inner):
                self._inner = inner

            def cursor(self, *args, **kwargs):
                return CountingCursor(self._inner.cursor(*args, **kwargs))

            def __getattr__(self, name):
                return getattr(self._inner, name)

        monkeypatch.setattr(main, "get_connection", lambda: CountingConn(connect()))
        r = client.get("/executive/summary?as_of=2026-06-15", headers=headers)
        assert r.status_code == 200
        return statement_count

    count_5 = count_queries(5)
    # Reset projects before testing 50
    sql("TRUNCATE project RESTART IDENTITY CASCADE")
    count_50 = count_queries(50)
    assert count_5 == count_50, f"Query count grew with project count: 5->{count_5}, 50->{count_50}"


def test_format_inr_and_s1_review_items(client, headers):
    # (d) Indian grouping formatter
    assert portfolio_config.format_inr(Decimal("100000.00")) == "₹1,00,000.00"
    assert portfolio_config.format_inr(Decimal("12345678.5")) == "₹1,23,45,678.50"
    assert portfolio_config.format_inr(Decimal("-2500.50")) == "-₹2,500.50"
    assert portfolio_config.format_inr(Decimal("500")) == "₹500.00"
    assert portfolio_config.format_inr(None) == "Not configured"

    # (a) & (b) Risk exposure: Open only; Critical OR (High AND High)
    p_safe = _create_project(client, headers, "Safe Risk Project")
    p_high_med = _create_project(client, headers, "High Med Risk")
    p_high_high = _create_project(client, headers, "High High Risk")
    p_crit_low = _create_project(client, headers, "Critical Low Risk")
    p_accepted = _create_project(client, headers, "Accepted Critical Risk")
    p_unplanned = _create_project(client, headers, "No Plan Project")

    for pid in (p_safe, p_high_med, p_high_high, p_crit_low, p_accepted):
        _create_plan(
            client,
            headers,
            pid,
            status="Active",
            bac="100000.00",
            planned_start_date="2026-06-01",
            original_end_date="2026-08-01",
        )
        client.post(
            f"/portfolio/plans/{pid}/milestones",
            headers=headers,
            json={
                "title": "M1",
                "status": "In Progress",
                "weight": "1.00",
                "planned_start": "2026-06-01",
                "planned_end": "2026-08-01",
                "completion_pct": "25.00",
            },
        )

    # High + Medium (Open) -> must NOT count
    sql(
        "INSERT INTO project_risks (proj_id, title, severity, likelihood, status) VALUES (%s, 'R1', 'High', 'Medium', 'Open')",
        (p_high_med,),
    )
    # High + High (Open) -> MUST count
    sql(
        "INSERT INTO project_risks (proj_id, title, severity, likelihood, status) VALUES (%s, 'R2', 'High', 'High', 'Open')",
        (p_high_high,),
    )
    # Critical + Low (Open) -> MUST count
    sql(
        "INSERT INTO project_risks (proj_id, title, severity, likelihood, status) VALUES (%s, 'R3', 'Critical', 'Low', 'Open')",
        (p_crit_low,),
    )
    # Critical + High (Accepted) -> must NOT count (only Open is unresolved)
    sql(
        "INSERT INTO project_risks (proj_id, title, severity, likelihood, status) VALUES (%s, 'R4', 'Critical', 'High', 'Accepted')",
        (p_accepted,),
    )

    r = client.get("/executive/summary?as_of=2026-06-15", headers=headers)
    assert r.status_code == 200
    body = r.json()
    _assert_no_floats(body)

    by_id = {p["proj_id"]: p for p in body["projects"]}
    assert by_id[p_safe]["unresolved_high_risk_count"] == 0
    assert by_id[p_high_med]["unresolved_high_risk_count"] == 0
    assert by_id[p_high_med]["health"] == "On Track"
    assert by_id[p_high_high]["unresolved_high_risk_count"] == 1
    assert by_id[p_high_high]["health"] == "At Risk"
    assert by_id[p_crit_low]["unresolved_high_risk_count"] == 1
    assert by_id[p_crit_low]["health"] == "At Risk"
    assert by_id[p_accepted]["unresolved_high_risk_count"] == 0
    assert by_id[p_accepted]["open_risk_count"] == 0

    # (c) Alert link_type (no bare API link path)
    alerts = body["management_alerts"]
    unplanned_alerts = [a for a in alerts if a["proj_id"] == p_unplanned]
    assert len(unplanned_alerts) == 1
    assert unplanned_alerts[0]["link_type"] == "no_plan"
    assert "link" not in unplanned_alerts[0]

    risk_alerts = [a for a in alerts if a["code"] == "high_exposure_risk"]
    assert {a["proj_id"] for a in risk_alerts} == {p_high_high, p_crit_low}
    assert all(a["link_type"] == "project" and "link" not in a for a in risk_alerts)

    # (d) & (e) Insight Indian grouping + plural/verb grammar
    insights = {i["category"]: i["statement"] for i in body["executive_insights"]}
    assert "₹5,00,000.00" in insights["finance"]
    assert "0 projects are over budget" in insights["finance"]
    assert "0 milestones are overdue" in insights["delivery"]
    assert "2 are At Risk" in insights["health"]
    assert "0 is Delayed" not in insights["health"]
    assert body["financial_overview"]["total_remaining_budget"] == "500000.00"


def test_delayed_breakdown_mutually_exclusive(client, headers):
    as_of = date(2026, 6, 15)
    p_dl = _create_project(client, headers, "Deadline Only")
    p_ms = _create_project(client, headers, "Milestone Only")
    p_both = _create_project(client, headers, "Both Delayed")

    _create_plan(client, headers, p_dl, status="Active", bac="50000.00", current_end_date="2026-06-10")
    _create_plan(client, headers, p_ms, status="Active", bac="50000.00", current_end_date="2026-07-10")
    _create_plan(client, headers, p_both, status="Active", bac="50000.00", current_end_date="2026-06-10")

    for pid in (p_ms, p_both):
        r = client.post(
            f"/portfolio/plans/{pid}/milestones",
            headers=headers,
            json={
                "title": "Late MS",
                "status": "In Progress",
                "weight": "1.00",
                "planned_start": "2026-06-01",
                "planned_end": "2026-06-12",
                "completion_pct": "20.00",
            },
        )
        assert r.status_code == 201

    r = client.get(f"/executive/summary?as_of={as_of.isoformat()}", headers=headers)
    assert r.status_code == 200
    body = r.json()
    _assert_no_floats(body)

    db = body["delivery_overview"]["delayed_breakdown"]
    assert db["deadline_passed_only"] == 1
    assert db["overdue_milestone_only"] == 1
    assert db["both"] == 1
    assert db["total_delayed"] == 3
    assert db["total_delayed"] == body["project_health"]["counts"]["Delayed"]


def test_as_of_expense_filtering_and_pre_start_rule(client, headers):
    p_hist = _create_project(client, headers, "Historical Expenses")
    p_unrep = _create_project(client, headers, "Unreported Project")
    p_future = _create_project(client, headers, "Pre-Start Project")

    today = date.today()
    past_d = today - timedelta(days=10)
    mid_d = today - timedelta(days=5)
    after_d = today - timedelta(days=1)

    _create_plan(client, headers, p_hist, status="Active", bac="100000.00", planned_start_date=past_d.isoformat())
    _create_plan(client, headers, p_unrep, status="Active", bac="100000.00", planned_start_date=past_d.isoformat())
    _create_plan(
        client,
        headers,
        p_future,
        status="Active",
        bac="100000.00",
        planned_start_date=(today + timedelta(days=10)).isoformat(),
        original_end_date=(today + timedelta(days=60)).isoformat(),
    )

    # Expenses before and after mid_d
    assert client.post(
        f"/portfolio/plans/{p_hist}/expenses",
        headers=headers,
        json={"amount": "15000.00", "expense_date": past_d.isoformat(), "category": "Hardware", "description": "Early"},
    ).status_code == 201
    assert client.post(
        f"/portfolio/plans/{p_hist}/expenses",
        headers=headers,
        json={"amount": "25000.00", "expense_date": after_d.isoformat(), "category": "Hardware", "description": "Later"},
    ).status_code == 201

    # Add a High/High open risk to p_future — pre-start must still be "Not enough data"
    sql(
        "INSERT INTO project_risks (proj_id, title, severity, likelihood, status) VALUES (%s, 'Early Risk', 'Critical', 'High', 'Open')",
        (p_future,),
    )

    # Query as of mid_d: only Early expense counts; Unreported stays null; Pre-start is Not enough data
    r_mid = client.get(f"/executive/summary?as_of={mid_d.isoformat()}", headers=headers)
    assert r_mid.status_code == 200
    body_mid = r_mid.json()
    _assert_no_floats(body_mid)
    by_id = {p["proj_id"]: p for p in body_mid["projects"]}

    assert by_id[p_hist]["actual_cost"] == "15000.00"
    assert by_id[p_hist]["expense_count"] == 1
    assert by_id[p_unrep]["spend_state"] == "Not reported"
    assert by_id[p_unrep]["actual_cost"] is None
    assert by_id[p_future]["health"] == "Not enough data"

    # Query as of today: total expenditure equals /portfolio/summary total
    r_today = client.get(f"/executive/summary?as_of={today.isoformat()}", headers=headers)
    pf = client.get("/portfolio/summary", headers=headers).json()["overview"]
    assert r_today.status_code == 200
    assert r_today.json()["financial_overview"]["total_actual_expenditure"] == pf["total_actual_expenditure"]
    assert r_today.json()["financial_overview"]["total_actual_expenditure"] == "40000.00"



