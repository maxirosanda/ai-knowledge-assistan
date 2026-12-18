"""Public contracts for document ingestion and pipeline execution."""
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from pydantic import BaseModel, ConfigDict, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DocumentType(StrEnum):
    PDF = "pdf"
    TXT = "txt"


class ProcessingStatus(StrEnum):
    PENDING = "pendiente"
    PROCESSING = "procesando"
    COMPLETED = "completado"
    FAILED = "fallido"


class IngestionStage(StrEnum):
    VALIDATION = "validacion"
    SPLITTING = "division"
    MARKDOWN_CONVERSION = "conversion_markdown"
    CONSOLIDATION = "consolidacion"
    SEMANTIC_CHUNKING = "chunking_semantico"
    VALIDATION_OUTPUT = "validacion_contenido"
    EMBEDDINGS = "embeddings"
    INDEXING = "indexacion"


class IngestionEventType(StrEnum):
    DOCUMENT_RECEIVED = "documento_recibido"
    STAGE_STARTED = "etapa_iniciada"
    STAGE_COMPLETED = "etapa_completada"
    STAGE_FAILED = "etapa_fallida"
    FRAGMENT_CREATED = "fragmento_creado"
    RETRY_REQUESTED = "reintento_solicitado"
    INGESTION_COMPLETED = "ingesta_completada"


class IngestionErrorCode(StrEnum):
    INVALID_EXTENSION = "extension_invalida"
    INVALID_MIME = "mime_invalido"
    FILE_TOO_LARGE = "archivo_demasiado_grande"
    CORRUPT_FILE = "archivo_corrupto"
    UNSUPPORTED_ENCODING = "codificacion_no_soportada"
    TOO_MANY_PAGES = "demasiadas_paginas"
    MISSING_FRAGMENT = "fragmento_faltante"
    STAGE_NOT_CONFIGURED = "etapa_no_configurada"
    STAGE_TIMEOUT = "timeout_etapa"
    STAGE_RETRIES_EXHAUSTED = "reintentos_agotados"
    ILOVEPDF_NOT_CONFIGURED = "ilovepdf_not_configured"
    ILOVEPDF_AUTHENTICATION_FAILED = "ilovepdf_authentication_failed"
    ILOVEPDF_TIMEOUT = "ilovepdf_timeout"
    ILOVEPDF_DOWNLOAD_INCOMPLETE = "ilovepdf_incomplete_download"
    ILOVEPDF_UNEXPECTED_RESPONSE = "ilovepdf_unexpected_response"
    ILOVEPDF_TRANSIENT_ERROR = "ilovepdf_transient_error"
    INTERNAL_ERROR = "error_interno"


class IngestionError(BaseModel):
    code: IngestionErrorCode
    message: str
    stage: IngestionStage | None = None
    retryable: bool = False
    occurred_at: datetime = Field(default_factory=utcnow)


class DocumentFragment(BaseModel):
    model_config = ConfigDict(use_enum_values=True)
    fragment_id: str
    document_id: str
    order: int = Field(ge=1)
    fragment_index: int = Field(default=1, ge=1)
    total_fragments: int = Field(default=1, ge=1)
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    status: ProcessingStatus = ProcessingStatus.PENDING
    source_path: str | None = None
    source_hash: str | None = None
    markdown_path: str | None = None
    markdown_hash: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    error: IngestionError | None = None


class DocumentRecord(BaseModel):
    model_config = ConfigDict(use_enum_values=True)
    document_id: str
    filename: str
    document_type: DocumentType
    mime_type: str
    size_bytes: int = Field(ge=0)
    sha256: str
    version: int = Field(default=1, ge=1)
    page_count: int | None = Field(default=None, ge=1)
    status: ProcessingStatus = ProcessingStatus.PENDING
    current_stage: IngestionStage | None = None
    source_path: str
    fragment_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    completed_at: datetime | None = None
    errors: list[IngestionError] = Field(default_factory=list)


class ConversionResult(BaseModel):
    document_id: str
    fragment_id: str
    fragment_order: int = Field(ge=1)
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    markdown: str
    markdown_sha256: str
    model: str | None = None
    status: str = "completado"
    warnings: list[str] = Field(default_factory=list)
    markdown_path: str | None = None
    prompt_version: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class SemanticChunk(BaseModel):
    chunk_id: str
    document_id: str
    source_fragment_ids: list[str] = Field(min_length=1)
    order: int = Field(ge=1)
    content: str = Field(min_length=1)
    content_sha256: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)


class StageState(BaseModel):
    stage: IngestionStage
    status: ProcessingStatus = ProcessingStatus.PENDING
    attempts: int = 0
    started_at: datetime | None = None
    completed_at: datetime | None = None
    error: IngestionError | None = None


class IngestionState(BaseModel):
    document_id: str
    status: ProcessingStatus
    current_stage: IngestionStage | None = None
    total_fragments: int = 0
    completed_fragments: int = 0
    failed_fragments: int = 0
    stages: list[StageState] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=utcnow)


class IngestionEvent(BaseModel):
    event_id: str
    document_id: str
    fragment_id: str | None = None
    event_type: IngestionEventType
    stage: IngestionStage | None = None
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)


class IngestionResponse(BaseModel):
    document: DocumentRecord
    state: IngestionState
    fragments: list[DocumentFragment]
    message: str


class IngestionListResponse(BaseModel):
    items: list[IngestionResponse]
    total: int


class IngestionRetryResponse(BaseModel):
    document_id: str
    retried_stages: list[IngestionStage]
    state: IngestionState
    message: str
