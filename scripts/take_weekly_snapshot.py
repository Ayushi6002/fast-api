"""Capture today's weekly project snapshot into an explicitly allowed database.

Fails closed unless SNAPSHOT_ALLOWED_DB is set (e.g., in D:\\fast api\\.env) and matches --dbname.
Always refuses 'practice' with no override.
No --as-of flag.
"""
import argparse
from datetime import date
import os
from pathlib import Path
import sys

from dotenv import load_dotenv
import psycopg

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import snapshots  # noqa: E402

load_dotenv(REPO_ROOT / ".env")

BLOCKED_DBS = frozenset({"practice"})


def validate_target_db(dbname: str, allowed_db: str | None) -> tuple[bool, str]:
    """Validate --dbname against SNAPSHOT_ALLOWED_DB. Fails closed."""
    if dbname in BLOCKED_DBS:
        return False, f"REFUSED: '{dbname}' is blocked with no override."
    allowed = (allowed_db or "").strip()
    if not allowed:
        return False, "REFUSED: SNAPSHOT_ALLOWED_DB is not set (failing closed)."
    if dbname != allowed:
        return False, f"REFUSED: '{dbname}' does not match SNAPSHOT_ALLOWED_DB."
    return True, "OK"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Capture today's weekly project snapshots into the database named by SNAPSHOT_ALLOWED_DB."
    )
    parser.add_argument("--dbname", required=True, help="Target database (must match SNAPSHOT_ALLOWED_DB).")
    args = parser.parse_args()

    allowed_db = os.getenv("SNAPSHOT_ALLOWED_DB", "").strip()
    ok, msg = validate_target_db(args.dbname, allowed_db)
    if not ok:
        print(msg, file=sys.stderr)
        return 1

    if args.dbname.endswith("_test"):
        host = os.getenv("TEST_DB_HOST", os.getenv("DB_HOST", "127.0.0.1"))
        port = int(os.getenv("TEST_DB_PORT", os.getenv("DB_PORT", "5432")))
        user = os.getenv("TEST_DB_USER", os.getenv("DB_USER", "postgres"))
        password = os.getenv("TEST_DB_PASSWORD") or os.getenv("DB_PASSWORD")
    else:
        host = os.getenv("DB_HOST", "127.0.0.1")
        port = int(os.getenv("DB_PORT", "5432"))
        user = os.getenv("DB_USER", "postgres")
        password = os.getenv("DB_PASSWORD")

    as_of = date.today()
    read_conn = psycopg.connect(host=host, port=port, dbname=args.dbname, user=user, password=password)
    write_conn = psycopg.connect(host=host, port=port, dbname=args.dbname, user=user, password=password)
    try:
        result = snapshots.capture_weekly_snapshot(read_conn, write_conn, as_of)
    finally:
        read_conn.close()
        write_conn.close()

    print(
        f"OK: week_start={result['week_start']} as_of_date={result['as_of_date']} "
        f"projects_total={result['projects_total']} rows_written={result['rows_written']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
