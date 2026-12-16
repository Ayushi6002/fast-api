
from fastapi import FastAPI, HTTPException

from models import Employee, EmployeeUpdate, Project
from database import get_connection

from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)




# --------------------------------------------------
# 1. CREATE EMPLOYEE
# --------------------------------------------------
@app.get("/")
def home():
    return FileResponse("employee_ui.html")
@app.post("/employees")
def create_employee(employee: Employee):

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


# --------------------------------------------------
# 2. GET ALL EMPLOYEES
# --------------------------------------------------

@app.get("/employees")
def get_employees():

    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("SELECT * FROM employees")

        employees = cursor.fetchall()

        return {"employees": employees}

    finally:
        cursor.close()
        conn.close()


# --------------------------------------------------
# 3. UPDATE EMPLOYEE
# --------------------------------------------------

@app.patch("/employees/{employee_id}")
def update_employee(employee_id: int, employee: EmployeeUpdate):

    # Sirf wahi fields jo client ne bheje
    update_data = employee.model_dump(exclude_unset=True)

    if not update_data:
        raise HTTPException(
            status_code=400,
            detail="No fields provided to update"
        )

    # Safety: sirf allowed columns hi query mein jaaye
    allowed_fields = {"name", "department", "salary"}
    if not set(update_data).issubset(allowed_fields):
        raise HTTPException(status_code=400, detail="Invalid field in request")

    # "name = %s, salary = %s" jaisa string banao
    set_clause = ", ".join(f"{field} = %s" for field in update_data)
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
# --------------------------------------------------
# 4. SOFT DELETE / DEACTIVATE EMPLOYEE
# --------------------------------------------------

@app.post("/employees/deactivate/{employee_id}")
def deactivate_employee(employee_id: int):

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


# --------------------------------------------------
# 5. CREATE PROJECT
# --------------------------------------------------

@app.post("/projects")
def create_project(project: Project):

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


# --------------------------------------------------
# 6. PROJECT REPORT WITH OPTIONAL FILTER
# --------------------------------------------------

@app.get("/projects/reports")
def get_project_report(proj_name: str | None = None):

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

        return {"projects": projects}

    finally:
        cursor.close()
        conn.close()
