"""Tests for PM Phase 3: Action Centre (sync, lifecycle, concurrency, RESTRICT FKs, history)."""
from datetime import date, timedelta

import psycopg
import pytest

import actions
from conftest import connect, sql
import executive
import portfolio_config


def _create_project(client, headers, name: str) -> int:
    r = client.post("/projects", headers=headers, json={"proj_name": name, "emp_id": None, "is_active": True})
    assert r.status_code == 200
    return r.json()["project_id"]


def _create_employee(client, headers, name: str, dept: str = "IT") -> int:
    r = client.post("/employees", headers=headers, json={"name": name, "department": dept, "salary": 60000})
    assert r.status_code == 200
    return r.json()["employee_id"]


def test_actions_auth_role_and_initial_never_refreshed(client, headers, monkeypatch):
    assert client.get("/portfolio/actions").status_code == 401
    assert client.post("/portfolio/actions/sync").status_code == 401

    r = client.get("/portfolio/actions", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["actions_available"] is True
    assert body["last_refreshed_at"] is None
    assert body["items"] == []

    monkeypatch.setattr(portfolio_config, "MANAGEMENT_ROLES", frozenset({"admin"}))
    assert client.get("/portfolio/actions", headers=headers).status_code == 403
    assert client.post("/portfolio/actions/sync", headers=headers).status_code == 403


def test_sync_idempotent_preserves_fields_clear_reopen_and_transaction(client, headers, employee_id, monkeypatch):
    pid = _create_project(client, headers, "Alerted Proj")
    today = date.today()
    client.post(
        "/portfolio/plans",
        headers=headers,
        json={"proj_id": pid, "status": "Active", "bac": "100000.00", "current_end_date": (today - timedelta(days=5)).isoformat()},
    )

    # First sync creates deadline_passed (Critical) + not_configured_data (Info)
    r_sync1 = client.post("/portfolio/actions/sync", headers=headers)
    assert r_sync1.status_code == 200
    assert r_sync1.json()["created"] >= 1
    assert r_sync1.json()["last_refreshed_at"] is not None

    items = client.get("/portfolio/actions", headers=headers).json()["items"]
    assert "salary" not in str(items).lower()
    dl_item = next(i for i in items if i["alert_code"] == "deadline_passed")
    assert dl_item["owner_id"] is None
    assert dl_item["action_text"] is None
    assert dl_item["due_date"] is None
    assert dl_item["status"] == "Open"

    # Update owner, action, due_date, status=Resolved
    new_due = (today + timedelta(days=3)).isoformat()
    r_upd = client.put(
        f"/portfolio/actions/{dl_item['action_id']}",
        headers=headers,
        json={
            "owner_id": employee_id,
            "action_text": "Escalate with vendor",
            "due_date": new_due,
            "status": "Resolved",
            "expected_updated_at": dl_item["updated_at"],
        },
    )
    assert r_upd.status_code == 200
    updated = r_upd.json()
    assert updated["owner_id"] == employee_id
    assert updated["action_text"] == "Escalate with vendor"
    assert updated["due_date"] == new_due
    assert updated["status"] == "Resolved"

    # Stale expected_updated_at -> 409 Conflict
    r_stale = client.put(
        f"/portfolio/actions/{dl_item['action_id']}",
        headers=headers,
        json={"action_text": "Overwrite attempt", "expected_updated_at": dl_item["updated_at"]},
    )
    assert r_stale.status_code == 409

    # Re-sync while alert still active -> preserves user fields & stays active
    r_sync2 = client.post("/portfolio/actions/sync", headers=headers)
    assert r_sync2.status_code == 200
    assert r_sync2.json()["created"] == 0
    items2 = client.get("/portfolio/actions", headers=headers).json()["items"]
    dl2 = next(i for i in items2 if i["action_id"] == dl_item["action_id"])
    assert dl2["owner_id"] == employee_id
    assert dl2["action_text"] == "Escalate with vendor"
    assert dl2["status"] == "Resolved"
    assert dl2["is_active_alert"] is True

    # If alert calculation fails, NOTHING is cleared
    def boom(*_a, **_kw):
        raise RuntimeError("alert engine failure")

    with monkeypatch.context() as mp:
        mp.setattr(executive, "compute_executive_summary", boom)
        with pytest.raises(RuntimeError, match="alert engine failure"):
            with connect() as rconn, connect() as wconn:
                actions.sync_action_items(rconn, wconn, today=today)
    still_active = client.get("/portfolio/actions", headers=headers).json()["items"]
    assert any(i["action_id"] == dl_item["action_id"] and i["is_active_alert"] for i in still_active)

    # Move project to On Hold -> alert no longer raised (row kept, NOT deleted)
    client.put(f"/portfolio/plans/{pid}", headers=headers, json={"status": "On Hold"})
    r_sync3 = client.post("/portfolio/actions/sync", headers=headers)
    assert r_sync3.status_code == 200
    assert r_sync3.json()["no_longer_raised"] >= 1
    assert client.get("/portfolio/actions?active_only=true", headers=headers).json()["items"] == []
    all_items = client.get("/portfolio/actions?active_only=false", headers=headers).json()["items"]
    dl3 = next(i for i in all_items if i["action_id"] == dl_item["action_id"])
    assert dl3["is_active_alert"] is False
    assert dl3["cleared_at"] is not None

    # Move back to Active -> alert reopens, preserves owner/action/due_date, flips Resolved -> Open
    client.put(f"/portfolio/plans/{pid}", headers=headers, json={"status": "Active"})
    r_sync4 = client.post("/portfolio/actions/sync", headers=headers)
    assert r_sync4.status_code == 200
    assert r_sync4.json()["reopened"] >= 1
    items4 = client.get("/portfolio/actions", headers=headers).json()["items"]
    dl4 = next(i for i in items4 if i["action_id"] == dl_item["action_id"])
    assert dl4["is_active_alert"] is True
    assert dl4["reopened_count"] == 1
    assert dl4["status"] == "Open"
    assert dl4["owner_id"] == employee_id
    assert dl4["action_text"] == "Escalate with vendor"
    assert dl4["due_date"] == new_due

    # History contains created, updated, alert_no_longer_raised, alert_reopened
    hist = client.get(f"/portfolio/actions/{dl_item['action_id']}/history", headers=headers).json()["history"]
    events = {h["event_type"] for h in hist}
    assert {"created", "updated", "alert_no_longer_raised", "alert_reopened"}.issubset(events)

    # ON DELETE RESTRICT on owner_id and action_item_history
    with pytest.raises((psycopg.errors.RestrictViolation, psycopg.errors.ForeignKeyViolation)):
        sql("DELETE FROM employees WHERE id = %s", (employee_id,))
    with pytest.raises((psycopg.errors.RestrictViolation, psycopg.errors.ForeignKeyViolation)):
        sql("DELETE FROM action_items WHERE action_id = %s", (dl_item["action_id"],))

    # Inactive owner is flagged, and editing OTHER fields is still allowed
    assert client.post(f"/employees/deactivate/{employee_id}", headers=headers).status_code == 200
    dl5 = next(i for i in client.get("/portfolio/actions", headers=headers).json()["items"] if i["action_id"] == dl_item["action_id"])
    assert dl5["owner_active"] is False
    r_edit_other = client.put(
        f"/portfolio/actions/{dl_item['action_id']}",
        headers=headers,
        json={"action_text": "Updated while owner inactive", "expected_updated_at": dl5["updated_at"]},
    )
    assert r_edit_other.status_code == 200
    assert r_edit_other.json()["action_text"] == "Updated while owner inactive"

    # Assigning a NEW inactive employee is rejected (400)
    inactive_new = _create_employee(client, headers, "Inactive New")
    client.post(f"/employees/deactivate/{inactive_new}", headers=headers)
    r_bad_owner = client.put(
        f"/portfolio/actions/{dl_item['action_id']}",
        headers=headers,
        json={"owner_id": inactive_new, "expected_updated_at": r_edit_other.json()["updated_at"]},
    )
    assert r_bad_owner.status_code == 400


def test_actions_sort_order_severity_then_due_date(client, headers):
    p1 = _create_project(client, headers, "Sort P1")
    p2 = _create_project(client, headers, "Sort P2")
    today = date.today()
    for pid in (p1, p2):
        client.post(
            "/portfolio/plans",
            headers=headers,
            json={"proj_id": pid, "status": "Active", "bac": "100000.00", "current_end_date": (today - timedelta(days=2)).isoformat()},
        )
    client.post("/portfolio/actions/sync", headers=headers)
    items = client.get("/portfolio/actions", headers=headers).json()["items"]
    crits = [i for i in items if i["severity"] == "Critical"]
    assert len(crits) == 2

    later = (today + timedelta(days=10)).isoformat()
    sooner = (today + timedelta(days=1)).isoformat()
    client.put(f"/portfolio/actions/{crits[0]['action_id']}", headers=headers, json={"due_date": later, "expected_updated_at": crits[0]["updated_at"]})
    client.put(f"/portfolio/actions/{crits[1]['action_id']}", headers=headers, json={"due_date": sooner, "expected_updated_at": crits[1]["updated_at"]})

    sorted_crits = [i for i in client.get("/portfolio/actions", headers=headers).json()["items"] if i["severity"] == "Critical"]
    assert sorted_crits[0]["due_date"] == sooner
    assert sorted_crits[1]["due_date"] == later


def test_actions_missing_migration_004_fallback(client, headers, monkeypatch):
    import main

    real_get_conn = main.get_connection

    class FakeCursor:
        def execute(self, *_args, **_kwargs):
            pass

        def fetchone(self):
            return (False,)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class FakeConn:
        def __init__(self):
            self.read_only = False

        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    def make_get_conn():
        calls = {"n": 0}

        def _get():
            calls["n"] += 1
            if calls["n"] == 1:
                return real_get_conn()
            return FakeConn()

        return _get

    # GET /portfolio/actions -> 200 with actions_available: False
    monkeypatch.setattr(main, "get_connection", make_get_conn())
    r_list = client.get("/portfolio/actions", headers=headers)
    assert r_list.status_code == 200
    assert r_list.json() == {"actions_available": False, "last_refreshed_at": None, "items": []}

    # GET /portfolio/actions/1/history -> 200 with actions_available: False
    monkeypatch.setattr(main, "get_connection", make_get_conn())
    r_hist = client.get("/portfolio/actions/1/history", headers=headers)
    assert r_hist.status_code == 200
    assert r_hist.json() == {"actions_available": False, "history": [], "owner_names": {}}

    # POST /portfolio/actions/sync -> 503
    monkeypatch.setattr(main, "get_connection", make_get_conn())
    r_sync = client.post("/portfolio/actions/sync", headers=headers)
    assert r_sync.status_code == 503


def test_action_history_returns_owner_names_and_handles_null(client, headers):
    emp_a = _create_employee(client, headers, "Alice Owner")
    emp_b = _create_employee(client, headers, "Bob <Owner>")
    pid = _create_project(client, headers, "History Proj")
    client.post(
        "/portfolio/plans",
        headers=headers,
        json={"proj_id": pid, "status": "Active", "bac": "100000.00", "current_end_date": (date.today() - timedelta(days=3)).isoformat()},
    )
    assert client.post("/portfolio/actions/sync", headers=headers).status_code == 200
    item = next(i for i in client.get("/portfolio/actions", headers=headers).json()["items"] if i["alert_code"] == "deadline_passed")

    r1 = client.put(
        f"/portfolio/actions/{item['action_id']}",
        headers=headers,
        json={"owner_id": emp_a, "status": "In Progress", "expected_updated_at": item["updated_at"]},
    )
    assert r1.status_code == 200

    r2 = client.put(
        f"/portfolio/actions/{item['action_id']}",
        headers=headers,
        json={"owner_id": emp_b, "action_text": "Follow up", "expected_updated_at": r1.json()["updated_at"]},
    )
    assert r2.status_code == 200

    r3 = client.put(
        f"/portfolio/actions/{item['action_id']}",
        headers=headers,
        json={"owner_id": None, "expected_updated_at": r2.json()["updated_at"]},
    )
    assert r3.status_code == 200

    hist_res = client.get(f"/portfolio/actions/{item['action_id']}/history", headers=headers)
    assert hist_res.status_code == 200
    body = hist_res.json()
    assert body["actions_available"] is True
    assert body["owner_names"] == {str(emp_a): "Alice Owner", str(emp_b): "Bob <Owner>"}
    assert len(body["history"]) == 4

