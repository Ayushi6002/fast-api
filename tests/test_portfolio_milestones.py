"""Comprehensive tests for Phase 4: Milestones, Progress & EVM."""
from decimal import Decimal
import pytest
import portfolio_config


def _setup_planned_project(client, headers, name="Atlas", bac="300000.00", start="2026-01-01", end="2026-04-11"):
    rp = client.post("/projects", headers=headers, json={"proj_name": name, "emp_id": None, "is_active": True})
    assert rp.status_code == 200
    pid = rp.json()["project_id"]
    payload = {"proj_id": pid, "status": "Active"}
    if bac is not None:
        payload["bac"] = bac
    if start is not None:
        payload["planned_start_date"] = start
    if end is not None:
        payload["original_end_date"] = end
    rpl = client.post("/portfolio/plans", headers=headers, json=payload)
    assert rpl.status_code == 201
    return pid


def test_milestone_crud_and_authorization(client, headers, monkeypatch):
    pid = _setup_planned_project(client, headers)
    other_pid = _setup_planned_project(client, headers, name="Other Project")

    # Create
    r = client.post(
        f"/portfolio/plans/{pid}/milestones",
        headers=headers,
        json={
            "title": "Architecture Design",
            "status": "In Progress",
            "weight": "2.00",
            "planned_start": "2026-01-01",
            "planned_end": "2026-01-31",
            "completion_pct": "50.00",
        },
    )
    assert r.status_code == 201
    mid = r.json()["milestone_id"]
    assert r.json()["weight"] == "2.00"
    assert r.json()["completion_pct"] == "50.00"

    # Cannot access/update/delete through another project's URL
    assert client.put(
        f"/portfolio/plans/{other_pid}/milestones/{mid}",
        headers=headers,
        json={"title": "Hijack"},
    ).status_code == 404
    assert client.delete(f"/portfolio/plans/{other_pid}/milestones/{mid}", headers=headers).status_code == 404

    # List
    r_list = client.get(f"/portfolio/plans/{pid}/milestones?as_of=2026-02-05", headers=headers)
    assert r_list.status_code == 200
    assert len(r_list.json()["milestones"]) == 1
    assert r_list.json()["milestones"][0]["is_overdue"] is True

    # Update to Completed with valid fields
    r_upd = client.put(
        f"/portfolio/plans/{pid}/milestones/{mid}",
        headers=headers,
        json={"status": "Completed", "completion_pct": "100", "actual_completion_date": "2026-02-01"},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["status"] == "Completed"
    assert r_upd.json()["completion_pct"] == "100.00"
    assert r_upd.json()["actual_completion_date"] == "2026-02-01"

    # Unauthorized role -> 403 (use context() so clean_db's monkeypatch stays active)
    with monkeypatch.context() as m:
        m.setattr(portfolio_config, "MANAGEMENT_ROLES", frozenset({"admin"}))
        assert client.post(
            f"/portfolio/plans/{pid}/milestones",
            headers=headers,
            json={
                "title": "Blocked",
                "weight": "1",
                "planned_start": "2026-01-01",
                "planned_end": "2026-01-10",
            },
        ).status_code == 403

    # Delete
    assert client.delete(f"/portfolio/plans/{pid}/milestones/{mid}", headers=headers).status_code == 200
    assert client.delete(f"/portfolio/plans/{pid}/milestones/{mid}", headers=headers).status_code == 404


def test_milestone_validation_rules_on_create_and_update(client, headers):
    pid = _setup_planned_project(client, headers)
    base = {
        "title": "Spec",
        "status": "Not Started",
        "weight": "1",
        "planned_start": "2026-01-10",
        "planned_end": "2026-01-20",
        "completion_pct": "0",
    }

    # Invalid status
    assert client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={**base, "status": "Done"}).status_code == 422
    # Blank title
    assert client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={**base, "title": "   "}).status_code == 422
    # Invalid weight
    assert client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={**base, "weight": "0"}).status_code == 422
    assert client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={**base, "weight": "-1"}).status_code == 422
    # Invalid completion_pct
    assert client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={**base, "completion_pct": "-1"}).status_code == 422
    assert client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={**base, "completion_pct": "101"}).status_code == 422
    # End before start
    assert client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={**base, "planned_end": "2026-01-05"}).status_code == 422
    # Completed requires 100% and actual_completion_date
    assert client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={**base, "status": "Completed", "completion_pct": "80", "actual_completion_date": "2026-01-19"}).status_code == 422
    assert client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={**base, "status": "Completed", "completion_pct": "100"}).status_code == 422
    # Non-completed cannot have 100%
    assert client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={**base, "status": "In Progress", "completion_pct": "100"}).status_code == 422

    # Valid milestone, then invalid updates
    mid = client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json=base).json()["milestone_id"]
    assert client.put(f"/portfolio/plans/{pid}/milestones/{mid}", headers=headers, json={"status": "Completed"}).status_code == 422
    assert client.put(f"/portfolio/plans/{pid}/milestones/{mid}", headers=headers, json={"completion_pct": "100"}).status_code == 422
    assert client.put(f"/portfolio/plans/{pid}/milestones/{mid}", headers=headers, json={"planned_end": "2026-01-01"}).status_code == 422


def test_progress_empty_weighted_zero_duration_overdue_and_blocked(client, headers):
    pid = _setup_planned_project(client, headers)

    # Empty milestones -> progress unconfigured (null)
    r_empty = client.get(f"/portfolio/plans/{pid}/progress?as_of=2026-02-01", headers=headers)
    assert r_empty.status_code == 200
    assert r_empty.json()["planned_progress_pct"] is None
    assert r_empty.json()["actual_progress_pct"] is None
    assert r_empty.json()["milestone_count"] == 0

    # Weighted + zero-duration + overdue + blocked
    # M1: weight 2, 2026-01-01..2026-01-11, Completed 100% -> planned=1.0, actual=1.0
    client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={
        "title": "M1", "status": "Completed", "weight": "2",
        "planned_start": "2026-01-01", "planned_end": "2026-01-11",
        "completion_pct": "100", "actual_completion_date": "2026-01-10",
    })
    # M2: weight 2, zero-duration 2026-01-11..2026-01-11, Blocked 50% -> planned=1.0 (as_of >= end), actual=0.5, overdue (end < as_of)
    client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={
        "title": "M2", "status": "Blocked", "weight": "2",
        "planned_start": "2026-01-11", "planned_end": "2026-01-11",
        "completion_pct": "50",
    })

    r_prog = client.get(f"/portfolio/plans/{pid}/progress?as_of=2026-01-15", headers=headers)
    assert r_prog.status_code == 200
    p = r_prog.json()
    assert p["planned_progress_pct"] == "100.00"
    assert p["actual_progress_pct"] == "75.00"
    assert p["progress_variance_pct"] == "-25.00"
    assert p["milestone_count"] == 2
    assert p["completed_milestone_count"] == 1
    assert p["overdue_milestone_count"] == 1
    assert p["blocked_milestone_count"] == 1


def test_evm_integration_and_missing_states(client, headers):
    # Case 1 via API: BAC=300000, planned 50%, actual 40%, AC=165000, duration=100d, elapsed=50d
    pid = _setup_planned_project(client, headers, name="EVM Case 1", bac="300000.00", start="2026-01-01", end="2026-04-11")
    client.post(f"/portfolio/plans/{pid}/milestones", headers=headers, json={
        "title": "Full Scope", "status": "In Progress", "weight": "1",
        "planned_start": "2026-01-01", "planned_end": "2026-04-11",
        "completion_pct": "40",
    })

    # Before cost tracking starts: AC is null, CPI/EAC unavailable
    r_unrep = client.get(f"/portfolio/plans/{pid}/evm?as_of=2026-02-20", headers=headers)
    assert r_unrep.status_code == 200
    e_unrep = r_unrep.json()["evm"]
    assert e_unrep["pv"] == "150000.00"
    assert e_unrep["ev"] == "120000.00"
    assert e_unrep["ac"] is None
    assert e_unrep["cpi"] is None
    assert e_unrep["eac"] is None

    # Confirm zero spend: AC is 0.00, CPI/EAC still unavailable
    client.post(f"/portfolio/plans/{pid}/cost-tracking/confirm-no-spend", headers=headers)
    r_zero = client.get(f"/portfolio/plans/{pid}/evm?as_of=2026-02-20", headers=headers)
    e_zero = r_zero.json()["evm"]
    assert e_zero["ac"] == "0.00"
    assert e_zero["cpi"] is None
    assert e_zero["eac"] is None

    # Too early to forecast (< 10% elapsed: 5 / 100 = 5%) & PV = 0 -> SPI unavailable
    r_early = client.get(f"/portfolio/plans/{pid}/evm?as_of=2026-01-01", headers=headers)
    e_early = r_early.json()["evm"]
    assert e_early["pv"] == "0.00"
    assert e_early["spi"] is None
    assert e_early["forecast_status"] == "Too early to forecast"

    # Record expense 165000 -> full EVM match
    client.post(f"/portfolio/plans/{pid}/expenses", headers=headers, json={
        "amount": "165000.00", "expense_date": "2026-02-15",
        "category": "External Services", "description": "Dev sprint",
    })
    r_full = client.get(f"/portfolio/plans/{pid}/evm?as_of=2026-02-20", headers=headers)
    assert r_full.status_code == 200
    e = r_full.json()["evm"]
    assert e["bac"] == "300000.00"
    assert e["pv"] == "150000.00"
    assert e["ev"] == "120000.00"
    assert e["ac"] == "165000.00"
    assert e["cv"] == "-45000.00"
    assert e["sv"] == "-30000.00"
    assert e["cpi"] == "0.727"
    assert e["spi"] == "0.800"
    assert e["eac"] == "412500.00"
    assert e["eac_optimistic"] == "345000.00"
    assert e["vac"] == "-112500.00"
    assert e["forecast_status"] == "Available"
    assert e["forecast_duration_days"] == "125.00"

    # Missing BAC -> PV/EV/CV/SV/CPI/SPI/EAC unavailable
    pid_nobac = _setup_planned_project(client, headers, name="No BAC", bac=None)
    r_nobac = client.get(f"/portfolio/plans/{pid_nobac}/evm?as_of=2026-02-20", headers=headers)
    assert r_nobac.status_code == 200
    assert r_nobac.json()["evm"]["bac"] is None
    assert r_nobac.json()["evm"]["pv"] is None
    assert "bac" in r_nobac.json()["unavailable_reasons"]
