from auth import (
    hash_password,
    verify_password,
    create_access_token,
    verify_access_token
)

def test_password_hashing():
    password = "Test@123"
    hashed = hash_password(password)

    assert verify_password(password, hashed)
    assert not verify_password("Wrong@123", hashed)


def test_jwt():
    token = create_access_token({"sub": "1"})

    payload = verify_access_token(token)

    assert payload is not None
    assert payload["sub"] == "1"


if __name__ == "__main__":
    test_password_hashing()
    test_jwt()
    print("All authentication tests passed!")