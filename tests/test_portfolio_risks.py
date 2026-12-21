"""Tests for GET /portfolio/risks (read-only risk heatmap API)."""
from conftest import sql
import portfolio_config


def _create_project(client, headers, name: str) -> int:
    r = client.post("/projects", headers=headers, json={"proj_name": name, "emp_id": None, "is_active": True})
    assert r.status_code == 200
    return r.json()["project_id"]


def test_risks_requires_auth(client):
    assert client.get("/portfolio/risks").status_code == 401
    assert client.get("/portfolio/risks", headers={"Authorization": "Bearer bad-token"}).status_code == 401


def test_risks_rejects_unauthorized_role(client, headers, monkeypatch):
    monkeypatch.setattr(portfolio_config, "MANAGEMENT_ROLES", frozenset({"admin"}))
    assert client.get("/portfolio/risks", headers=headers).status_code == 403


def test_risks_empty_database(client, headers):
    r = client.get("/portfolio/risks", headers=headers)
    assert r.status_code == 200
    assert r.json() == {"risks": []}


def test_risks_returns_expected_fields_without_employee_names(client, headers, employee_id):
    pid = _create_project(client, headers, "Core Platform")
    sql(
        """
        INSERT INTO project_risks (proj_id, title, severity, likelihood, status, mitigation, owner_id)
        VALUES
            (%s, 'Vendor delay', 'High', 'High', 'Open', 'Add backup vendor', %s),
            (%s, 'Scope creep', 'Low', 'Medium', 'Mitigated', 'Freeze scope', NULL),
            (%s, 'Outage risk', 'Critical', 'Low', 'Open', 'Multi-region failover', %s)
        """,
        (pid, employee_id, pid, pid, employee_id),
    )

    r = client.get("/portfolio/risks", headers=headers)
    assert r.status_code == 200
    risks = r.json()["risks"]
    assert len(risks) == 3

    expected_keys = {"proj_id", "proj_name", "risk_id", "title", "severity", "likelihood", "status", "mitigation"}
    for item in risks:
        assert set(item.keys()) == expected_keys
        assert "owner_id" not in item
        assert "Asha" not in str(item)

    # Ordered Critical -> High -> Low
    assert risks[0]["title"] == "Outage risk"
    assert risks[0]["severity"] == "Critical"
    assert risks[1]["title"] == "Vendor delay"
    assert risks[1]["severity"] == "High"
    assert risks[2]["title"] == "Scope creep"
    assert risks[2]["status"] == "Mitigated"
