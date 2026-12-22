"""Read-only validation report for practice_demo (or any specified DB)."""
import argparse
import os
import sys

from dotenv import load_dotenv
import psycopg

load_dotenv()


def main():
    parser = argparse.ArgumentParser(description="Validate database data quality and integrity (read-only).")
    parser.add_argument("--dbname", required=True)
    args = parser.parse_args()

    conn = psycopg.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "5432")),
        dbname=args.dbname,
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD"),
    )
    conn.read_only = True
    errors = []
    try:
        with conn.cursor() as cur:
            db_name = cur.execute("SELECT current_database()").fetchone()[0]
            print(f"Validating database: {db_name} (READ-ONLY)")
            tables = [
                "users", "employees", "project", "project_plans",
                "project_expenses", "project_milestones", "project_assignments",
                "project_deadline_changes", "project_risks",
            ]
            print("\nTable counts:")
            for t in tables:
                cnt = cur.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                print(f"  {t:26s}: {cnt}")

            checks = [
                ("Duplicate employee keys", "SELECT COUNT(*) FROM (SELECT LOWER(btrim(name)), LOWER(btrim(department)), salary FROM employees GROUP BY 1,2,3 HAVING COUNT(*) > 1) t"),
                ("Invalid/non-positive salaries", "SELECT COUNT(*) FROM employees WHERE salary IS NULL OR salary <= 0"),
                ("Invalid plan dates", "SELECT COUNT(*) FROM project_plans WHERE (planned_start_date IS NOT NULL AND original_end_date IS NOT NULL AND original_end_date < planned_start_date) OR (planned_start_date IS NOT NULL AND current_end_date IS NOT NULL AND current_end_date < planned_start_date)"),
                ("Invalid expense amounts", "SELECT COUNT(*) FROM project_expenses WHERE amount <= 0"),
                ("Invalid milestone completion", "SELECT COUNT(*) FROM project_milestones WHERE (status='Completed' AND (completion_pct <> 100 OR actual_completion_date IS NULL)) OR (status<>'Completed' AND completion_pct >= 100)"),
                ("Invalid allocation_pct", "SELECT COUNT(*) FROM project_assignments WHERE allocation_pct < 1 OR allocation_pct > 100"),
                ("Orphan project.emp_id", "SELECT COUNT(*) FROM project p LEFT JOIN employees e ON e.id = p.emp_id WHERE p.emp_id IS NOT NULL AND e.id IS NULL"),
            ]
            print("\nIntegrity checks:")
            for label, q in checks:
                bad = cur.execute(q).fetchone()[0]
                status = "PASS" if bad == 0 else f"FAIL ({bad})"
                print(f"  {label:32s}: {status}")
                if bad > 0:
                    errors.append(label)

            evm_ready = cur.execute(
                """
                SELECT COUNT(*) FROM project_plans pl
                WHERE pl.bac IS NOT NULL AND pl.cost_tracking_started = TRUE
                  AND EXISTS (SELECT 1 FROM project_milestones m WHERE m.proj_id = pl.proj_id)
                """
            ).fetchone()[0]
            print(f"\nProjects with full EVM inputs   : {evm_ready}")
    finally:
        conn.close()

    if errors:
        print(f"\nVALIDATION FAILED: {errors}", file=sys.stderr)
        sys.exit(1)
    print("\nVALIDATION PASSED")


if __name__ == "__main__":
    main()
