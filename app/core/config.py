"""Centralized application settings loaded from environment and .env."""
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", case_sensitive=False, extra="ignore")
    app_name: str = "AI Knowledge Assistant"
    app_version: str = "0.1.0"
    app_env: Literal["development", "test", "production"] = "development"
    app_base_url: str = "http://127.0.0.1:8000"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    openai_api_key: str = Field(default="", repr=False)
    openai_embedding_model: Literal["text-embedding-3-small"] = "text-embedding-3-small"
    openai_embedding_dimension: int = Field(default=1536, ge=1536, le=1536)
    pinecone_api_key: str = Field(default="", repr=False)
    pinecone_index_name: str = ""
    pinecone_namespace: str = "documentos"
    pinecone_upsert_batch_size: int = Field(default=100, ge=1, le=1000)
    embedding_batch_size: int = Field(default=100, ge=1, le=2048)
    openai_model: str = "gpt-4o-mini"
    rag_min_score: float = Field(default=0.25, ge=-1.0, le=1.0)
    rag_context_max_chars: int = Field(default=18000, ge=1000, le=100000)
    rag_agent_max_iterations: int = Field(default=2, ge=1, le=5)
    rag_agent_enabled: bool = True
    langgraph_checkpoint_path: Path = PROJECT_ROOT / "data" / "checkpoints" / "langgraph.sqlite3"
    ingestion_markdown_model: str = "gpt-4o"
    ingestion_markdown_prompt_version: str = "1.0.0"
    ingestion_chunking_model: str = "gpt-4o-mini"
    ingestion_chunking_prompt_version: str = "1.0.0"
    ingestion_chunking_prompt_path: Path = PROJECT_ROOT / "app" / "ingestion" / "prompts" / "semantic_chunking_v1.md"
    ingestion_markdown_prompt_path: Path = PROJECT_ROOT / "app" / "ingestion" / "prompts" / "pdf_to_markdown_v1.md"
    ingestion_markdown_render_dpi: int = Field(default=160, ge=100, le=300)
    openai_timeout_seconds: float = Field(default=180.0, gt=0, le=600)
    ingestion_chunking_timeout_seconds: float = Field(default=600.0, gt=0, le=1800)
    ingestion_max_file_size_mb: int = Field(default=50, ge=1, le=500)
    ingestion_max_pdf_pages: int = Field(default=500, ge=1, le=10000)
    ingestion_fragment_pages: int = Field(default=3, ge=1, le=20)
    ingestion_max_concurrency: int = Field(default=3, ge=1, le=32)
    ingestion_timeout_seconds: float = Field(default=120.0, gt=0, le=1800)
    ingestion_max_retries: int = Field(default=3, ge=0, le=10)
    ingestion_backoff_seconds: float = Field(default=1.0, gt=0, le=60)
    ingestion_storage_dir: Path = PROJECT_ROOT / "data" / "ingestion"
    ilovepdf_public_key: str = Field(default="", repr=False)
    ilovepdf_secret_key: str = Field(default="", repr=False)
    ilovepdf_region: Literal["", "eu", "us", "ca", "fr", "de", "pl", "in", "sg"] = "us"
    ilovepdf_timeout_seconds: float = Field(default=120.0, gt=0, le=1800)
    ilovepdf_max_retries: int = Field(default=2, ge=0, le=8)
    ilovepdf_backoff_seconds: float = Field(default=1.0, gt=0, le=60)
    frontend_dir: Path = PROJECT_ROOT / "frontend"
    auth_editor_username: str = ""
    auth_editor_password_hash: str = ""
    auth_lector_username: str = ""
    auth_lector_password_hash: str = ""
    jwt_secret_key: str = ""
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=30, ge=5, le=1440)
    auth_cookie_secure: bool = False
    auth_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    auth_cookie_name: str = "aka_session"
    auth_login_max_attempts: int = Field(default=5, ge=3, le=20)
    auth_login_window_seconds: int = Field(default=300, ge=60, le=3600)

    @field_validator("jwt_secret_key")
    @classmethod
    def validate_secret(cls, value: str) -> str:
        if value and len(value.encode("utf-8")) < 32:
            raise ValueError("JWT_SECRET_KEY debe tener al menos 32 bytes")
        return value

    @model_validator(mode="after")
    def validate_auth_configuration(self):
        values = [self.auth_editor_username, self.auth_editor_password_hash, self.auth_lector_username, self.auth_lector_password_hash, self.jwt_secret_key]
        if not all(values):
            raise ValueError("Configuración incompleta: definí las dos cuentas locales, sus hashes y JWT_SECRET_KEY")
        if not self.auth_editor_password_hash.startswith("$argon2id$") or not self.auth_lector_password_hash.startswith("$argon2id$"):
            raise ValueError("Las contraseñas deben estar almacenadas como hashes Argon2id")
        if self.app_env == "production" and (not self.auth_cookie_secure or not self.app_base_url.startswith("https://")):
            raise ValueError("Producción requiere APP_BASE_URL HTTPS y AUTH_COOKIE_SECURE=true")
        if self.auth_editor_username and self.auth_editor_username == self.auth_lector_username:
            raise ValueError("Los nombres de usuario deben ser distintos")
        if self.auth_cookie_samesite == "none" and not self.auth_cookie_secure:
            raise ValueError("SameSite=None requiere AUTH_COOKIE_SECURE=true")
        return self

    @property
    def is_development(self) -> bool:
        return self.app_env in ("development", "test")

    @property
    def auth_enabled(self) -> bool:
        return bool(self.auth_editor_username and self.auth_editor_password_hash and self.auth_lector_username and self.auth_lector_password_hash and self.jwt_secret_key)

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
