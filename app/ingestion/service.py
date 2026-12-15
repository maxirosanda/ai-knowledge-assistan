"""Document intake service: validation, deterministic planning and persistence."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
from app.core.config import get_settings
from app.ingestion.planning import validate_upload, inspect_pdf, build_fragments, IngestionValidationError
from app.ingestion.repository import SQLiteIngestionRepository
from app.ingestion.schemas import (
    DocumentRecord, DocumentFragment, DocumentType, ProcessingStatus,
    IngestionState, StageState, IngestionStage, IngestionEvent, IngestionEventType,
    IngestionError, IngestionErrorCode, IngestionResponse,
)


class IngestionService:
    def __init__(self, settings=None, repository=None):
        self.settings = settings or get_settings()
        storage = self.settings.ingestion_storage_dir
        self.repository = repository or SQLiteIngestionRepository(storage / "ingestion.sqlite3")
        self.upload_dir = storage / "uploads"
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    def receive(self, filename: str | None, content_type: str | None, data: bytes) -> IngestionResponse:
        doc_type = validate_upload(filename, content_type, data, self.settings)
        page_count = inspect_pdf(data, self.settings) if doc_type == DocumentType.PDF else None
        document_id = str(uuid4())
        digest = sha256(data).hexdigest()
        safe_suffix = ".pdf" if doc_type == DocumentType.PDF else ".txt"
        stored_path = self.upload_dir / f"{document_id}{safe_suffix}"
        stored_path.write_bytes(data)
        now = datetime.now(timezone.utc)
        doc = DocumentRecord(
            document_id=document_id, filename=Path(filename or f"document{safe_suffix}").name,
            document_type=doc_type, mime_type=content_type or "", size_bytes=len(data),
            sha256=digest, page_count=page_count, source_path=str(stored_path),
            created_at=now, updated_at=now,
        )
        if doc_type == DocumentType.PDF:
            fragments = build_fragments(document_id, page_count, self.settings.ingestion_fragment_pages,
                                        str(stored_path), digest)
            split_completed = page_count <= self.settings.ingestion_fragment_pages
        else:
            fragments = [DocumentFragment(
                fragment_id=str(uuid4()), document_id=document_id, order=1,
                page_start=None, page_end=None, source_path=str(stored_path), source_hash=digest,
            )]
            split_completed = True
        doc.fragment_ids = [x.fragment_id for x in fragments]
        stage_states = [
            StageState(stage=IngestionStage.VALIDATION, status=ProcessingStatus.COMPLETED,
                       completed_at=now),
            StageState(stage=IngestionStage.SPLITTING,
                       status=ProcessingStatus.COMPLETED if split_completed else ProcessingStatus.PENDING),
            *[StageState(stage=stage) for stage in [
                IngestionStage.MARKDOWN_CONVERSION, IngestionStage.CONSOLIDATION,
                IngestionStage.SEMANTIC_CHUNKING, IngestionStage.VALIDATION_OUTPUT,
                IngestionStage.EMBEDDINGS, IngestionStage.INDEXING,
            ]]
        ]
        state = IngestionState(document_id=document_id, status=ProcessingStatus.PENDING,
                               total_fragments=len(fragments), stages=stage_states)
        self.repository.save_document(doc)
        self.repository.save_fragments(fragments)
        self.repository.save_state(state)
        self.repository.add_event(IngestionEvent(
            event_id=str(uuid4()), document_id=document_id,
            event_type=IngestionEventType.DOCUMENT_RECEIVED,
            message="Documento recibido y validado; pipeline preparado",
            details={"type": doc_type.value, "page_count": page_count, "fragment_count": len(fragments)},
        ))
        for fragment in fragments:
            self.repository.add_event(IngestionEvent(
                event_id=str(uuid4()), document_id=document_id, fragment_id=fragment.fragment_id,
                event_type=IngestionEventType.FRAGMENT_CREATED,
                message="Fragmento planificado", details={"order": fragment.order,
                    "page_start": fragment.page_start, "page_end": fragment.page_end},
            ))
        return self.get(document_id)

    def get(self, document_id: str) -> IngestionResponse:
        doc = self.repository.get_document(document_id)
        if not doc:
            raise KeyError(document_id)
        return IngestionResponse(
            document=doc, state=self.repository.get_state(document_id),
            fragments=self.repository.get_fragments(document_id),
            message="Documento registrado; las etapas especializadas todavía no están implementadas",
        )


_service = None
def get_ingestion_service() -> IngestionService:
    global _service
    if _service is None:
        _service = IngestionService()
    return _service
