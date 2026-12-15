"""Request identity and role helpers."""
from fastapi import HTTPException, Request, status

def current_user(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Autenticación requerida")
    return user

def require_editor(request: Request) -> dict:
    user = current_user(request)
    if user["role"] != "editor":
        raise HTTPException(status_code=403, detail="Permisos insuficientes")
    return user
