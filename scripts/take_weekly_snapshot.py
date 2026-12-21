"""Capture today's weekly project snapshot into practice_test ONLY.

Hard-guarded: refuses practice, practice_demo, and any database other than practice_test.
No --as-of flag and no override flag.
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

ALLOWED_DB = "practice_test"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Capture today's weekly project snapshots (practice_test only)."
    )
    parser.add_argument("--dbname", required=True, help="Target database (must be practice_test).")
    args = parser.parse_args()

    if args.dbname != ALLOWED_DB:
        print(
            f"REFUSED: '{args.dbname}' is not allowed. Only '{ALLOWED_DB}' is permitted (no override).",
            file=sys.stderr,
        )
        return 1

    host = os.getenv("TEST_DB_HOST", os.getenv("DB_HOST", "127.0.0.1"))
    port = int(os.getenv("TEST_DB_PORT", os.getenv("DB_PORT", "5432")))
    user = os.getenv("TEST_DB_USER", os.getenv("DB_USER", "postgres"))
    password = os.getenv("TEST_DB_PASSWORD") or os.getenv("DB_PASSWORD")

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
