"""Verify default TEST_DB_HOST is 127.0.0.1 when unset."""
import importlib
import tests.conftest as test_conftest


def test_default_test_db_host_is_127_0_0_1(monkeypatch):
    monkeypatch.delenv("TEST_DB_HOST", raising=False)
    reloaded = importlib.reload(test_conftest)
    assert reloaded.DB["host"] == "127.0.0.1"
