"""Tests for PM Phase 2: team workload (allocation) endpoint."""
from conftest import sql
import portfolio_config


def _create_employee(client, headers, name: str, dept: str = "Engineering", is_active: bool = True) -> int:
    r = client.post("/employees", headers=headers, json={"name": name, "department": dept, "salary": 60000, "is_active": is_active})
    assert r.status_code == 200
    return r.json()["employee_id"]


def _create_project(client, headers, name: str, status: str | None = None) -> int:
    r = client.post("/projects", headers=headers, json={"proj_name": name, "emp_id": None, "is_active": True})
    assert r.status_code == 200
    pid = r.json()["project_id"]
    if status is not None:
        rp = client.post("/portfolio/plans", headers=headers, json={"proj_id": pid, "status": status})
        assert rp.status_code == 201
    return pid


def _assign(pid: int, emp_id: int, alloc: int, role: str = "Engineer") -> None:
    sql(
        "INSERT INTO project_assignments (proj_id, employee_id, role, allocation_pct) VALUES (%s, %s, %s, %s)",
        (pid, emp_id, role, alloc),
    )


def test_workload_auth_role_and_empty_db(client, headers, monkeypatch):
    assert client.get("/portfolio/workload").status_code == 401
    assert client.get("/portfolio/workload", headers={"Authorization": "Bearer bad-token"}).status_code == 401

    r = client.get("/portfolio/workload", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["workload_available"] is True
    assert body["date_filtering_supported"] is False
    assert body["summary"]["active_employees"] == 0
    assert body["employees"] == []

    monkeypatch.setattr(portfolio_config, "MANAGEMENT_ROLES", frozenset({"admin"}))
    assert client.get("/portfolio/workload", headers=headers).status_code == 403


def test_workload_bands_status_filtering_and_no_salaries(client, headers):
    e_free = _create_employee(client, headers, "Emp Free")
    e_partial_low = _create_employee(client, headers, "Emp Partial 1")
    e_partial_hi = _create_employee(client, headers, "Emp Partial 99")
    e_full = _create_employee(client, headers, "Emp Full")
    e_over = _create_employee(client, headers, "Emp Over")
    e_upcoming_only = _create_employee(client, headers, "Emp Upcoming Only")
    e_inactive = _create_employee(client, headers, "Emp Inactive", is_active=False)

    p_active_1 = _create_project(client, headers, "Active A", status="Active")
    p_active_2 = _create_project(client, headers, "Active B", status="Active")
    p_unplanned = _create_project(client, headers, "Unplanned U", status=None)
    p_not_started = _create_project(client, headers, "Upcoming N", status="Not Started")
    p_on_hold = _create_project(client, headers, "Paused H", status="On Hold")
    p_done = _create_project(client, headers, "Done D", status="Completed")
    p_cancel = _create_project(client, headers, "Cancelled C", status="Cancelled")

    # Partial 1% & 99%
    _assign(p_active_1, e_partial_low, 1)
    _assign(p_active_1, e_partial_hi, 99)

    # Full 100% via Active (60) + Not planned (40)
    _assign(p_active_1, e_full, 60)
    _assign(p_unplanned, e_full, 40)

    # Overloaded 101% (Active 50 + Active 51) + Completed 100% (ignored)
    _assign(p_active_1, e_over, 50)
    _assign(p_active_2, e_over, 51)
    _assign(p_done, e_over, 100)

    # Free current (0%) + Upcoming/on hold (30 + 20 = 50%) + Cancelled (100% ignored)
    _assign(p_not_started, e_upcoming_only, 30)
    _assign(p_on_hold, e_upcoming_only, 20)
    _assign(p_cancel, e_upcoming_only, 100)

    # Inactive employee ignored even if assigned
    _assign(p_active_1, e_inactive, 100)

    r = client.get("/portfolio/workload", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert "salary" not in str(body).lower()
    assert body["counted_project_statuses"] == ["Active", "Not planned"]
    assert body["upcoming_statuses"] == ["Not Started", "On Hold"]

    s = body["summary"]
    assert s["active_employees"] == 6
    assert s["free_count"] == 2  # e_free + e_upcoming_only
    assert s["partly_allocated_count"] == 2
    assert s["full_count"] == 1
    assert s["overloaded_count"] == 1
    assert s["not_reported_count"] == 0

    by_id = {e["employee_id"]: e for e in body["employees"]}
    assert e_inactive not in by_id
    assert by_id[e_free]["band"] == "Free"
    assert by_id[e_free]["total_allocation_pct"] == 0
    assert by_id[e_free]["upcoming_or_on_hold_pct"] == 0

    assert by_id[e_partial_low]["band"] == "Partly allocated"
    assert by_id[e_partial_low]["total_allocation_pct"] == 1
    assert by_id[e_partial_hi]["band"] == "Partly allocated"
    assert by_id[e_partial_hi]["total_allocation_pct"] == 99

    assert by_id[e_full]["band"] == "Full"
    assert by_id[e_full]["total_allocation_pct"] == 100

    assert by_id[e_over]["band"] == "Overloaded"
    assert by_id[e_over]["total_allocation_pct"] == 101

    assert by_id[e_upcoming_only]["band"] == "Free"
    assert by_id[e_upcoming_only]["total_allocation_pct"] == 0
    assert by_id[e_upcoming_only]["upcoming_or_on_hold_pct"] == 50
    assert by_id[e_upcoming_only]["upcoming_assignment_count"] == 2


def test_workload_not_reported_null_allocation_and_missing_table(client, headers, monkeypatch):
    import main

    real_get_conn = main.get_connection

    class FakeCursor:
        def __init__(self, responses):
            self._responses = responses
            self._idx = 0

        def execute(self, *_args, **_kwargs):
            pass

        def fetchone(self):
            val = self._responses[self._idx]
            self._idx += 1
            return val

        def fetchall(self):
            val = self._responses[self._idx]
            self._idx += 1
            return val

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class FakeConn:
        def __init__(self, responses):
            self._responses = responses
            self.read_only = False

        def cursor(self):
            return FakeCursor(self._responses)

        def close(self):
            pass

    def make_get_conn(responses):
        calls = {"n": 0}

        def _get():
            calls["n"] += 1
            # First call is get_current_user; second call is get_team_workload
            if calls["n"] == 1:
                return real_get_conn()
            return FakeConn(responses)

        return _get

    # 1) NULL allocation_pct -> "Not reported" (never 0 or "Free")
    # Sequence: to_regclass -> employees -> assignments
    monkeypatch.setattr(
        main,
        "get_connection",
        make_get_conn([
            (True,),
            [(10, "Null Alloc Emp", "IT")],
            [
                (10, 1, "Active Proj", "Dev", None, "Active"),
                (10, 2, "Upcoming Proj", "Dev", None, "Not Started"),
            ],
        ]),
    )
    r_null = client.get("/portfolio/workload", headers=headers)
    assert r_null.status_code == 200
    body_null = r_null.json()
    assert body_null["workload_available"] is True
    assert body_null["summary"]["not_reported_count"] == 1
    assert body_null["summary"]["free_count"] == 0
    emp = body_null["employees"][0]
    assert emp["band"] == "Not reported"
    assert emp["total_allocation_pct"] is None
    assert emp["upcoming_or_on_hold_pct"] is None

    # 2) Missing project_assignments table -> workload_available: False
    monkeypatch.setattr(main, "get_connection", make_get_conn([(False,)]))
    r_missing = client.get("/portfolio/workload", headers=headers)
    assert r_missing.status_code == 200
    assert r_missing.json()["workload_available"] is False
    assert r_missing.json()["summary"] is None
    assert r_missing.json()["employees"] == []

