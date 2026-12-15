from io import BytesIO
from pathlib import Path
from pypdf import PdfWriter
import pytest

from app.core.config import get_settings
from app.ingestion.planning import validate_upload, inspect_pdf, make_page_ranges, IngestionValidationError
from app.ingestion.service import IngestionService
from app.ingestion.schemas import ProcessingStatus, IngestionStage


def make_pdf(page_count: int) -> bytes:
    writer = PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=612, height=792)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def test_page_ranges_are_consecutive_blocks_of_three():
    assert make_page_ranges(3, 3) == [(1, 3)]
    assert make_page_ranges(4, 3) == [(1, 3), (4, 4)]
    assert make_page_ranges(8, 3) == [(1, 3), (4, 6), (7, 8)]


def test_pdf_page_count_is_read_from_real_pdf(tmp_path):
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    assert inspect_pdf(make_pdf(4), settings) == 4


def test_rejects_mime_mismatch():
    settings = get_settings()
    with pytest.raises(IngestionValidationError) as exc:
        validate_upload("manual.pdf", "text/plain", b"%PDF-1.7", settings)
    assert exc.value.code == "mime_invalido"


def test_small_pdf_skips_external_splitter_and_large_pdf_prepares_ranges(tmp_path):
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    service = IngestionService(settings=settings)
    small = service.receive("small.pdf", "application/pdf", make_pdf(3))
    assert len(small.fragments) == 1
    split = next(x for x in small.state.stages if x.stage == IngestionStage.SPLITTING)
    assert split.status == ProcessingStatus.COMPLETED

    large = service.receive("large.pdf", "application/pdf", make_pdf(4))
    assert [(x.page_start, x.page_end) for x in large.fragments] == [(1, 3), (4, 4)]
    split = next(x for x in large.state.stages if x.stage == IngestionStage.SPLITTING)
    assert split.status == ProcessingStatus.PENDING


def test_txt_skips_pdf_split_and_has_single_logical_fragment(tmp_path):
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    service = IngestionService(settings=settings)
    result = service.receive("notes.txt", "text/plain", "Hola mundo".encode())
    assert result.document.page_count is None
    assert len(result.fragments) == 1
    assert result.fragments[0].page_start is None
    assert next(x for x in result.state.stages if x.stage == IngestionStage.SPLITTING).status == ProcessingStatus.COMPLETED


def test_document_persists_and_can_be_retrieved(tmp_path):
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    service = IngestionService(settings=settings)
    created = service.receive("notes.txt", "text/plain", b"Contenido UTF-8")
    loaded = service.get(created.document.document_id)
    assert loaded.document.sha256 == created.document.sha256
    assert loaded.fragments[0].fragment_id == created.fragments[0].fragment_id


def test_repository_lists_documents_newest_first(tmp_path):
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    service = IngestionService(settings=settings)
    first = service.receive("first.txt", "text/plain", b"primero")
    second = service.receive("second.txt", "text/plain", b"segundo")
    listed = service.repository.list_documents()
    assert [item.document_id for item in listed] == [second.document.document_id, first.document.document_id]
