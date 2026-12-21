"""Tests for Hardening Phase 1: connection pooling, structured logging, and backup script."""
import io
import json
import logging
from pathlib import Path
import time

import pytest

from conftest import DB
import database
import main
from scripts import backup_db


def test_pool_reuse_and_no_session_leak(monkeypatch):
    monkeypatch.setenv("DB_HOST", DB["host"])
    monkeypatch.setenv("DB_PORT", str(DB["port"]))
    monkeypatch.setenv("DB_NAME", DB["dbname"])
    monkeypatch.setenv("DB_USER", DB["user"])
    monkeypatch.setenv("DB_PASSWORD", DB["password"])
    monkeypatch.setenv("DB_POOL_MIN_SIZE", "1")
    monkeypatch.setenv("DB_POOL_MAX_SIZE", "2")
    database.close_pool()

    try:
        c1 = database.get_connection()
        try:
            c1.read_only = True
            with c1.cursor() as cur:
                cur.execute("SHOW transaction_read_only")
                assert cur.fetchone()[0] == "on"
                cur.execute("SET work_mem = '32MB'")
        finally:
            c1.close()
            # Calling close() twice must be safe/idempotent
            c1.close()

        c2 = database.get_connection()
        try:
            with c2.cursor() as cur:
                cur.execute("SHOW transaction_read_only")
                assert cur.fetchone()[0] == "off"
                cur.execute("SHOW work_mem")
                assert cur.fetchone()[0] != "32MB"
        finally:
            c2.close()
    finally:
        database.close_pool()


def test_request_id_header_generated_and_propagated(client):
    r1 = client.get("/")
    assert r1.status_code == 200
    assert r1.headers.get("X-Request-ID")

    r2 = client.get("/", headers={"X-Request-ID": "custom-req-123"})
    assert r2.status_code == 200
    assert r2.headers.get("X-Request-ID") == "custom-req-123"


def test_unhandled_exception_structured_log_without_secrets(client, headers, monkeypatch):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(main._JsonLogFormatter())
    main.app_logger.addHandler(handler)
    try:
        def boom():
            raise RuntimeError("secret-boom-details")

        monkeypatch.setattr(main, "get_connection", boom)
        r = client.get("/employees", headers={**headers, "X-Request-ID": "err-req-99"})
        assert r.status_code == 500
        body = r.json()
        assert body == {"detail": "Internal server error", "request_id": "err-req-99"}
        assert r.headers["X-Request-ID"] == "err-req-99"
        assert "secret-boom-details" not in r.text

        raw_log = stream.getvalue().strip()
        parsed = json.loads(raw_log)
        assert parsed["request_id"] == "err-req-99"
        assert parsed["status_code"] == 500
        assert parsed["exc_type"] == "RuntimeError"
        assert "Authorization" not in raw_log
        assert headers["Authorization"] not in raw_log
    finally:
        main.app_logger.removeHandler(handler)


def test_backup_refuses_repo_directory():
    inside = Path(backup_db.REPO_ROOT) / "backups"
    with pytest.raises(ValueError, match="outside the repository"):
        backup_db.validate_out_dir(inside)


def test_backup_rotation_keeps_last_7(tmp_path: Path):
    for i in range(10):
        f = tmp_path / f"practice_test_20261221_12000{i}_000000.dump"
        f.write_bytes(b"dump")
        time.sleep(0.01)

    removed = backup_db.rotate_backups(tmp_path, "practice_test", keep=7)
    assert len(removed) == 3
    remaining = sorted(p.name for p in tmp_path.glob("practice_test_*.dump"))
    assert len(remaining) == 7
    assert remaining[0].endswith("120003_000000.dump")
    assert remaining[-1].endswith("120009_000000.dump")
