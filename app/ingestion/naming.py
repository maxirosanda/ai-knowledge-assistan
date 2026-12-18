"""Stable, filesystem-safe names for ingestion artifacts."""
from __future__ import annotations
import re
import unicodedata
from pathlib import Path


def safe_document_stem(filename: str) -> str:
    """Return a readable portable stem without changing the stored original filename."""
    stem = Path(filename or "documento").stem.strip() or "documento"
    normalized = unicodedata.normalize("NFKD", stem)
    ascii_stem = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", ascii_stem)
    slug = re.sub(r"[_-]{2,}", "_", slug).strip("._-")
    return (slug or "documento")[:100]


def document_folder_name(filename: str, document_id: str) -> str:
    # ID suffix prevents collisions when different uploads share the same filename.
    return f"{safe_document_stem(filename)}_{document_id[:8]}"


def fragment_filename(filename: str, index: int, page_start: int, page_end: int) -> str:
    stem = safe_document_stem(filename)
    return f"{stem}_fragment_{index:04d}_pages_{page_start:04d}-{page_end:04d}.pdf"


def document_storage_dir(storage_dir: Path, filename: str, document_id: str) -> Path:
    """Return the readable canonical folder, migrating legacy UUID-only folders once.

    The short ID suffix keeps equal filenames distinct while retaining the source name.
    Existing documents/{document_id} folders are moved in place so prior artifacts remain usable.
    """
    documents_root = Path(storage_dir) / "documents"
    readable = documents_root / document_folder_name(filename, document_id)
    legacy = documents_root / document_id
    if readable.exists():
        return readable
    if legacy.exists() and legacy.is_dir():
        documents_root.mkdir(parents=True, exist_ok=True)
        legacy.rename(readable)
    return readable
