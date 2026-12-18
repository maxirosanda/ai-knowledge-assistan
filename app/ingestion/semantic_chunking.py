"""Second OpenAI call: faithful semantic Markdown segmentation and persistence."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.core.config import Settings
from app.ingestion.schemas import DocumentRecord, DocumentFragment
from app.ingestion.naming import document_storage_dir

logger = logging.getLogger(__name__)
PROMPT_VERSION = "2.0.0"
PAGE_MARKER = re.compile(r"<!--\s*Página original:\s*(\d+)\s*-->")


class SemanticChunkingError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class ProposedChunk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Backend-generated block identifiers; the model never copies source text.
    block_ids: list[str] = Field(min_length=1)
    section_title: str | None
    section_path: list[str]
    page_start: int | None
    page_end: int | None
    overlap_context: bool
    warnings: list[str]

    @model_validator(mode="after")
    def validate_pages(self):
        if self.page_start is not None and self.page_start < 1:
            raise ValueError("page_start debe ser positivo")
        if self.page_end is not None and self.page_end < 1:
            raise ValueError("page_end debe ser positivo")
        if self.page_start is not None and self.page_end is not None and self.page_end < self.page_start:
            raise ValueError("Rango de páginas invertido")
        if self.overlap_context:
            raise ValueError("La asignación por bloques no admite solapamientos")
        return self


class SemanticChunkingOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chunks: list[ProposedChunk] = Field(min_length=1)


class PersistedChunk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chunk_id: str
    vector_id: str
    document_id: str
    version: int
    chunk_index: int = Field(ge=1)
    total_chunks: int = Field(ge=1)
    content: str = Field(min_length=1)
    content_hash: str
    section_title: str | None
    section_path: list[str]
    page_start: int | None
    page_end: int | None
    original_filename: str
    created_at: datetime
    updated_at: datetime
    previous_chunk_id: str | None
    next_chunk_id: str | None
    overlap_context: bool = False
    overlap_prefix_chars: int = Field(default=0, ge=0)
    warnings: list[str] = Field(default_factory=list)


class ChunksDocumentMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str
    original_filename: str
    version: int
    total_pages: int | None
    total_chunks: int
    created_at: datetime
    updated_at: datetime
    markdown_filename: str = "document.md"
    content_hash: str


class ChunksFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document: ChunksDocumentMetadata
    chunks: list[PersistedChunk]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_json(path: Path, value: BaseModel | dict[str, Any]) -> None:
    payload = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
    encoded = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _is_blank(line: str) -> bool:
    return not line.strip()


def _is_fence(line: str) -> bool:
    return bool(re.match(r"^\s{0,3}(```+|~~~+)", line))


def _is_heading(line: str) -> bool:
    return bool(re.match(r"^\s{0,3}#{1,6}\s+", line))


def _is_page_marker(line: str) -> bool:
    return bool(PAGE_MARKER.search(line))


def _is_table_start(lines: list[str], index: int) -> bool:
    if index + 1 >= len(lines):
        return False
    return "|" in lines[index] and bool(re.match(r"^\s*\|?\s*:?-{3,}", lines[index + 1]))


def markdown_blocks(markdown: str) -> list[dict[str, str]]:
    """Split source into lossless Markdown blocks; concatenating text is identity."""
    lines = markdown.splitlines(keepends=True)
    blocks: list[dict[str, str]] = []
    pending = ""
    i = 0
    while i < len(lines):
        if _is_blank(lines[i]):
            pending += lines[i]
            i += 1
            continue
        body = ""
        line = lines[i]
        if _is_fence(line):
            fence_match = re.match(r"^\s{0,3}(```+|~~~+)", line)
            fence = fence_match.group(1) if fence_match else "```"
            body += line
            i += 1
            while i < len(lines):
                body += lines[i]
                closing = re.match(r"^\s{0,3}" + re.escape(fence[0]) + "{" + str(len(fence)) + r",}\s*$", lines[i].rstrip("\r\n"))
                i += 1
                if closing:
                    break
        elif _is_table_start(lines, i):
            while i < len(lines) and ("|" in lines[i] or _is_blank(lines[i])):
                body += lines[i]
                i += 1
        elif _is_heading(line) or _is_page_marker(line):
            body = line
            i += 1
        else:
            while i < len(lines):
                if body and (_is_blank(lines[i]) or _is_heading(lines[i]) or _is_page_marker(lines[i]) or _is_fence(lines[i]) or _is_table_start(lines, i)):
                    break
                body += lines[i]
                i += 1
        blocks.append({"block_id": f"B{len(blocks) + 1:06d}", "content": pending + body})
        pending = ""
    if pending:
        if blocks:
            blocks[-1]["content"] += pending
        else:
            blocks.append({"block_id": "B000001", "content": pending})
    if "".join(block["content"] for block in blocks) != markdown:
        raise SemanticChunkingError("block_split_integrity_failed", "La división interna en bloques alteró el Markdown original.")
    return blocks


class OpenAISemanticChunker:
    def __init__(self, settings: Settings, client: Any | None = None):
        self.settings = settings
        self.client = client
        self.model = settings.ingestion_chunking_model
        self.prompt_path = settings.ingestion_chunking_prompt_path
        self.timeout_seconds = settings.ingestion_chunking_timeout_seconds

    def _prompt(self) -> str:
        try:
            prompt = Path(self.prompt_path).read_text(encoding="utf-8")
        except OSError as exc:
            raise SemanticChunkingError("prompt_missing", "No se encontró el prompt de chunking semántico.") from exc
        if not prompt.strip():
            raise SemanticChunkingError("prompt_empty", "El prompt de chunking semántico está vacío.")
        return prompt

    async def chunk(self, markdown: str) -> SemanticChunkingOutput:
        if not markdown.strip():
            raise SemanticChunkingError("empty_markdown", "El Markdown consolidado está vacío.")
        if not self.settings.openai_api_key and self.client is None:
            raise SemanticChunkingError("openai_not_configured", "Falta configurar OPENAI_API_KEY.")
        if self.client is None:
            try:
                from openai import AsyncOpenAI
            except ImportError as exc:
                raise SemanticChunkingError("openai_sdk_missing", "Falta instalar el SDK openai.") from exc
            self.client = AsyncOpenAI(api_key=self.settings.openai_api_key,
                                      timeout=self.settings.ingestion_chunking_timeout_seconds, max_retries=0)
        started = time.monotonic()
        try:
            blocks = markdown_blocks(markdown)
            block_payload = json.dumps(blocks, ensure_ascii=False)
            response = await self.client.responses.parse(
                model=self.model,
                input=[{"role": "system", "content": self._prompt()},
                       {"role": "user", "content": "Agrupá estos bloques originales en chunks semánticos. Cada block_id debe aparecer exactamente una vez y en orden. No inventes IDs.\n\n" + block_payload}],
                text_format=SemanticChunkingOutput,
            )
        except Exception as exc:
            elapsed = round(time.monotonic() - started, 2)
            logger.exception(
                "OpenAI semantic chunking request failed (model=%s, chars=%s, timeout=%ss, elapsed=%ss)",
                self.model, len(markdown), self.settings.ingestion_chunking_timeout_seconds, elapsed,
            )
            error_name = type(exc).__name__
            if error_name in {"APITimeoutError", "ReadTimeout", "TimeoutError"}:
                raise SemanticChunkingError(
                    "openai_timeout",
                    f"OpenAI tardó más de {self.settings.ingestion_chunking_timeout_seconds:g} segundos "
                    f"en segmentar {len(markdown):,} caracteres. La etapa se puede reintentar; "
                    "si vuelve a ocurrir, conviene procesar el documento por secciones/páginas.",
                ) from exc
            if "LengthFinishReason" in error_name or "incomplete" in str(exc).lower():
                raise SemanticChunkingError("openai_incomplete", "OpenAI interrumpió la salida estructurada antes de completarla; reintentá o dividí el documento por secciones.") from exc
            raise SemanticChunkingError("openai_api_error", f"Falló la llamada de segmentación a OpenAI: {error_name}: {str(exc)[:300]}") from exc

        # Responses API distinguishes refusal and incomplete output from completed structured data.
        for item in getattr(response, "output", []) or []:
            if getattr(item, "type", None) == "message":
                for content in getattr(item, "content", []) or []:
                    if getattr(content, "type", None) == "refusal":
                        raise SemanticChunkingError("openai_refusal", "OpenAI rechazó la solicitud de segmentación.")
        status = getattr(response, "status", None)
        if status != "completed":
            reason = getattr(getattr(response, "incomplete_details", None), "reason", None)
            raise SemanticChunkingError("openai_incomplete", f"La respuesta de OpenAI quedó incompleta ({reason or status}).")
        parsed = getattr(response, "output_parsed", None)
        if parsed is None:
            raise SemanticChunkingError("invalid_structured_output", "OpenAI no devolvió un objeto estructurado completo.")
        try:
            return SemanticChunkingOutput.model_validate(parsed)
        except ValidationError as exc:
            raise SemanticChunkingError("schema_validation_failed", f"La salida no cumple el esquema: {exc.errors(include_url=False)[:3]}") from exc


class SemanticChunkingStageHandler:
    def __init__(self, settings: Settings, client: Any | None = None):
        self.settings = settings
        self.chunker = OpenAISemanticChunker(settings, client)
        self.storage_dir = Path(settings.ingestion_storage_dir)
        # La segmentación analiza el documento entero y puede tardar más que una etapa local.
        self.timeout_seconds = settings.ingestion_chunking_timeout_seconds + 60

    async def execute(self, document: DocumentRecord, fragments: list[DocumentFragment], artifacts: dict[str, Any]) -> dict[str, Any]:
        markdown = artifacts.get("consolidated_markdown")
        if not markdown:
            path = document_storage_dir(self.storage_dir, document.filename, document.document_id) / "document.md"
            if not path.is_file():
                raise SemanticChunkingError("canonical_markdown_missing", "No existe document.md consolidado.")
            markdown = path.read_text(encoding="utf-8")
        metadata_path = document_storage_dir(self.storage_dir, document.filename, document.document_id) / "metadata.json"
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SemanticChunkingError("document_metadata_missing", "No se pudo leer metadata.json del documento.") from exc
        expected_hash = _sha(markdown.encode("utf-8"))
        stored_hash = metadata.get("markdown_sha256") or metadata.get("content_hash")
        if stored_hash and stored_hash != expected_hash:
            raise SemanticChunkingError("canonical_hash_mismatch", "El Markdown canónico cambió desde su consolidación.")

        blocks = markdown_blocks(markdown)
        block_by_id = {block["block_id"]: block["content"] for block in blocks}
        proposal = await self.chunker.chunk(markdown)
        proposed_chunks = proposal.chunks

        # Semantic boundaries are expressed only as backend-generated block IDs.
        # This avoids literal anchors, LLM text copying, and accidental rewriting.
        flattened_ids = [block_id for item in proposed_chunks for block_id in item.block_ids]
        expected_ids = [block["block_id"] for block in blocks]
        if flattened_ids != expected_ids:
            seen = set(flattened_ids)
            missing = [block_id for block_id in expected_ids if block_id not in seen]
            duplicates = sorted({block_id for block_id in flattened_ids if flattened_ids.count(block_id) > 1})
            unknown = [block_id for block_id in flattened_ids if block_id not in block_by_id]
            raise SemanticChunkingError(
                "block_coverage_invalid",
                "La asignación semántica de bloques es inválida: "
                f"faltantes={missing[:5]}, duplicados={duplicates[:5]}, desconocidos={unknown[:5]} o fuera de orden.",
            )
        resolved_contents = ["".join(block_by_id[block_id] for block_id in item.block_ids) for item in proposed_chunks]
        overlap_prefixes: list[int] = [0] * len(proposed_chunks)
        if "".join(resolved_contents) != markdown:
            raise SemanticChunkingError("content_integrity_failed", "Los bloques asignados no reconstruyen exactamente document.md.")

        total_pages = document.page_count
        # Page metadata is authoritative only when derived from markers physically
        # present in the backend-extracted Markdown slice. Never reject otherwise
        # valid content because the model guessed a boundary incorrectly.
        resolved_page_ranges: list[tuple[int | None, int | None]] = []
        resolved_warnings: list[list[str]] = []
        for index, chunk in enumerate(proposed_chunks, 1):
            pages = [int(n) for n in PAGE_MARKER.findall(resolved_contents[index - 1])]
            if total_pages is not None and any(page < 1 or page > total_pages for page in pages):
                raise SemanticChunkingError(
                    "page_out_of_range",
                    f"El chunk {index} contiene marcadores fuera del rango real del documento.",
                )
            if pages:
                actual_start, actual_end = min(pages), max(pages)
            else:
                actual_start, actual_end = None, None
            chunk_warnings = list(chunk.warnings)
            if chunk.page_start != actual_start or chunk.page_end != actual_end:
                if actual_start is None:
                    chunk_warnings.append(
                        "No se pudo determinar el rango de páginas: el segmento no contiene marcadores de página originales."
                    )
                else:
                    chunk_warnings.append(
                        "Se reemplazó el rango de páginas propuesto por OpenAI por el rango derivado de los marcadores originales."
                    )
            resolved_page_ranges.append((actual_start, actual_end))
            resolved_warnings.append(list(dict.fromkeys(chunk_warnings)))

        now = datetime.now(timezone.utc)
        created_at = datetime.fromisoformat(metadata.get("created_at", document.created_at.isoformat()))
        previous_version = int(metadata.get("version", document.version))
        old_content_hash = metadata.get("markdown_sha256") or metadata.get("content_hash")
        prior_chunks_path = document_storage_dir(self.storage_dir, document.filename, document.document_id) / "chunks.json"
        if prior_chunks_path.is_file():
            try:
                prior_chunks_meta = json.loads(prior_chunks_path.read_text(encoding="utf-8")).get("document", {})
                previous_version = max(previous_version, int(prior_chunks_meta.get("version", previous_version)))
                old_content_hash = prior_chunks_meta.get("content_hash", old_content_hash)
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        version = max(document.version, previous_version + (1 if old_content_hash and old_content_hash != expected_hash else 0))
        total = len(proposed_chunks)
        chunk_ids = [str(uuid.uuid5(uuid.NAMESPACE_URL, f"{document.document_id}:{version}:{i}")) for i in range(1, total + 1)]
        persisted: list[PersistedChunk] = []
        for index, item in enumerate(proposed_chunks, 1):
            chunk_content = resolved_contents[index - 1]
            chunk_hash = _sha(chunk_content.encode("utf-8"))
            persisted.append(PersistedChunk(
                chunk_id=chunk_ids[index - 1], vector_id=f"{document.document_id}:v{version}:{index}",
                document_id=document.document_id, version=version, chunk_index=index, total_chunks=total,
                content=chunk_content, content_hash=chunk_hash, section_title=item.section_title,
                section_path=item.section_path,
                page_start=resolved_page_ranges[index - 1][0],
                page_end=resolved_page_ranges[index - 1][1],
                original_filename=document.filename, created_at=created_at, updated_at=now,
                previous_chunk_id=chunk_ids[index - 2] if index > 1 else None,
                next_chunk_id=chunk_ids[index] if index < total else None,
                overlap_context=False, overlap_prefix_chars=0,
                warnings=resolved_warnings[index - 1]))
        doc_meta = ChunksDocumentMetadata(
            document_id=document.document_id, original_filename=document.filename, version=version,
            total_pages=total_pages, total_chunks=total, created_at=created_at, updated_at=now,
            content_hash=expected_hash)
        output = ChunksFile(document=doc_meta, chunks=persisted)
        document_dir = document_storage_dir(self.storage_dir, document.filename, document.document_id)
        document_dir.mkdir(parents=True, exist_ok=True)
        _atomic_json(document_dir / "chunks.json", output)
        # Keep metadata synchronized while preserving its original creation date.
        metadata.update({"version": version, "created_at": created_at.isoformat(),
                         "updated_at": now.isoformat(), "content_hash": expected_hash,
                         "markdown_sha256": expected_hash, "total_chunks": total,
                         "chunking_status": "completado", "chunking_prompt_version": PROMPT_VERSION})
        _atomic_json(metadata_path, metadata)
        return {"semantic_chunks": [item.model_dump(mode="json") for item in persisted],
                "chunks_file": str(document_dir / "chunks.json"), "chunks_validated": True,
                "content_validated": True, "content_hash": expected_hash, "version": version,
                "total_chunks": total}


def reconstruct_markdown(chunks_file: Path, document_id: str, version: int) -> str:
    try:
        data = ChunksFile.model_validate_json(Path(chunks_file).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValidationError) as exc:
        raise SemanticChunkingError("chunks_file_invalid", "El archivo chunks.json no cumple el esquema esperado.") from exc
    selected = [chunk for chunk in data.chunks if chunk.document_id == document_id and chunk.version == version]
    selected.sort(key=lambda item: item.chunk_index)
    if not selected or [item.chunk_index for item in selected] != list(range(1, len(selected) + 1)):
        raise SemanticChunkingError("chunks_incomplete", "No se puede reconstruir: faltan chunks o hay índices inválidos.")
    if any(item.total_chunks != len(selected) for item in selected):
        raise SemanticChunkingError("chunks_total_mismatch", "total_chunks no coincide.")
    return "".join(item.content[item.overlap_prefix_chars:] for item in selected)
