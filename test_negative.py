
import uuid
import pytest

from fastapi.testclient import TestClient
from main import app


client = TestClient(app)


# --------------------------------------------------
# TEST DATA
# --------------------------------------------------

RUN_ID = uuid.uuid4().hex[:10]

USERNAME = f"negative_test_{RUN_ID}"
EMAIL = f"negative_{RUN_ID}@example.com"
PASSWORD = "TestPassword@123"


# --------------------------------------------------
# FIXTURE: CREATE A TEST USER AND GET JWT
# --------------------------------------------------

@pytest.fixture(scope="module")
def test_user():
    """
    Creates a unique user for this test run
    and obtains an access token.
    """

    registration_data = {
        "username": USERNAME,
        "email": EMAIL,
        "password": PASSWORD
    }

    response = client.post(
        "/auth/register",
        json=registration_data
    )

    assert response.status_code == 201, (
        f"Test user registration failed: {response.text}"
    )

    login_response = client.post(
        "/auth/login",
        data={
            "username": USERNAME,
            "password": PASSWORD
        }
    )

    assert login_response.status_code == 200

    token = login_response.json()["access_token"]

    return {
        "token": token,
        "headers": {
            "Authorization": f"Bearer {token}"
        }
    }


# ==================================================
# 1. REGISTRATION NEGATIVE TESTS
# ==================================================

@pytest.mark.parametrize(
    "payload",
    [
        {
            "username": "ab",
            "email": "valid@example.com",
            "password": "Password@123"
        },
        {
            "username": "validuser",
            "email": "invalid-email",
            "password": "Password@123"
        },
        {
            "username": "validuser",
            "email": "valid@example.com",
            "password": "short"
        },
        {
            "username": "",
            "email": "valid@example.com",
            "password": "Password@123"
        },
        {
            "username": "validuser"
        },
        {
            "email": "valid@example.com",
            "password": "Password@123"
        }
    ]
)
def test_invalid_registration(payload):

    response = client.post(
        "/auth/register",
        json=payload
    )

    assert response.status_code == 422


def test_duplicate_username(test_user):

    response = client.post(
        "/auth/register",
        json={
            "username": USERNAME,
            "email": f"another_{RUN_ID}@example.com",
            "password": PASSWORD
        }
    )

    assert response.status_code == 409


def test_duplicate_email(test_user):

    response = client.post(
        "/auth/register",
        json={
            "username": f"another_{RUN_ID}",
            "email": EMAIL,
            "password": PASSWORD
        }
    )

    assert response.status_code == 409


# ==================================================
# 2. LOGIN NEGATIVE TESTS
# ==================================================

def test_login_wrong_password():

    response = client.post(
        "/auth/login",
        data={
            "username": USERNAME,
            "password": "WrongPassword@123"
        }
    )

    assert response.status_code == 401


def test_login_nonexistent_user():

    response = client.post(
        "/auth/login",
        data={
            "username": f"missing_{RUN_ID}",
            "password": PASSWORD
        }
    )

    assert response.status_code == 401


def test_login_missing_password():

    response = client.post(
        "/auth/login",
        data={
            "username": USERNAME
        }
    )

    assert response.status_code == 422


def test_login_missing_username():

    response = client.post(
        "/auth/login",
        data={
            "password": PASSWORD
        }
    )

    assert response.status_code == 422


# ==================================================
# 3. JWT AUTHENTICATION NEGATIVE TESTS
# ==================================================

def test_access_without_token():

    response = client.get("/auth/me")

    assert response.status_code == 401


def test_access_with_invalid_token():

    response = client.get(
        "/auth/me",
        headers={
            "Authorization": "Bearer invalid.token.value"
        }
    )

    assert response.status_code == 401


def test_access_with_malformed_authorization_header():

    response = client.get(
        "/auth/me",
        headers={
            "Authorization": "InvalidHeader"
        }
    )

    assert response.status_code == 401


def test_access_with_empty_bearer_token():

    response = client.get(
        "/auth/me",
        headers={
            "Authorization": "Bearer "
        }
    )

    assert response.status_code == 401


def test_protected_endpoints_without_token():

    protected_requests = [
        ("GET", "/employees"),
        ("GET", "/employees/deactivated"),
        ("POST", "/employees"),
        ("POST", "/employees/update/1"),
        ("POST", "/employees/deactivate/1"),
        ("POST", "/employees/reactivate/1"),
        ("POST", "/projects"),
        ("GET", "/projects/reports")
    ]

    for method, endpoint in protected_requests:

        response = client.request(
            method,
            endpoint
        )

        assert response.status_code == 401, (
            f"{method} {endpoint} was accessible "
            f"without authentication. "
            f"Received {response.status_code}"
        )


# ==================================================
# 4. EMPLOYEE CREATION NEGATIVE TESTS
# ==================================================

def test_create_employee_missing_name(test_user):

    response = client.post(
        "/employees",
        headers=test_user["headers"],
        json={
            "department": "IT",
            "salary": 50000
        }
    )

    assert response.status_code == 422


def test_create_employee_missing_department(test_user):

    response = client.post(
        "/employees",
        headers=test_user["headers"],
        json={
            "name": "Negative Test Employee",
            "salary": 50000
        }
    )

    assert response.status_code == 422


def test_create_employee_missing_salary(test_user):

    response = client.post(
        "/employees",
        headers=test_user["headers"],
        json={
            "name": "Negative Test Employee",
            "department": "IT"
        }
    )

    assert response.status_code == 422


def test_create_employee_invalid_salary_type(test_user):

    response = client.post(
        "/employees",
        headers=test_user["headers"],
        json={
            "name": "Negative Test Employee",
            "department": "IT",
            "salary": "not-a-number"
        }
    )

    assert response.status_code == 422


def test_create_employee_invalid_boolean(test_user):

    response = client.post(
        "/employees",
        headers=test_user["headers"],
        json={
            "name": "Negative Test Employee",
            "department": "IT",
            "salary": 50000,
            "is_active": "not-a-boolean"
        }
    )

    assert response.status_code == 422


# ==================================================
# 5. EMPLOYEE UPDATE NEGATIVE TESTS
# ==================================================

def test_update_employee_empty_body(test_user):

    response = client.post(
        "/employees/update/1",
        headers=test_user["headers"],
        json={}
    )

    assert response.status_code == 400


def test_update_employee_nonexistent_id(test_user):

    response = client.post(
        "/employees/update/999999999",
        headers=test_user["headers"],
        json={
            "name": "Updated Name"
        }
    )

    assert response.status_code == 404


def test_update_employee_invalid_id(test_user):

    response = client.post(
        "/employees/update/invalid-id",
        headers=test_user["headers"],
        json={
            "name": "Updated Name"
        }
    )

    assert response.status_code == 422


def test_update_employee_invalid_salary_type(test_user):

    response = client.post(
        "/employees/update/1",
        headers=test_user["headers"],
        json={
            "salary": "invalid"
        }
    )

    assert response.status_code == 422


# ==================================================
# 6. EMPLOYEE DEACTIVATION NEGATIVE TESTS
# ==================================================

def test_deactivate_nonexistent_employee(test_user):

    response = client.post(
        "/employees/deactivate/999999999",
        headers=test_user["headers"]
    )

    assert response.status_code == 404


def test_deactivate_invalid_employee_id(test_user):

    response = client.post(
        "/employees/deactivate/invalid",
        headers=test_user["headers"]
    )

    assert response.status_code == 422


# ==================================================
# 7. EMPLOYEE REACTIVATION NEGATIVE TESTS
# ==================================================

def test_reactivate_nonexistent_employee(test_user):

    response = client.post(
        "/employees/reactivate/999999999",
        headers=test_user["headers"]
    )

    assert response.status_code == 404


def test_reactivate_invalid_employee_id(test_user):

    response = client.post(
        "/employees/reactivate/invalid",
        headers=test_user["headers"]
    )

    assert response.status_code == 422


# ==================================================
# 8. PROJECT CREATION NEGATIVE TESTS
# ==================================================

def test_create_project_missing_name(test_user):

    response = client.post(
        "/projects",
        headers=test_user["headers"],
        json={
            "emp_id": None
        }
    )

    assert response.status_code == 422


def test_create_project_invalid_employee_id_type(test_user):

    response = client.post(
        "/projects",
        headers=test_user["headers"],
        json={
            "proj_name": "Negative Test Project",
            "emp_id": "not-a-number"
        }
    )

    assert response.status_code == 422


def test_create_project_invalid_boolean(test_user):

    response = client.post(
        "/projects",
        headers=test_user["headers"],
        json={
            "proj_name": "Negative Test Project",
            "emp_id": None,
            "is_active": "invalid"
        }
    )

    assert response.status_code == 422


# ==================================================
# 9. PROJECT REPORT NEGATIVE / EDGE TESTS
# ==================================================

def test_project_report_without_authentication():

    response = client.get("/projects/reports")

    assert response.status_code == 401


def test_project_report_with_unmatched_filter(test_user):

    response = client.get(
        "/projects/reports",
        headers=test_user["headers"],
        params={
            "proj_name": f"no_such_project_{RUN_ID}"
        }
    )

    assert response.status_code == 200
    assert response.json()["projects"] == []


def test_project_report_with_sql_injection_string(test_user):

    response = client.get(
        "/projects/reports",
        headers=test_user["headers"],
        params={
            "proj_name": "' OR 1=1 --"
        }
    )

    # The filter should be treated as ordinary text,
    # not executed as SQL.
    assert response.status_code == 200
    assert response.json()["projects"] == []


# ==================================================
# 10. INVALID HTTP METHOD TESTS
# ==================================================

@pytest.mark.parametrize(
    "method, endpoint",
    [
        ("GET", "/auth/register"),
        ("GET", "/auth/login"),
        ("PUT", "/employees"),
        ("DELETE", "/employees"),
        ("PATCH", "/employees/update/1"),
        ("PUT", "/projects")
    ]
)
def test_unsupported_http_methods(method, endpoint):

    response = client.request(
        method,
        endpoint
    )

    assert response.status_code == 405


# ==================================================
# TEST EXECUTION SUMMARY
# ==================================================

if __name__ == "__main__":

    print("Run the test suite using:")
    print("pytest -v test_negative.py")
