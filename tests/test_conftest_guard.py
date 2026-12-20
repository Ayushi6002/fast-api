"""Verify _assert_safe_test_db refuses unsafe DB configs before connecting."""
import psycopg
import pytest
import tests.conftest as test_conftest


@pytest.mark.parametrize("overrides,env_db_name", [
    ({"dbname": "practice"}, None),
    ({"dbname": "staging"}, None),
    ({"dbname": "custom_dev_test"}, "custom_dev_test"),
    ({"host": "db.example.com"}, None),
])
def test_schema_guard_refuses_unsafe_db_without_connecting(monkeypatch, overrides, env_db_name):
    if env_db_name is not None:
        monkeypatch.setenv("DB_NAME", env_db_name)
    bad_db = {**test_conftest.DB, **overrides}

    def fail_connect(*args, **kwargs):
        raise AssertionError("connect called")

    monkeypatch.setattr(psycopg, "connect", fail_connect)
    monkeypatch.setattr(test_conftest, "connect", fail_connect)
    with pytest.raises(RuntimeError):
        test_conftest._assert_safe_test_db(bad_db)
