from collections import Counter
from datetime import datetime, timezone
import numpy as np
import pandas as pd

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

EMP_COLS = ["id", "name", "department", "salary", "is_active"]
PROJ_COLS = ["proj_id", "proj_name", "emp_id", "is_active"]


def _round_or_none(value, digits: int = 2) -> float | None:
    if value is None or pd.isna(value):
        return None
    return round(float(value), digits)


def compute_analytics(
    emp_df: pd.DataFrame,
    proj_df: pd.DataFrame,
    overload_threshold: int = 3,
    department_filter: str | None = None,
) -> dict:
    emp = emp_df.copy() if emp_df is not None and not emp_df.empty else pd.DataFrame(columns=EMP_COLS)
    proj = proj_df.copy() if proj_df is not None and not proj_df.empty else pd.DataFrame(columns=PROJ_COLS)

    for col in EMP_COLS:
        if col not in emp.columns:
            emp[col] = None
    for col in PROJ_COLS:
        if col not in proj.columns:
            proj[col] = None

    # Normalize department spelling BEFORE validation/dedup, matching the notebook
    emp["_raw_name"] = emp["name"].fillna("").astype(str).str.strip()
    emp["_raw_dept"] = emp["department"].fillna("").astype(str).str.strip()
    emp["_dept_lower"] = emp["_raw_dept"].str.lower()

    dept_spellings: dict[str, Counter[str]] = {}
    for d_low, d_raw in zip(emp["_dept_lower"], emp["_raw_dept"]):
        if d_raw:
            dept_spellings.setdefault(d_low, Counter())[d_raw] += 1

    canonical_dept = {
        d_low: sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        for d_low, counts in dept_spellings.items()
    }

    emp["_norm_dept"] = emp["_dept_lower"].map(lambda d: canonical_dept.get(d, ""))
    emp["_is_active_bool"] = emp["is_active"].fillna(False).astype(bool)

    # Salary validation (reject bools, NaN, non-numeric, <= 0)
    def _parse_salary(val):
        if val is None or isinstance(val, bool):
            return np.nan
        try:
            num = float(val)
            return num if np.isfinite(num) and num > 0 else np.nan
        except (TypeError, ValueError):
            return np.nan

    emp["_salary_num"] = emp["salary"].map(_parse_salary)

    def _clean_valid_subset(df: pd.DataFrame) -> tuple[pd.DataFrame, Counter[str]]:
        issues: Counter[str] = Counter()
        blank_mask = (df["_raw_name"] == "") | (df["_norm_dept"] == "")
        placeholder_mask = (
            df["_raw_name"].str.lower().isin(PLACEHOLDER_WORDS)
            | df["_norm_dept"].str.lower().isin(PLACEHOLDER_WORDS)
        )
        bad_sal_mask = df["_salary_num"].isna()

        if int(blank_mask.sum()) > 0:
            issues["Blank name or department"] = int(blank_mask.sum())
        if int(placeholder_mask.sum()) > 0:
            issues["Placeholder text"] = int(placeholder_mask.sum())
        if int(bad_sal_mask.sum()) > 0:
            issues["Invalid or non-positive salary"] = int(bad_sal_mask.sum())

        valid = df[~(blank_mask | placeholder_mask | bad_sal_mask)].copy()
        if valid.empty:
            return valid, issues

        valid["_salary_int"] = valid["_salary_num"].astype(int)
        valid["_name_lower"] = valid["_raw_name"].str.lower()
        valid["_norm_dept_lower"] = valid["_norm_dept"].str.lower()
        valid = valid.sort_values(by=["_is_active_bool", "id"], ascending=[False, True])
        dup_mask = valid.duplicated(subset=["_name_lower", "_norm_dept_lower", "_salary_int"], keep="first")
        if int(dup_mask.sum()) > 0:
            issues["Duplicate record"] = int(dup_mask.sum())
        cleaned = valid[~dup_mask].sort_values(by="id").copy()
        return cleaned, issues

    company_avg_salary: float | None = None
    if department_filter is not None:
        target_lower = department_filter.strip().lower()
        if target_lower not in canonical_dept:
            raise ValueError("Department not found")
        all_cleaned, _ = _clean_valid_subset(emp)
        all_active = all_cleaned[all_cleaned["_is_active_bool"]]
        if not all_active.empty:
            company_avg_salary = float(all_active["_salary_int"].mean())
        emp = emp[emp["_dept_lower"] == target_lower].copy()

    records_total = int(len(emp))
    all_emp_by_id = {
        int(row["id"]): {"is_active": bool(row["_is_active_bool"])}
        for _, row in emp.iterrows()
        if pd.notna(row["id"])
    }

    cleaned, issue_counts = _clean_valid_subset(emp)
    records_used = int(len(cleaned))
    excluded_count = records_total - records_used
    data_quality_score_pct = _round_or_none((records_used / records_total) * 100, 1) if records_total > 0 else None

    active_emps = cleaned[cleaned["_is_active_bool"]].copy()
    deactivated_count = int((~cleaned["_is_active_bool"]).sum()) if records_used > 0 else 0
    active_count = int(len(active_emps))
    deactivation_rate_pct = _round_or_none((deactivated_count / records_used) * 100, 1) if records_used > 0 else None

    active_salaries = active_emps["_salary_int"].to_numpy(dtype=float) if active_count > 0 else np.array([], dtype=float)
    avg_salary_active = _round_or_none(np.mean(active_salaries), 2) if active_count > 0 else None
    median_salary_active = _round_or_none(np.median(active_salaries), 2) if active_count > 0 else None
    total_salary_cost_active = int(np.sum(active_salaries)) if active_count > 0 else 0

    # Project classification using ALL employee rows (or department-scoped rows)
    by_status: dict[str, int] = {status: 0 for status in PROJECT_STATUSES}
    needs_attention: list[dict] = []
    open_projects_by_emp: Counter[int] = Counter()

    for _, prow in proj.iterrows():
        raw_eid = prow["emp_id"]
        eid = int(raw_eid) if pd.notna(raw_eid) else None
        if department_filter is not None and eid not in all_emp_by_id:
            continue

        is_proj_active = bool(prow["is_active"]) if pd.notna(prow["is_active"]) else False
        if not is_proj_active:
            status = "Closed"
        elif eid is None:
            status = "Not assigned"
        elif eid not in all_emp_by_id:
            status = "Employee record missing"
        elif not all_emp_by_id[eid]["is_active"]:
            status = "On hold - needs reassignment"
        else:
            status = "Active"
            open_projects_by_emp[eid] += 1

        by_status[status] += 1
        if status in ("Not assigned", "Employee record missing", "On hold - needs reassignment"):
            needs_attention.append({
                "proj_id": int(prow["proj_id"]),
                "proj_name": str(prow["proj_name"] or "").strip(),
                "emp_id": eid,
                "assignment_status": status,
            })

    # Utilization & workload
    workload_rows = [
        {
            "emp_id": int(r["id"]),
            "name": str(r["_raw_name"]),
            "department": str(r["_norm_dept"]),
            "project_count": int(open_projects_by_emp.get(int(r["id"]), 0)),
        }
        for _, r in active_emps.iterrows()
    ]
    bench = [w for w in workload_rows if w["project_count"] == 0]
    overloaded = [w for w in workload_rows if w["project_count"] >= overload_threshold]
    top_workload = sorted(
        [w for w in workload_rows if w["project_count"] > 0],
        key=lambda w: (-w["project_count"], w["emp_id"]),
    )[:10]

    bench_count = len(bench)
    utilization_pct = _round_or_none(((active_count - bench_count) / active_count) * 100, 1) if active_count > 0 else None

    # Department breakdown
    departments: list[dict] = []
    if active_count > 0:
        ref_avg = company_avg_salary if department_filter is not None else avg_salary_active
        for dept_name in sorted(active_emps["_norm_dept"].unique()):
            grp = active_emps[active_emps["_norm_dept"] == dept_name]
            sals = grp["_salary_int"].to_numpy(dtype=float)
            dept_avg = float(np.mean(sals))
            vs_avg = ((dept_avg - ref_avg) / ref_avg) * 100 if ref_avg else None
            open_projs = sum(open_projects_by_emp.get(int(eid), 0) for eid in grp["id"])
            departments.append({
                "department": str(dept_name),
                "headcount": int(len(grp)),
                "avg_salary": _round_or_none(dept_avg, 2),
                "median_salary": _round_or_none(np.median(sals), 2),
                "min_salary": int(np.min(sals)),
                "max_salary": int(np.max(sals)),
                "total_salary": int(np.sum(sals)),
                "vs_company_avg_pct": _round_or_none(vs_avg, 1),
                "open_projects": int(open_projs),
            })

    # Salary distribution (5 bins)
    bins: list[dict] = []
    if active_count > 0:
        min_sal = int(np.min(active_salaries))
        max_sal = int(np.max(active_salaries))
        if min_sal == max_sal:
            bins.append({"from": min_sal, "to": max_sal, "count": active_count})
        else:
            counts, edges = np.histogram(active_salaries, bins=5)
            for i in range(5):
                bins.append({
                    "from": int(round(float(edges[i]))),
                    "to": int(round(float(edges[i + 1]))),
                    "count": int(counts[i]),
                })

    # Salary outliers (1.5 * IQR)
    low_limit = None
    high_limit = None
    outlier_rows: list[dict] = []
    if active_count >= 4:
        q1, q3 = np.quantile(active_salaries, [0.25, 0.75])
        iqr = float(q3 - q1)
        low_limit = _round_or_none(float(q1) - 1.5 * iqr, 2)
        high_limit = _round_or_none(float(q3) + 1.5 * iqr, 2)
        for _, r in active_emps.iterrows():
            sal = int(r["_salary_int"])
            if sal < low_limit or sal > high_limit:
                outlier_rows.append({
                    "id": int(r["id"]),
                    "name": str(r["_raw_name"]),
                    "department": str(r["_norm_dept"]),
                    "salary": sal,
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
