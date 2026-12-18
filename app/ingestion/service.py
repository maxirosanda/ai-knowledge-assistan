"""Document intake service: validation, deterministic planning and persistence."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4, uuid5, NAMESPACE_URL
from app.core.config import get_settings
from app.ingestion.planning import validate_upload, inspect_pdf, build_fragments, IngestionValidationError
from app.ingestion.repository import SQLiteIngestionRepository
from app.ingestion.ilovepdf import (
    ILovePDFSplitter, ILovePDFError, ILovePDFConfigurationError, ILovePDFAuthenticationError,
    ILovePDFTimeoutError, ILovePDFDownloadError, ILovePDFResponseError,
    ILovePDFTransientError,
)
from app.ingestion.naming import document_folder_name, fragment_filename, safe_document_stem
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
        digest = sha256(data).hexdigest()
        original_filename = Path(filename or ("document.pdf" if doc_type == DocumentType.PDF else "document.txt")).name
        # Repeated POSTs of the same filename + bytes resolve to the same logical
        # document instead of creating a second documents/{uuid}/ directory.
        existing = self.repository.find_document_by_source(original_filename, digest)
        if existing:
            return self.get(existing.document_id)
        document_id = str(uuid5(NAMESPACE_URL, f"ai-knowledge-assistant:{original_filename}:{digest}"))
        existing_by_id = self.repository.get_document(document_id)
        if existing_by_id:
            return self.get(document_id)
        safe_suffix = ".pdf" if doc_type == DocumentType.PDF else ".txt"
        # Keep the uploaded document's readable name in uploads/ as well.
        # Use a filesystem-safe stem and a short document ID to avoid collisions
        # without allowing path traversal or overwriting an earlier upload.
        upload_stem = safe_document_stem(filename or f"document{safe_suffix}")
        stored_path = self.upload_dir / f"{upload_stem}_{document_id[:8]}{safe_suffix}"
        stored_path.write_bytes(data)
        now = datetime.now(timezone.utc)
        doc = DocumentRecord(
            document_id=document_id, filename=original_filename,
            document_type=doc_type, mime_type=content_type or "", size_bytes=len(data),
            sha256=digest, page_count=page_count, source_path=str(stored_path),
            created_at=now, updated_at=now,
        )
        if doc_type == DocumentType.PDF:
            fragments = build_fragments(document_id, page_count, self.settings.ingestion_fragment_pages,
                                        str(stored_path), digest)
            # Short PDFs skip iLovePDF but still receive a physical, consistently named fragment.
            if page_count <= self.settings.ingestion_fragment_pages:
                fragment_dir = self.settings.ingestion_storage_dir / "fragments_pdfs" / document_folder_name(doc.filename, document_id)
                fragment_dir.mkdir(parents=True, exist_ok=True)
                target = fragment_dir / fragment_filename(doc.filename, 1, 1, page_count)
                target.write_bytes(data)
                fragments[0].source_path = str(target)
                fragments[0].source_hash = digest
            split_completed = page_count <= self.settings.ingestion_fragment_pages
        else:
            fragments = [DocumentFragment(
                fragment_id=str(uuid4()), document_id=document_id, order=1,
                page_start=None, page_end=None, source_path=str(stored_path), source_hash=digest,
            )]
            split_completed = True
        initial_artifacts = {}
        if doc_type == DocumentType.TXT:
            # TXT is already text: persist it as its single Markdown conversion, without iLovePDF/OpenAI.
            markdown = data.decode("utf-8-sig")
            markdown_hash = sha256(markdown.encode("utf-8")).hexdigest()
            fragments[0].status = ProcessingStatus.COMPLETED
            fragments[0].markdown_hash = markdown_hash
            fragments[0].updated_at = now
            initial_artifacts = {"conversions": [{
                "document_id": document_id, "fragment_id": fragments[0].fragment_id,
                "fragment_order": 1, "page_start": None, "page_end": None,
                "markdown": markdown, "markdown_sha256": markdown_hash,
                "status": "completado", "markdown_path": None,
            }]}
        doc.fragment_ids = [x.fragment_id for x in fragments]
        stage_states = [
            StageState(stage=IngestionStage.VALIDATION, status=ProcessingStatus.COMPLETED,
                       completed_at=now),
            StageState(stage=IngestionStage.SPLITTING,
                       status=ProcessingStatus.COMPLETED if split_completed else ProcessingStatus.PENDING),
            *[StageState(stage=stage)
              for stage in [IngestionStage.MARKDOWN_CONVERSION, IngestionStage.CONSOLIDATION,
                            IngestionStage.SEMANTIC_CHUNKING, IngestionStage.VALIDATION_OUTPUT,
                            IngestionStage.EMBEDDINGS, IngestionStage.INDEXING]]
        ]
        state = IngestionState(document_id=document_id, status=ProcessingStatus.PENDING,
                               total_fragments=len(fragments), stages=stage_states)
        self.repository.save_document(doc)
        self.repository.save_fragments(fragments)
        self.repository.save_state(state)
        if initial_artifacts:
            self.repository.save_artifacts(document_id, initial_artifacts)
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


    async def split_pdf(self, document_id: str) -> IngestionResponse:
        """Run the remote split stage only for PDFs longer than the configured range."""
        doc = self.repository.get_document(document_id)
        state = self.repository.get_state(document_id)
        if not doc or not state:
            raise KeyError(document_id)
        if doc.document_type != DocumentType.PDF or not doc.page_count:
            return self.get(document_id)
        if doc.page_count <= self.settings.ingestion_fragment_pages:
            # Explicit invariant: short PDFs remain a single logical fragment, no API call.
            return self.get(document_id)
        stage = next(item for item in state.stages if item.stage == IngestionStage.SPLITTING)
        if stage.status == ProcessingStatus.COMPLETED:
            return self.get(document_id)
        now = datetime.now(timezone.utc)
        stage.status = ProcessingStatus.PROCESSING
        stage.started_at = now
        stage.attempts += 1
        state.status = ProcessingStatus.PROCESSING
        state.current_stage = IngestionStage.SPLITTING
        doc.status = ProcessingStatus.PROCESSING
        doc.current_stage = IngestionStage.SPLITTING
        self.repository.save_state(state)
        self.repository.save_document(doc)
        self.repository.add_event(IngestionEvent(
            event_id=str(uuid4()), document_id=document_id,
            event_type=IngestionEventType.STAGE_STARTED, stage=IngestionStage.SPLITTING,
            message="Comenzó la división del PDF con iLovePDF",
        ))
        try:
            splitter = ILovePDFSplitter(self.settings)
            fragment_dir = (self.settings.ingestion_storage_dir / "fragments_pdfs" /
                            document_folder_name(doc.filename, document_id))
            fragments = await splitter.split(doc, fragment_dir)
            self.repository.replace_fragments(document_id, fragments)
            doc.fragment_ids = [item.fragment_id for item in fragments]
            doc.updated_at = datetime.now(timezone.utc)
            state.total_fragments = len(fragments)
            state.completed_fragments = 0
            stage.status = ProcessingStatus.COMPLETED
            stage.completed_at = datetime.now(timezone.utc)
            stage.error = None
            state.status = ProcessingStatus.PENDING
            state.current_stage = None
            doc.status = ProcessingStatus.PENDING
            doc.current_stage = None
            self.repository.save_document(doc)
            self.repository.save_state(state)
            self.repository.add_event(IngestionEvent(
                event_id=str(uuid4()), document_id=document_id,
                event_type=IngestionEventType.STAGE_COMPLETED, stage=IngestionStage.SPLITTING,
                message="PDF dividido correctamente en fragmentos consecutivos",
                details={"fragment_count": len(fragments), "page_count": doc.page_count},
            ))
        except Exception as exc:
            stage.status = ProcessingStatus.FAILED
            error_codes = {
                ILovePDFConfigurationError: IngestionErrorCode.ILOVEPDF_NOT_CONFIGURED,
                ILovePDFAuthenticationError: IngestionErrorCode.ILOVEPDF_AUTHENTICATION_FAILED,
                ILovePDFTimeoutError: IngestionErrorCode.ILOVEPDF_TIMEOUT,
                ILovePDFDownloadError: IngestionErrorCode.ILOVEPDF_DOWNLOAD_INCOMPLETE,
                ILovePDFResponseError: IngestionErrorCode.ILOVEPDF_UNEXPECTED_RESPONSE,
                ILovePDFTransientError: IngestionErrorCode.ILOVEPDF_TRANSIENT_ERROR,
            }
            error_code = next((code for error_type, code in error_codes.items() if isinstance(exc, error_type)),
                              IngestionErrorCode.INTERNAL_ERROR)
            safe_message = (exc.args[0] if isinstance(exc, ILovePDFError) and exc.args
                            else "Ocurrió un error interno durante la división del PDF")
            stage.error = IngestionError(
                code=error_code,
                message=safe_message,
                stage=IngestionStage.SPLITTING,
                retryable=isinstance(exc, ILovePDFError) and exc.retryable,
            )
            state.status = ProcessingStatus.FAILED
            doc.status = ProcessingStatus.FAILED
            doc.errors.append(stage.error)
            self.repository.save_document(doc)
            self.repository.save_state(state)
            self.repository.add_event(IngestionEvent(
                event_id=str(uuid4()), document_id=document_id,
                event_type=IngestionEventType.STAGE_FAILED, stage=IngestionStage.SPLITTING,
                message="Falló la división del PDF con iLovePDF",
                details={"error_code": exc.code},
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
