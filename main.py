from contextlib import asynccontextmanager
import json
import logging
import re
import time
import uuid

import psycopg

from fastapi import FastAPI, HTTPException, Depends, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import (
    OAuth2PasswordRequestForm,
    OAuth2PasswordBearer
)
from datetime import datetime, timezone
from fastapi import FastAPI, HTTPException, Depends, Request, Query
from models import (
    Employee,
    EmployeeProjectsReportResponse,
    EmployeeUpdate,
    Project,
    ProjectReportResponse,
    UserRegister,
)
from database import close_pool, get_connection
from analytics import build_router
from portfolio import build_router as build_portfolio_router
from executive import build_router as build_executive_router
from actions import build_router as build_actions_router
from assistant import build_router as build_assistant_router

from auth import (
    hash_password,
    verify_password,
    create_access_token,
    verify_access_token
)

_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class _JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("request_id", "method", "path", "status_code", "exc_type"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = val
        return json.dumps(payload)


def _configure_logging() -> logging.Logger:
    logger = logging.getLogger("app")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(_JsonLogFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


app_logger = _configure_logging()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        yield
    finally:
        close_pool()


app = FastAPI(lifespan=lifespan)


@app.middleware("http")
async def request_id_and_error_logging_middleware(request: Request, call_next):
    incoming_id = request.headers.get("X-Request-ID", "")
    request_id = incoming_id if _SAFE_REQUEST_ID.match(incoming_id) else uuid.uuid4().hex
    request.state.request_id = request_id
    try:
        response = await call_next(request)
    except Exception as exc:
        # Never log headers, Authorization tokens, cookies, or request bodies.
        app_logger.error(
            "Unhandled server error",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": 500,
                "exc_type": type(exc).__name__,
            },
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error", "request_id": request_id},
            headers={"X-Request-ID": request_id},
        )
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", uuid.uuid4().hex)
    app_logger.error(
        "Unhandled server error",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status_code": 500,
            "exc_type": type(exc).__name__,
        },
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "request_id": request_id},
        headers={"X-Request-ID": request_id},
    )


# ==================================================
# LOGIN RATE LIMIT (kept in memory, resets on restart)
# ==================================================

MAX_FAILED_LOGINS = 5
LOCK_SECONDS = 300
failed_logins: dict = {}


# ==================================================
# OAUTH2 CONFIGURATION
# ==================================================

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/auth/login"
)


# ==================================================
# AUTHENTICATION - VERIFY CURRENT USER
# ==================================================

def get_current_user(token: str = Depends(oauth2_scheme)):

    # 1. Verify JWT
    payload = verify_access_token(token)

    if payload is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"}
        )

    # 2. Extract user ID
    user_id = payload.get("sub")

    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid token payload"
        )

    try:
        user_id = int(user_id)
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=401,
            detail="Invalid user ID in token"
        )

    # 3. Check user in PostgreSQL
    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(
            """
            SELECT id, username, email, is_active, role
            FROM users
            WHERE id = %s
            """,
            (user_id,)
        )

        user = cursor.fetchone()

        if user is None or not user[3]:
            raise HTTPException(
                status_code=401,
                detail="User not found or inactive"
            )

        return {
            "id": user[0],
            "username": user[1],
            "email": user[2],
            "role": user[4],
        }

    finally:
        cursor.close()
        conn.close()


# ==================================================
# HOME - FRONTEND
# ==================================================

@app.get("/")
def home():
    return FileResponse("employee_ui.html")


@app.get("/health/db")
def db_health(current_user: dict = Depends(get_current_user)):
    """Safe diagnostic returning active database name and portfolio schema readiness."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        conn.read_only = True
        cursor.execute(
            "SELECT current_database(), to_regclass('public.project_plans') IS NOT NULL"
        )
        row = cursor.fetchone()
        return {
            "database": row[0],
            "portfolio_schema_ready": bool(row[1]),
        }
    finally:
        cursor.close()
        conn.close()



# ==================================================
# GET DEACTIVATED EMPLOYEES
# ==================================================

@app.get("/employees/deactivated")
def get_deactivated_employees(
    current_user: dict = Depends(get_current_user)
):
    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            SELECT id, name, department, salary, is_active
            FROM employees
            WHERE is_active = FALSE
            ORDER BY id
        """)

        rows = cursor.fetchall()

        employees = [
            {
                "id": row[0],
                "name": row[1],
                "department": row[2],
                "salary": row[3],
                "is_active": row[4]
            }
            for row in rows
        ]

        return {"employees": employees}

    finally:
        cursor.close()
        conn.close()


# ==================================================
# REACTIVATE EMPLOYEE
# ==================================================

@app.post("/employees/reactivate/{employee_id}")
def reactivate_employee(
    employee_id: int,
    current_user: dict = Depends(get_current_user)
):
    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            UPDATE employees
            SET is_active = TRUE
            WHERE id = %s AND is_active = FALSE
            RETURNING id, name, department
        """, (employee_id,))

        employee = cursor.fetchone()

        if employee is None:
            raise HTTPException(
                status_code=404,
                detail="Deactivated employee not found"
            )

        conn.commit()

        return {
            "message": "Employee reactivated successfully",
            "employee_id": employee[0],
            "name": employee[1],
            "department": employee[2]
        }

    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()
        conn.close()

    


def require_admin(current_user: dict = Depends(get_current_user)):
    if current_user.get("role") != "admin":
        raise HTTPException(
            status_code=403,
            detail="Admin access required"
        )
    return current_user


# ==================================================
# 1. USER REGISTRATION (ADMIN ONLY)
# ==================================================

@app.post("/auth/register", status_code=201)
def register_user(
    user: UserRegister,
    _admin: dict = Depends(require_admin),
):

    conn = get_connection()
    cursor = conn.cursor()

    try:

        # Check existing username or email
        cursor.execute(
            """
            SELECT id
            FROM users
            WHERE username = %s OR LOWER(email) = %s
            """,
            (user.username, user.email)
        )

        existing_user = cursor.fetchone()

        if existing_user:
            raise HTTPException(
                status_code=409,
                detail="Username or email already registered"
            )

        # Hash password
        hashed_password = hash_password(user.password)

        # Insert new user
        cursor.execute(
            """
            INSERT INTO users (username, email, password_hash)
            VALUES (%s, %s, %s)
            RETURNING id, username, email
            """,
            (
                user.username,
                user.email,
                hashed_password
            )
        )

        new_user = cursor.fetchone()

        conn.commit()

        return {
            "message": "User registered successfully",
            "user": {
                "id": new_user[0],
                "username": new_user[1],
                "email": new_user[2]
            }
        }

    except psycopg.errors.UniqueViolation:
        conn.rollback()

        raise HTTPException(
            status_code=409,
            detail="Username or email already registered"
        )

    finally:
        cursor.close()
        conn.close()


# ==================================================
# 2. USER LOGIN
# ==================================================

@app.post("/auth/login")
def login_user(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends()
):

    identifier = form_data.username

    if "\x00" in identifier or len(form_data.password) > 128:
        raise HTTPException(status_code=422, detail="Invalid input")

    # Block after too many wrong attempts from the same computer
    client_ip = request.client.host if request.client else "unknown"
    key = (client_ip, identifier.lower())
    now = time.monotonic()
    recent = [t for t in failed_logins.get(key, []) if now - t < LOCK_SECONDS]

    if len(recent) >= MAX_FAILED_LOGINS:
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Try again in 5 minutes."
        )

    conn = get_connection()
    cursor = conn.cursor()

    try:

        # An "@" means email; otherwise it is a username
        if "@" in identifier:
            condition = "LOWER(email) = LOWER(%s)"
        else:
            condition = "username = %s"

        cursor.execute(
            f"""
            SELECT id, username, email, password_hash, is_active
            FROM users
            WHERE {condition}
            """,
            (identifier,)
        )

        user = cursor.fetchone()

        # Check the password BEFORE revealing anything about the account
        if user is None or not verify_password(form_data.password, user[3]):
            failed_logins[key] = recent + [now]
            raise HTTPException(
                status_code=401,
                detail="Invalid username/email or password",
                headers={"WWW-Authenticate": "Bearer"}
            )

        if not user[4]:
            raise HTTPException(
                status_code=403,
                detail="Account is inactive"
            )

        failed_logins.pop(key, None)

        # Generate JWT
        access_token = create_access_token(
            data={"sub": str(user[0])}
        )

        return {
            "access_token": access_token,
            "token_type": "bearer"
        }

    finally:
        cursor.close()
        conn.close()


# ==================================================
# 3. GET CURRENT USER PROFILE
# ==================================================

@app.get("/auth/me")
def get_my_profile(
    current_user: dict = Depends(get_current_user)
):
    return current_user


# ==================================================
# 4. CREATE EMPLOYEE
# PROTECTED API
# ==================================================

@app.post("/employees")
def create_employee(
    employee: Employee,
    current_user: dict = Depends(get_current_user)
):

    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(
            """
            INSERT INTO employees (name, department, salary, is_active)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (
                employee.name,
                employee.department,
                employee.salary,
                employee.is_active
            )
        )

        new_employee_id = cursor.fetchone()[0]

        conn.commit()

        return {
            "message": "Employee added successfully",
            "employee_id": new_employee_id
        }

    finally:
        cursor.close()
        conn.close()


# ==================================================
# 5. GET ALL EMPLOYEES
# PROTECTED API
# ==================================================

@app.get("/employees")
def get_employees(
    current_user: dict = Depends(get_current_user)
):

    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(
            "SELECT id, name, department, salary, is_active FROM employees ORDER BY id"
        )

        employees = cursor.fetchall()

        return {
            "employees": employees
        }

    finally:
        cursor.close()
        conn.close()


# ==================================================
# 6. UPDATE EMPLOYEE
# POST METHOD AS REQUIRED
# PROTECTED API
# ==================================================

@app.post("/employees/update/{employee_id}")
def update_employee(
    employee_id: int,
    employee: EmployeeUpdate,
    current_user: dict = Depends(get_current_user)
):

    # Get only fields provided by the client
    update_data = employee.model_dump(
        exclude_unset=True,
        exclude_none=True)

    if not update_data:
        raise HTTPException(
            status_code=400,
            detail="No fields provided to update"
        )

    # Allow only specific columns
    allowed_fields = {"name", "department", "salary"}

    if not set(update_data).issubset(allowed_fields):
        raise HTTPException(
            status_code=400,
            detail="Invalid field in request"
        )

    # Build SQL update statement
    set_clause = ", ".join(
        f"{field} = %s" for field in update_data
    )

    values = list(update_data.values()) + [employee_id]

    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(
            f"""
            UPDATE employees
            SET {set_clause}
            WHERE id = %s AND is_active = TRUE
            RETURNING id
            """,
            values
        )

        updated_employee = cursor.fetchone()

        if updated_employee is None:
            raise HTTPException(
                status_code=404,
                detail="Active employee not found"
            )

        conn.commit()

        return {
            "message": "Employee updated successfully",
            "employee_id": updated_employee[0],
            "updated_fields": list(update_data.keys())
        }

    finally:
        cursor.close()
        conn.close()


# ==================================================
# 7. DEACTIVATE EMPLOYEE
# SOFT DELETE
# PROTECTED API
# ==================================================

@app.post("/employees/deactivate/{employee_id}")
def deactivate_employee(
    employee_id: int,
    current_user: dict = Depends(get_current_user)
):

    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(
            """
            UPDATE employees
            SET is_active = FALSE
            WHERE id = %s AND is_active = TRUE
            RETURNING id
            """,
            (employee_id,)
        )

        updated_employee = cursor.fetchone()

        if updated_employee is None:
            raise HTTPException(
                status_code=404,
                detail="Employee not found or already inactive"
            )

        conn.commit()

        return {
            "message": "Employee deactivated successfully",
            "employee_id": updated_employee[0]
        }

    finally:
        cursor.close()
        conn.close()


# ==================================================
# 8. CREATE PROJECT
# PROTECTED API
# ==================================================

@app.post("/projects")
def create_project(
    project: Project,
    current_user: dict = Depends(get_current_user)
):

    conn = get_connection()
    cursor = conn.cursor()

    try:
        if project.emp_id is not None:
            cursor.execute(
                """
                SELECT id FROM employees
                WHERE id = %s AND is_active = TRUE
                FOR SHARE
                """,
                (project.emp_id,)
            )

            if cursor.fetchone() is None:
                raise HTTPException(
                    status_code=404,
                    detail="Active employee not found"
                )

        cursor.execute(
            """
            INSERT INTO project (proj_name, emp_id, is_active)
            VALUES (%s, %s, %s)
            RETURNING proj_id
            """,
            (
                project.proj_name,
                project.emp_id,
                project.is_active
            )
        )

        new_project_id = cursor.fetchone()[0]

        conn.commit()

        return {
            "message": "Project created successfully",
            "project_id": new_project_id
        }

    finally:
        cursor.close()
        conn.close()


# ==================================================
# 9. PROJECT REPORT
# OPTIONAL PROJECT NAME FILTER
# PROTECTED API
# ==================================================

@app.get("/projects/reports", response_model=ProjectReportResponse)
def get_project_report(
    proj_name: str | None = None,
    current_user: dict = Depends(get_current_user)
):
    if proj_name and "\x00" in proj_name:
        raise HTTPException(status_code=422, detail="Invalid project name")

    query = """
        SELECT
            p.proj_id,
            p.proj_name,
            p.emp_id,
            e.name        AS emp_name,
            e.department,
            p.is_active   AS project_status
        FROM project p
        LEFT JOIN employees e ON p.emp_id = e.id
    """
    params = ()

    if proj_name:
        safe_name = (
            proj_name.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        query += " WHERE p.proj_name ILIKE %s"
        params = (f"%{safe_name}%",)

    query += " ORDER BY p.proj_id"

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(query, params)
        rows = cursor.fetchall()

        projects = [
            {
                "project_id": r[0],
                "project_name": r[1],
                "employee_id": r[2],
                "employee_name": r[3],      # None if no employee assigned
                "department": r[4],
                "project_active": r[5],
            }
            for r in rows
        ]

        return {"total": len(projects), "projects": projects}
    finally:
        cursor.close()
        conn.close()

# ==================================================
# 10. EMPLOYEE PROJECT REPORT (by employee id and/or name)
# PROTECTED API
# ==================================================

def escape_like(value: str) -> str:
    # Treat %, _ and \ as ordinary characters in ILIKE
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@app.get("/reports/employee-projects", response_model=EmployeeProjectsReportResponse)
def employee_project_report(
    emp_id: int | None = Query(default=None, gt=0, le=2_147_483_647),
    name: str | None = None,
    current_user: dict = Depends(get_current_user)
):
    name = name.strip() if name else None

    if emp_id is None and not name:
        raise HTTPException(
            status_code=400,
            detail="Provide emp_id or name"
        )

    if name and "\x00" in name:
        raise HTTPException(status_code=422, detail="Invalid name")

    conditions, params = [], []

    if emp_id is not None:
        conditions.append("e.id = %s")
        params.append(emp_id)

    if name:
        conditions.append("e.name ILIKE %s")
        params.append(f"%{escape_like(name)}%")

    # conditions only contains the fixed strings above, values go in params
    query = f"""
        SELECT
            e.id, e.name, e.department, e.is_active,
            p.proj_id, p.proj_name, p.is_active
        FROM employees e
        LEFT JOIN project p ON p.emp_id = e.id
        WHERE {" AND ".join(conditions)}
        ORDER BY e.id, p.proj_id
    """

    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(query, params)
        rows = cursor.fetchall()
    finally:
        cursor.close()
        conn.close()

    if not rows:
        raise HTTPException(status_code=404, detail="Employee not found")

    employees = {}

    for r in rows:
        emp = employees.setdefault(r[0], {
            "emp_id": r[0],
            "emp_name": r[1],
            "department": r[2],
            "employee_active": r[3],
            "projects": []
        })

        if r[4] is not None:  # employee may have no project
            emp["projects"].append({
                "project_id": r[4],
                "project_name": r[5],
                "project_status": r[6]
            })

    for emp in employees.values():
        total = len(emp["projects"])
        active = sum(1 for p in emp["projects"] if p["project_status"])

        emp["summary"] = {
            "total_projects": total,
            "active_projects": active,
            "inactive_projects": total - active
        }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_employees": len(employees),
        "employees": list(employees.values())
    }


# ==================================================
# 11. COMPANY OVERALL REPORT (all employees + totals)
# PROTECTED API
# ==================================================

@app.get("/reports/overall")
def overall_report(
    current_user: dict = Depends(get_current_user)
):
    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            SELECT
                e.id, e.name, e.department, e.is_active,
                COUNT(p.proj_id) AS total_projects,
                COUNT(p.proj_id) FILTER (WHERE p.is_active) AS active_projects
            FROM employees e
            LEFT JOIN project p ON p.emp_id = e.id
            GROUP BY e.id
            ORDER BY e.id
        """)
        rows = cursor.fetchall()

        cursor.execute("SELECT COUNT(*) FROM project WHERE emp_id IS NULL")
        unassigned = cursor.fetchone()[0]

    finally:
        cursor.close()
        conn.close()

    employees = [
        {
            "emp_id": r[0],
            "emp_name": r[1],
            "department": r[2],
            "employee_active": r[3],
            "total_projects": r[4],
            "active_projects": r[5],
            "inactive_projects": r[4] - r[5]
        }
        for r in rows
    ]

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "company_summary": {
            "total_employees": len(employees),
            "employees_with_projects": sum(1 for e in employees if e["total_projects"] > 0),
            "employees_without_projects": sum(1 for e in employees if e["total_projects"] == 0),
            "total_assigned_projects": sum(e["total_projects"] for e in employees),
            "unassigned_projects": unassigned
        },
        "employees": employees
    }
# ==================================================
# DELETE EMPLOYEE (PERMANENT) - PROTECTED
# ==================================================

@app.delete("/employees/{id}")
def delete_employee(
    id: int,
    current_user: dict = Depends(get_current_user)
):

    conn = get_connection()
    cursor = conn.cursor()

    try:
        # Keep their projects, but remove the assignment
        cursor.execute(
            "UPDATE project SET emp_id = NULL WHERE emp_id = %s",
            (id,)
        )

        cursor.execute(
            "DELETE FROM employees WHERE id = %s RETURNING id",
            (id,)
        )

        if cursor.fetchone() is None:
            raise HTTPException(
                status_code=404,
                detail="Employee not found"
            )

        conn.commit()

        return {
            "message": "Employee deleted successfully",
            "employee_id": id
        }

    except HTTPException:
        conn.rollback()
        raise

    except psycopg.Error:
        conn.rollback()
        raise HTTPException(
            status_code=500,
            detail="Database error"
        )

    finally:
        cursor.close()
        conn.close()


app.include_router(build_router(get_current_user, lambda: get_connection()))


app.include_router(build_portfolio_router(get_current_user, lambda: get_connection()))


app.include_router(build_executive_router(get_current_user, lambda: get_connection()))


app.include_router(build_actions_router(get_current_user, lambda: get_connection()))


app.include_router(build_assistant_router(get_current_user, lambda: get_connection()))
