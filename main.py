
import psycopg

from fastapi import FastAPI, HTTPException, Depends
from fastapi.responses import FileResponse
from fastapi.security import (
    OAuth2PasswordRequestForm,
    OAuth2PasswordBearer
)

from models import Employee, EmployeeUpdate, Project, UserRegister
from database import get_connection

from auth import (
    hash_password,
    verify_password,
    create_access_token,
    verify_access_token
)


app = FastAPI()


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
            SELECT id, username, email, is_active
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
            "email": user[2]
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

    


# ==================================================
# 1. USER REGISTRATION
# ==================================================

@app.post("/auth/register", status_code=201)
def register_user(user: UserRegister):

    conn = get_connection()
    cursor = conn.cursor()

    try:

        # Check existing username or email
        cursor.execute(
            """
            SELECT id
            FROM users
            WHERE username = %s OR email = %s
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
    form_data: OAuth2PasswordRequestForm = Depends()
):

    conn = get_connection()
    cursor = conn.cursor()

    try:

        # Find user using username or email
        cursor.execute(
            """
            SELECT id, username, email, password_hash, is_active
            FROM users
            WHERE username = %s OR email = %s
            """,
            (form_data.username, form_data.username)
        )

        user = cursor.fetchone()

        if user is None:
            raise HTTPException(
                status_code=401,
                detail="Invalid username/email or password",
                headers={"WWW-Authenticate": "Bearer"}
            )

        # Check account status
        if not user[4]:
            raise HTTPException(
                status_code=403,
                detail="Account is inactive"
            )

        # Verify password
        if not verify_password(
            form_data.password,
            user[3]
        ):
            raise HTTPException(
                status_code=401,
                detail="Invalid username/email or password",
                headers={"WWW-Authenticate": "Bearer"}
            )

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
            "SELECT * FROM employees"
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
            WHERE id = %s
            RETURNING id
            """,
            values
        )

        updated_employee = cursor.fetchone()

        if updated_employee is None:
            raise HTTPException(
                status_code=404,
                detail="Employee not found"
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

@app.get("/projects/reports")
def get_project_report(
    proj_name: str | None = None,
    current_user: dict = Depends(get_current_user)
):

    conn = get_connection()
    cursor = conn.cursor()

    try:
        query = """
            SELECT
                p.proj_id,
                p.proj_name,
                p.emp_id,
                e.name AS emp_name,
                e.department,
                p.is_active AS project_status
            FROM project p
            LEFT JOIN employees e
            ON p.emp_id = e.id
        """

        if proj_name:
            query += " WHERE p.proj_name ILIKE %s"

            cursor.execute(
                query,
                (f"%{proj_name}%",)
            )

        else:
            cursor.execute(query)

        projects = cursor.fetchall()

        return {
            "projects": projects
        }

    finally:
        cursor.close()
        conn.close()
