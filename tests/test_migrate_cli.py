"""Tests for scripts/migrate.py CLI error handling and partial-schema stamp refusal."""
import subprocess
import sys
import pytest
from scripts.migrate import run_migrations


def test_migrate_cli_unreachable_port_exits_one_without_traceback(monkeypatch):
    proc = subprocess.run(
        [sys.executable, "-m", "scripts.migrate", "--dbname", "practice_test"],
        env={"DB_HOST": "127.0.0.1", "DB_PORT": "59999", "DB_USER": "postgres", "DB_PASSWORD": "bad", "SYSTEMROOT": "C:\\Windows"},
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    out = proc.stdout + proc.stderr
    assert "Traceback" not in out


class _FakeCursor:
    def __init__(self, existing_tables):
        self.existing_tables = existing_tables
        self._last = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=None):
        q = " ".join(query.split())
        if "SELECT version, checksum FROM public.schema_migrations" in q:
            self._last = []
        elif "information_schema.tables" in q and params:
            self._last = [(params[0] in self.existing_tables,)]
        elif "information_schema.tables" in q:
            self._last = [("users" in self.existing_tables,)]
        else:
            self._last = [(True,)]

    def fetchall(self):
        return self._last or []

    def fetchone(self):
        return self._last[0] if self._last else (False,)


class _FakeTx:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeConn:
    def __init__(self, existing_tables):
        self.existing_tables = existing_tables

    def cursor(self):
        return _FakeCursor(self.existing_tables)

    def transaction(self):
        return _FakeTx()

    def commit(self):
        pass


def test_stamp_refuses_partial_schema():
    conn = _FakeConn({"users"})
    with pytest.raises(RuntimeError, match="partial schema"):
        run_migrations(conn, direction="up")


def test_stamp_succeeds_when_all_four_tables_exist():
    conn = _FakeConn({"users", "employees", "project", "departments"})
    # Should stamp 000 and attempt 001 without raising partial schema
    run_migrations(conn, direction="up")
