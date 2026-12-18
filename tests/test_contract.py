"""API and UI contract regression tests."""
from pathlib import Path
import re


def test_projects_reports_contract(client, headers, employee_id):
    client.post("/projects", headers=headers, json={"proj_name": "Payroll App", "emp_id": employee_id, "is_active": True})
    r = client.get("/projects/reports", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert set(body.keys()) == {"total", "projects"}
    assert len(body["projects"]) == 1
    assert set(body["projects"][0].keys()) == {
        "project_id", "project_name", "employee_id", "employee_name", "department", "project_active"
    }


def test_employee_projects_report_contract(client, headers, employee_id):
    client.post("/projects", headers=headers, json={"proj_name": "Payroll App", "emp_id": employee_id, "is_active": True})
    r = client.get(f"/reports/employee-projects?emp_id={employee_id}", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert set(body.keys()) == {"generated_at", "total_employees", "employees"}
    emp = body["employees"][0]
    assert set(emp.keys()) == {"emp_id", "emp_name", "department", "employee_active", "summary", "projects"}
    assert set(emp["summary"].keys()) == {"total_projects", "active_projects", "inactive_projects"}
    assert set(emp["projects"][0].keys()) == {"project_id", "project_name", "project_status"}


def test_overall_report_contract(client, headers, employee_id):
    r = client.get("/reports/overall", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert set(body.keys()) == {"generated_at", "company_summary", "employees"}
    assert set(body["company_summary"].keys()) == {
        "total_employees", "employees_with_projects", "employees_without_projects",
        "total_assigned_projects", "unassigned_projects"
    }
    assert set(body["employees"][0].keys()) == {
        "emp_id", "emp_name", "department", "employee_active",
        "total_projects", "active_projects", "inactive_projects"
    }


def test_ui_load_projects_does_not_index_array():
    html = Path("employee_ui.html").read_text(encoding="utf-8")
    m = re.search(r"async function loadProjects\(\)\s*\{(.*?)\n\s*\}", html, re.S)
    assert m, "loadProjects() not found in employee_ui.html"
    fn_body = m.group(1)
    assert "r[0]" not in fn_body, "loadProjects() must use object fields, not r[0]"
    assert "r.project_id" in fn_body
