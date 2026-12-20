"""Tests for Phase 2: Project Plans, Portfolio Summary, RBAC, and FK rules."""
import psycopg
import pytest
from conftest import sql


def _create_project(client, headers, name="Atlas Migration", emp_id=None):
    r = client.post("/projects", headers=headers, json={"proj_name": name, "emp_id": emp_id, "is_active": True})
    assert r.status_code == 200
    return r.json()["project_id"]


def test_portfolio_requires_auth(client):
    assert client.get("/portfolio/summary").status_code == 401
    assert client.post("/portfolio/plans", json={"proj_id": 1}).status_code == 401


def test_portfolio_rejects_unauthorized_role(client, headers, monkeypatch):
    import portfolio_config
    monkeypatch.setattr(portfolio_config, "MANAGEMENT_ROLES", frozenset({"admin"}))
    # Registered test user defaults to 'management'
    r = client.get("/portfolio/summary", headers=headers)
    assert r.status_code == 403


def test_plan_crud_and_legacy_not_planned(client, headers, employee_id):
    pid1 = _create_project(client, headers, "Legacy Unplanned")
    pid2 = _create_project(client, headers, "Cloud Modernization", emp_id=employee_id)

    # Legacy project without plan -> Not planned
    r_legacy = client.get(f"/portfolio/plans/{pid1}", headers=headers)
    assert r_legacy.status_code == 200
    assert r_legacy.json()["portfolio_status"] == "Not planned"
    assert r_legacy.json()["plan"] is None

    # Create plan
    r_create = client.post(
        "/portfolio/plans",
        headers=headers,
        json={
            "proj_id": pid2,
            "description": "Migrate core services",
            "priority": "High",
            "status": "Active",
            "bac": "500000.00",
            "manager_id": employee_id,
            "planned_start_date": "2026-01-01",
            "original_end_date": "2026-06-30",
            "required_headcount": 4,
        },
    )
    assert r_create.status_code == 201
    plan = r_create.json()
    assert plan["bac"] == "500000.00"
    assert plan["original_end_date"] == "2026-06-30"
    assert plan["current_end_date"] == "2026-06-30"
    assert plan["cost_tracking_started"] is False

    # Duplicate plan -> 409
    assert client.post("/portfolio/plans", headers=headers, json={"proj_id": pid2}).status_code == 409

    # Update current_end_date preserves original_end_date
    r_upd = client.put(
        f"/portfolio/plans/{pid2}",
        headers=headers,
        json={"current_end_date": "2026-07-15"},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["original_end_date"] == "2026-06-30"
    assert r_upd.json()["current_end_date"] == "2026-07-15"

    # Summary reflects 1 planned, 1 Not planned, actual_cost None
    r_sum = client.get("/portfolio/summary", headers=headers)
    assert r_sum.status_code == 200
    ov = r_sum.json()["overview"]
    assert ov["total_projects"] == 2
    assert ov["planned_projects"] == 1
    assert ov["not_planned_projects"] == 1
    assert ov["total_approved_budget"] == "500000.00"
    assert ov["total_actual_expenditure"] == "0.00"
    by_id = {p["proj_id"]: p for p in r_sum.json()["projects"]}
    assert by_id[pid1]["status"] == "Not planned"
    assert by_id[pid2]["actual_cost"] is None


def test_plan_validation_and_fk_restrict(client, headers, employee_id):
    pid = _create_project(client, headers, "Restricted Project", emp_id=employee_id)
    # Invalid dates -> 422
    r_bad = client.post(
        "/portfolio/plans",
        headers=headers,
        json={
            "proj_id": pid,
            "planned_start_date": "2026-06-01",
            "original_end_date": "2026-05-01",
        },
    )
    assert r_bad.status_code == 422

    assert client.post(
        "/portfolio/plans",
        headers=headers,
        json={"proj_id": pid, "manager_id": employee_id},
    ).status_code == 201

    # Deleting project with plan must raise RestrictViolation / ForeignKeyViolation (ON DELETE RESTRICT)
    with pytest.raises((psycopg.errors.RestrictViolation, psycopg.errors.ForeignKeyViolation)):
        sql("DELETE FROM project WHERE proj_id = %s", (pid,))

    # Deleting manager employee sets manager_id to NULL (ON DELETE SET NULL) and returns 200
    r_del = client.delete(f"/employees/{employee_id}", headers=headers)
    assert r_del.status_code == 200
    r_plan = client.get(f"/portfolio/plans/{pid}", headers=headers)
    assert r_plan.json()["plan"]["manager_id"] is None
