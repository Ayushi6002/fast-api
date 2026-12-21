"""Project Portfolio Management API router (Phase 2: Plans, Phase 3: Expenses, Phase 4: Milestones & EVM)."""
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

import portfolio_config
from portfolio_config import PLAN_STATUSES
from project_metrics import calculate_budget_metrics, calculate_evm, calculate_milestone_progress
import snapshots as snapshot_service

MilestoneStatus = Literal["Not Started", "In Progress", "Completed", "Blocked"]

ExpenseCategory = Literal[
    "Cloud & Infrastructure",
    "Software & Licenses",
    "Hardware",
    "External Services",
    "Travel & Operations",
    "Other",
]


class ProjectPlanCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proj_id: int = Field(gt=0)
    description: str | None = None
    priority: Literal["Low", "Medium", "High", "Critical"] = "Medium"
    status: Literal["Not Started", "Active", "On Hold", "Completed", "Cancelled"] = "Not Started"
    bac: Decimal | None = Field(default=None, gt=0)
    manager_id: int | None = Field(default=None, gt=0)
    head_id: int | None = Field(default=None, gt=0)
    planned_start_date: date | None = None
    original_end_date: date | None = None
    current_end_date: date | None = None
    required_headcount: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_dates(self):
        if self.planned_start_date and self.original_end_date and self.original_end_date < self.planned_start_date:
            raise ValueError("original_end_date must be >= planned_start_date")
        if self.planned_start_date and self.current_end_date and self.current_end_date < self.planned_start_date:
            raise ValueError("current_end_date must be >= planned_start_date")
        return self


class ProjectPlanUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    priority: Literal["Low", "Medium", "High", "Critical"] | None = None
    status: Literal["Not Started", "Active", "On Hold", "Completed", "Cancelled"] | None = None
    bac: Decimal | None = Field(default=None, gt=0)
    manager_id: int | None = Field(default=None, gt=0)
    head_id: int | None = Field(default=None, gt=0)
    planned_start_date: date | None = None
    current_end_date: date | None = None
    required_headcount: int | None = Field(default=None, gt=0)


class ExpenseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Decimal = Field(gt=0)
    expense_date: date
    category: ExpenseCategory
    vendor: str | None = Field(default=None, max_length=120)
    reference_no: str | None = Field(default=None, max_length=80)
    description: str = Field(min_length=1)
    notes: str | None = None

    @model_validator(mode="after")
    def strip_description(self):
        self.description = self.description.strip()
        if not self.description:
            raise ValueError("description must not be blank")
        return self


class ExpenseUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Decimal | None = Field(default=None, gt=0)
    expense_date: date | None = None
    category: ExpenseCategory | None = None
    vendor: str | None = Field(default=None, max_length=120)
    reference_no: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, min_length=1)
    notes: str | None = None

    @model_validator(mode="after")
    def strip_description(self):
        if self.description is not None:
            self.description = self.description.strip()
            if not self.description:
                raise ValueError("description must not be blank")
        return self


def _fmt_dec(val) -> str | None:
    if val is None:
        return None
    return str(Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _fmt_ratio(val) -> str | None:
    if val is None:
        return None
    return str(Decimal(str(val)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def _validate_milestone_fields(
    title: str,
    status: str,
    weight: Decimal,
    planned_start: date,
    planned_end: date,
    completion_pct: Decimal,
    actual_completion_date: date | None,
) -> None:
    if not title or not title.strip():
        raise ValueError("title must not be blank")
    if status not in portfolio_config.MILESTONE_STATUSES:
        raise ValueError("Invalid milestone status")
    if weight is None or weight <= Decimal("0"):
        raise ValueError("weight must be greater than zero")
    if completion_pct is None or completion_pct < Decimal("0") or completion_pct > Decimal("100"):
        raise ValueError("completion_pct must be between 0 and 100")
    if planned_end < planned_start:
        raise ValueError("planned_end must be >= planned_start")
    if status == "Completed" and (completion_pct != Decimal("100") or actual_completion_date is None):
        raise ValueError("Completed milestone requires completion_pct = 100 and actual_completion_date")
    if status != "Completed" and completion_pct >= Decimal("100"):
        raise ValueError("Non-completed milestone must have completion_pct < 100")


class MilestoneCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    status: MilestoneStatus = "Not Started"
    weight: Decimal = Field(gt=0)
    planned_start: date
    planned_end: date
    completion_pct: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    actual_completion_date: date | None = None

    @model_validator(mode="after")
    def validate_milestone(self):
        self.title = self.title.strip()
        _validate_milestone_fields(
            self.title,
            self.status,
            self.weight,
            self.planned_start,
            self.planned_end,
            self.completion_pct,
            self.actual_completion_date,
        )
        return self


class MilestoneUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=120)
    status: MilestoneStatus | None = None
    weight: Decimal | None = Field(default=None, gt=0)
    planned_start: date | None = None
    planned_end: date | None = None
    completion_pct: Decimal | None = Field(default=None, ge=0, le=100)
    actual_completion_date: date | None = None

    @model_validator(mode="after")
    def strip_title(self):
        if self.title is not None:
            self.title = self.title.strip()
            if not self.title:
                raise ValueError("title must not be blank")
        return self


def _milestone_row_to_dict(row: tuple, as_of: date | None = None) -> dict:
    return {
        "milestone_id": row[0],
        "proj_id": row[1],
        "title": row[2],
        "status": row[3],
        "weight": _fmt_dec(row[4]),
        "planned_start": row[5].isoformat() if row[5] else None,
        "planned_end": row[6].isoformat() if row[6] else None,
        "completion_pct": _fmt_dec(row[7]),
        "actual_completion_date": row[8].isoformat() if row[8] else None,
        "is_overdue": bool(as_of is not None and row[6] < as_of and row[3] != "Completed"),
    }


def _plan_row_to_dict(row: tuple) -> dict:
    return {
        "plan_id": row[0],
        "proj_id": row[1],
        "description": row[2],
        "priority": row[3],
        "status": row[4],
        "bac": _fmt_dec(row[5]),
        "manager_id": row[6],
        "head_id": row[7],
        "planned_start_date": row[8].isoformat() if row[8] else None,
        "original_end_date": row[9].isoformat() if row[9] else None,
        "current_end_date": row[10].isoformat() if row[10] else None,
        "required_headcount": row[11],
        "cost_tracking_started": bool(row[12]),
    }


def _expense_row_to_dict(row: tuple) -> dict:
    return {
        "expense_id": row[0],
        "proj_id": row[1],
        "amount": _fmt_dec(row[2]),
        "expense_date": row[3].isoformat() if row[3] else None,
        "category": row[4],
        "vendor": row[5],
        "reference_no": row[6],
        "description": row[7],
        "notes": row[8],
        "created_by": row[9],
        "updated_by": row[10],
        "created_at": row[11].isoformat() if row[11] else None,
        "updated_at": row[12].isoformat() if row[12] else None,
        "deleted_at": row[13].isoformat() if row[13] else None,
        "deleted_by": row[14],
        "created_by_username": row[15] if len(row) > 15 else None,
        "updated_by_username": row[16] if len(row) > 16 else None,
        "deleted_by_username": row[17] if len(row) > 17 else None,
    }


def build_router(get_current_user: Callable, get_connection: Callable) -> APIRouter:
    router = APIRouter(prefix="/portfolio", tags=["portfolio"])

    def require_management(current_user: dict = Depends(get_current_user)) -> dict:
        role = current_user.get("role")
        if role is None:
            conn = get_connection()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT role FROM users WHERE id = %s", (current_user["id"],))
                    r = cur.fetchone()
                    role = r[0] if r else None
            finally:
                conn.close()
        if role not in portfolio_config.MANAGEMENT_ROLES:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return {**current_user, "role": role}

    @router.post("/plans", status_code=201)
    def create_plan(payload: ProjectPlanCreate, _user: dict = Depends(require_management)):
        conn = get_connection()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT 1 FROM project WHERE proj_id = %s", (payload.proj_id,))
                    if not cur.fetchone():
                        raise HTTPException(status_code=404, detail="Project not found")

                    cur.execute("SELECT 1 FROM project_plans WHERE proj_id = %s", (payload.proj_id,))
                    if cur.fetchone():
                        raise HTTPException(status_code=409, detail="Project plan already exists")

                    for emp_field, emp_val in (("manager_id", payload.manager_id), ("head_id", payload.head_id)):
                        if emp_val is not None:
                            cur.execute("SELECT 1 FROM employees WHERE id = %s", (emp_val,))
                            if not cur.fetchone():
                                raise HTTPException(status_code=400, detail=f"Invalid {emp_field}")

                    cur_end = payload.current_end_date or payload.original_end_date
                    cur.execute(
                        """
                        INSERT INTO project_plans (
                            proj_id, description, priority, status, bac,
                            manager_id, head_id, planned_start_date,
                            original_end_date, current_end_date, required_headcount
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING plan_id, proj_id, description, priority, status, bac,
                                  manager_id, head_id, planned_start_date,
                                  original_end_date, current_end_date, required_headcount,
                                  cost_tracking_started
                        """,
                        (
                            payload.proj_id,
                            payload.description,
                            payload.priority,
                            payload.status,
                            payload.bac,
                            payload.manager_id,
                            payload.head_id,
                            payload.planned_start_date,
                            payload.original_end_date,
                            cur_end,
                            payload.required_headcount,
                        ),
                    )
                    return _plan_row_to_dict(cur.fetchone())
        finally:
            conn.close()

    @router.get("/plans/{proj_id}")
    def get_plan(proj_id: int, _user: dict = Depends(require_management)):
        conn = get_connection()
        try:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute("SELECT proj_id, proj_name, emp_id, is_active FROM project WHERE proj_id = %s", (proj_id,))
                proj = cur.fetchone()
                if not proj:
                    raise HTTPException(status_code=404, detail="Project not found")

                cur.execute(
                    """
                    SELECT plan_id, proj_id, description, priority, status, bac,
                           manager_id, head_id, planned_start_date,
                           original_end_date, current_end_date, required_headcount,
                           cost_tracking_started
                    FROM project_plans
                    WHERE proj_id = %s
                    """,
                    (proj_id,),
                )
                plan_row = cur.fetchone()
                budget = None
                if plan_row:
                    actual_cost = None
                    if plan_row[12]:
                        cur.execute(
                            "SELECT COALESCE(SUM(amount), 0) FROM project_expenses WHERE proj_id = %s AND deleted_at IS NULL",
                            (proj_id,),
                        )
                        actual_cost = cur.fetchone()[0]
                    bm = calculate_budget_metrics(plan_row[5], actual_cost)
                    budget = {
                        "bac": _fmt_dec(bm["bac"]),
                        "actual_cost": _fmt_dec(bm["actual_cost"]),
                        "remaining_budget": _fmt_dec(bm["remaining_budget"]),
                        "budget_utilization_pct": _fmt_dec(bm["budget_utilization_pct"]),
                        "is_over_budget": bm["is_over_budget"],
                        "over_budget_amount": _fmt_dec(bm["over_budget_amount"]),
                    }
                return {
                    "proj_id": proj[0],
                    "proj_name": proj[1],
                    "legacy_emp_id": proj[2],
                    "legacy_is_active": bool(proj[3]),
                    "portfolio_status": plan_row[4] if plan_row else "Not planned",
                    "plan": _plan_row_to_dict(plan_row) if plan_row else None,
                    "budget": budget,
                }
        finally:
            conn.close()

    @router.put("/plans/{proj_id}")
    def update_plan(proj_id: int, payload: ProjectPlanUpdate, _user: dict = Depends(require_management)):
        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            raise HTTPException(status_code=400, detail="No fields provided to update")

        conn = get_connection()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT planned_start_date, current_end_date FROM project_plans WHERE proj_id = %s", (proj_id,))
                    existing = cur.fetchone()
                    if not existing:
                        raise HTTPException(status_code=404, detail="Project plan not found")

                    start_d = updates.get("planned_start_date", existing[0])
                    end_d = updates.get("current_end_date", existing[1])
                    if start_d and end_d and end_d < start_d:
                        raise HTTPException(status_code=422, detail="current_end_date must be >= planned_start_date")

                    set_clauses = [f"{col} = %s" for col in updates]
                    set_clauses.append("updated_at = CURRENT_TIMESTAMP")
                    values = list(updates.values()) + [proj_id]
                    cur.execute(
                        f"""
                        UPDATE project_plans
                        SET {", ".join(set_clauses)}
                        WHERE proj_id = %s
                        RETURNING plan_id, proj_id, description, priority, status, bac,
                                  manager_id, head_id, planned_start_date,
                                  original_end_date, current_end_date, required_headcount,
                                  cost_tracking_started
                        """,
                        values,
                    )
                    return _plan_row_to_dict(cur.fetchone())
        finally:
            conn.close()

    @router.post("/plans/{proj_id}/expenses", status_code=201)
    def create_expense(proj_id: int, payload: ExpenseCreate, user: dict = Depends(require_management)):
        conn = get_connection()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT 1 FROM project WHERE proj_id = %s", (proj_id,))
                    if not cur.fetchone():
                        raise HTTPException(status_code=404, detail="Project not found")

                    cur.execute("SELECT 1 FROM project_plans WHERE proj_id = %s", (proj_id,))
                    if not cur.fetchone():
                        raise HTTPException(
                            status_code=409,
                            detail="Project plan required before recording expenses",
                        )

                    cur.execute(
                        """
                        INSERT INTO project_expenses (
                            proj_id, amount, expense_date, category,
                            vendor, reference_no, description, notes,
                            created_by, updated_by
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING expense_id, proj_id, amount, expense_date, category,
                                  vendor, reference_no, description, notes,
                                  created_by, updated_by, created_at, updated_at,
                                  deleted_at, deleted_by
                        """,
                        (
                            proj_id,
                            payload.amount,
                            payload.expense_date,
                            payload.category,
                            payload.vendor,
                            payload.reference_no,
                            payload.description,
                            payload.notes,
                            user["id"],
                            user["id"],
                        ),
                    )
                    exp_row = cur.fetchone()
                    cur.execute(
                        """
                        UPDATE project_plans
                        SET cost_tracking_started = TRUE, updated_at = CURRENT_TIMESTAMP
                        WHERE proj_id = %s
                        """,
                        (proj_id,),
                    )
                    return _expense_row_to_dict(exp_row)
        finally:
            conn.close()

    @router.get("/plans/{proj_id}/expenses")
    def list_expenses(
        proj_id: int,
        include_deleted: bool = Query(False),
        _user: dict = Depends(require_management),
    ):
        conn = get_connection()
        try:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM project WHERE proj_id = %s", (proj_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Project not found")

                cur.execute(
                    "SELECT bac, cost_tracking_started FROM project_plans WHERE proj_id = %s",
                    (proj_id,),
                )
                plan_row = cur.fetchone()
                if not plan_row:
                    raise HTTPException(status_code=404, detail="Project plan not found")

                where_deleted = "" if include_deleted else "AND e.deleted_at IS NULL"
                cur.execute(
                    f"""
                    SELECT e.expense_id, e.proj_id, e.amount, e.expense_date, e.category,
                           e.vendor, e.reference_no, e.description, e.notes,
                           e.created_by, e.updated_by, e.created_at, e.updated_at,
                           e.deleted_at, e.deleted_by,
                           uc.username, uu.username, ud.username
                    FROM project_expenses e
                    JOIN users uc ON uc.id = e.created_by
                    JOIN users uu ON uu.id = e.updated_by
                    LEFT JOIN users ud ON ud.id = e.deleted_by
                    WHERE e.proj_id = %s {where_deleted}
                    ORDER BY e.expense_date DESC, e.expense_id DESC
                    """,
                    (proj_id,),
                )
                rows = cur.fetchall()

                actual_cost = None
                if plan_row[1]:
                    cur.execute(
                        "SELECT COALESCE(SUM(amount), 0) FROM project_expenses WHERE proj_id = %s AND deleted_at IS NULL",
                        (proj_id,),
                    )
                    actual_cost = cur.fetchone()[0]

                bm = calculate_budget_metrics(plan_row[0], actual_cost)
                return {
                    "proj_id": proj_id,
                    "cost_tracking_started": bool(plan_row[1]),
                    "bac": _fmt_dec(bm["bac"]),
                    "actual_cost": _fmt_dec(bm["actual_cost"]),
                    "remaining_budget": _fmt_dec(bm["remaining_budget"]),
                    "budget_utilization_pct": _fmt_dec(bm["budget_utilization_pct"]),
                    "is_over_budget": bm["is_over_budget"],
                    "over_budget_amount": _fmt_dec(bm["over_budget_amount"]),
                    "expenses": [_expense_row_to_dict(r) for r in rows],
                }
        finally:
            conn.close()

    @router.put("/plans/{proj_id}/expenses/{expense_id}")
    def update_expense(
        proj_id: int,
        expense_id: int,
        payload: ExpenseUpdate,
        user: dict = Depends(require_management),
    ):
        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            raise HTTPException(status_code=400, detail="No fields provided to update")

        conn = get_connection()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT deleted_at FROM project_expenses WHERE expense_id = %s AND proj_id = %s",
                        (expense_id, proj_id),
                    )
                    row = cur.fetchone()
                    if not row:
                        raise HTTPException(status_code=404, detail="Expense not found")
                    if row[0] is not None:
                        raise HTTPException(status_code=409, detail="Cannot update a deleted expense")

                    set_clauses = [f"{col} = %s" for col in updates]
                    set_clauses.extend(["updated_by = %s", "updated_at = CURRENT_TIMESTAMP"])
                    values = list(updates.values()) + [user["id"], expense_id, proj_id]
                    cur.execute(
                        f"""
                        UPDATE project_expenses
                        SET {", ".join(set_clauses)}
                        WHERE expense_id = %s AND proj_id = %s
                        RETURNING expense_id, proj_id, amount, expense_date, category,
                                  vendor, reference_no, description, notes,
                                  created_by, updated_by, created_at, updated_at,
                                  deleted_at, deleted_by
                        """,
                        values,
                    )
                    return _expense_row_to_dict(cur.fetchone())
        finally:
            conn.close()

    @router.delete("/plans/{proj_id}/expenses/{expense_id}")
    def delete_expense(
        proj_id: int,
        expense_id: int,
        user: dict = Depends(require_management),
    ):
        conn = get_connection()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT deleted_at FROM project_expenses WHERE expense_id = %s AND proj_id = %s",
                        (expense_id, proj_id),
                    )
                    row = cur.fetchone()
                    if not row:
                        raise HTTPException(status_code=404, detail="Expense not found")
                    if row[0] is not None:
                        raise HTTPException(status_code=409, detail="Expense is already deleted")

                    cur.execute(
                        """
                        UPDATE project_expenses
                        SET deleted_at = CURRENT_TIMESTAMP, deleted_by = %s, updated_at = CURRENT_TIMESTAMP
                        WHERE expense_id = %s AND proj_id = %s
                        RETURNING expense_id, proj_id, amount, expense_date, category,
                                  vendor, reference_no, description, notes,
                                  created_by, updated_by, created_at, updated_at,
                                  deleted_at, deleted_by
                        """,
                        (user["id"], expense_id, proj_id),
                    )
                    return _expense_row_to_dict(cur.fetchone())
        finally:
            conn.close()

    @router.post("/plans/{proj_id}/cost-tracking/confirm-no-spend")
    def confirm_no_spend(proj_id: int, _user: dict = Depends(require_management)):
        conn = get_connection()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE project_plans
                        SET cost_tracking_started = TRUE, updated_at = CURRENT_TIMESTAMP
                        WHERE proj_id = %s
                        RETURNING proj_id, cost_tracking_started, bac
                        """,
                        (proj_id,),
                    )
                    row = cur.fetchone()
                    if not row:
                        raise HTTPException(status_code=404, detail="Project plan not found")
                    cur.execute(
                        "SELECT COALESCE(SUM(amount), 0) FROM project_expenses WHERE proj_id = %s AND deleted_at IS NULL",
                        (proj_id,),
                    )
                    actual_cost = cur.fetchone()[0]
                    bm = calculate_budget_metrics(row[2], actual_cost)
                    return {
                        "proj_id": row[0],
                        "cost_tracking_started": bool(row[1]),
                        "actual_cost": _fmt_dec(bm["actual_cost"]),
                        "remaining_budget": _fmt_dec(bm["remaining_budget"]),
                        "budget_utilization_pct": _fmt_dec(bm["budget_utilization_pct"]),
                    }
        finally:
            conn.close()

    @router.post("/plans/{proj_id}/milestones", status_code=201)
    def create_milestone(proj_id: int, payload: MilestoneCreate, _user: dict = Depends(require_management)):
        conn = get_connection()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT 1 FROM project WHERE proj_id = %s", (proj_id,))
                    if not cur.fetchone():
                        raise HTTPException(status_code=404, detail="Project not found")
                    cur.execute("SELECT 1 FROM project_plans WHERE proj_id = %s", (proj_id,))
                    if not cur.fetchone():
                        raise HTTPException(
                            status_code=409,
                            detail="Project plan required before adding milestones",
                        )
                    cur.execute(
                        """
                        INSERT INTO project_milestones (
                            proj_id, title, status, weight, planned_start,
                            planned_end, completion_pct, actual_completion_date
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING milestone_id, proj_id, title, status, weight,
                                  planned_start, planned_end, completion_pct, actual_completion_date
                        """,
                        (
                            proj_id,
                            payload.title,
                            payload.status,
                            payload.weight,
                            payload.planned_start,
                            payload.planned_end,
                            payload.completion_pct,
                            payload.actual_completion_date,
                        ),
                    )
                    return _milestone_row_to_dict(cur.fetchone())
        finally:
            conn.close()

    @router.get("/plans/{proj_id}/milestones")
    def list_milestones(
        proj_id: int,
        as_of: date | None = Query(None),
        _user: dict = Depends(require_management),
    ):
        effective_as_of = as_of or date.today()
        conn = get_connection()
        try:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM project WHERE proj_id = %s", (proj_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Project not found")
                cur.execute("SELECT 1 FROM project_plans WHERE proj_id = %s", (proj_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Project plan not found")
                cur.execute(
                    """
                    SELECT milestone_id, proj_id, title, status, weight,
                           planned_start, planned_end, completion_pct, actual_completion_date
                    FROM project_milestones
                    WHERE proj_id = %s
                    ORDER BY planned_start ASC, planned_end ASC, milestone_id ASC
                    """,
                    (proj_id,),
                )
                rows = cur.fetchall()
                return {
                    "proj_id": proj_id,
                    "as_of": effective_as_of.isoformat(),
                    "milestones": [_milestone_row_to_dict(r, effective_as_of) for r in rows],
                }
        finally:
            conn.close()

    @router.put("/plans/{proj_id}/milestones/{milestone_id}")
    def update_milestone(
        proj_id: int,
        milestone_id: int,
        payload: MilestoneUpdate,
        _user: dict = Depends(require_management),
    ):
        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            raise HTTPException(status_code=400, detail="No fields provided to update")

        conn = get_connection()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT milestone_id, proj_id, title, status, weight,
                               planned_start, planned_end, completion_pct, actual_completion_date
                        FROM project_milestones
                        WHERE milestone_id = %s AND proj_id = %s
                        """,
                        (milestone_id, proj_id),
                    )
                    existing = cur.fetchone()
                    if not existing:
                        raise HTTPException(status_code=404, detail="Milestone not found")

                    merged = {
                        "title": updates.get("title", existing[2]),
                        "status": updates.get("status", existing[3]),
                        "weight": updates.get("weight", existing[4]),
                        "planned_start": updates.get("planned_start", existing[5]),
                        "planned_end": updates.get("planned_end", existing[6]),
                        "completion_pct": updates.get("completion_pct", existing[7]),
                        "actual_completion_date": updates.get("actual_completion_date", existing[8]),
                    }
                    try:
                        _validate_milestone_fields(
                            merged["title"],
                            merged["status"],
                            merged["weight"],
                            merged["planned_start"],
                            merged["planned_end"],
                            merged["completion_pct"],
                            merged["actual_completion_date"],
                        )
                    except ValueError as exc:
                        raise HTTPException(status_code=422, detail=str(exc)) from exc

                    set_clauses = [f"{col} = %s" for col in updates]
                    values = list(updates.values()) + [milestone_id, proj_id]
                    cur.execute(
                        f"""
                        UPDATE project_milestones
                        SET {", ".join(set_clauses)}
                        WHERE milestone_id = %s AND proj_id = %s
                        RETURNING milestone_id, proj_id, title, status, weight,
                                  planned_start, planned_end, completion_pct, actual_completion_date
                        """,
                        values,
                    )
                    return _milestone_row_to_dict(cur.fetchone())
        finally:
            conn.close()

    @router.delete("/plans/{proj_id}/milestones/{milestone_id}")
    def delete_milestone(
        proj_id: int,
        milestone_id: int,
        _user: dict = Depends(require_management),
    ):
        conn = get_connection()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        "DELETE FROM project_milestones WHERE milestone_id = %s AND proj_id = %s RETURNING milestone_id",
                        (milestone_id, proj_id),
                    )
                    row = cur.fetchone()
                    if not row:
                        raise HTTPException(status_code=404, detail="Milestone not found")
                    return {"message": "Milestone deleted", "milestone_id": row[0]}
        finally:
            conn.close()

    def _compute_progress_block(proj_id: int, milestone_rows: list[tuple], effective_as_of: date) -> tuple[dict, dict]:
        ms_dicts = [
            {
                "weight": r[4],
                "planned_start": r[5],
                "planned_end": r[6],
                "completion_pct": r[7],
                "status": r[3],
                "actual_completion_date": r[8],
            }
            for r in milestone_rows
        ]
        raw_prog = calculate_milestone_progress(ms_dicts, effective_as_of)
        pp = raw_prog["planned_progress"]
        ap = raw_prog["actual_progress"]
        pp_pct = (pp * Decimal("100")) if pp is not None else None
        ap_pct = (ap * Decimal("100")) if ap is not None else None
        var_pct = (ap_pct - pp_pct) if (pp_pct is not None and ap_pct is not None) else None

        completed_cnt = sum(1 for r in milestone_rows if r[3] == "Completed")
        overdue_cnt = sum(1 for r in milestone_rows if r[6] < effective_as_of and r[3] != "Completed")
        blocked_cnt = sum(1 for r in milestone_rows if r[3] == "Blocked")

        progress_block = {
            "proj_id": proj_id,
            "as_of": effective_as_of.isoformat(),
            "planned_progress_pct": _fmt_dec(pp_pct),
            "actual_progress_pct": _fmt_dec(ap_pct),
            "progress_variance_pct": _fmt_dec(var_pct),
            "milestone_count": len(milestone_rows),
            "completed_milestone_count": completed_cnt,
            "overdue_milestone_count": overdue_cnt,
            "blocked_milestone_count": blocked_cnt,
        }
        return progress_block, raw_prog

    @router.get("/plans/{proj_id}/progress")
    def get_progress(
        proj_id: int,
        as_of: date | None = Query(None),
        _user: dict = Depends(require_management),
    ):
        effective_as_of = as_of or date.today()
        conn = get_connection()
        try:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM project WHERE proj_id = %s", (proj_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Project not found")
                cur.execute("SELECT 1 FROM project_plans WHERE proj_id = %s", (proj_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Project plan not found")
                cur.execute(
                    """
                    SELECT milestone_id, proj_id, title, status, weight,
                           planned_start, planned_end, completion_pct, actual_completion_date
                    FROM project_milestones
                    WHERE proj_id = %s
                    ORDER BY planned_start ASC, planned_end ASC, milestone_id ASC
                    """,
                    (proj_id,),
                )
                rows = cur.fetchall()
        finally:
            conn.close()

        progress_block, _ = _compute_progress_block(proj_id, rows, effective_as_of)
        return progress_block

    @router.get("/plans/{proj_id}/evm")
    def get_evm(
        proj_id: int,
        as_of: date | None = Query(None),
        _user: dict = Depends(require_management),
    ):
        effective_as_of = as_of or date.today()
        conn = get_connection()
        try:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM project WHERE proj_id = %s", (proj_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Project not found")
                cur.execute(
                    """
                    SELECT bac, cost_tracking_started, planned_start_date, current_end_date
                    FROM project_plans
                    WHERE proj_id = %s
                    """,
                    (proj_id,),
                )
                plan_row = cur.fetchone()
                if not plan_row:
                    raise HTTPException(status_code=404, detail="Project plan not found")

                cur.execute(
                    """
                    SELECT milestone_id, proj_id, title, status, weight,
                           planned_start, planned_end, completion_pct, actual_completion_date
                    FROM project_milestones
                    WHERE proj_id = %s
                    ORDER BY planned_start ASC, planned_end ASC, milestone_id ASC
                    """,
                    (proj_id,),
                )
                ms_rows = cur.fetchall()

                actual_cost = None
                if plan_row[1]:
                    cur.execute(
                        "SELECT COALESCE(SUM(amount), 0) FROM project_expenses WHERE proj_id = %s AND deleted_at IS NULL",
                        (proj_id,),
                    )
                    actual_cost = cur.fetchone()[0]
        finally:
            conn.close()

        bac = plan_row[0]
        tracking = bool(plan_row[1])
        progress_block, raw_prog = _compute_progress_block(proj_id, ms_rows, effective_as_of)
        bm = calculate_budget_metrics(bac, actual_cost)

        start_d = plan_row[2] or (min(r[5] for r in ms_rows) if ms_rows else None)
        end_d = plan_row[3] or (max(r[6] for r in ms_rows) if ms_rows else None)
        planned_duration_days = (end_d - start_d).days if (start_d and end_d and end_d >= start_d) else None
        elapsed_days = (effective_as_of - start_d).days if start_d else None

        evm_raw = calculate_evm(
            bac=bac,
            planned_progress=raw_prog["planned_progress"],
            actual_progress=raw_prog["actual_progress"],
            actual_cost=actual_cost,
            planned_duration_days=planned_duration_days,
            elapsed_days=elapsed_days,
        )

        forecast_finish_date = None
        if evm_raw["forecast_status"] == "Available" and start_d and evm_raw["forecast_duration_days"] is not None:
            forecast_days_int = int(evm_raw["forecast_duration_days"].quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            forecast_finish_date = (start_d + timedelta(days=forecast_days_int)).isoformat()

        unavailable_reasons = {}
        if bac is None:
            unavailable_reasons["bac"] = "Approved budget (BAC) is not configured."
        if not ms_rows:
            unavailable_reasons["progress"] = "No milestones configured."
        if not tracking:
            unavailable_reasons["ac"] = "Cost tracking has not started."
        elif evm_raw["ac"] == Decimal("0.00"):
            unavailable_reasons["cpi"] = "Actual cost is zero; CPI and EAC cannot be calculated."
        if evm_raw["pv"] is not None and evm_raw["pv"] == Decimal("0.00"):
            unavailable_reasons["spi"] = "Planned value is zero; SPI cannot be calculated."
        if evm_raw["forecast_status"] != "Available":
            unavailable_reasons["forecast"] = "Too early to forecast (requires SPI and >= 10% elapsed duration)."

        return {
            "proj_id": proj_id,
            "as_of": effective_as_of.isoformat(),
            "cost_tracking_started": tracking,
            "progress": progress_block,
            "budget": {
                "bac": _fmt_dec(bm["bac"]),
                "actual_cost": _fmt_dec(bm["actual_cost"]),
                "remaining_budget": _fmt_dec(bm["remaining_budget"]),
                "budget_utilization_pct": _fmt_dec(bm["budget_utilization_pct"]),
                "is_over_budget": bm["is_over_budget"],
                "over_budget_amount": _fmt_dec(bm["over_budget_amount"]),
            },
            "evm": {
                "bac": _fmt_dec(evm_raw["bac"]),
                "pv": _fmt_dec(evm_raw["pv"]),
                "ev": _fmt_dec(evm_raw["ev"]),
                "ac": _fmt_dec(evm_raw["ac"]),
                "cv": _fmt_dec(evm_raw["cv"]),
                "sv": _fmt_dec(evm_raw["sv"]),
                "cpi": _fmt_ratio(evm_raw["cpi"]),
                "spi": _fmt_ratio(evm_raw["spi"]),
                "eac": _fmt_dec(evm_raw["eac"]),
                "eac_optimistic": _fmt_dec(evm_raw["eac_optimistic"]),
                "vac": _fmt_dec(evm_raw["vac"]),
                "forecast_duration_days": _fmt_dec(evm_raw["forecast_duration_days"]),
                "forecast_status": evm_raw["forecast_status"],
                "forecast_finish_date": forecast_finish_date,
                "planned_duration_days": planned_duration_days,
                "elapsed_days": elapsed_days,
            },
            "unavailable_reasons": unavailable_reasons,
        }

    @router.get("/summary")
    def portfolio_summary(_user: dict = Depends(require_management)):
        conn = get_connection()
        try:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT p.proj_id, p.proj_name, p.is_active,
                           pl.status, pl.priority, pl.bac, pl.cost_tracking_started,
                           pl.current_end_date, m.name AS manager_name,
                           COALESCE(exp.total_amount, 0) AS expense_sum
                    FROM project p
                    LEFT JOIN project_plans pl ON pl.proj_id = p.proj_id
                    LEFT JOIN employees m ON m.id = pl.manager_id
                    LEFT JOIN (
                        SELECT proj_id, SUM(amount) AS total_amount
                        FROM project_expenses
                        WHERE deleted_at IS NULL
                        GROUP BY proj_id
                    ) exp ON exp.proj_id = p.proj_id
                    ORDER BY p.proj_id
                    """
                )
                rows = cur.fetchall()
        finally:
            conn.close()

        by_status = {s: 0 for s in PLAN_STATUSES}
        by_status["Not planned"] = 0
        total_bac = Decimal("0.00")
        total_actual = Decimal("0.00")
        planned_count = 0
        not_planned_count = 0
        not_started_tracking_count = 0
        confirmed_zero_count = 0
        recorded_spend_count = 0
        over_budget_count = 0
        items = []

        for pid, pname, legacy_active, status, priority, bac, tracking, end_date, mgr_name, exp_sum in rows:
            effective_status = status if status is not None else "Not planned"
            by_status[effective_status] = by_status.get(effective_status, 0) + 1
            if status is None:
                not_planned_count += 1
            else:
                planned_count += 1
                if not tracking:
                    not_started_tracking_count += 1
                elif Decimal(str(exp_sum)) == Decimal("0"):
                    confirmed_zero_count += 1
                else:
                    recorded_spend_count += 1

            if bac is not None:
                total_bac += bac

            actual_cost = None
            if tracking:
                actual_cost = Decimal(str(exp_sum))
                total_actual += actual_cost

            bm = calculate_budget_metrics(bac, actual_cost)
            if bm["is_over_budget"]:
                over_budget_count += 1

            items.append({
                "proj_id": pid,
                "proj_name": pname,
                "legacy_is_active": bool(legacy_active),
                "status": effective_status,
                "priority": priority,
                "manager_name": mgr_name,
                "bac": _fmt_dec(bm["bac"]),
                "cost_tracking_started": bool(tracking) if status is not None else False,
                "actual_cost": _fmt_dec(bm["actual_cost"]),
                "remaining_budget": _fmt_dec(bm["remaining_budget"]),
                "budget_utilization_pct": _fmt_dec(bm["budget_utilization_pct"]),
                "is_over_budget": bm["is_over_budget"],
                "over_budget_amount": _fmt_dec(bm["over_budget_amount"]),
                "current_end_date": end_date.isoformat() if end_date else None,
            })

        return {
            "overview": {
                "total_projects": len(rows),
                "planned_projects": planned_count,
                "not_planned_projects": not_planned_count,
                "by_status": by_status,
                "total_approved_budget": _fmt_dec(total_bac),
                "total_actual_expenditure": _fmt_dec(total_actual),
                "cost_tracking_not_started_count": not_started_tracking_count,
                "confirmed_zero_spend_count": confirmed_zero_count,
                "recorded_spend_count": recorded_spend_count,
                "over_budget_count": over_budget_count,
            },
            "projects": items,
        }

    @router.get("/plans/{proj_id}/snapshots")
    def list_project_snapshots(proj_id: int, _user: dict = Depends(require_management)):
        conn = get_connection()
        try:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM project WHERE proj_id = %s", (proj_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Project not found")
            available, rows = snapshot_service.get_project_snapshots(conn, proj_id)
            return {
                "proj_id": proj_id,
                "snapshots_available": available,
                "thresholds": {
                    "cpi_warn": str(portfolio_config.CPI_WARN_THRESHOLD),
                    "spi_warn": str(portfolio_config.SPI_WARN_THRESHOLD),
                },
                "snapshots": rows,
            }
        finally:
            conn.close()

    @router.get("/workload")
    def get_team_workload(_user: dict = Depends(require_management)):
        conn = get_connection()
        try:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass('public.project_assignments') IS NOT NULL")
                if not cur.fetchone()[0]:
                    return {
                        "workload_available": False,
                        "date_filtering_supported": False,
                        "counted_project_statuses": ["Active", "Not planned"],
                        "upcoming_statuses": ["Not Started", "On Hold"],
                        "summary": None,
                        "employees": [],
                    }

                cur.execute(
                    """
                    SELECT id, name, department
                    FROM employees
                    WHERE is_active IS TRUE
                    ORDER BY name, id
                    """
                )
                emp_rows = cur.fetchall()

                cur.execute(
                    """
                    SELECT pa.employee_id, pa.proj_id, p.proj_name, pa.role,
                           pa.allocation_pct, COALESCE(pl.status, 'Not planned') AS project_status
                    FROM project_assignments pa
                    JOIN employees e ON e.id = pa.employee_id AND e.is_active IS TRUE
                    JOIN project p ON p.proj_id = pa.proj_id
                    LEFT JOIN project_plans pl ON pl.proj_id = pa.proj_id
                    ORDER BY p.proj_name, pa.id
                    """
                )
                asg_rows = cur.fetchall()
        finally:
            conn.close()

        asg_by_emp: dict[int, list[dict]] = {}
        for emp_id, proj_id, proj_name, role, alloc_pct, proj_status in asg_rows:
            asg_by_emp.setdefault(emp_id, []).append(
                {
                    "proj_id": proj_id,
                    "proj_name": proj_name,
                    "role": role,
                    "allocation_pct": alloc_pct,
                    "project_status": proj_status,
                }
            )

        current_statuses = {"Active", "Not planned"}
        upcoming_statuses = {"Not Started", "On Hold"}

        summary = {
            "active_employees": len(emp_rows),
            "free_count": 0,
            "partly_allocated_count": 0,
            "full_count": 0,
            "overloaded_count": 0,
            "not_reported_count": 0,
        }
        employees_out = []

        for emp_id, name, department in emp_rows:
            items = asg_by_emp.get(emp_id, [])
            cur_items = [x for x in items if x["project_status"] in current_statuses]
            upc_items = [x for x in items if x["project_status"] in upcoming_statuses]

            has_null_cur = any(x["allocation_pct"] is None for x in cur_items)
            if has_null_cur:
                total_alloc = None
                band = "Not reported"
                summary["not_reported_count"] += 1
            else:
                total_alloc = sum(x["allocation_pct"] for x in cur_items)
                if total_alloc == 0:
                    band = "Free"
                    summary["free_count"] += 1
                elif total_alloc < 100:
                    band = "Partly allocated"
                    summary["partly_allocated_count"] += 1
                elif total_alloc == 100:
                    band = "Full"
                    summary["full_count"] += 1
                else:
                    band = "Overloaded"
                    summary["overloaded_count"] += 1

            has_null_upc = any(x["allocation_pct"] is None for x in upc_items)
            upcoming_alloc = None if has_null_upc else sum(x["allocation_pct"] for x in upc_items)

            employees_out.append(
                {
                    "employee_id": emp_id,
                    "name": name,
                    "department": department,
                    "total_allocation_pct": total_alloc,
                    "upcoming_or_on_hold_pct": upcoming_alloc,
                    "band": band,
                    "assignment_count": len(cur_items),
                    "upcoming_assignment_count": len(upc_items),
                    "assignments": cur_items,
                    "upcoming_assignments": upc_items,
                }
            )

        return {
            "workload_available": True,
            "date_filtering_supported": False,
            "counted_project_statuses": ["Active", "Not planned"],
            "upcoming_statuses": ["Not Started", "On Hold"],
            "summary": summary,
            "employees": employees_out,
        }

    @router.get("/risks")
    def list_risks(_user: dict = Depends(require_management)):
        conn = get_connection()
        try:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT r.proj_id, p.proj_name, r.risk_id, r.title,
                           r.severity, r.likelihood, r.status, r.mitigation
                    FROM project_risks r
                    JOIN project p ON p.proj_id = r.proj_id
                    ORDER BY
                        CASE r.severity
                            WHEN 'Critical' THEN 0
                            WHEN 'High' THEN 1
                            WHEN 'Medium' THEN 2
                            ELSE 3
                        END,
                        CASE r.likelihood
                            WHEN 'High' THEN 0
                            WHEN 'Medium' THEN 1
                            ELSE 2
                        END,
                        p.proj_name,
                        r.risk_id
                    """
                )
                rows = cur.fetchall()
        finally:
            conn.close()

        return {
            "risks": [
                {
                    "proj_id": r[0],
                    "proj_name": r[1],
                    "risk_id": r[2],
                    "title": r[3],
                    "severity": r[4],
                    "likelihood": r[5],
                    "status": r[6],
                    "mitigation": r[7],
                }
                for r in rows
            ]
        }

    return router
