"""Executive Command Center service and API router (read-only, single source of truth)."""
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Query

import portfolio_config
from project_metrics import (
    calculate_budget_metrics,
    calculate_evm,
    calculate_milestone_progress,
    calculate_utilization,
    classify_budget_state,
    classify_project_health,
    classify_spend_state,
)

ZERO = Decimal("0.00")

HEALTH_BUCKETS = (
    "On Track",
    "At Risk",
    "Delayed",
    "Not enough data",
    "On Hold",
    "Completed",
    "Cancelled",
    "Not planned",
)

SEVERITY_ORDER = {
    "Critical": 0,
    "High": 1,
    "Medium": 2,
    "Low": 3,
    "Info": 4,
}


def _fmt_dec(val: Decimal | int | None) -> str | None:
    if val is None:
        return None
    return str(Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _fmt_ratio(val: Decimal | None) -> str | None:
    if val is None:
        return None
    return str(Decimal(str(val)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def _money_str(val: Decimal | int) -> str:
    return str(Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _plural_is(count: int) -> str:
    return "is" if count == 1 else "are"


def _plural_word(count: int, singular: str, plural: str | None = None) -> str:
    return singular if count == 1 else (plural or singular + "s")


def _build_alerts(
    projects: list[dict],
    as_of: date,
) -> list[dict]:
    """Build deterministic, plain-English management alerts ordered by severity then impact."""
    raw_alerts: list[tuple[int, Decimal, int, str, dict]] = []

    def add_alert(
        severity: str,
        impact: Decimal,
        proj_id: int,
        proj_name: str,
        code: str,
        reason: str,
        metric: str,
        recommended_action: str,
        link_type: str = "project",
    ) -> None:
        raw_alerts.append(
            (
                SEVERITY_ORDER[severity],
                -impact,
                proj_id,
                code,
                {
                    "severity": severity,
                    "code": code,
                    "proj_id": proj_id,
                    "proj_name": proj_name,
                    "reason": reason,
                    "metric": metric,
                    "recommended_action": recommended_action,
                    "link_type": link_type,
                },
            )
        )

    for p in projects:
        pid = p["proj_id"]
        pname = p["proj_name"]
        status = p["plan_status"]
        active_delivery = status in ("Active", "Not Started")

        if p["is_over_budget"]:
            over_amt = Decimal(p["over_budget_amount"]) if p["over_budget_amount"] is not None else ZERO
            add_alert(
                "Critical",
                over_amt,
                pid,
                pname,
                "over_budget",
                f"{pname} has spent more than its approved budget by {portfolio_config.format_inr(p['over_budget_amount'])}.",
                f"Over by {portfolio_config.format_inr(p['over_budget_amount'])}",
                "Review recent expenses and either pause discretionary spend or approve a budget revision.",
            )
        elif (
            active_delivery
            and p["budget_utilization_pct"] is not None
            and Decimal(p["budget_utilization_pct"]) >= portfolio_config.BUDGET_APPROACHING_THRESHOLD
        ):
            util = Decimal(p["budget_utilization_pct"])
            add_alert(
                "High",
                util,
                pid,
                pname,
                "approaching_budget",
                f"{pname} has used {p['budget_utilization_pct']}% of its approved budget.",
                f"{p['budget_utilization_pct']}% used",
                "Monitor remaining spend closely and verify upcoming milestone costs.",
            )

        if active_delivery and p["current_end_date"] is not None:
            end_d = date.fromisoformat(p["current_end_date"])
            if end_d < as_of:
                days_late = (as_of - end_d).days
                add_alert(
                    "Critical",
                    Decimal(days_late),
                    pid,
                    pname,
                    "deadline_passed",
                    f"{pname} missed its target deadline of {p['current_end_date']} by {days_late} day(s).",
                    f"{days_late} day(s) overdue",
                    "Confirm a recovery plan or formally revise the target deadline.",
                )

        if active_delivery and p["overdue_milestone_count"] > 0:
            cnt = p["overdue_milestone_count"]
            add_alert(
                "High",
                Decimal(cnt),
                pid,
                pname,
                "overdue_milestones",
                f"{pname} has {cnt} overdue milestone(s) as of {as_of.isoformat()}.",
                f"{cnt} overdue",
                "Unblock pending deliverables with the project manager and update completion dates.",
            )

        if active_delivery and p["unresolved_high_risk_count"] > 0:
            rcnt = p["unresolved_high_risk_count"]
            add_alert(
                "High",
                Decimal(rcnt),
                pid,
                pname,
                "high_exposure_risk",
                f"{pname} has {rcnt} unresolved High or Critical risk(s).",
                f"{rcnt} open high risk(s)",
                "Assign owners and mitigation steps for open high-exposure risks.",
            )

        if active_delivery and p["staffing_gap"] is not None and p["staffing_gap"] > 0:
            gap = p["staffing_gap"]
            add_alert(
                "Medium",
                Decimal(gap),
                pid,
                pname,
                "staffing_gap",
                f"{pname} needs {p['required_headcount']} staff member(s) but has {p['assigned_employee_count']} assigned.",
                f"Short by {gap}",
                "Assign available team members to close the staffing gap.",
            )

        if active_delivery and p["health"] == "Not enough data":
            add_alert(
                "Info",
                ZERO,
                pid,
                pname,
                "not_configured_data",
                f"{pname} does not have enough data to confirm it is on track ({'; '.join(p['health_reasons'])}).",
                "Not configured",
                "Configure an approved budget and milestones to enable full health tracking.",
            )
        elif status is None:
            add_alert(
                "Info",
                ZERO,
                pid,
                pname,
                "not_planned",
                f"{pname} has no project plan yet.",
                "Not planned",
                "Create a project plan with status, budget, and timeline dates.",
                link_type="no_plan",
            )
        elif active_delivery and not p["cost_tracking_started"]:
            add_alert(
                "Info",
                ZERO,
                pid,
                pname,
                "cost_tracking_not_started",
                f"{pname} has not started cost tracking yet (spend is Not reported, not zero).",
                "Not reported",
                "Record expenses or confirm no spend to distinguish zero spend from unreported spend.",
            )

    raw_alerts.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return [item[4] for item in raw_alerts]


def _build_insights(
    company_overview: dict,
    project_health: dict,
    financial_overview: dict,
    delivery_overview: dict,
    workforce_overview: dict,
    as_of: date,
) -> list[dict]:
    """Generate template insights backed strictly by computed figures."""
    insights: list[dict] = []
    total = company_overview["total_projects"]

    if total == 0:
        return [
            {
                "category": "overview",
                "statement": f"No projects are recorded as of {as_of.isoformat()}; portfolio metrics are unavailable.",
            }
        ]

    counts = project_health["counts"]
    on_track = counts["On Track"]
    at_risk = counts["At Risk"]
    delayed = counts["Delayed"]
    insufficient = counts["Not enough data"]
    insights.append(
        {
            "category": "health",
            "statement": (
                f"Of {total} {_plural_word(total, 'project')}, "
                f"{on_track} {_plural_is(on_track)} On Track, "
                f"{at_risk} {_plural_is(at_risk)} At Risk, "
                f"{delayed} {_plural_is(delayed)} Delayed, "
                f"and {insufficient} {_plural_word(insufficient, 'does', 'do')} not have enough data yet."
            ),
        }
    )

    if financial_overview["configured_budget_project_count"] == 0:
        insights.append(
            {
                "category": "finance",
                "statement": "Approved budget is not configured for any project; budget utilization cannot be calculated.",
            }
        )
    else:
        over_cnt = financial_overview["over_budget_count"]
        rec_cnt = financial_overview["recorded_spend_count"]
        unrep_cnt = financial_overview["cost_tracking_not_started_count"]
        insights.append(
            {
                "category": "finance",
                "statement": (
                    f"Total approved budget is {portfolio_config.format_inr(financial_overview['total_approved_budget'])} "
                    f"with {portfolio_config.format_inr(financial_overview['total_actual_expenditure'])} recorded spend "
                    f"across {rec_cnt} {_plural_word(rec_cnt, 'project')}; "
                    f"{over_cnt} {_plural_word(over_cnt, 'project')} {_plural_is(over_cnt)} over budget and "
                    f"{unrep_cnt} {_plural_word(unrep_cnt, 'has', 'have')} not started cost tracking."
                ),
            }
        )

    overdue_ms = delivery_overview["overdue_milestones_total"]
    due_7 = delivery_overview["deadlines_due"]["next_7_days"]
    due_30 = delivery_overview["deadlines_due"]["next_30_days"]
    insights.append(
        {
            "category": "delivery",
            "statement": (
                f"{overdue_ms} {_plural_word(overdue_ms, 'milestone')} {_plural_is(overdue_ms)} overdue as of {as_of.isoformat()}, "
                f"and {due_7} project {_plural_word(due_7, 'deadline')} {_plural_word(due_7, 'falls', 'fall')} due in the next 7 days "
                f"({due_30} in 30 days)."
            ),
        }
    )

    if workforce_overview["active_employee_count"] == 0:
        insights.append(
            {
                "category": "workforce",
                "statement": "There are 0 active employees; workforce utilization cannot be calculated.",
            }
        )
    else:
        assigned_cnt = workforce_overview["assigned_employee_count"]
        active_cnt = workforce_overview["active_employee_count"]
        asg_cnt = workforce_overview["assignment_count"]
        insights.append(
            {
                "category": "workforce",
                "statement": (
                    f"{assigned_cnt} of {active_cnt} active {_plural_word(active_cnt, 'employee')} "
                    f"{_plural_word(assigned_cnt, 'holds', 'hold')} project assignments "
                    f"({asg_cnt} {_plural_word(asg_cnt, 'assignment')}, "
                    f"{workforce_overview['total_fte']} FTE, {workforce_overview['utilization_pct']}% utilization)."
                ),
            }
        )

    return insights


def compute_executive_summary(conn, as_of: date) -> dict:
    """Compute the full executive command center summary in a constant number of SQL queries."""
    conn.read_only = True
    unresolved_statuses = tuple(sorted(portfolio_config.UNRESOLVED_RISK_STATUSES))
    crit_sev = portfolio_config.CRITICAL_RISK_SEVERITY
    high_sev = portfolio_config.HIGH_RISK_SEVERITY
    high_lik = portfolio_config.HIGH_RISK_LIKELIHOOD

    with conn.cursor() as cur:
        # Query 1: Projects + plans + separate per-table subqueries (zero join fan-out)
        cur.execute(
            """
            SELECT
                p.proj_id,
                p.proj_name,
                p.is_active AS legacy_is_active,
                pl.plan_id,
                pl.status,
                pl.priority,
                pl.bac,
                pl.cost_tracking_started,
                pl.planned_start_date,
                pl.original_end_date,
                pl.current_end_date,
                pl.required_headcount,
                m.name AS manager_name,
                COALESCE(exp.total_amount, 0) AS expense_sum,
                COALESCE(exp.expense_count, 0) AS expense_count,
                COALESCE(asg.assigned_employee_count, 0) AS assigned_employee_count,
                COALESCE(asg.assignment_count, 0) AS assignment_count,
                COALESCE(asg.total_allocation_pct, 0) AS total_allocation_pct,
                COALESCE(rsk.unresolved_high_risk_count, 0) AS unresolved_high_risk_count,
                COALESCE(rsk.open_risk_count, 0) AS open_risk_count,
                COALESCE(dch.deadline_change_count, 0) AS deadline_change_count
            FROM project p
            LEFT JOIN project_plans pl ON pl.proj_id = p.proj_id
            LEFT JOIN employees m ON m.id = pl.manager_id
            LEFT JOIN (
                SELECT proj_id, SUM(amount) AS total_amount, COUNT(*) AS expense_count
                FROM project_expenses
                WHERE deleted_at IS NULL AND expense_date <= %s
                GROUP BY proj_id
            ) exp ON exp.proj_id = p.proj_id
            LEFT JOIN (
                SELECT
                    proj_id,
                    COUNT(DISTINCT employee_id) AS assigned_employee_count,
                    COUNT(*) AS assignment_count,
                    SUM(allocation_pct) AS total_allocation_pct
                FROM project_assignments
                GROUP BY proj_id
            ) asg ON asg.proj_id = p.proj_id
            LEFT JOIN (
                SELECT
                    proj_id,
                    COUNT(*) FILTER (
                        WHERE status = ANY(%s)
                          AND (severity = %s OR (severity = %s AND likelihood = %s))
                    ) AS unresolved_high_risk_count,
                    COUNT(*) FILTER (WHERE status = ANY(%s)) AS open_risk_count
                FROM project_risks
                GROUP BY proj_id
            ) rsk ON rsk.proj_id = p.proj_id
            LEFT JOIN (
                SELECT proj_id, COUNT(*) AS deadline_change_count
                FROM project_deadline_changes
                GROUP BY proj_id
            ) dch ON dch.proj_id = p.proj_id
            ORDER BY p.proj_id
            """,
            (as_of, list(unresolved_statuses), crit_sev, high_sev, high_lik, list(unresolved_statuses)),
        )
        project_rows = cur.fetchall()

        # Query 2: All milestones fetched once and grouped in memory (no N+1)
        cur.execute(
            """
            SELECT milestone_id, proj_id, title, status, weight,
                   planned_start, planned_end, completion_pct, actual_completion_date
            FROM project_milestones
            ORDER BY proj_id, planned_start, planned_end, milestone_id
            """
        )
        ms_by_proj: dict[int, list[dict]] = defaultdict(list)
        for mr in cur.fetchall():
            ms_by_proj[mr[1]].append(
                {
                    "milestone_id": mr[0],
                    "proj_id": mr[1],
                    "title": mr[2],
                    "status": mr[3],
                    "weight": mr[4],
                    "planned_start": mr[5],
                    "planned_end": mr[6],
                    "completion_pct": mr[7],
                    "actual_completion_date": mr[8],
                }
            )

        # Query 3: Workforce aggregates (distinct headcount, assigned, assignments, allocation_pct)
        cur.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM employees) AS total_employee_count,
                (SELECT COUNT(*) FROM employees WHERE is_active = TRUE) AS active_employee_count,
                (SELECT COUNT(DISTINCT employee_id) FROM project_assignments) AS assigned_employee_count,
                (SELECT COUNT(*) FROM project_assignments) AS assignment_count,
                (SELECT COALESCE(SUM(allocation_pct), 0) FROM project_assignments) AS total_allocation_pct
            """
        )
        wf_row = cur.fetchone()

    health_counts = {bucket: 0 for bucket in HEALTH_BUCKETS}
    total_bac = ZERO
    total_actual = ZERO
    configured_budget_count = 0
    not_configured_budget_count = 0
    not_started_tracking_count = 0
    confirmed_zero_count = 0
    recorded_spend_count = 0
    over_budget_count = 0
    approaching_budget_count = 0
    planned_count = 0
    not_planned_count = 0

    total_milestones = 0
    completed_milestones = 0
    overdue_milestones_total = 0
    blocked_milestones_total = 0
    due_overdue_projects = 0
    due_7 = 0
    due_15 = 0
    due_30 = 0
    delayed_deadline_only = 0
    delayed_milestone_only = 0
    delayed_both = 0
    total_required_headcount = 0
    total_deadline_changes = 0
    total_open_risks = 0
    total_unresolved_high_risks = 0

    projects_out: list[dict] = []

    for row in project_rows:
        (
            pid,
            pname,
            legacy_active,
            plan_id,
            plan_status,
            priority,
            bac,
            tracking_raw,
            planned_start_date,
            original_end_date,
            current_end_date,
            required_headcount,
            manager_name,
            expense_sum,
            expense_count,
            proj_assigned_emps,
            proj_assignment_cnt,
            proj_alloc_sum,
            proj_high_risks,
            proj_open_risks,
            proj_deadline_changes,
        ) = row

        has_plan = plan_id is not None
        tracking = bool(tracking_raw) if has_plan else False

        if has_plan:
            planned_count += 1
        else:
            not_planned_count += 1

        exp_sum_dec = Decimal(str(expense_sum))
        actual_cost = exp_sum_dec if tracking else None
        spend_state = classify_spend_state(has_plan, tracking, actual_cost)

        if has_plan:
            if not tracking:
                not_started_tracking_count += 1
            elif exp_sum_dec == ZERO:
                confirmed_zero_count += 1
            else:
                recorded_spend_count += 1

        if bac is not None:
            configured_budget_count += 1
            total_bac += bac
        else:
            not_configured_budget_count += 1

        if actual_cost is not None:
            total_actual += actual_cost

        bm = calculate_budget_metrics(bac, actual_cost)
        budget_state = classify_budget_state(
            bm["bac"],
            bm["actual_cost"],
            bm["budget_utilization_pct"],
            portfolio_config.BUDGET_APPROACHING_THRESHOLD,
        )
        if bm["is_over_budget"]:
            over_budget_count += 1
        elif budget_state == "Approaching budget":
            approaching_budget_count += 1

        ms_items = ms_by_proj.get(pid, [])
        ms_count = len(ms_items)
        ms_completed = sum(1 for m in ms_items if m["status"] == "Completed")
        ms_overdue = sum(1 for m in ms_items if m["planned_end"] < as_of and m["status"] != "Completed")
        ms_blocked = sum(1 for m in ms_items if m["status"] == "Blocked")

        total_milestones += ms_count
        completed_milestones += ms_completed
        overdue_milestones_total += ms_overdue
        blocked_milestones_total += ms_blocked
        total_deadline_changes += proj_deadline_changes
        total_open_risks += proj_open_risks
        total_unresolved_high_risks += proj_high_risks

        raw_prog = calculate_milestone_progress(ms_items, as_of)
        pp = raw_prog["planned_progress"]
        ap = raw_prog["actual_progress"]
        start_d = planned_start_date or (min(m["planned_start"] for m in ms_items) if ms_items else None)
        end_d = current_end_date or (max(m["planned_end"] for m in ms_items) if ms_items else None)
        planned_duration_days = (end_d - start_d).days if (start_d and end_d and end_d >= start_d) else None
        elapsed_days = (as_of - start_d).days if start_d else None

        evm_raw = calculate_evm(
            bac=bac,
            planned_progress=pp,
            actual_progress=ap,
            actual_cost=actual_cost,
            planned_duration_days=planned_duration_days,
            elapsed_days=elapsed_days,
        )

        if plan_status in ("Active", "Not Started") and planned_start_date is not None and planned_start_date > as_of:
            health_info = {
                "health": "Not enough data",
                "reasons": [f"Project has not started yet (planned start {planned_start_date.isoformat()})."],
            }
        else:
            health_info = classify_project_health(
                plan_status=plan_status,
                current_end_date=current_end_date,
                as_of=as_of,
                milestone_count=ms_count,
                overdue_milestone_count=ms_overdue,
                bac=bac,
                budget_utilization_pct=bm["budget_utilization_pct"],
                cpi=evm_raw["cpi"],
                spi=evm_raw["spi"],
                eac=evm_raw["eac"],
                unresolved_high_risk_count=proj_high_risks,
                cpi_warn_threshold=portfolio_config.CPI_WARN_THRESHOLD,
                spi_warn_threshold=portfolio_config.SPI_WARN_THRESHOLD,
                budget_approaching_threshold=portfolio_config.BUDGET_APPROACHING_THRESHOLD,
            )
        health_counts[health_info["health"]] += 1

        if health_info["health"] == "Delayed":
            dl_passed = current_end_date is not None and current_end_date < as_of
            ms_over = ms_overdue > 0
            if dl_passed and ms_over:
                delayed_both += 1
            elif dl_passed:
                delayed_deadline_only += 1
            elif ms_over:
                delayed_milestone_only += 1

        if plan_status in ("Active", "Not Started") and current_end_date is not None:
            days_until = (current_end_date - as_of).days
            if days_until < 0:
                due_overdue_projects += 1
            elif days_until <= 7:
                due_7 += 1
                due_15 += 1
                due_30 += 1
            elif days_until <= 15:
                due_15 += 1
                due_30 += 1
            elif days_until <= 30:
                due_30 += 1

        staffing_gap = None
        if required_headcount is not None:
            total_required_headcount += required_headcount
            staffing_gap = max(0, required_headcount - proj_assigned_emps)

        proj_fte = calculate_utilization(proj_alloc_sum, 0)["fte"]
        pp_pct = (pp * Decimal("100")) if pp is not None else None
        ap_pct = (ap * Decimal("100")) if ap is not None else None

        projects_out.append(
            {
                "proj_id": pid,
                "proj_name": pname,
                "legacy_is_active": bool(legacy_active),
                "plan_status": plan_status,
                "status": plan_status if plan_status is not None else "Not planned",
                "priority": priority,
                "manager_name": manager_name,
                "health": health_info["health"],
                "health_reasons": health_info["reasons"],
                "spend_state": spend_state,
                "budget_state": budget_state,
                "bac": _fmt_dec(bm["bac"]),
                "cost_tracking_started": tracking,
                "actual_cost": _fmt_dec(bm["actual_cost"]),
                "remaining_budget": _fmt_dec(bm["remaining_budget"]),
                "budget_utilization_pct": _fmt_dec(bm["budget_utilization_pct"]),
                "is_over_budget": bm["is_over_budget"],
                "over_budget_amount": _fmt_dec(bm["over_budget_amount"]),
                "expense_count": expense_count,
                "planned_progress_pct": _fmt_dec(pp_pct),
                "actual_progress_pct": _fmt_dec(ap_pct),
                "milestone_count": ms_count,
                "completed_milestone_count": ms_completed,
                "overdue_milestone_count": ms_overdue,
                "blocked_milestone_count": ms_blocked,
                "current_end_date": current_end_date.isoformat() if current_end_date else None,
                "original_end_date": original_end_date.isoformat() if original_end_date else None,
                "deadline_change_count": proj_deadline_changes,
                "required_headcount": required_headcount,
                "assigned_employee_count": proj_assigned_emps,
                "assignment_count": proj_assignment_cnt,
                "fte": _fmt_dec(proj_fte),
                "staffing_gap": staffing_gap,
                "open_risk_count": proj_open_risks,
                "unresolved_high_risk_count": proj_high_risks,
                "advanced_analytics": {
                    "pv": _fmt_dec(evm_raw["pv"]),
                    "ev": _fmt_dec(evm_raw["ev"]),
                    "ac": _fmt_dec(evm_raw["ac"]),
                    "cv": _fmt_dec(evm_raw["cv"]),
                    "sv": _fmt_dec(evm_raw["sv"]),
                    "cpi": _fmt_ratio(evm_raw["cpi"]),
                    "spi": _fmt_ratio(evm_raw["spi"]),
                    "eac": _fmt_dec(evm_raw["eac"]),
                    "vac": _fmt_dec(evm_raw["vac"]),
                    "forecast_status": evm_raw["forecast_status"],
                },
            }
        )

    total_projects = len(project_rows)
    total_emp_count, active_emp_count, assigned_emp_count, assignment_count, total_alloc_pct = wf_row
    wf_util = calculate_utilization(total_alloc_pct, active_emp_count)

    portfolio_util_pct = (
        _fmt_dec((total_actual / total_bac) * Decimal("100"))
        if total_bac > ZERO and (recorded_spend_count > 0 or confirmed_zero_count > 0)
        else None
    )

    company_overview = {
        "total_projects": total_projects,
        "planned_projects": planned_count,
        "not_planned_projects": not_planned_count,
        "active_employees": active_emp_count,
        "total_employees": total_emp_count,
        "currency_symbol": portfolio_config.CURRENCY_SYMBOL,
    }

    project_health = {
        "counts": health_counts,
        "thresholds": {
            "cpi_warn": str(portfolio_config.CPI_WARN_THRESHOLD),
            "spi_warn": str(portfolio_config.SPI_WARN_THRESHOLD),
            "budget_approaching_pct": _money_str(portfolio_config.BUDGET_APPROACHING_THRESHOLD),
        },
    }

    total_remaining = (
        _money_str(total_bac - total_actual)
        if configured_budget_count > 0
        else None
    )

    financial_overview = {
        "total_approved_budget": _money_str(total_bac),
        "total_actual_expenditure": _money_str(total_actual),
        "total_remaining_budget": total_remaining,
        "portfolio_utilization_pct": portfolio_util_pct,
        "configured_budget_project_count": configured_budget_count,
        "not_configured_budget_project_count": not_configured_budget_count,
        "cost_tracking_not_started_count": not_started_tracking_count,
        "confirmed_zero_spend_count": confirmed_zero_count,
        "recorded_spend_count": recorded_spend_count,
        "over_budget_count": over_budget_count,
        "approaching_budget_count": approaching_budget_count,
    }

    delivery_overview = {
        "total_milestones": total_milestones,
        "completed_milestones": completed_milestones,
        "overdue_milestones_total": overdue_milestones_total,
        "blocked_milestones_total": blocked_milestones_total,
        "deadline_changes_total": total_deadline_changes,
        "open_risks_total": total_open_risks,
        "unresolved_high_risks_total": total_unresolved_high_risks,
        "deadlines_due": {
            "overdue_projects": due_overdue_projects,
            "next_7_days": due_7,
            "next_15_days": due_15,
            "next_30_days": due_30,
        },
        "delayed_breakdown": {
            "total_delayed": delayed_deadline_only + delayed_milestone_only + delayed_both,
            "deadline_passed_only": delayed_deadline_only,
            "overdue_milestone_only": delayed_milestone_only,
            "both": delayed_both,
        },
    }

    workforce_overview = {
        "total_employee_count": total_emp_count,
        "active_employee_count": active_emp_count,
        "assigned_employee_count": assigned_emp_count,
        "assignment_count": assignment_count,
        "required_headcount_total": total_required_headcount,
        "total_fte": _fmt_dec(wf_util["fte"]),
        "utilization_ratio": _fmt_dec(wf_util["utilization_ratio"]),
        "utilization_pct": _fmt_dec(wf_util["utilization_pct"]),
    }

    management_alerts = _build_alerts(projects_out, as_of)
    executive_insights = _build_insights(
        company_overview,
        project_health,
        financial_overview,
        delivery_overview,
        workforce_overview,
        as_of,
    )

    return {
        "as_of": as_of.isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "company_overview": company_overview,
        "project_health": project_health,
        "financial_overview": financial_overview,
        "delivery_overview": delivery_overview,
        "workforce_overview": workforce_overview,
        "management_alerts": management_alerts,
        "executive_insights": executive_insights,
        "projects": projects_out,
    }


def build_router(get_current_user: Callable, get_connection: Callable) -> APIRouter:
    router = APIRouter(prefix="/executive", tags=["executive"])

    def require_management(current_user: dict = Depends(get_current_user)) -> dict:
        role = current_user.get("role")
        if role is None:
            conn = get_connection()
            try:
                conn.read_only = True
                with conn.cursor() as cur:
                    cur.execute("SELECT role FROM users WHERE id = %s", (current_user["id"],))
                    r = cur.fetchone()
                    role = r[0] if r else None
            finally:
                conn.close()
        if role not in portfolio_config.MANAGEMENT_ROLES:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return {**current_user, "role": role}

    @router.get("/summary")
    def executive_summary(
        as_of: date | None = Query(None),
        _user: dict = Depends(require_management),
    ):
        effective_as_of = as_of or date.today()
        conn = get_connection()
        try:
            return compute_executive_summary(conn, effective_as_of)
        finally:
            conn.close()

    return router
