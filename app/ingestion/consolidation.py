"""Canonical Markdown assembly with validation, audit copies and atomic publication."""
from __future__ import annotations
import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


from app.ingestion.schemas import DocumentRecord, DocumentFragment, ProcessingStatus


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class ConsolidationError(RuntimeError):
    pass


class MarkdownConsolidator:
    def __init__(self, storage_dir: Path):
        self.storage_dir = Path(storage_dir)

    def document_dir(self, document: DocumentRecord) -> Path:
        # Stable identity is the document ID; no user-provided filename enters this path.
        return self.storage_dir / "documents" / document.document_id

    def consolidate(self, document: DocumentRecord, fragments: list[DocumentFragment],
                    artifacts: dict[str, Any]) -> dict[str, Any]:
        conversions = artifacts.get("conversions", [])
        if not fragments or len(conversions) != len(fragments):
            raise ConsolidationError("Hay fragmentos faltantes o conversiones incompletas")
        if any(f.status != ProcessingStatus.COMPLETED for f in fragments):
            raise ConsolidationError("Todos los fragmentos deben estar completados")
        by_id: dict[str, dict] = {}
        for item in conversions:
            fid = item.get("fragment_id")
            if not fid or fid in by_id:
                raise ConsolidationError("Hay conversiones duplicadas o sin fragment_id")
            by_id[fid] = item
        ordered = sorted(fragments, key=lambda f: (f.fragment_index, f.order))
        if len({f.fragment_index for f in ordered}) != len(ordered):
            raise ConsolidationError("Hay fragment_index duplicados")
        if [f.fragment_index for f in ordered] != list(range(1, len(ordered) + 1)):
            raise ConsolidationError("La secuencia de fragment_index está incompleta")
        if document.document_type == "pdf":
            cursor = 1
            for f in ordered:
                if f.page_start is None or f.page_end is None or f.page_start != cursor or f.page_end < f.page_start:
                    raise ConsolidationError("Los rangos de páginas faltan, se superponen o no son consecutivos")
                cursor = f.page_end + 1
            if cursor != (document.page_count or 0) + 1:
                raise ConsolidationError("Los fragmentos no cubren todas las páginas del PDF original")
        parts: list[str] = []
        for position, fragment in enumerate(ordered):
            item = by_id.get(fragment.fragment_id)
            if not item or item.get("status", "completado") != "completado":
                raise ConsolidationError(f"La conversión del fragmento {fragment.fragment_index} no está completada")
            if item.get("document_id") != document.document_id or item.get("fragment_order") != fragment.order:
                raise ConsolidationError("La conversión pertenece a otro documento o fragmento")
            markdown = item.get("markdown")
            if not isinstance(markdown, str) or not markdown.strip():
                raise ConsolidationError(f"El Markdown del fragmento {fragment.fragment_index} está vacío")
            if item.get("markdown_sha256") != _digest(markdown.encode("utf-8")):
                raise ConsolidationError(f"El hash del fragmento {fragment.fragment_index} no coincide")
            if item.get("page_start") != fragment.page_start or item.get("page_end") != fragment.page_end:
                raise ConsolidationError("Los rangos de la conversión no coinciden con los del fragmento")
            if document.document_type == "pdf":
                markers = [int(value) for value in re.findall(r"<!--\s*Página original:\s*(\d+)\s*-->", markdown)]
                if markers != list(range(fragment.page_start, fragment.page_end + 1)):
                    raise ConsolidationError(f"Faltan marcadores de página válidos en el fragmento {fragment.fragment_index}")
            parts.append(markdown.rstrip())

        target_dir = self.document_dir(document)
        fragments_dir = target_dir / "fragments"
        target_dir.mkdir(parents=True, exist_ok=True)
        fragments_dir.mkdir(parents=True, exist_ok=True)
        # Preserve the exact uploaded original; copy atomically only when absent.
        original = Path(document.source_path)
        if not original.is_file():
            raise ConsolidationError("No se encuentra el archivo original")
        canonical_original = target_dir / f"original{original.suffix.lower()}"
        if not canonical_original.exists():
            tmp_original = canonical_original.with_name(canonical_original.name + ".tmp")
            shutil.copyfile(original, tmp_original)
            os.replace(tmp_original, canonical_original)

        # Persist audit fragments before publishing the canonical file.
        for fragment, markdown in zip(ordered, parts):
            fragment_target = fragments_dir / f"fragment_{fragment.fragment_index:03d}.md"
            tmp = fragment_target.with_name(fragment_target.name + ".tmp")
            tmp.write_text(markdown + "\n", encoding="utf-8")
            os.replace(tmp, fragment_target)

        # Explicit boundaries, with no rewriting or deduplication of source content.
        consolidated = ("\n\n---\n\n").join(parts) + "\n"
        markdown_bytes = consolidated.encode("utf-8")
        target = target_dir / "document.md"
        fd, temp_name = tempfile.mkstemp(prefix=".document-", suffix=".tmp", dir=target_dir)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(markdown_bytes)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, target)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

        now = datetime.now(timezone.utc)
        metadata_path = target_dir / "metadata.json"
        previous = {}
        if metadata_path.exists():
            try:
                previous = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                previous = {}
        metadata = {
            "document_id": document.document_id,
            "original_filename": document.filename,
            "document_type": str(document.document_type),
            "page_count": document.page_count,
            "created_at": previous.get("created_at", document.created_at.isoformat()),
            "updated_at": now.isoformat(),
            "version": document.version,
            "original_sha256": _digest(original.read_bytes()),
            "markdown_sha256": _digest(markdown_bytes),
            "fragment_count": len(ordered),
            "consolidation_status": "completado",
            "canonical_markdown": str(target),
            "original_file": str(canonical_original),
        }
        meta_tmp = metadata_path.with_name("metadata.json.tmp")
        meta_tmp.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(meta_tmp, metadata_path)
        return {"consolidated_markdown": consolidated,
                "consolidation": {"status": "completado", "path": str(target),
                                  "metadata_path": str(metadata_path),
                                  "markdown_sha256": metadata["markdown_sha256"],
                                  "fragment_count": len(ordered)}}


class MarkdownConsolidationStageHandler:
    def __init__(self, storage_dir: Path):
        self.consolidator = MarkdownConsolidator(storage_dir)

    async def execute(self, document, fragments, artifacts):
        return self.consolidator.consolidate(document, fragments, artifacts)
