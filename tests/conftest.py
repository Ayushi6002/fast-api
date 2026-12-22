"""Shared fixtures. Runs against a throwaway database, never your real one.

Setup (once):  createdb -h localhost -U postgres practice_test
Run:           TEST_DB_PASSWORD=... pytest tests -v
"""
import os
import sys
from pathlib import Path

import psycopg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-that-is-long-enough-123456")

from fastapi.testclient import TestClient  # noqa: E402

import auth  # noqa: E402
import main  # noqa: E402

DB = dict(
    host=os.getenv("TEST_DB_HOST", "localhost"),
    port=int(os.getenv("TEST_DB_PORT", "5432")),
    dbname=os.getenv("TEST_DB_NAME", "practice_test"),
    user=os.getenv("TEST_DB_USER", "postgres"),
    password=os.getenv("TEST_DB_PASSWORD", ""),
)

# ASSUMED schema (the repo has none). Replace with your real DDL.
SCHEMA = """
DROP TABLE IF EXISTS project, employees, users CASCADE;
CREATE TABLE users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(50) UNIQUE NOT NULL,
    email VARCHAR(255) UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE employees (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    department VARCHAR(100) NOT NULL,
    salary INTEGER NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE project (
    proj_id SERIAL PRIMARY KEY,
    proj_name VARCHAR(100) NOT NULL,
    emp_id INTEGER REFERENCES employees(id),
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);
"""

PASSWORD = "Str0ng@Pass1"


def connect():
    return psycopg.connect(**DB)


def sql(query, params=None):
    with connect() as conn:
        cur = conn.execute(query, params)
        return cur.fetchall() if cur.description else None


from scripts.migrate import run_migrations  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def schema():
    # Safety guard: this suite drops schemas.
    assert DB["dbname"].endswith("_test"), "Refusing to run on a non-test database"
    assert DB["host"] in ("localhost", "127.0.0.1"), "Refusing to run on a non-local database"
    with connect() as conn:
        with conn.transaction():
            conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        run_migrations(conn, direction="up")


@pytest.fixture(autouse=True)
def clean_db(monkeypatch):
    sql("TRUNCATE project, employees, users RESTART IDENTITY CASCADE")
    main.failed_logins.clear()
    monkeypatch.setattr(main, "get_connection", connect)


@pytest.fixture
def client():
    # False: unhandled errors show up as HTTP 500, as a real client would see them
    return TestClient(main.app, raise_server_exceptions=False)


def create_user(username="tester", email="tester@example.com", password=PASSWORD, role="management"):
    pw_hash = auth.hash_password(password)
    sql(
        """
        INSERT INTO users (username, email, password_hash, role, is_active)
        VALUES (%s, %s, %s, %s, TRUE)
        """,
        (username, email.lower(), pw_hash, role),
    )


def register(client, username="tester", email="tester@example.com", password=PASSWORD, headers=None):
    return client.post(
        "/auth/register",
        headers=headers,
        json={"username": username, "email": email, "password": password},
    )


def login(client, username="tester", password=PASSWORD):
    return client.post("/auth/login", data={"username": username, "password": password})


@pytest.fixture
def admin_headers(client):
    create_user(username="admin_user", email="admin@example.com", password=PASSWORD, role="admin")
    login_resp = login(client, username="admin_user", password=PASSWORD)
    assert login_resp.status_code == 200, (
        f"Admin login failed: status={login_resp.status_code}, detail={login_resp.json().get('detail')}"
    )
    body = login_resp.json()
    return {"Authorization": f"Bearer {body['access_token']}"}


@pytest.fixture
def headers(client):
    create_user(username="tester", email="tester@example.com", password=PASSWORD, role="management")
    login_resp = login(client)
    assert login_resp.status_code == 200, (
        f"Login failed: status={login_resp.status_code}, detail={login_resp.json().get('detail')}"
    )
    body = login_resp.json()
    assert "access_token" in body, f"Missing access_token in login response keys={list(body.keys())}"
    return {"Authorization": f"Bearer {body['access_token']}"}


@pytest.fixture
def employee_id(client, headers):
    r = client.post("/employees", headers=headers,
                    json={"name": "Asha", "department": "IT", "salary": 50000})
    return r.json()["employee_id"]
