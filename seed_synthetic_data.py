"""Deterministic, idempotent synthetic data seeder for employees and project tables."""
import random
import pandas as pd

from analytics_engine import EMP_COLS, PLACEHOLDER_WORDS, PROJ_COLS, compute_analytics
from database import get_connection

SEED = 42

DEPT_SPECS = [
    ("Engineering", 24, 65000, 125000),
    ("IT", 16, 55000, 95000),
    ("AI/ML", 14, 75000, 135000),
    ("Data Science", 12, 70000, 120000),
    ("Cybersecurity", 10, 60000, 115000),
    ("Product Management", 8, 80000, 130000),
    ("Operations", 8, 45000, 80000),
    ("Finance", 4, 50000, 90000),
    ("Human Resources", 4, 45000, 78000),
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
    "Singh", "chauhan", "Rao", "Bhat", "Bose", "Sen", "Das", "Mukherjee",
    "Banerjee", "Chatterjee", "Pillai", "Subramanian", "Krishnan", "Venkatesh",
    "Tiwari", "Pandey", "Mishra", "Dubey", "Shukla", "Saxena", "Bansal",
    "Goyal", "Jain", "Khanna", "Chopra",
]

PROJECT_NAMES = [
    "Enterprise Resource Planning Platform",
    "Customer Analytics Platform",
    "Fraud Detection System",
    "Cloud Infrastructure Modernization",
    "Internal HR Automation",
    "Cybersecurity Monitoring Platform",
    "Business Intelligence Dashboard",
    "AI-Powered Recommendation Engine",
    "Data Warehouse Modernization",
    "Customer Relationship Management Platform",
    "Zero-Trust Identity Rollout",
    "Automated Payroll Reconciliation",
    "Real-Time Telemetry Pipeline",
    "API Gateway Consolidation",
    "Predictive Churn Modeling",
    "Incident Response Playbook Portal",
    "Vendor Spend Analytics",
    "Self-Service BI Portal",
    "Mobile Workforce Companion",
    "Compliance Audit Tracker",
    "Document Intelligence Extractor",
    "Multi-Region Failover Readiness",
    "Endpoint Detection Upgrade",
    "Partner Onboarding Workflow",
    "Inventory Forecasting Service",
    "Financial Close Automation",
    "Employee Feedback Pulse",
    "Search Relevance Tuning",
    "Data Governance Catalog",
    "Cloud Cost Optimization",
    "Legacy Monolith Strangler",
    "Single Sign-On Migration",
    "Anomaly Alerting Service",
    "Customer Support Triage Bot",
    "Contract Lifecycle Repository",
    "DevSecOps Pipeline Hardening",
    "SLA Monitoring Console",
    "Knowledge Base Semantic Search",
    "Billing Engine Refactor",
    "Disaster Recovery Automation",
    "Access Review Certification",
    "Sales Pipeline Attribution",
    "Feature Flag Control Plane",
    "Log Retention Archiver",
    "Quarterly OKR Tracker",
]


def generate_employees(rng: random.Random) -> list[dict]:
    employees = []
    seen_keys = set()
    deactivated_indices = set(rng.sample(range(100), 12))
    idx = 0

    for dept, count, min_sal, max_sal in DEPT_SPECS:
        for i in range(count):
            while True:
                first = rng.choice(FIRST_NAMES)
                last = rng.choice(LAST_NAMES).capitalize()
                name = f"{first} {last}"
                if dept == "Engineering" and i == 0:
                    salary = 165000  # realistic senior outlier
                else:
                    salary = rng.randrange(min_sal, max_sal + 1, 1000)
                key = (name.lower(), dept.lower(), salary)
                if (
                    key not in seen_keys
                    and first.lower() not in PLACEHOLDER_WORDS
                    and last.lower() not in PLACEHOLDER_WORDS
                ):
                    seen_keys.add(key)
                    break

            employees.append({
                "name": name,
                "department": dept,
                "salary": salary,
                "is_active": idx not in deactivated_indices,
            })
            idx += 1

    return employees


def main():
    rng = random.Random(SEED)
    emp_data = generate_employees(rng)

    # Pre-insert validation
    df = pd.DataFrame(emp_data)
    assert len(df) == 100
    assert df["name"].str.strip().ne("").all()
    assert df["department"].str.strip().ne("").all()
    assert (df["salary"] > 0).all()

    conn = get_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) FROM project WHERE proj_name = %s",
                    (PROJECT_NAMES[0],),
                )
                if cur.fetchone()[0] > 0:
                    print("Synthetic dataset already seeded; skipping insertion.")
                    return

                active_ids = []
                inactive_ids = []
                for emp in emp_data:
                    cur.execute(
                        """
                        INSERT INTO employees (name, department, salary, is_active)
                        VALUES (%s, %s, %s, %s)
                        RETURNING id
                        """,
                        (emp["name"], emp["department"], emp["salary"], emp["is_active"]),
                    )
                    new_id = cur.fetchone()[0]
                    if emp["is_active"]:
                        active_ids.append(new_id)
                    else:
                        inactive_ids.append(new_id)

                # Assign projects:
                # - 3 overloaded active employees (3-4 projects each)
                # - ~25 active employees with 1-2 projects
                # - 5 unassigned open projects
                # - 5 closed projects
                # - 2 open projects on deactivated employees (on hold)
                overloaded_pool = active_ids[:3]
                regular_pool = active_ids[3:28]
                p_idx = 0

                for eid in overloaded_pool:
                    for _ in range(3):
                        cur.execute(
                            "INSERT INTO project (proj_name, emp_id, is_active) VALUES (%s, %s, TRUE)",
                            (PROJECT_NAMES[p_idx], eid),
                        )
                        p_idx += 1

                for eid in regular_pool:
                    if p_idx >= 33:
                        break
                    cur.execute(
                        "INSERT INTO project (proj_name, emp_id, is_active) VALUES (%s, %s, TRUE)",
                        (PROJECT_NAMES[p_idx], eid),
                    )
                    p_idx += 1

                while p_idx < 38:
                    cur.execute(
                        "INSERT INTO project (proj_name, emp_id, is_active) VALUES (%s, NULL, TRUE)",
                        (PROJECT_NAMES[p_idx],),
                    )
                    p_idx += 1

                while p_idx < 43:
                    cur.execute(
                        "INSERT INTO project (proj_name, emp_id, is_active) VALUES (%s, %s, FALSE)",
                        (PROJECT_NAMES[p_idx], rng.choice(active_ids)),
                    )
                    p_idx += 1

                while p_idx < len(PROJECT_NAMES):
                    cur.execute(
                        "INSERT INTO project (proj_name, emp_id, is_active) VALUES (%s, %s, TRUE)",
                        (PROJECT_NAMES[p_idx], rng.choice(inactive_ids)),
                    )
                    p_idx += 1

        print(f"Inserted {len(emp_data)} employees and {len(PROJECT_NAMES)} projects.")
    finally:
        conn.close()

    # Post-insert validation via analytics_engine
    conn = get_connection()
    conn.read_only = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, name, department, salary, is_active FROM employees ORDER BY id")
            emp_rows = cur.fetchall()
            cur.execute("SELECT proj_id, proj_name, emp_id, is_active FROM project ORDER BY proj_id")
            proj_rows = cur.fetchall()
    finally:
        conn.close()

    res = compute_analytics(
        pd.DataFrame(emp_rows, columns=EMP_COLS),
        pd.DataFrame(proj_rows, columns=PROJ_COLS),
        overload_threshold=3,
    )
    print("Post-seed KPIs:", res["kpis"])
    print("Projects by status:", res["projects"]["by_status"])
    print("Overloaded count:", len(res["workload"]["overloaded"]))


if __name__ == "__main__":
    main()
