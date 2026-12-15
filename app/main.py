"""FastAPI application factory and frontend static-file mounting."""

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from app.core.config import get_settings
from app.api.routes import router as api_router


def create_app() -> FastAPI:
    settings = get_settings()
    frontend_dir = settings.frontend_dir.resolve()
    index_file = frontend_dir / "index.html"

    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url="/docs" if settings.is_development else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.is_development else None,
    )

    application.include_router(api_router)

    if not index_file.is_file():
        raise RuntimeError(f"Frontend entry point not found: {index_file}")

    application.mount(
        "/static",
        StaticFiles(directory=str(frontend_dir)),
        name="frontend-static",
    )

    @application.get("/", include_in_schema=False)
    async def frontend_index() -> FileResponse:
        return FileResponse(index_file, media_type="text/html")

    return application


app = create_app()
