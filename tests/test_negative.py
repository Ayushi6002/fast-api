"""Negative tests. Each asserts what a CORRECT API should do.
Tests marked bug(...) are confirmed defects: strict xfail, so once you fix one
the run turns red (XPASS) to remind you to remove the marker."""
from datetime import datetime, timedelta, timezone

import jwt
import pytest

import auth
from conftest import PASSWORD, login, register, sql


def bug(reason):
    return pytest.mark.xfail(strict=True, reason=reason)


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def make_token(claims, key=None, algorithm="HS256", exp_minutes=5):
    claims = dict(claims)
    if exp_minutes is not None:
        claims["exp"] = datetime.now(timezone.utc) + timedelta(minutes=exp_minutes)
    return jwt.encode(claims, auth.SECRET_KEY if key is None else key, algorithm=algorithm)


PROTECTED = [
    ("GET", "/auth/me"),
    ("GET", "/employees"),
    ("GET", "/employees/deactivated"),
    ("POST", "/employees"),
    ("POST", "/employees/update/1"),
    ("POST", "/employees/deactivate/1"),
    ("POST", "/employees/reactivate/1"),
    ("POST", "/projects"),
    ("GET", "/projects/reports"),
]


# ---------- 1. Authentication on every protected route ----------

@pytest.mark.parametrize("method,path", PROTECTED)
@pytest.mark.parametrize("auth_header", [
    None, "", "Bearer", "Bearer ", "Bearer not.a.jwt", "Basic dXNlcjpwYXNz", "Token abc",
])
def test_bad_auth_header(client, method, path, auth_header):
    h = {} if auth_header is None else {"Authorization": auth_header}
    assert client.request(method, path, headers=h).status_code == 401


@pytest.mark.parametrize("token_args", [
    dict(claims={"sub": "1"}, exp_minutes=-1),                                   # expired
    dict(claims={"sub": "1"}, key="attacker-key-attacker-key-attacker-key"),     # forged
    dict(claims={"sub": "1"}, key="", algorithm="none"),                         # alg=none
    dict(claims={}),                                                             # no sub
    dict(claims={"sub": "abc"}),
    dict(claims={"sub": "-1"}),
    dict(claims={"sub": "999999"}),
    dict(claims={"sub": "9" * 30}),
], ids=["expired", "forged", "alg-none", "no-sub", "sub-text",
        "sub-negative", "sub-unknown", "sub-huge"])
def test_bad_jwt(client, headers, token_args):
    assert client.get("/auth/me", headers=bearer(make_token(**token_args))).status_code == 401


def test_tampered_token(client, headers):
    head, body, sig = headers["Authorization"].split()[1].split(".")
    sig = ("A" if sig[0] != "A" else "B") + sig[1:]
    assert client.get("/auth/me", headers=bearer(f"{head}.{body}.{sig}")).status_code == 401


@bug("BUG-01: token without 'exp' is accepted and never expires")
def test_token_without_exp(client, headers):
    token = make_token({"sub": "1"}, exp_minutes=None)
    assert client.get("/auth/me", headers=bearer(token)).status_code == 401


def test_deactivated_user_token_rejected(client, headers):
    sql("UPDATE users SET is_active = FALSE")
    assert client.get("/auth/me", headers=headers).status_code == 401


def test_deleted_user_token_rejected(client, headers):
    sql("DELETE FROM users")
    assert client.get("/auth/me", headers=headers).status_code == 401


# ---------- 2. Registration ----------

VALID_USER = {"username": "tester", "email": "tester@example.com", "password": PASSWORD}


@pytest.mark.parametrize("change", [
    {"username": "ab"}, {"username": "a" * 51}, {"username": ""}, {"username": None},
    {"username": 12345}, {"email": "plain"}, {"email": "a@"}, {"email": "@b.com"},
    {"email": None}, {"password": "short7!"}, {"password": ""}, {"password": None},
    {"password": 12345678},
])
def test_register_invalid_field(client, change):
    assert client.post("/auth/register", json={**VALID_USER, **change}).status_code == 422


@pytest.mark.parametrize("missing", ["username", "email", "password"])
def test_register_missing_field(client, missing):
    body = {k: v for k, v in VALID_USER.items() if k != missing}
    assert client.post("/auth/register", json=body).status_code == 422


@pytest.mark.parametrize("raw", [b"", b"{bad json", b"[]", b"null"])
def test_register_bad_body(client, raw):
    r = client.post("/auth/register", content=raw, headers={"Content-Type": "application/json"})
    assert r.status_code == 422


@pytest.mark.parametrize("username,email", [
    ("tester", "other@example.com"), ("other", "tester@example.com"),
])
def test_register_duplicate(client, username, email):
    register(client)
    assert register(client, username, email).status_code == 409


@bug("BUG-02: same email in different case creates a second account")
def test_register_duplicate_email_case(client):
    register(client)
    assert register(client, "other", "TESTER@example.com").status_code == 409


@bug("BUG-03: whitespace-only username accepted")
def test_register_blank_username(client):
    assert register(client, username="     ").status_code == 422


@bug("BUG-04: no maximum password length")
def test_register_giant_password(client):
    assert register(client, password="a" * 100_000).status_code == 422


@bug("BUG-05: NUL byte reaches PostgreSQL and causes 500")
def test_register_nul_byte(client):
    assert register(client, username="abc\x00def").status_code == 422


@bug("BUG-06: a username can be someone else's email address")
def test_register_email_as_username(client):
    assert register(client, username="victim@example.com",
                    email="attacker@example.com").status_code == 422


@bug("BUG-06: squatting on an email locks its real owner out of email login")
def test_squatter_cannot_block_email_login(client):
    register(client, "victim@example.com", "attacker@example.com", "Attacker@123")
    register(client, "victim", "victim@example.com")
    assert login(client, "victim@example.com").status_code == 200


# ---------- 3. Login ----------

@pytest.mark.parametrize("username,password", [
    ("tester", "Wrong@Pass1"), ("nobody", PASSWORD), ("tester", PASSWORD.lower()),
    ("tester", PASSWORD + " "), ("' OR '1'='1", "x"), ("tester' --", "x"),
])
def test_login_rejected(client, username, password):
    register(client)
    assert login(client, username, password).status_code == 401


@pytest.mark.parametrize("data", [{}, {"username": "tester"}, {"password": PASSWORD},
                                  {"username": "", "password": ""}])
def test_login_missing_fields(client, data):
    assert client.post("/auth/login", data=data).status_code == 422


def test_login_json_instead_of_form(client):
    r = client.post("/auth/login", json={"username": "tester", "password": PASSWORD})
    assert r.status_code == 422


def test_login_inactive_user(client):
    register(client)
    sql("UPDATE users SET is_active = FALSE")
    assert login(client).status_code == 403


@bug("BUG-07: wrong password on inactive account returns 403, revealing it exists")
def test_login_inactive_wrong_password(client):
    register(client)
    sql("UPDATE users SET is_active = FALSE")
    assert login(client, password="Wrong@Pass1").status_code == 401


@bug("BUG-08: no brute-force protection")
def test_login_rate_limited(client):
    register(client)
    codes = [login(client, password="Wrong@Pass1").status_code for _ in range(20)]
    assert 429 in codes


# ---------- 4. Employees: create ----------

EMP = {"name": "Asha", "department": "IT", "salary": 50000}


@pytest.mark.parametrize("change", [
    {"name": None}, {"name": 123}, {"department": None}, {"department": []},
    {"salary": None}, {"salary": "lots"}, {"salary": 10.5}, {"salary": {}},
    {"is_active": "maybe"},
])
def test_create_employee_wrong_type(client, headers, change):
    assert client.post("/employees", headers=headers, json={**EMP, **change}).status_code == 422


@pytest.mark.parametrize("missing", ["name", "department", "salary"])
def test_create_employee_missing(client, headers, missing):
    body = {k: v for k, v in EMP.items() if k != missing}
    assert client.post("/employees", headers=headers, json=body).status_code == 422


@pytest.mark.parametrize("change", [
    pytest.param({"salary": -5000}, marks=bug("BUG-09: negative salary accepted")),
    pytest.param({"salary": 0}, marks=bug("BUG-09: zero salary accepted")),
    pytest.param({"name": ""}, marks=bug("BUG-10: empty name accepted")),
    pytest.param({"name": "   "}, marks=bug("BUG-10: blank name accepted")),
    pytest.param({"department": ""}, marks=bug("BUG-10: empty department accepted")),
    pytest.param({"salary": True}, marks=bug("BUG-11: boolean coerced to salary 1")),
    pytest.param({"salary": 2**31}, marks=bug("BUG-12: integer overflow gives 500")),
    pytest.param({"name": "a" * 101}, marks=bug("BUG-13: over-long name gives 500")),
    pytest.param({"name": "a\x00b"}, marks=bug("BUG-05: NUL byte gives 500")),
])
def test_create_employee_invalid_value(client, headers, change):
    assert client.post("/employees", headers=headers, json={**EMP, **change}).status_code == 422


def test_sql_injection_stored_as_text(client, headers):
    payload = "x'); DROP TABLE users; --"
    assert client.post("/employees", headers=headers, json={**EMP, "name": payload}).status_code == 200
    assert sql("SELECT name FROM employees")[0][0] == payload
    assert sql("SELECT count(*) FROM users")[0][0] == 1


# ---------- 5. Employees: update / deactivate / reactivate ----------

@pytest.mark.parametrize("body", [{}, {"name": None}, {"salary": None}, {"is_active": False},
                                  {"id": 99}, {"unknown": "x"}])
def test_update_nothing_valid(client, headers, employee_id, body):
    r = client.post(f"/employees/update/{employee_id}", headers=headers, json=body)
    assert r.status_code == 400


@pytest.mark.parametrize("body", [{"salary": 0}, {"salary": -1}, {"salary": "x"}, {"name": 5}])
def test_update_invalid(client, headers, employee_id, body):
    r = client.post(f"/employees/update/{employee_id}", headers=headers, json=body)
    assert r.status_code == 422


@pytest.mark.parametrize("body", [
    pytest.param({"name": ""}, marks=bug("BUG-10: name can be blanked")),
    pytest.param({"salary": 2**31}, marks=bug("BUG-12: overflow gives 500")),
    pytest.param({"name": "New", "is_active": False},
                 marks=bug("BUG-14: unknown fields silently ignored")),
])
def test_update_invalid_bugs(client, headers, employee_id, body):
    r = client.post(f"/employees/update/{employee_id}", headers=headers, json=body)
    assert r.status_code == 422


ACTIONS = ["update", "deactivate", "reactivate"]


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("bad_id", ["0", "-1", "999999", "9" * 25])
def test_unknown_employee_id(client, headers, action, bad_id):
    r = client.post(f"/employees/{action}/{bad_id}", headers=headers, json={"name": "x"})
    assert r.status_code == 404


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("bad_id", ["abc", "1.5", "null", "1;DROP"])
def test_malformed_employee_id(client, headers, action, bad_id):
    r = client.post(f"/employees/{action}/{bad_id}", headers=headers, json={"name": "x"})
    assert r.status_code == 422


def test_double_deactivate(client, headers, employee_id):
    url = f"/employees/deactivate/{employee_id}"
    assert client.post(url, headers=headers).status_code == 200
    assert client.post(url, headers=headers).status_code == 404


def test_reactivate_active_employee(client, headers, employee_id):
    r = client.post(f"/employees/reactivate/{employee_id}", headers=headers)
    assert r.status_code == 404


@bug("BUG-15: deactivated employees can still be edited")
def test_update_deactivated_employee(client, headers, employee_id):
    client.post(f"/employees/deactivate/{employee_id}", headers=headers)
    r = client.post(f"/employees/update/{employee_id}", headers=headers, json={"salary": 1})
    assert r.status_code in (404, 409)


@pytest.mark.parametrize("method,path", [
    ("GET", "/employees/update/1"), ("DELETE", "/employees"), ("PUT", "/projects"),
    ("GET", "/auth/login"),
])
def test_wrong_method(client, headers, method, path):
    assert client.request(method, path, headers=headers).status_code == 405


# ---------- 6. Projects and reports ----------

@pytest.mark.parametrize("body", [
    {}, {"proj_name": None}, {"proj_name": 5}, {"proj_name": "P", "emp_id": "abc"},
    {"proj_name": "P", "emp_id": 1.5}, {"proj_name": "P", "is_active": "maybe"},
])
def test_create_project_wrong_type(client, headers, body):
    assert client.post("/projects", headers=headers, json=body).status_code == 422


@pytest.mark.parametrize("body", [
    pytest.param({"proj_name": ""}, marks=bug("BUG-16: empty project name accepted")),
    pytest.param({"proj_name": "a" * 101}, marks=bug("BUG-13: over-long name gives 500")),
    pytest.param({"proj_name": "P", "emp_id": 999999},
                 marks=bug("BUG-17: unknown emp_id gives 500")),
    pytest.param({"proj_name": "P", "emp_id": -1},
                 marks=bug("BUG-17: negative emp_id gives 500")),
])
def test_create_project_invalid(client, headers, body):
    r = client.post("/projects", headers=headers, json=body)
    assert r.status_code in (400, 404, 422)


@bug("BUG-18: project can be assigned to a deactivated employee")
def test_project_for_deactivated_employee(client, headers, employee_id):
    client.post(f"/employees/deactivate/{employee_id}", headers=headers)
    r = client.post("/projects", headers=headers,
                    json={"proj_name": "P", "emp_id": employee_id})
    assert r.status_code in (400, 404, 409, 422)


def test_report_sql_injection(client, headers):
    client.post("/projects", headers=headers, json={"proj_name": "Alpha"})
    r = client.get("/projects/reports", headers=headers, params={"proj_name": "' OR 1=1 --"})
    assert r.status_code == 200 and r.json()["projects"] == []


@pytest.mark.parametrize("wildcard", ["%", "_"])
@bug("BUG-19: % and _ act as wildcards in the report filter")
def test_report_wildcards_are_literal(client, headers, wildcard):
    client.post("/projects", headers=headers, json={"proj_name": "Alpha"})
    r = client.get("/projects/reports", headers=headers, params={"proj_name": wildcard})
    assert r.json()["projects"] == []


@bug("BUG-05: NUL byte in query string gives 500")
def test_report_nul_byte(client, headers):
    r = client.get("/projects/reports", headers=headers, params={"proj_name": "a\x00b"})
    assert r.status_code in (400, 422)
