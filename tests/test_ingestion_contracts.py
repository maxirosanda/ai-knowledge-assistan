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


def test_short_pdf_is_copied_to_filename_based_fragment_folder(tmp_path):
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    service = IngestionService(settings=settings)
    result = service.receive("Teoría de Circuitos 1.pdf", "application/pdf", make_pdf(2))
    fragment_path = Path(result.fragments[0].source_path)
    assert fragment_path.is_file()
    assert fragment_path.parent.parent.name == "fragments_pdfs"
    assert fragment_path.parent.name.startswith("Teoria_de_Circuitos_1_")
    assert fragment_path.name == "Teoria_de_Circuitos_1_fragment_0001_pages_0001-0002.pdf"
    assert Path(result.document.source_path).parent.name == "uploads"


def test_same_original_filename_gets_distinct_fragment_directories(tmp_path):
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    service = IngestionService(settings=settings)
    first = service.receive("Electronica 1.pdf", "application/pdf", make_pdf(1))
    second = service.receive("Electronica 1.pdf", "application/pdf", make_pdf(2))
    first_dir = Path(first.fragments[0].source_path).parent
    second_dir = Path(second.fragments[0].source_path).parent
    assert first_dir != second_dir
    assert first_dir.name.startswith("Electronica_1_")
    assert second_dir.name.startswith("Electronica_1_")


@pytest.mark.asyncio
async def test_markdown_is_written_to_separate_filename_based_directory(tmp_path):
    from types import SimpleNamespace
    from app.ingestion.markdown_converter import OpenAIMarkdownConverter

    settings = get_settings().model_copy(update={
        "ingestion_storage_dir": tmp_path,
        "openai_api_key": "test-key",
    })
    service = IngestionService(settings=settings)
    received = service.receive("Teoría de Circuitos 1.pdf", "application/pdf", make_pdf(1))

    class FakeResponses:
        async def create(self, **kwargs):
            return SimpleNamespace(output_text=(
                "<!-- Página original: 1 -->\n\n"
                "## Página\n\n"
                "### Descripción visual añadida por el modelo\nSin figuras."
            ))

    fake_client = SimpleNamespace(responses=FakeResponses())
    converter = OpenAIMarkdownConverter(settings, client=fake_client)
    result = await converter.convert(received.document, received.fragments[0])
    markdown_path = Path(result.markdown_path)
    assert markdown_path.is_file()
    assert markdown_path.parent.parent.name == "fragments_mardowns"
    assert markdown_path.parent.name.startswith("Teoria_de_Circuitos_1_")
    assert markdown_path.name == "Teoria_de_Circuitos_1_fragment_0001_pages_0001-0001.md"
    assert "fragments_pdfs" not in markdown_path.parts



def test_uploaded_original_is_stored_with_readable_filename_and_unique_suffix(tmp_path):
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    service = IngestionService(settings=settings)

    first = service.receive("Teoría de Circuitos 1.pdf", "application/pdf", make_pdf(1))
    second = service.receive("Teoría de Circuitos 1.pdf", "application/pdf", make_pdf(2))

    first_upload = Path(first.document.source_path)
    second_upload = Path(second.document.source_path)

    assert first_upload.is_file()
    assert second_upload.is_file()
    assert first_upload.parent.name == "uploads"
    assert first_upload.name.startswith("Teoria_de_Circuitos_1_")
    assert first_upload.name.endswith(".pdf")
    assert first_upload != second_upload
    assert first.document.filename == "Teoría de Circuitos 1.pdf"
    assert second.document.filename == "Teoría de Circuitos 1.pdf"


def test_uploaded_text_file_keeps_original_readable_name(tmp_path):
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    service = IngestionService(settings=settings)
    result = service.receive("Apuntes de clase.txt", "text/plain", b"Contenido")

    upload_path = Path(result.document.source_path)
    assert upload_path.is_file()
    assert upload_path.name.startswith("Apuntes_de_clase_")
    assert upload_path.suffix == ".txt"


def test_repeated_identical_upload_is_idempotent_and_does_not_create_second_document_folder(tmp_path):
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    service = IngestionService(settings=settings)
    content = make_pdf(2)
    first = service.receive("mismo.pdf", "application/pdf", content)
    second = service.receive("mismo.pdf", "application/pdf", content)

    assert second.document.document_id == first.document.document_id
    assert len(service.repository.list_documents()) == 1
    assert not (tmp_path / "documents").exists()  # no canonical folder is created before consolidation
    assert len(list((tmp_path / "fragments_pdfs").iterdir())) == 1
