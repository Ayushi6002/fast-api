"""Deterministic, idempotent synthetic enterprise data seeder for practice_demo ONLY."""
import argparse
from datetime import date, timedelta
from decimal import Decimal
import os
import random
import secrets
import sys

from dotenv import load_dotenv
import psycopg

from auth import hash_password
from portfolio_config import EXPENSE_CATEGORIES

load_dotenv()

SEED = 2026

DEPARTMENTS = [
    ("Engineering", 34, 65000, 145000),
    ("Data Science", 16, 72000, 135000),
    ("AI/ML", 14, 78000, 148000),
    ("Cybersecurity", 12, 65000, 125000),
    ("IT", 14, 52000, 95000),
    ("Product Management", 10, 82000, 138000),
    ("Operations", 12, 42000, 82000),
    ("Finance", 10, 50000, 98000),
    ("Human Resources", 8, 45000, 80000),
]

FIRST_NAMES = [
    "Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Sai", "Reyansh", "Ayaan",
    "Krishna", "Ishaan", "Shaurya", "Atharva", "Advik", "Pranav", "Kabir",
    "Ananya", "Diya", "Saanvi", "Aadhya", "Kiara", "Pari", "Myra", "Sara",
    "Ira", "Riya", "Meera", "Neha", "Pooja", "Kavya", "Shreya", "Tanvi",
    "Rohan", "Karan", "Vikram", "Siddharth", "Nikhil", "Manish", "Rahul",
    "Deepak", "Suresh", "Rajesh", "Anil", "Gaurav", "Varun", "Harsh", "Yash",
    "Nandini", "Divya", "Swati", "Preeti",
]

LAST_NAMES = [
    "Sharma", "Verma", "Patel", "Reddy", "Nair", "Iyer", "Menon", "Kulkarni",
    "Deshmukh", "Joshi", "Gupta", "Agarwal", "Mehta", "Malhotra", "Kapoor",
    "Singh", "Chauhan", "Rao", "Bhat", "Bose", "Sen", "Das", "Mukherjee",
    "Banerjee", "Chatterjee", "Pillai", "Subramanian", "Krishnan", "Venkatesh",
    "Tiwari", "Pandey", "Mishra", "Dubey", "Shukla", "Saxena", "Bansal",
    "Goyal", "Jain", "Khanna", "Chopra",
]

PROJECT_TEMPLATES = [
    ("Enterprise CRM Modernization", "Active", "High", Decimal("1800000.00"), 6, True, "over"),
    ("AI-Powered Customer Support", "Active", "Critical", Decimal("1200000.00"), 5, True, "healthy"),
    ("Cloud Migration Programme", "Active", "Critical", Decimal("2500000.00"), 8, True, "delayed"),
    ("Fraud Detection Platform", "Active", "High", Decimal("1500000.00"), 5, True, "healthy"),
    ("Cybersecurity Monitoring System", "Active", "High", Decimal("950000.00"), 4, True, "over"),
    ("Data Warehouse Modernization", "Active", "High", Decimal("2100000.00"), 7, True, "healthy"),
    ("Supply Chain Analytics", "Active", "Medium", Decimal("850000.00"), 4, True, "delayed"),
    ("Mobile Banking Application", "Active", "Critical", Decimal("2200000.00"), 8, True, "healthy"),
    ("Healthcare Analytics Platform", "On Hold", "High", Decimal("1400000.00"), 5, True, "paused"),
    ("Enterprise HR Automation", "Completed", "Medium", Decimal("650000.00"), 3, True, "done"),
    ("Retail Demand Forecasting", "Completed", "Medium", Decimal("780000.00"), 4, True, "done"),
    ("Network Infrastructure Modernization", "Active", "High", Decimal("1100000.00"), 4, True, "healthy"),
    ("Zero-Trust Identity Rollout", "Active", "Critical", Decimal("920000.00"), 4, True, "delayed"),
    ("Automated Payroll Reconciliation", "Completed", "Low", Decimal("450000.00"), 2, True, "done"),
    ("Real-Time Telemetry Pipeline", "Active", "High", Decimal("1050000.00"), 4, True, "healthy"),
    ("API Gateway Consolidation", "Active", "Medium", Decimal("720000.00"), 3, True, "healthy"),
    ("Predictive Churn Modeling", "Active", "Medium", Decimal("680000.00"), 3, True, "over"),
    ("Vendor Spend Analytics", "Not Started", "Low", Decimal("420000.00"), 2, False, "unstarted"),
    ("Self-Service BI Portal", "Not Started", "Medium", Decimal("560000.00"), 3, True, "zero_spend"),
    ("Compliance Audit Tracker", "Not Started", "High", Decimal("480000.00"), 2, True, "zero_spend"),
    ("Document Intelligence Extractor", "Active", "Medium", Decimal("890000.00"), 3, False, "unreported"),
    ("Multi-Region Failover Readiness", "On Hold", "High", None, 4, False, "no_budget"),
    ("Endpoint Detection Upgrade", "Active", "High", None, 3, True, "no_budget_spend"),
    ("Partner Onboarding Workflow", "Cancelled", "Low", Decimal("350000.00"), 2, True, "cancelled"),
    ("Inventory Forecasting Service", "Active", "Medium", Decimal("620000.00"), 3, True, "healthy"),
    ("Financial Close Automation", "Active", "Medium", Decimal("590000.00"), 3, True, "healthy"),
    ("Legacy Billing Archive", None, None, None, None, False, "legacy"),
    ("Internal Wiki Refresh", None, None, None, None, False, "legacy"),
    ("Quarterly OKR Utility", None, None, None, None, False, "legacy"),
    ("Office Badge Sync Tool", None, None, None, None, False, "legacy"),
]

VENDORS = [
    "AWS India", "Microsoft Azure", "Google Cloud", "Infosys Consulting",
    "TCS Digital", "Wipro Infrastructure", "Dell Enterprise", "HP India",
    "Atlassian", "Datadog", "Snowflake", "Okta",
]

MILESTONE_SEQUENCE = [
    ("Requirements Gathering", Decimal("1.00")),
    ("Architecture and Design", Decimal("1.50")),
    ("Core Development", Decimal("3.00")),
    ("Integration & Testing", Decimal("2.00")),
    ("UAT & Deployment", Decimal("1.50")),
]

RISK_TITLES = [
    "Vendor delivery delay",
    "Scope creep on integrations",
    "Key engineer bandwidth constraint",
    "Security review bottleneck",
    "Data migration quality gap",
    "Third-party API rate limit",
    "Budget overrun on cloud compute",
]


def _connect(dbname: str):
    return psycopg.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "5432")),
        dbname=dbname,
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD"),
    )


def main():
    parser = argparse.ArgumentParser(description="Seed realistic demo data into practice_demo ONLY.")
    parser.add_argument("--dbname", required=True)
    parser.add_argument("--confirm-db", required=True)
    parser.add_argument("--as-of", default="2026-12-20")
    args = parser.parse_args()

    if args.dbname != "practice_demo" or args.confirm_db != "practice_demo":
        print("REFUSED: seed_demo_data.py only allows --dbname practice_demo --confirm-db practice_demo", file=sys.stderr)
        sys.exit(1)

    as_of = date.fromisoformat(args.as_of)
    rng = random.Random(SEED)

    conn = _connect(args.dbname)
    try:
        with conn.transaction():
            with conn.cursor() as cur:
                cur_db = cur.execute("SELECT current_database()").fetchone()[0]
                if cur_db != "practice_demo":
                    raise RuntimeError(f"Connected to unexpected database: {cur_db}")

                existing_proj = cur.execute(
                    "SELECT COUNT(*) FROM project WHERE proj_name = %s",
                    (PROJECT_TEMPLATES[0][0],),
                ).fetchone()[0]
                if existing_proj > 0:
                    print("Demo data already present in practice_demo; skipping.")
                    return

                # 1. Seed 4 login users (1 admin, 3 management) with random generated passwords
                demo_users = [
                    ("demo_admin", "demo.admin@example.com", "admin"),
                    ("vp_engineering", "vp.eng@example.com", "management"),
                    ("pmo_director", "pmo.dir@example.com", "management"),
                    ("finance_lead", "finance.lead@example.com", "management"),
                ]
                user_ids = []
                demo_creds = []
                for uname, email, role in demo_users:
                    pw = secrets.token_urlsafe(12)
                    cur.execute(
                        "INSERT INTO users (username, email, password_hash, role, is_active) VALUES (%s, %s, %s, %s, TRUE) RETURNING id",
                        (uname, email, hash_password(pw), role),
                    )
                    user_ids.append(cur.fetchone()[0])
                    demo_creds.append((uname, role, pw))

                # 2. Seed 130 realistic employees
                total_emp = sum(d[1] for d in DEPARTMENTS)
                deact_set = set(rng.sample(range(total_emp), 15))
                seen_keys = set()
                active_emp_ids = []
                all_emp_ids = []
                idx = 0
                for dept, count, min_sal, max_sal in DEPARTMENTS:
                    for _ in range(count):
                        while True:
                            fn = rng.choice(FIRST_NAMES)
                            ln = rng.choice(LAST_NAMES)
                            name = f"{fn} {ln}"
                            sal = rng.randrange(min_sal, max_sal + 1, 1000)
                            key = (name.lower(), dept.lower(), sal)
                            if key not in seen_keys:
                                seen_keys.add(key)
                                break
                        is_act = idx not in deact_set
                        cur.execute(
                            "INSERT INTO employees (name, department, salary, is_active, created_by, updated_by) VALUES (%s, %s, %s, %s, 'seed_demo', 'seed_demo') RETURNING id",
                            (name, dept, sal, is_act),
                        )
                        eid = cur.fetchone()[0]
                        all_emp_ids.append(eid)
                        if is_act:
                            active_emp_ids.append(eid)
                        idx += 1

                # 3. Seed 30 projects + plans + expenses + milestones + assignments + risks + deadline changes
                counts = {"users": len(user_ids), "employees": len(all_emp_ids), "projects": 0, "plans": 0, "expenses": 0, "milestones": 0, "assignments": 0, "risks": 0, "deadline_changes": 0}
                for p_idx, (pname, status, priority, bac, headcount, tracking, profile) in enumerate(PROJECT_TEMPLATES):
                    owner_id = None if profile == "unstarted" else rng.choice(active_emp_ids)
                    is_legacy_active = status not in ("Completed", "Cancelled")
                    cur.execute(
                        "INSERT INTO project (proj_name, emp_id, is_active, created_by, updated_by) VALUES (%s, %s, %s, 'seed_demo', 'seed_demo') RETURNING proj_id",
                        (pname, owner_id, is_legacy_active),
                    )
                    pid = cur.fetchone()[0]
                    counts["projects"] += 1

                    if status is None:
                        continue

                    start_d = as_of - timedelta(days=rng.randint(90, 160)) if profile != "unstarted" else as_of + timedelta(days=15)
                    orig_end_d = start_d + timedelta(days=rng.randint(150, 220))
                    curr_end_d = orig_end_d + timedelta(days=30) if profile == "delayed" else orig_end_d

                    cur.execute(
                        """
                        INSERT INTO project_plans (
                            proj_id, description, priority, status, bac,
                            manager_id, head_id, planned_start_date,
                            original_end_date, current_end_date,
                            required_headcount, cost_tracking_started
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            pid,
                            f"Strategic initiative: {pname}",
                            priority,
                            status,
                            bac,
                            rng.choice(active_emp_ids),
                            rng.choice(active_emp_ids),
                            start_d,
                            orig_end_d,
                            curr_end_d,
                            headcount,
                            tracking,
                        ),
                    )
                    counts["plans"] += 1

                    if profile == "delayed":
                        cur.execute(
                            """
                            INSERT INTO project_deadline_changes (
                                proj_id, old_end_date, new_end_date, reason, requested_by, approved_by
                            ) VALUES (%s, %s, %s, %s, %s, %s)
                            """,
                            (pid, orig_end_d, curr_end_d, "Integration dependency slip", user_ids[1], user_ids[2]),
                        )
                        counts["deadline_changes"] += 1

                    # Expenses
                    if tracking and profile not in ("zero_spend", "unstarted"):
                        base_bac = bac if bac is not None else Decimal("500000.00")
                        if profile == "over":
                            target_spend = base_bac * Decimal("1.18")
                        elif profile == "done":
                            target_spend = base_bac * Decimal("0.94")
                        elif profile == "delayed":
                            target_spend = base_bac * Decimal("0.65")
                        else:
                            target_spend = base_bac * Decimal("0.42")

                        n_exp = rng.randint(6, 10)
                        per_exp = (target_spend / n_exp).quantize(Decimal("0.01"))
                        for e_i in range(n_exp):
                            edate = min(as_of, start_d + timedelta(days=rng.randint(5, 110)))
                            cur.execute(
                                """
                                INSERT INTO project_expenses (
                                    proj_id, amount, expense_date, category, vendor,
                                    reference_no, description, created_by, updated_by
                                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                                """,
                                (
                                    pid,
                                    per_exp,
                                    edate,
                                    rng.choice(EXPENSE_CATEGORIES),
                                    rng.choice(VENDORS),
                                    f"INV-{pid:03d}-{e_i+1:02d}",
                                    f"{pname} expense item {e_i+1}",
                                    rng.choice(user_ids),
                                    rng.choice(user_ids),
                                ),
                            )
                            counts["expenses"] += 1

                    # Milestones
                    span_days = max(30, (curr_end_d - start_d).days)
                    step = span_days // len(MILESTONE_SEQUENCE)
                    for m_i, (m_title, m_weight) in enumerate(MILESTONE_SEQUENCE):
                        ms_start = start_d + timedelta(days=m_i * step)
                        ms_end = curr_end_d if m_i == len(MILESTONE_SEQUENCE) - 1 else (start_d + timedelta(days=(m_i + 1) * step))
                        if profile == "done":
                            m_status, m_pct, m_done = "Completed", Decimal("100.00"), ms_end
                        elif profile == "unstarted" or profile == "zero_spend":
                            m_status, m_pct, m_done = "Not Started", Decimal("0.00"), None
                        elif m_i < 2:
                            m_status, m_pct, m_done = "Completed", Decimal("100.00"), min(ms_end, as_of)
                        elif m_i == 2:
                            m_status = "Blocked" if profile == "paused" else "In Progress"
                            m_pct = Decimal("35.00") if profile == "delayed" else Decimal("65.00")
                            m_done = None
                        else:
                            m_status, m_pct, m_done = "Not Started", Decimal("0.00"), None
                        cur.execute(
                            """
                            INSERT INTO project_milestones (
                                proj_id, title, status, weight, planned_start,
                                planned_end, completion_pct, actual_completion_date
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                            """,
                            (pid, m_title, m_status, m_weight, ms_start, ms_end, m_pct, m_done),
                        )
                        counts["milestones"] += 1

                    # Assignments
                    n_assign = rng.randint(5, 8)
                    for eid in rng.sample(active_emp_ids, n_assign):
                        cur.execute(
                            """
                            INSERT INTO project_assignments (proj_id, employee_id, role, allocation_pct)
                            VALUES (%s, %s, %s, %s)
                            """,
                            (pid, eid, rng.choice(["Engineer", "Lead", "Analyst", "QA", "Architect"]), rng.choice([25, 40, 50, 75, 100])),
                        )
                        counts["assignments"] += 1

                    # Risks
                    n_risks = 2 if profile in ("delayed", "over", "paused") else 1
                    for _ in range(n_risks):
                        sev = "Critical" if profile == "paused" else rng.choice(["Low", "Medium", "High"])
                        cur.execute(
                            """
                            INSERT INTO project_risks (
                                proj_id, title, severity, likelihood, status, mitigation, owner_id
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                            """,
                            (pid, rng.choice(RISK_TITLES), sev, rng.choice(["Low", "Medium", "High"]), "Open", "Weekly review and escalation plan", rng.choice(active_emp_ids)),
                        )
                        counts["risks"] += 1

        print("Seeded practice_demo successfully:", counts)
        print("Generated demo user credentials (store securely; not written to git):")
        for uname, role, pw in demo_creds:
            print(f"  {uname} ({role}): {pw}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
