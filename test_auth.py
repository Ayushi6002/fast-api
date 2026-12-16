from auth import (
    hash_password,
    verify_password,
    create_access_token,
    verify_access_token
)

password = "Test@123"

# Test password hashing
hashed = hash_password(password)

print("Password verified:",
      verify_password(password, hashed))

print("Wrong password:",
      verify_password("Wrong@123", hashed))

# Test JWT
token = create_access_token({"sub": "1"})

print("Generated token:", token)

payload = verify_access_token(token)

print("Decoded payload:", payload)