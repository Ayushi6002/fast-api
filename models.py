from pydantic import BaseModel, Field, EmailStr


class Employee(BaseModel):
    name: str
    department: str
    salary: int
    is_active: bool = True


class EmployeeUpdate(BaseModel):
    name: str | None = None
    department: str | None = None
    salary: int | None = Field(default=None, gt=0)


class Project(BaseModel):
    proj_name: str
    emp_id: int | None = None
    is_active: bool = True


class UserRegister(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    email: EmailStr
    password: str = Field(min_length=8)