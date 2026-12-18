from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Query
import pandas as pd

from analytics_engine import EMP_COLS, PROJ_COLS, compute_analytics


def _compute_analytics(
    emp_rows: list[tuple],
    proj_rows: list[tuple],
    overload_threshold: int = 3,
    department_filter: str | None = None,
) -> dict:
    emp_df = pd.DataFrame(emp_rows, columns=EMP_COLS)
    proj_df = pd.DataFrame(proj_rows, columns=PROJ_COLS)
    try:
        return compute_analytics(
            emp_df,
            proj_df,
            overload_threshold=overload_threshold,
            department_filter=department_filter,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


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
