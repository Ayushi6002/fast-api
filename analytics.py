from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
import numbers
import statistics
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Query

PLACEHOLDER_WORDS = {
    "string", "test", "abc", "xyz", "demo", "sample", "dummy", "asdf"
}

PROJECT_STATUSES = [
    "Active",
    "Not assigned",
    "On hold - needs reassignment",
    "Employee record missing",
    "Closed",
]


def _round_or_none(value: float | None, digits: int = 2) -> float | None:
    if value is None:
        return None
    return round(value, digits)


def _is_valid_salary(salary) -> bool:
    if salary is None or isinstance(salary, bool):
        return False
    if isinstance(salary, (numbers.Real, Decimal)):
        return salary > 0
    return False


def _compute_analytics(
    emp_rows: list[tuple],
    proj_rows: list[tuple],
    overload_threshold: int,
    department_filter: str | None = None,
) -> dict:
    # Normalize department spelling BEFORE validation/dedup, matching the notebook
    dept_spellings: defaultdict[str, Counter[str]] = defaultdict(Counter)
    for _emp_id, _name, department, _salary, _is_active in emp_rows:
        raw_dept = (department or "").strip()
        if raw_dept:
            dept_spellings[raw_dept.lower()][raw_dept] += 1

    canonical_dept: dict[str, str] = {}
    for lower_dept, counts in dept_spellings.items():
        canonical_dept[lower_dept] = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

    company_avg_salary: float | None = None
    if department_filter is not None:
        target_lower = department_filter.strip().lower()
        if target_lower not in canonical_dept:
            raise HTTPException(status_code=404, detail="Department not found")
        # Compute company average from all cleaned active employees before scoping
        all_valid: list[dict] = []
        for emp_id, name, department, salary, is_active in emp_rows:
            rn = (name or "").strip()
            rd = (department or "").strip()
            nd = canonical_dept.get(rd.lower(), rd) if rd else ""
            if rn and nd and rn.lower() not in PLACEHOLDER_WORDS and nd.lower() not in PLACEHOLDER_WORDS and _is_valid_salary(salary):
                all_valid.append({"id": emp_id, "name": rn, "department": nd, "salary": int(salary), "is_active": bool(is_active)})
        all_dedup: defaultdict[tuple[str, str, int], list[dict]] = defaultdict(list)
        for r in all_valid:
            all_dedup[(r["name"].lower(), r["department"].lower(), r["salary"])].append(r)
        all_active_sals = [
            sorted(g, key=lambda x: (not x["is_active"], x["id"]))[0]["salary"]
            for g in all_dedup.values()
        ]
        all_active_sals = [
            sorted(g, key=lambda x: (not x["is_active"], x["id"]))[0]["salary"]
            for g in all_dedup.values()
            if sorted(g, key=lambda x: (not x["is_active"], x["id"]))[0]["is_active"]
        ]
        company_avg_salary = statistics.mean(all_active_sals) if all_active_sals else None
        emp_rows = [
            r for r in emp_rows
            if (r[2] or "").strip().lower() == target_lower
        ]

    records_total = len(emp_rows)
    issue_counts: Counter[str] = Counter()

    all_emp_by_id: dict[int, dict] = {}
    valid_rows: list[dict] = []

    for emp_id, name, department, salary, is_active in emp_rows:
        raw_name = (name or "").strip()
        raw_dept = (department or "").strip()
        norm_dept = canonical_dept.get(raw_dept.lower(), raw_dept) if raw_dept else ""

        all_emp_by_id[emp_id] = {
            "id": emp_id,
            "name": raw_name,
            "department": norm_dept,
            "salary": salary,
            "is_active": bool(is_active),
        }

        row_bad = False
        if not raw_name or not norm_dept:
            issue_counts["Blank name or department"] += 1
            row_bad = True

        if raw_name.lower() in PLACEHOLDER_WORDS or norm_dept.lower() in PLACEHOLDER_WORDS:
            issue_counts["Placeholder text"] += 1
            row_bad = True

        if not _is_valid_salary(salary):
            issue_counts["Invalid or non-positive salary"] += 1
            row_bad = True

        if row_bad:
            continue

        valid_rows.append({
            "id": emp_id,
            "name": raw_name,
            "department": norm_dept,
            "salary": int(salary),
            "is_active": bool(is_active),
        })

    # Deduplicate on (name.lower(), department.lower(), salary), keeping active then lowest id
    dedup_groups: defaultdict[tuple[str, str, int], list[dict]] = defaultdict(list)
    for row in valid_rows:
        key = (row["name"].lower(), row["department"].lower(), row["salary"])
        dedup_groups[key].append(row)

    cleaned_employees: list[dict] = []
    for group in dedup_groups.values():
        group.sort(key=lambda r: (not r["is_active"], r["id"]))
        cleaned_employees.append(group[0])
        if len(group) > 1:
            issue_counts["Duplicate record"] += len(group) - 1

    cleaned_employees.sort(key=lambda r: r["id"])
    records_used = len(cleaned_employees)
    excluded_count = records_total - records_used
    data_quality_score_pct = _round_or_none((records_used / records_total) * 100, 1) if records_total > 0 else None

    active_emps = [e for e in cleaned_employees if e["is_active"]]
    deactivated_emps = [e for e in cleaned_employees if not e["is_active"]]
    active_count = len(active_emps)
    deactivated_count = len(deactivated_emps)
    deactivation_rate_pct = _round_or_none((deactivated_count / records_used) * 100, 1) if records_used > 0 else None

    active_salaries = [e["salary"] for e in active_emps]
    avg_salary_active = _round_or_none(statistics.mean(active_salaries), 2) if active_salaries else None
    median_salary_active = _round_or_none(statistics.median(active_salaries), 2) if active_salaries else None
    total_salary_cost_active = sum(active_salaries) if active_salaries else 0

    # Project classification using ALL employee rows (or department-scoped rows)
    by_status: dict[str, int] = {status: 0 for status in PROJECT_STATUSES}
    needs_attention: list[dict] = []
    open_projects_by_emp: Counter[int] = Counter()

    for proj_id, proj_name, emp_id, is_active in proj_rows:
        if department_filter is not None and emp_id not in all_emp_by_id:
            continue

        if not is_active:
            status = "Closed"
        elif emp_id is None:
            status = "Not assigned"
        elif emp_id not in all_emp_by_id:
            status = "Employee record missing"
        elif not all_emp_by_id[emp_id]["is_active"]:
            status = "On hold - needs reassignment"
        else:
            status = "Active"
            open_projects_by_emp[emp_id] += 1

        by_status[status] += 1
        if status in ("Not assigned", "Employee record missing", "On hold - needs reassignment"):
            needs_attention.append({
                "proj_id": proj_id,
                "proj_name": (proj_name or "").strip(),
                "emp_id": emp_id,
                "assignment_status": status,
            })

    # Utilization & workload on cleaned active employees
    workload_rows = []
    for emp in active_emps:
        cnt = open_projects_by_emp.get(emp["id"], 0)
        workload_rows.append({
            "emp_id": emp["id"],
            "name": emp["name"],
            "department": emp["department"],
            "project_count": cnt,
        })

    bench = [w for w in workload_rows if w["project_count"] == 0]
    overloaded = [w for w in workload_rows if w["project_count"] >= overload_threshold]
    top_workload = sorted(
        [w for w in workload_rows if w["project_count"] > 0],
        key=lambda w: (-w["project_count"], w["emp_id"]),
    )[:10]

    bench_count = len(bench)
    utilized_count = active_count - bench_count
    utilization_pct = _round_or_none((utilized_count / active_count) * 100, 1) if active_count > 0 else None

    # Department breakdown (cleaned active employees)
    dept_groups: defaultdict[str, list[dict]] = defaultdict(list)
    for emp in active_emps:
        dept_groups[emp["department"]].append(emp)

    departments: list[dict] = []
    for dept_name in sorted(dept_groups.keys()):
        emps = dept_groups[dept_name]
        sals = [e["salary"] for e in emps]
        dept_avg = statistics.mean(sals)
        ref_avg = company_avg_salary if department_filter is not None else avg_salary_active
        vs_avg = ((dept_avg - ref_avg) / ref_avg) * 100 if ref_avg else None
        open_projs = sum(open_projects_by_emp.get(e["id"], 0) for e in emps)
        departments.append({
            "department": dept_name,
            "headcount": len(emps),
            "avg_salary": _round_or_none(dept_avg, 2),
            "median_salary": _round_or_none(statistics.median(sals), 2),
            "min_salary": min(sals),
            "max_salary": max(sals),
            "total_salary": sum(sals),
            "vs_company_avg_pct": _round_or_none(vs_avg, 1),
            "open_projects": open_projs,
        })

    # Salary distribution (5 bins)
    bins: list[dict] = []
    if active_salaries:
        min_sal = min(active_salaries)
        max_sal = max(active_salaries)
        if min_sal == max_sal:
            bins.append({"from": min_sal, "to": max_sal, "count": len(active_salaries)})
        else:
            num_bins = 5
            step = (max_sal - min_sal) / num_bins
            for i in range(num_bins):
                low = min_sal + i * step
                high = max_sal if i == num_bins - 1 else min_sal + (i + 1) * step
                if i == num_bins - 1:
                    cnt = sum(1 for s in active_salaries if low <= s <= high)
                else:
                    cnt = sum(1 for s in active_salaries if low <= s < high)
                bins.append({"from": round(low), "to": round(high), "count": cnt})

    # Salary outliers (1.5 * IQR)
    low_limit = None
    high_limit = None
    outlier_rows: list[dict] = []
    if len(active_salaries) >= 4:
        q1, _, q3 = statistics.quantiles(active_salaries, n=4, method="inclusive")
        iqr = q3 - q1
        low_limit = _round_or_none(q1 - 1.5 * iqr, 2)
        high_limit = _round_or_none(q3 + 1.5 * iqr, 2)
        for emp in active_emps:
            if emp["salary"] < low_limit or emp["salary"] > high_limit:
                outlier_rows.append({
                    "id": emp["id"],
                    "name": emp["name"],
                    "department": emp["department"],
                    "salary": emp["salary"],
                })

    # Plain-English insights
    insights: list[str] = []
    if active_count == 0:
        insights.append("No active employees found after data cleaning.")
    else:
        insights.append(
            f"{active_count} active employees across {len(departments)} department(s); "
            f"utilization is {utilization_pct}% ({bench_count} on bench)."
        )
        if departments:
            top_dept = max(departments, key=lambda d: (d["headcount"], d["department"]))
            insights.append(
                f"Largest department is {top_dept['department']} with {top_dept['headcount']} active employee(s)."
            )
        if needs_attention:
            insights.append(
                f"{len(needs_attention)} open project(s) need attention (unassigned or linked to inactive/missing employees)."
            )
        if overloaded:
            insights.append(
                f"{len(overloaded)} employee(s) have {overload_threshold}+ open projects."
            )
        if excluded_count > 0:
            insights.append(
                f"Data quality score is {data_quality_score_pct}% ({excluded_count} record(s) excluded during cleaning)."
            )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "kpis": {
            "records_total": records_total,
            "records_used": records_used,
            "active": active_count,
            "deactivated": deactivated_count,
            "deactivation_rate_pct": deactivation_rate_pct,
            "avg_salary_active": avg_salary_active,
            "median_salary_active": median_salary_active,
            "total_salary_cost_active": total_salary_cost_active,
            "data_quality_score_pct": data_quality_score_pct,
            "utilization_pct": utilization_pct,
            "bench_count": bench_count,
        },
        "departments": departments,
        "salary_distribution": {
            "bins": bins,
            "mean": avg_salary_active,
            "median": median_salary_active,
        },
        "salary_outliers": {
            "low_limit": low_limit,
            "high_limit": high_limit,
            "rows": outlier_rows,
        },
        "projects": {
            "by_status": by_status,
            "needs_attention": needs_attention,
        },
        "workload": {
            "top": top_workload,
            "bench": bench,
            "overloaded": overloaded,
            "overload_threshold": overload_threshold,
        },
        "data_quality": {
            "score_pct": data_quality_score_pct,
            "issues": [{"rule": rule, "count": count} for rule, count in sorted(issue_counts.items())],
            "excluded_count": excluded_count,
        },
        "insights": insights,
    }


def _fetch_rows(get_connection: Callable) -> tuple[list[tuple], list[tuple]]:
    conn = get_connection()
    try:
        conn.read_only = True
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT id, name, department, salary, is_active FROM employees ORDER BY id"
            )
            emp_rows = cursor.fetchall()

            cursor.execute(
                "SELECT proj_id, proj_name, emp_id, is_active FROM project ORDER BY proj_id"
            )
            proj_rows = cursor.fetchall()
        return emp_rows, proj_rows
    finally:
        conn.close()


def build_router(get_current_user: Callable, get_connection: Callable) -> APIRouter:
    router = APIRouter(prefix="/analytics", tags=["analytics"])

    @router.get("/summary")
    def analytics_summary(
        overload_threshold: int = Query(3, ge=2, le=20),
        _current_user: dict = Depends(get_current_user),
    ):
        emp_rows, proj_rows = _fetch_rows(get_connection)
        return _compute_analytics(emp_rows, proj_rows, overload_threshold)

    @router.get("/department/{name:path}")
    def analytics_department(
        name: str,
        overload_threshold: int = Query(3, ge=2, le=20),
        _current_user: dict = Depends(get_current_user),
    ):
        emp_rows, proj_rows = _fetch_rows(get_connection)
        return _compute_analytics(emp_rows, proj_rows, overload_threshold, department_filter=name)

    return router
