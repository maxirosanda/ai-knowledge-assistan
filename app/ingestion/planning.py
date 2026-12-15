"""Deterministic file validation and page-range planning only."""
from pathlib import Path
from pypdf import PdfReader
from app.core.config import Settings
from app.ingestion.schemas import DocumentType, DocumentFragment


class IngestionValidationError(Exception):
    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


MIME_BY_TYPE = {
    DocumentType.PDF: {"application/pdf", "application/x-pdf"},
    DocumentType.TXT: {"text/plain"},
}


def validate_upload(filename: str | None, content_type: str | None, data: bytes, settings: Settings) -> DocumentType:
    suffix = Path(filename or "").suffix.lower()
    try:
        doc_type = DocumentType(suffix.lstrip("."))
    except ValueError:
        raise IngestionValidationError("extension_invalida", "Solo se admiten archivos PDF y TXT")
    if content_type not in MIME_BY_TYPE[doc_type]:
        raise IngestionValidationError("mime_invalido", "El tipo MIME no coincide con el formato admitido")
    if not data:
        raise IngestionValidationError("archivo_corrupto", "El archivo está vacío")
    if len(data) > settings.ingestion_max_file_size_mb * 1024 * 1024:
        raise IngestionValidationError("archivo_demasiado_grande", "El archivo supera el tamaño máximo permitido")
    if doc_type == DocumentType.PDF:
        if not data.startswith(b"%PDF-"):
            raise IngestionValidationError("archivo_corrupto", "El archivo no tiene una cabecera PDF válida")
    else:
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise IngestionValidationError("codificacion_no_soportada", "El TXT debe estar codificado en UTF-8")
    return doc_type


def inspect_pdf(data: bytes, settings: Settings) -> int:
    try:
        from io import BytesIO
        reader = PdfReader(BytesIO(data), strict=True)
        if reader.is_encrypted:
            raise ValueError("PDF cifrado")
        pages = len(reader.pages)
    except Exception:
        raise IngestionValidationError("archivo_corrupto", "No se pudo leer el PDF o está dañado")
    if pages < 1:
        raise IngestionValidationError("archivo_corrupto", "El PDF no contiene páginas")
    if pages > settings.ingestion_max_pdf_pages:
        raise IngestionValidationError("demasiadas_paginas", "El PDF supera el límite de páginas configurado")
    return pages


def make_page_ranges(page_count: int, max_pages: int) -> list[tuple[int, int]]:
    return [(start, min(start + max_pages - 1, page_count))
            for start in range(1, page_count + 1, max_pages)]


def build_fragments(document_id: str, page_count: int, max_pages: int,
                    source_path: str, source_hash: str) -> list[DocumentFragment]:
    return [
        DocumentFragment(
            fragment_id=__import__("uuid").uuid4().hex,
            document_id=document_id,
            order=index,
            fragment_index=index,
            total_fragments=len(make_page_ranges(page_count, max_pages)),
            page_start=start,
            page_end=end,
            source_path=source_path,
            source_hash=source_hash,
        )
        for index, (start, end) in enumerate(make_page_ranges(page_count, max_pages), start=1)
    ]
