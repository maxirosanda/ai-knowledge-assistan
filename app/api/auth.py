"""Local two-account authentication endpoints."""
from collections import defaultdict, deque
from time import monotonic
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from app.core.config import get_settings
from app.core.security import DUMMY_HASH, create_access_token, decode_access_token, verify_password
import jwt

router = APIRouter(prefix="/api/auth", tags=["authentication"])
_attempts: dict[str, deque[float]] = defaultdict(deque)

class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)

@router.post("/login")
async def login(data: LoginInput, request: Request, response: Response):
    settings = get_settings()
    if not settings.auth_enabled:
        raise HTTPException(503, "Autenticación no configurada")
    ip = request.client.host if request.client else "unknown"
    now = monotonic()
    attempts = _attempts[ip]
    while attempts and now - attempts[0] > settings.auth_login_window_seconds:
        attempts.popleft()
    if len(attempts) >= settings.auth_login_max_attempts:
        raise HTTPException(429, "Demasiados intentos. Esperá unos minutos.")
    accounts = {
        settings.auth_editor_username: (settings.auth_editor_password_hash, "editor"),
        settings.auth_lector_username: (settings.auth_lector_password_hash, "lector"),
    }
    account = accounts.get(data.username)
    stored_hash = account[0] if account else DUMMY_HASH
    valid = verify_password(data.password, stored_hash)
    if not account or not valid:
        attempts.append(now)
        raise HTTPException(401, "Usuario o contraseña incorrectos")
    attempts.clear()
    token = create_access_token(data.username, account[1], settings)
    response.set_cookie(settings.auth_cookie_name, token, httponly=True, secure=settings.auth_cookie_secure, samesite=settings.auth_cookie_samesite, max_age=settings.jwt_access_token_expire_minutes * 60, path="/")
    return {"authenticated": True, "user": {"username": data.username, "role": account[1]}}

@router.post("/logout")
async def logout(response: Response):
    settings = get_settings()
    response.delete_cookie(settings.auth_cookie_name, path="/", httponly=True, secure=settings.auth_cookie_secure, samesite=settings.auth_cookie_samesite)
    return {"authenticated": False}

@router.get("/me")
async def me(request: Request):
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(401, "Sesión ausente o expirada")
    return {"authenticated": True, "user": {"username": user["sub"], "role": user["role"]}}
