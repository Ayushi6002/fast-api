"""Tests for PM Phase 1: weekly project snapshots, CLI guard, and read API."""
from datetime import date
import subprocess
import sys

from conftest import connect, sql
import portfolio_config
import snapshots


def _create_project(client, headers, name: str) -> int:
    r = client.post("/projects", headers=headers, json={"proj_name": name, "emp_id": None, "is_active": True})
    assert r.status_code == 200
    return r.json()["project_id"]


def test_snapshots_auth_role_and_404(client, headers, monkeypatch):
    assert client.get("/portfolio/plans/1/snapshots").status_code == 401
    assert client.get("/portfolio/plans/999999/snapshots", headers=headers).status_code == 404

    monkeypatch.setattr(portfolio_config, "MANAGEMENT_ROLES", frozenset({"admin"}))
    assert client.get("/portfolio/plans/1/snapshots", headers=headers).status_code == 403


def test_snapshots_empty_and_no_post_endpoint(client, headers):
    pid = _create_project(client, headers, "Empty Snap Proj")
    r = client.get(f"/portfolio/plans/{pid}/snapshots", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["snapshots_available"] is True
    assert body["snapshots"] == []
    assert body["thresholds"] == {"cpi_warn": "0.95", "spi_warn": "0.95"}

    # POST /portfolio/snapshots/capture was intentionally removed
    assert client.post("/portfolio/snapshots/capture", headers=headers).status_code in (404, 405)


def test_capture_weekly_snapshot_upsert_and_no_older_overwrite(client, headers):
    p_planned = _create_project(client, headers, "Planned Snap")
    p_unplanned = _create_project(client, headers, "Unplanned Snap")
    assert client.post(
        "/portfolio/plans",
        headers=headers,
        json={"proj_id": p_planned, "status": "Active", "bac": "100000.00", "planned_start_date": "2026-12-01"},
    ).status_code == 201
    assert client.post(
        f"/portfolio/plans/{p_planned}/expenses",
        headers=headers,
        json={"amount": "20000.00", "expense_date": "2026-12-10", "category": "Hardware", "description": "Dev"},
    ).status_code == 201

    # Capture week 2026-12-07 on Wednesday 2026-12-09 (expense on Dec 10 excluded)
    with connect() as rconn, connect() as wconn:
        res1 = snapshots.capture_weekly_snapshot(rconn, wconn, date(2026, 12, 9))
    assert res1["week_start"] == "2026-12-07"
    assert res1["projects_total"] == 2
    assert res1["rows_written"] == 2

    # Re-run same week on Friday 2026-12-11 (expense on Dec 10 now included; updates row)
    with connect() as rconn, connect() as wconn:
        res2 = snapshots.capture_weekly_snapshot(rconn, wconn, date(2026, 12, 11))
    assert res2["rows_written"] == 2

    # Attempt to re-run with OLDER date 2026-12-08 in same week -> MUST NOT overwrite Dec 11
    with connect() as rconn, connect() as wconn:
        res3 = snapshots.capture_weekly_snapshot(rconn, wconn, date(2026, 12, 8))
    assert res3["rows_written"] == 0

    # Capture next week 2026-12-14 -> creates a 2nd row
    with connect() as rconn, connect() as wconn:
        res4 = snapshots.capture_weekly_snapshot(rconn, wconn, date(2026, 12, 15))
    assert res4["week_start"] == "2026-12-14"
    assert res4["rows_written"] == 2

    r_planned = client.get(f"/portfolio/plans/{p_planned}/snapshots", headers=headers).json()
    assert len(r_planned["snapshots"]) == 2
    assert r_planned["snapshots"][0]["week_start"] == "2026-12-07"
    assert r_planned["snapshots"][0]["as_of_date"] == "2026-12-11"
    assert r_planned["snapshots"][0]["actual_cost"] == "20000.00"
    assert r_planned["snapshots"][1]["week_start"] == "2026-12-14"
    assert "salary" not in str(r_planned).lower()

    # Unplanned project keeps NULL metrics (never converted to 0)
    r_unplanned = client.get(f"/portfolio/plans/{p_unplanned}/snapshots", headers=headers).json()
    assert len(r_unplanned["snapshots"]) == 2
    assert r_unplanned["snapshots"][0]["bac"] is None
    assert r_unplanned["snapshots"][0]["actual_cost"] is None
    assert r_unplanned["snapshots"][0]["spi"] is None
    assert r_unplanned["snapshots"][0]["cpi"] is None
    assert r_unplanned["snapshots"][0]["health"] == "Not planned"


def test_snapshots_graceful_when_table_missing(client, headers, monkeypatch):
    pid = _create_project(client, headers, "No Table Yet")
    monkeypatch.setattr(snapshots, "get_project_snapshots", lambda conn, p: (False, []))
    r = client.get(f"/portfolio/plans/{pid}/snapshots", headers=headers)
    assert r.status_code == 200
    assert r.json()["snapshots_available"] is False
    assert r.json()["snapshots"] == []


def test_cli_refuses_practice_and_practice_demo():
    import os
    from scripts import take_weekly_snapshot as cli

    # Unit checks for fail-closed guard
    assert cli.validate_target_db("practice", "practice")[0] is False
    assert cli.validate_target_db("practice", "practice_test")[0] is False
    assert cli.validate_target_db("practice_demo", "")[0] is False
    assert cli.validate_target_db("practice_demo", None)[0] is False
    assert cli.validate_target_db("practice_demo", "practice_test")[0] is False
    assert cli.validate_target_db("practice_test", "practice_test")[0] is True

    # Subprocess checks (unset / mismatch / practice always refused)
    base_env = os.environ.copy()
    base_env.pop("SNAPSHOT_ALLOWED_DB", None)

    for dbname, allowed in [
        ("practice", "practice"),
        ("practice_demo", ""),
        ("practice_demo", "practice_test"),
    ]:
        env = base_env.copy()
        if allowed:
            env["SNAPSHOT_ALLOWED_DB"] = allowed
        else:
            env["SNAPSHOT_ALLOWED_DB"] = ""
        res = subprocess.run(
            [sys.executable, "scripts/take_weekly_snapshot.py", "--dbname", dbname],
            capture_output=True,
            text=True,
            env=env,
        )
        assert res.returncode != 0
        assert "REFUSED" in res.stderr
