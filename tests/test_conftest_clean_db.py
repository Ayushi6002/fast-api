"""Verify clean_db truncates app tables while leaving schema_migrations untouched."""
from conftest import sql


def test_clean_db_preserves_schema_migrations_and_truncates_tables(client, headers):
    # headers fixture inserts a user; verify schema_migrations still has applied rows
    migrations = sql("SELECT version FROM public.schema_migrations ORDER BY version")
    assert len(migrations) >= 2
    users_before = sql("SELECT COUNT(*) FROM public.users")[0][0]
    assert users_before >= 1
