"""FastAPI application factory, API security middleware and frontend."""
from urllib.parse import urlsplit
from contextlib import asynccontextmanager
import logging
import jwt
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from app.core.config import get_settings
from app.core.security import decode_access_token
from app.api.routes import router as api_router
from app.api.auth import router as auth_router
from app.api.chat import router as chat_router
from app.ingestion.api import router as ingestion_router

PUBLIC_API_PATHS = {"/api/auth/login"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
logger = logging.getLogger(__name__)

def create_app() -> FastAPI:
    settings = get_settings()
    frontend_dir = settings.frontend_dir.resolve()
    index_file = frontend_dir / "index.html"
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        # The SQLite file is local runtime data and is intentionally excluded from Git.
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
        checkpoint_path = settings.langgraph_checkpoint_path.resolve()
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            async with AsyncSqliteSaver.from_conn_string(str(checkpoint_path)) as checkpointer:
                application.state.langgraph_checkpointer = checkpointer
                logger.info("LangGraph SQLite checkpointer inicializado en %s", checkpoint_path)
                yield
        except Exception:
            logger.exception("No se pudo inicializar o utilizar el checkpointer SQLite de LangGraph.")
            raise

    application = FastAPI(lifespan=lifespan, title=settings.app_name, version=settings.app_version, docs_url="/docs" if settings.is_development else None, redoc_url=None, openapi_url="/openapi.json" if settings.is_development else None)
    application.include_router(api_router)
    application.include_router(auth_router)
    application.include_router(chat_router)
    application.include_router(ingestion_router)

    @application.middleware("http")
    async def authenticate_api(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and path not in PUBLIC_API_PATHS:
            if not settings.auth_enabled:
                return JSONResponse({"detail": "Autenticación no configurada"}, status_code=503)
            token = request.cookies.get(settings.auth_cookie_name)
            if not token:
                return JSONResponse({"detail": "Autenticación requerida"}, status_code=401)
            try:
                claims = decode_access_token(token, settings)
            except (jwt.InvalidTokenError, ValueError, TypeError):
                return JSONResponse({"detail": "Sesión inválida o expirada"}, status_code=401)
            # Re-derive role from the two local accounts; a signed but stale/altered role is not trusted.
            roles = {settings.auth_editor_username: "editor", settings.auth_lector_username: "lector"}
            expected_role = roles.get(claims["sub"])
            if expected_role is None or claims["role"] != expected_role:
                return JSONResponse({"detail": "Sesión inválida"}, status_code=401)
            request.state.user = {"sub": claims["sub"], "role": expected_role}
            if request.method in UNSAFE_METHODS:
                # Logout is a session operation, not a document mutation:
                # both configured roles may end their own session.
                if path not in {"/api/auth/logout", "/api/chat"} and expected_role != "editor":
                    return JSONResponse({"detail": "Permisos insuficientes"}, status_code=403)
                origin = request.headers.get("origin")
                referer = request.headers.get("referer")
                expected = urlsplit(settings.app_base_url)
                valid_origin = False
                for candidate in (origin, referer):
                    if candidate:
                        parsed = urlsplit(candidate)
                        if parsed.scheme == expected.scheme and parsed.netloc == expected.netloc:
                            valid_origin = True
                            break
                if not valid_origin:
                    return JSONResponse({"detail": "Solicitud rechazada por protección CSRF"}, status_code=403)
        return await call_next(request)

    if not index_file.is_file():
        raise RuntimeError(f"Frontend entry point not found: {index_file}")
    application.mount("/static", StaticFiles(directory=str(frontend_dir)), name="frontend-static")
    @application.get("/", include_in_schema=False)
    async def frontend_index() -> FileResponse:
        return FileResponse(index_file, media_type="text/html")
    return application

app = create_app()
