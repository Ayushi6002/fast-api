from typing import Annotated

from pydantic import (
    BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator
)

MAX_INT = 2_147_483_647  # largest value of a PostgreSQL INTEGER

# Trimmed, not empty, at most 100 characters, no NUL byte.
# Change 100 if your table columns have a different size.
Text = Annotated[str, StringConstraints(
    strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00]+$"
)]

# strict=True: true, "100" and 10.5 are not accepted as numbers
PositiveInt = Annotated[int, Field(strict=True, gt=0, le=MAX_INT)]


class Employee(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Text
    department: Text
    salary: PositiveInt
    is_active: bool = True


class EmployeeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Text | None = None
    department: Text | None = None
    salary: PositiveInt | None = None


class Project(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proj_name: Text
    emp_id: PositiveInt | None = None
    is_active: bool = True


class UserRegister(BaseModel):
    # Letters, numbers, dot, underscore, hyphen. No spaces and no "@".
    username: str = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9_.-]+$")
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def lowercase_email(cls, value: str) -> str:
        return value.lower()


class ProjectReportItem(BaseModel):
    project_id: int
    project_name: str
    employee_id: int | None = None
    employee_name: str | None = None
    department: str | None = None
    project_active: bool


class ProjectReportResponse(BaseModel):
    total: int
    projects: list[ProjectReportItem]


class EmployeeProjectItem(BaseModel):
    project_id: int
    project_name: str
    project_status: bool


class EmployeeProjectSummary(BaseModel):
    total_projects: int
    active_projects: int
    inactive_projects: int


class EmployeeProjectsCard(BaseModel):
    emp_id: int
    emp_name: str
    department: str
    employee_active: bool
    summary: EmployeeProjectSummary
    projects: list[EmployeeProjectItem]


class EmployeeProjectsReportResponse(BaseModel):
    generated_at: str
    total_employees: int
    employees: list[EmployeeProjectsCard]
