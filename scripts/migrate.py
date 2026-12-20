"""Ordered SQL migration runner with schema_migrations ledger and advisory lock."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import sys

from dotenv import load_dotenv
import psycopg

load_dotenv()

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
ADVISORY_LOCK_ID = 8421001


def _connect(dbname: str):
    return psycopg.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "5432")),
        dbname=dbname,
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD"),
    )


def _split_up_down(sql_text: str) -> tuple[str, str]:
    normalized = sql_text.replace("\r\n", "\n")
    parts = re.split(r"^-- DOWN\s*$", normalized, maxsplit=1, flags=re.MULTILINE)
    if len(parts) == 2:
        up_part = re.sub(r"^-- UP\s*$", "", parts[0], count=1, flags=re.MULTILINE)
        return up_part.strip(), parts[1].strip()
    return normalized.strip(), ""


def _ensure_ledger(cur):
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS public.schema_migrations (
            version VARCHAR(20) PRIMARY KEY,
            name VARCHAR(200) NOT NULL,
            checksum VARCHAR(64) NOT NULL,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def run_migrations(conn, direction: str = "up", target: str | None = None):
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_lock(%s)", (ADVISORY_LOCK_ID,))
    conn.commit()
    try:
        if direction == "up":
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL lock_timeout = '5s'")
                    _ensure_ledger(cur)
                    cur.execute("SELECT version, checksum FROM public.schema_migrations")
                    applied = dict(cur.fetchall())

            for fpath in files:
                version = fpath.name.split("_", 1)[0]
                raw = fpath.read_text(encoding="utf-8").replace("\r\n", "\n")
                checksum = hashlib.sha256(raw.encode("utf-8")).hexdigest()
                if version in applied:
                    if applied[version] != checksum:
                        raise RuntimeError(f"Checksum mismatch for {fpath.name}")
                    print(f"  [skip] {fpath.name} (already applied)")
                    continue

                up_sql, _ = _split_up_down(raw)
                with conn.transaction():
                    with conn.cursor() as cur:
                        cur.execute("SET LOCAL lock_timeout = '5s'")
                        if version == "000":
                            cur.execute(
                                "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='users')"
                            )
                            if cur.fetchone()[0]:
                                cur.execute(
                                    "INSERT INTO public.schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                                    (version, fpath.name + " (stamped)", checksum),
                                )
                                print(f"  [stamp] {fpath.name} (existing schema detected)")
                                continue
                        cur.execute("SET search_path TO public")
                        cur.execute(up_sql)
                        cur.execute(
                            "INSERT INTO public.schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                            (version, fpath.name, checksum),
                        )
                        print(f"  [apply] {fpath.name}")
        else:
            target = target or "001"
            fpath = next((f for f in files if f.name.startswith(target + "_")), None)
            if not fpath:
                raise RuntimeError(f"Migration {target} not found")
            _, down_sql = _split_up_down(fpath.read_text(encoding="utf-8"))
            if not down_sql:
                raise RuntimeError(f"No -- DOWN section in {fpath.name}")
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL lock_timeout = '5s'")
                    _ensure_ledger(cur)
                    cur.execute("SELECT version FROM public.schema_migrations ORDER BY version DESC LIMIT 1")
                    row = cur.fetchone()
                    if not row or row[0] != target:
                        latest = row[0] if row else "none"
                        raise RuntimeError(f"REFUSED: can only roll back latest applied version (latest={latest}, requested={target})")
                    cur.execute("SET search_path TO public")
                    cur.execute(down_sql)
                    cur.execute("DELETE FROM public.schema_migrations WHERE version = %s", (target,))
                    if cur.rowcount != 1:
                        raise RuntimeError(f"Expected 1 ledger row deleted for {target}, got {cur.rowcount}")
                    print(f"  [down] {fpath.name}")
    finally:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_ID,))
        conn.commit()


def main():
    parser = argparse.ArgumentParser(description="Run SQL migrations.")
    parser.add_argument("--dbname", required=True, help="Target database name.")
    parser.add_argument("--confirm-db", default=None, help="Required for non-test DBs.")
    parser.add_argument("--direction", choices=["up", "down"], default="up")
    parser.add_argument("--target", default=None, help="Target version for down (e.g. 001).")
    args = parser.parse_args()

    allowed = args.dbname == "practice_migration_check" or args.dbname.endswith("_test")
    if not allowed and args.confirm_db != args.dbname:
        print(f"REFUSED: '{args.dbname}' requires --confirm-db {args.dbname}", file=sys.stderr)
        sys.exit(1)

    host = os.getenv("DB_HOST", "localhost")
    port = os.getenv("DB_PORT", "5432")
    print(f"Target: {host}:{port}/{args.dbname} (direction={args.direction})")

    conn = _connect(args.dbname)
    try:
        run_migrations(conn, direction=args.direction, target=args.target)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
