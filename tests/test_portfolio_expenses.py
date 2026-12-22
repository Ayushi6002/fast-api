"""Comprehensive tests for Phase 3: Budget & Expense Management."""
from decimal import Decimal
import pytest
from conftest import sql
import portfolio_config


def _setup_planned_project(client, headers, name="ERP Rollout", bac="100000.00"):
    rp = client.post("/projects", headers=headers, json={"proj_name": name, "emp_id": None, "is_active": True})
    assert rp.status_code == 200
    pid = rp.json()["project_id"]
    payload = {"proj_id": pid, "status": "Active"}
    if bac is not None:
        payload["bac"] = bac
    rpl = client.post("/portfolio/plans", headers=headers, json=payload)
    assert rpl.status_code == 201
    return pid


def test_expense_create_and_sets_cost_tracking(client, headers):
    pid = _setup_planned_project(client, headers, bac="100000.00")
    r = client.post(
        f"/portfolio/plans/{pid}/expenses",
        headers=headers,
        json={
            "amount": "25000.50",
            "expense_date": "2026-03-10",
            "category": "Cloud & Infrastructure",
            "vendor": "AWS",
            "reference_no": "INV-001",
            "description": "Monthly cloud compute",
            "notes": "Prod cluster",
        },
    )
    assert r.status_code == 201
    exp = r.json()
    assert exp["amount"] == "25000.50"
    assert exp["created_by"] == 1
    assert exp["updated_by"] == 1

    # Verify cost_tracking_started flipped atomically to TRUE
    r_list = client.get(f"/portfolio/plans/{pid}/expenses", headers=headers)
    assert r_list.status_code == 200
    body = r_list.json()
    assert body["cost_tracking_started"] is True
    assert body["actual_cost"] == "25000.50"
    assert body["remaining_budget"] == "74999.50"
    assert body["budget_utilization_pct"] == "25.00"
    assert len(body["expenses"]) == 1


def test_expense_rejects_unauthorized_role(client, headers, monkeypatch):
    pid = _setup_planned_project(client, headers)
    monkeypatch.setattr(portfolio_config, "MANAGEMENT_ROLES", frozenset({"admin"}))
    r = client.post(
        f"/portfolio/plans/{pid}/expenses",
        headers=headers,
        json={"amount": "100.00", "expense_date": "2026-03-01", "category": "Other", "description": "x"},
    )
    assert r.status_code == 403


def test_expense_validation_and_missing_project_or_plan(client, headers):
    # Project without plan -> 409
    rp = client.post("/projects", headers=headers, json={"proj_name": "Unplanned", "emp_id": None, "is_active": True})
    unplanned_id = rp.json()["project_id"]
    assert client.post(
        f"/portfolio/plans/{unplanned_id}/expenses",
        headers=headers,
        json={"amount": "500.00", "expense_date": "2026-03-01", "category": "Other", "description": "test"},
    ).status_code == 409

    # Missing project -> 404
    assert client.post(
        "/portfolio/plans/99999/expenses",
        headers=headers,
        json={"amount": "500.00", "expense_date": "2026-03-01", "category": "Other", "description": "test"},
    ).status_code == 404

    pid = _setup_planned_project(client, headers)
    # Invalid amount (0, negative) -> 422
    assert client.post(
        f"/portfolio/plans/{pid}/expenses",
        headers=headers,
        json={"amount": "0", "expense_date": "2026-03-01", "category": "Other", "description": "zero"},
    ).status_code == 422
    assert client.post(
        f"/portfolio/plans/{pid}/expenses",
        headers=headers,
        json={"amount": "-50", "expense_date": "2026-03-01", "category": "Other", "description": "neg"},
    ).status_code == 422
    # Invalid category -> 422
    assert client.post(
        f"/portfolio/plans/{pid}/expenses",
        headers=headers,
        json={"amount": "100", "expense_date": "2026-03-01", "category": "InvalidCat", "description": "bad"},
    ).status_code == 422


def test_expense_update_soft_delete_and_history(client, headers):
    pid = _setup_planned_project(client, headers, bac="100000.00")
    r_add = client.post(
        f"/portfolio/plans/{pid}/expenses",
        headers=headers,
        json={"amount": "40000.00", "expense_date": "2026-03-01", "category": "Hardware", "description": "Laptops"},
    )
    eid = r_add.json()["expense_id"]

    # Update expense
    r_upd = client.put(
        f"/portfolio/plans/{pid}/expenses/{eid}",
        headers=headers,
        json={"amount": "45000.00", "description": "Laptops + docks"},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["amount"] == "45000.00"
    assert r_upd.json()["updated_by"] == 1

    # Soft delete
    r_del = client.delete(f"/portfolio/plans/{pid}/expenses/{eid}", headers=headers)
    assert r_del.status_code == 200
    assert r_del.json()["deleted_at"] is not None
    assert r_del.json()["deleted_by"] == 1

    # Repeated delete -> 409
    assert client.delete(f"/portfolio/plans/{pid}/expenses/{eid}", headers=headers).status_code == 409

    # Updating deleted expense -> 409
    assert client.put(
        f"/portfolio/plans/{pid}/expenses/{eid}",
        headers=headers,
        json={"amount": "1000.00"},
    ).status_code == 409

    # DB record preserved
    assert sql("SELECT COUNT(*) FROM project_expenses WHERE expense_id = %s", (eid,))[0][0] == 1

    # Default list excludes deleted; actual_cost is 0.00 (tracking started)
    r_def = client.get(f"/portfolio/plans/{pid}/expenses", headers=headers)
    assert r_def.json()["expenses"] == []
    assert r_def.json()["actual_cost"] == "0.00"

    # History includes deleted
    r_hist = client.get(f"/portfolio/plans/{pid}/expenses?include_deleted=true", headers=headers)
    assert len(r_hist.json()["expenses"]) == 1


def test_confirm_no_spend_and_missing_vs_zero_and_over_budget(client, headers):
    pid_unrep = _setup_planned_project(client, headers, name="Unreported", bac="100000.00")
    pid_zero = _setup_planned_project(client, headers, name="Confirmed Zero", bac="100000.00")
    pid_nobac = _setup_planned_project(client, headers, name="No Budget", bac=None)
    pid_over = _setup_planned_project(client, headers, name="Over Budget", bac="100000.00")

    # Confirm no spend (idempotent, creates 0 expenses)
    assert client.post(f"/portfolio/plans/{pid_zero}/cost-tracking/confirm-no-spend", headers=headers).status_code == 200
    r_idem = client.post(f"/portfolio/plans/{pid_zero}/cost-tracking/confirm-no-spend", headers=headers)
    assert r_idem.status_code == 200
    assert r_idem.json()["cost_tracking_started"] is True
    assert r_idem.json()["actual_cost"] == "0.00"
    assert r_idem.json()["budget_utilization_pct"] == "0.00"
    assert sql("SELECT COUNT(*) FROM project_expenses WHERE proj_id = %s", (pid_zero,))[0][0] == 0

    # No BAC + expense -> utilization None
    client.post(
        f"/portfolio/plans/{pid_nobac}/expenses",
        headers=headers,
        json={"amount": "20000.00", "expense_date": "2026-03-02", "category": "Other", "description": "Consulting"},
    )
    # Over budget: 120000 vs 100000 -> over by 20000, utilization 120%
    client.post(
        f"/portfolio/plans/{pid_over}/expenses",
        headers=headers,
        json={"amount": "120000.00", "expense_date": "2026-03-03", "category": "External Services", "description": "Vendor"},
    )

    r_sum = client.get("/portfolio/summary", headers=headers)
    assert r_sum.status_code == 200
    ov = r_sum.json()["overview"]
    assert ov["total_approved_budget"] == "300000.00"
    assert ov["total_actual_expenditure"] == "140000.00"
    assert ov["cost_tracking_not_started_count"] == 1
    assert ov["confirmed_zero_spend_count"] == 1
    assert ov["recorded_spend_count"] == 2
    assert ov["over_budget_count"] == 1

    by_id = {p["proj_id"]: p for p in r_sum.json()["projects"]}
    assert by_id[pid_unrep]["actual_cost"] is None
    assert by_id[pid_unrep]["budget_utilization_pct"] is None
    assert by_id[pid_zero]["actual_cost"] == "0.00"
    assert by_id[pid_nobac]["budget_utilization_pct"] is None
    assert by_id[pid_over]["is_over_budget"] is True
    assert by_id[pid_over]["over_budget_amount"] == "20000.00"
    assert by_id[pid_over]["budget_utilization_pct"] == "120.00"
