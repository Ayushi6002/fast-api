"""Promote an existing active user to 'admin' by exact, case-sensitive username."""
import argparse
import os
import sys

from dotenv import load_dotenv
import psycopg

load_dotenv()


def main():
    parser = argparse.ArgumentParser(description="Bootstrap an admin user (dry-run by default).")
    parser.add_argument("--dbname", required=True)
    parser.add_argument("--confirm-db", default=None, help="Required for non-test DBs.")
    parser.add_argument("--username", required=True)
    parser.add_argument("--apply", action="store_true", help="Apply the promotion (default is dry-run).")
    args = parser.parse_args()

    allowed = args.dbname == "practice_migration_check" or args.dbname.endswith("_test")
    if not allowed and args.confirm_db != args.dbname:
        print(f"REFUSED: '{args.dbname}' requires --confirm-db {args.dbname}", file=sys.stderr)
        sys.exit(1)

    host = os.getenv("DB_HOST", "localhost")
    port = os.getenv("DB_PORT", "5432")
    print(f"Target: {host}:{port}/{args.dbname}")

    conn = psycopg.connect(
        host=host,
        port=int(port),
        dbname=args.dbname,
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD"),
    )
    try:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = 'public' AND table_name = 'users' AND column_name = 'role'
                    )
                    """
                )
                if not cur.fetchone()[0]:
                    print("ERROR: users.role column missing; run migrations first.", file=sys.stderr)
                    sys.exit(1)

                cur.execute(
                    "SELECT id, is_active, role FROM users WHERE username = %s",
                    (args.username,),
                )
                row = cur.fetchone()
                if row is None:
                    print(f"ERROR: user '{args.username}' not found.", file=sys.stderr)
                    sys.exit(1)
                uid, is_active, role = row
                if not is_active:
                    print(f"ERROR: user '{args.username}' is inactive.", file=sys.stderr)
                    sys.exit(1)
                if role == "admin":
                    print(f"OK: user '{args.username}' (id={uid}) is already admin.")
                    return
                if not args.apply:
                    print(f"[DRY-RUN] Would promote user '{args.username}' (id={uid}) from '{role}' to 'admin'.")
                    return
                cur.execute("UPDATE users SET role = 'admin' WHERE id = %s", (uid,))
                if cur.rowcount != 1:
                    raise RuntimeError(f"Expected 1 row updated, got {cur.rowcount}")
                cur.execute("SELECT role, count(*) FROM users GROUP BY role ORDER BY role")
                counts = cur.fetchall()
                print(f"OK: promoted user '{args.username}' (id={uid}) to 'admin'. Role counts: {counts}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
