from datetime import datetime, timedelta, timezone
import os
import jwt 
from pwdlib import PasswordHash
from dotenv import load_dotenv



SECRET_KEY = "29May2006*"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30

password_hash = PasswordHash.recommended()
load_dotenv()

SECRET_KEY = os.getenv("SECRET_KEY")

if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY is missing!")

def hash_password(password:str):
    return password_hash.hash(password)

def verify_password(password: str, hashed_password:str):
    return password_hash.verify(password, hashed_password)

def create_access_token(data:dict):
    to_encode = data.copy()

    expire = datetime.now(timezone.utc) + timedelta(
        minutes = ACCESS_TOKEN_EXPIRE_MINUTES
    )

    to_encode.update({"exp":expire})
    return jwt.encode(
        to_encode,
        SECRET_KEY,
        algorithms = [ALGORITHM]
    )

def verify_access_token(token:str):
    try:
        payload = jwt.decode(
            token,
            SECRET_KEY,
            algorithms=[ALGORITHM]
        )

        return payload 

        except jwt.InvalidTokenError:
            return None

