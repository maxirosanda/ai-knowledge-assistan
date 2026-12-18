"""Pipeline orchestration and retry policy; stage implementations are injected."""
import asyncio
from hashlib import sha256
from datetime import datetime, timezone
from typing import Any
from app.ingestion.schemas import (
    DocumentRecord, DocumentFragment, IngestionState, StageState, IngestionStage,
    ProcessingStatus, IngestionEvent, IngestionEventType, IngestionError, IngestionErrorCode,
    ConversionResult,
)
from app.ingestion.ports import StageHandler


STAGE_ORDER = [
    IngestionStage.VALIDATION, IngestionStage.SPLITTING, IngestionStage.MARKDOWN_CONVERSION,
    IngestionStage.CONSOLIDATION, IngestionStage.SEMANTIC_CHUNKING,
    IngestionStage.VALIDATION_OUTPUT, IngestionStage.EMBEDDINGS, IngestionStage.INDEXING,
]


class StageNotConfigured(RuntimeError):
    pass


class IngestionOrchestrator:
    def __init__(self, repository, handlers: dict[IngestionStage, StageHandler] | None = None,
                 concurrency: int = 3, timeout_seconds: float = 120,
                 max_retries: int = 3, backoff_seconds: float = 1):
        self.repository = repository
        self.handlers = handlers or {}
        self.semaphore = asyncio.Semaphore(concurrency)
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds

    def _event(self, document_id, event_type, message, stage=None, fragment_id=None, details=None):
        from uuid import uuid4
        self.repository.add_event(IngestionEvent(
            event_id=str(uuid4()), document_id=document_id, fragment_id=fragment_id,
            event_type=event_type, stage=stage, message=message, details=details or {},
        ))

    async def run_stage(self, document_id: str, stage: IngestionStage, force: bool = False):
        doc = self.repository.get_document(document_id)
        fragments = self.repository.get_fragments(document_id)
        state = self.repository.get_state(document_id)
        if not doc or not state:
            raise KeyError(document_id)
        stage_state = next((x for x in state.stages if x.stage == stage), None)
        if stage_state is None:
            raise ValueError("La etapa no corresponde a este tipo de documento")
        if stage_state.status == ProcessingStatus.COMPLETED and not force:
            return state
        if force:
            stage_state.status = ProcessingStatus.PENDING
            stage_state.error = None
        handler = self.handlers.get(stage)
        if handler is None:
            stage_state.status = ProcessingStatus.FAILED
            stage_state.error = IngestionError(code=IngestionErrorCode.STAGE_NOT_CONFIGURED,
                message=f"La etapa {stage.value} todavía no tiene implementación", stage=stage, retryable=True)
            state.status = ProcessingStatus.FAILED
            doc.status = ProcessingStatus.FAILED
            doc.errors.append(stage_state.error)
            self.repository.save_state(state); self.repository.save_document(doc)
            self._event(document_id, IngestionEventType.STAGE_FAILED, "Etapa sin implementación", stage)
            return state

        state.current_stage = stage
        state.status = ProcessingStatus.PROCESSING
        stage_state.status = ProcessingStatus.PROCESSING
        stage_state.started_at = datetime.now(timezone.utc)
        stage_state.attempts += 1
        doc.current_stage = stage
        doc.status = ProcessingStatus.PROCESSING
        self.repository.save_state(state); self.repository.save_document(doc)
        self._event(document_id, IngestionEventType.STAGE_STARTED, "Comenzó la etapa", stage)
        last_error = None
        async with self.semaphore:
            for attempt in range(self.max_retries + 1):
                try:
                    # A downstream stage must never run with a missing/incomplete fragment.
                    artifacts: dict[str, Any] = self.repository.get_artifacts(document_id)
                    if stage in (IngestionStage.CONSOLIDATION, IngestionStage.SEMANTIC_CHUNKING,
                                 IngestionStage.VALIDATION_OUTPUT, IngestionStage.EMBEDDINGS, IngestionStage.INDEXING):
                        conversions = artifacts.get("conversions", [])
                        if not fragments or len(conversions) != len(fragments):
                            raise RuntimeError("No se puede continuar: faltan conversiones de fragmentos")
                    if stage in (IngestionStage.SEMANTIC_CHUNKING, IngestionStage.VALIDATION_OUTPUT,
                                 IngestionStage.EMBEDDINGS, IngestionStage.INDEXING) and not artifacts.get("consolidated_markdown"):
                        raise RuntimeError("No se puede continuar: falta Markdown consolidado")
                    if stage in (IngestionStage.VALIDATION_OUTPUT, IngestionStage.EMBEDDINGS,
                                 IngestionStage.INDEXING) and not artifacts.get("semantic_chunks"):
                        raise RuntimeError("No se puede continuar: faltan chunks semánticos")
                    if stage in (IngestionStage.EMBEDDINGS, IngestionStage.INDEXING) and artifacts.get("content_validated") is not True:
                        raise RuntimeError("No se puede continuar: el contenido no fue validado")
                    if stage == IngestionStage.INDEXING and not artifacts.get("embeddings"):
                        raise RuntimeError("No se puede indexar: faltan embeddings")
                    stage_timeout = getattr(handler, "timeout_seconds", self.timeout_seconds)
                    output = await asyncio.wait_for(handler.execute(doc, fragments, artifacts), timeout=stage_timeout)
                    if output:
                        artifacts.update(output)
                        self.repository.save_artifacts(document_id, artifacts)
                        if stage == IngestionStage.SEMANTIC_CHUNKING and output.get("version"):
                            doc.version = int(output["version"])
                            doc.updated_at = datetime.now(timezone.utc)
                            self.repository.save_document(doc)
                    if stage == IngestionStage.SPLITTING and "fragments" in artifacts:
                        planned = [DocumentFragment.model_validate(item) for item in artifacts["fragments"]]
                        planned.sort(key=lambda item: item.order)
                        if doc.page_count is None or not planned:
                            raise RuntimeError("La división no devolvió fragmentos PDF válidos")
                        cursor = 1
                        for index, item in enumerate(planned, start=1):
                            if item.document_id != document_id or item.order != index or item.page_start != cursor:
                                raise RuntimeError("Los rangos de páginas de los fragmentos no son consecutivos")
                            if item.page_end is None or item.page_end < item.page_start:
                                raise RuntimeError("Rango de páginas inválido")
                            cursor = item.page_end + 1
                        if cursor != doc.page_count + 1:
                            raise RuntimeError("La división no cubre todas las páginas del PDF")
                        fragments = planned
                        doc.fragment_ids = [item.fragment_id for item in planned]
                        state.total_fragments = len(planned)
                        self.repository.save_fragments(planned)
                        self.repository.save_document(doc)
                    if stage == IngestionStage.MARKDOWN_CONVERSION:
                        conversions = [ConversionResult.model_validate(item) for item in artifacts.get("conversions", [])]
                        conversion_by_id = {item.fragment_id: item for item in conversions}
                        expected_ids = {item.fragment_id for item in fragments}
                        if len(conversions) != len(fragments) or set(conversion_by_id) != expected_ids:
                            raise RuntimeError("La conversión no devolvió exactamente un resultado por fragmento")
                        for fragment in fragments:
                            result = conversion_by_id[fragment.fragment_id]
                            if result.document_id != document_id or result.page_start != fragment.page_start or result.page_end != fragment.page_end:
                                raise RuntimeError("Los metadatos de conversión no coinciden con el fragmento original")
                            if result.status != "completado" or not result.markdown.strip():
                                raise RuntimeError(f"La conversión del fragmento {fragment.order} no está completa")
                            if sha256(result.markdown.encode("utf-8")).hexdigest() != result.markdown_sha256:
                                raise RuntimeError("El hash del Markdown no coincide")
                            if fragment.page_start is not None and fragment.page_end is not None:
                                markers = [int(value) for value in __import__("re").findall(r"<!--\s*Página original:\s*(\d+)\s*-->", result.markdown)]
                                expected_pages = list(range(fragment.page_start, fragment.page_end + 1))
                                if markers != expected_pages:
                                    raise RuntimeError(f"El Markdown del fragmento {fragment.order} no contiene todas las marcas de página en orden")
                            fragment.markdown_path = result.markdown_path
                            fragment.markdown_hash = result.markdown_sha256
                        for fragment in fragments:
                            fragment.status = ProcessingStatus.COMPLETED
                            fragment.updated_at = datetime.now(timezone.utc)
                        self.repository.save_fragments(fragments)
                        state.completed_fragments = len(fragments)
                        state.failed_fragments = 0
                    stage_state.status = ProcessingStatus.COMPLETED
                    stage_state.completed_at = datetime.now(timezone.utc)
                    stage_state.error = None
                    state.status = ProcessingStatus.COMPLETED if all(
                        x.status == ProcessingStatus.COMPLETED for x in state.stages
                    ) else ProcessingStatus.PENDING
                    doc.status = state.status
                    self.repository.save_state(state); self.repository.save_document(doc)
                    self._event(document_id, IngestionEventType.STAGE_COMPLETED, "Etapa completada", stage)
                    return state
                except Exception as exc:
                    last_error = exc
                    if attempt < self.max_retries:
                        await asyncio.sleep(self.backoff_seconds * (2 ** attempt))
        stage_state.status = ProcessingStatus.FAILED
        code = IngestionErrorCode.STAGE_TIMEOUT if isinstance(last_error, asyncio.TimeoutError) else IngestionErrorCode.STAGE_RETRIES_EXHAUSTED
        safe_detail = str(last_error) if isinstance(last_error, (RuntimeError, ValueError)) else "Revisá los logs internos para más detalles"
        stage_state.error = IngestionError(code=code, message=f"La etapa falló: {safe_detail}", stage=stage, retryable=True)
        if stage == IngestionStage.MARKDOWN_CONVERSION:
            state.failed_fragments = max(1, len(fragments) - state.completed_fragments)
        state.status = ProcessingStatus.FAILED
        doc.status = ProcessingStatus.FAILED
        doc.errors.append(stage_state.error)
        self.repository.save_state(state); self.repository.save_document(doc)
        self._event(document_id, IngestionEventType.STAGE_FAILED, "La etapa falló", stage)
        return state

    async def run_pipeline(self, document_id: str):
        state = self.repository.get_state(document_id)
        if not state:
            raise KeyError(document_id)
        for stage in STAGE_ORDER:
            current = self.repository.get_state(document_id)
            stage_state = next((x for x in current.stages if x.stage == stage), None)
            if stage_state is None or stage_state.status == ProcessingStatus.COMPLETED:
                continue
            updated = await self.run_stage(document_id, stage)
            if updated.status == ProcessingStatus.FAILED:
                break
        return self.repository.get_state(document_id)

    async def retry_failed(self, document_id: str):
        state = self.repository.get_state(document_id)
        if not state:
            raise KeyError(document_id)
        failed = [x.stage for x in state.stages if x.status == ProcessingStatus.FAILED]
        if not failed:
            return []
        self._event(document_id, IngestionEventType.RETRY_REQUESTED, "Reintento de etapas fallidas")
        for stage in failed:
            await self.run_stage(document_id, stage)
        return failed
