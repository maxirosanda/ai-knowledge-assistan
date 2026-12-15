"""Password hashing and strict JWT operations."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from app.core.config import Settings

password_hash = PasswordHasher()
# Always perform a password verification, including unknown usernames.
DUMMY_HASH = password_hash.hash("not-a-real-user-password-constant")

def verify_password(plain: str, hashed: str) -> bool:
    try:
        return password_hash.verify(hashed, plain)
    except (VerificationError, InvalidHashError, TypeError):
        return False

def create_access_token(username: str, role: str, settings: Settings) -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": username, "role": role, "iat": now, "exp": now + timedelta(minutes=settings.jwt_access_token_expire_minutes), "jti": str(uuid4())}
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)

def decode_access_token(token: str, settings: Settings) -> dict:
    payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm], options={"require": ["sub", "role", "iat", "exp", "jti"]})
    if payload.get("role") not in ("editor", "lector") or not isinstance(payload.get("sub"), str) or not payload["sub"] or not isinstance(payload.get("jti"), str):
        raise jwt.InvalidTokenError("Invalid claims")
    return payload
