import asyncio
import hashlib
import json
from pathlib import Path

import pytest
from app.core.config import get_settings
from app.ingestion.consolidation import MarkdownConsolidator, ConsolidationError, MarkdownConsolidationStageHandler
from app.ingestion.schemas import DocumentRecord, DocumentFragment, ProcessingStatus
from app.ingestion.naming import document_folder_name


def make_doc(tmp_path, pages=4):
    original = tmp_path / "source.pdf"
    original.write_bytes(b"%PDF-test-original")
    return DocumentRecord(document_id="doc-123", filename="source.pdf", document_type="pdf",
        mime_type="application/pdf", size_bytes=original.stat().st_size,
        sha256=hashlib.sha256(original.read_bytes()).hexdigest(), page_count=pages,
        source_path=str(original))


def make_fragment(index, start, end, total=2):
    return DocumentFragment(fragment_id=f"frag-{index}", document_id="doc-123", order=index,
        fragment_index=index, total_fragments=total, page_start=start, page_end=end,
        status=ProcessingStatus.COMPLETED)


def conversion(fragment, markdown):
    return {"document_id": "doc-123", "fragment_id": fragment.fragment_id,
        "fragment_order": fragment.order, "page_start": fragment.page_start,
        "page_end": fragment.page_end, "markdown": markdown,
        "markdown_sha256": hashlib.sha256(markdown.encode()).hexdigest(), "status": "completado"}


def test_out_of_order_fragments_are_sorted_and_preserve_repeated_content(tmp_path):
    doc = make_doc(tmp_path)
    first, second = make_fragment(1, 1, 2), make_fragment(2, 3, 4)
    artifacts = {"conversions": [conversion(second, "<!-- Página original: 3 -->\nRepetido\n<!-- Página original: 4 -->"),
                                  conversion(first, "<!-- Página original: 1 -->\nRepetido\n<!-- Página original: 2 -->")]}
    result = MarkdownConsolidator(tmp_path).consolidate(doc, [second, first], artifacts)
    content = Path(result["consolidation"]["path"]).read_text(encoding="utf-8")
    assert content.index("Página original: 1") < content.index("Página original: 3")
    assert content.count("Repetido") == 2
    assert (Path(result["consolidation"]["path"]).parent / "fragments" / "fragment_001.md").is_file()


@pytest.mark.parametrize("fragments,conversions", [
    ([make_fragment(1, 1, 2)], []),
    ([make_fragment(1, 1, 2), make_fragment(1, 3, 4)], []),
    ([make_fragment(1, 1, 2), make_fragment(2, 3, 4)], [conversion(make_fragment(1, 1, 2), "x"),
                                                           conversion(make_fragment(2, 3, 4), "y")]),
])
def test_missing_duplicate_or_failed_inputs_are_rejected_without_publishing(tmp_path, fragments, conversions):
    doc = make_doc(tmp_path)
    if fragments and fragments[0].fragment_index == 1 and len(fragments) == 1:
        fragments[0].status = ProcessingStatus.COMPLETED
    if len(fragments) == 2 and fragments[1].fragment_index == 1:
        fragments[1].fragment_index = 2
    if len(conversions) == 2:
        fragments[1].status = ProcessingStatus.FAILED
    with pytest.raises(ConsolidationError):
        MarkdownConsolidator(tmp_path).consolidate(doc, fragments, {"conversions": conversions})
    assert not (tmp_path / "documents" / document_folder_name(doc.filename, doc.document_id) / "document.md").exists()


def test_single_part_and_retry_are_idempotent(tmp_path):
    doc = make_doc(tmp_path, pages=2)
    fragment = make_fragment(1, 1, 2, total=1)
    fragment.fragment_index = 1
    fragment.order = 1
    fragment.markdown_path = None
    handler = MarkdownConsolidationStageHandler(tmp_path)
    artifacts = {"conversions": [conversion(fragment, "<!-- Página original: 1 -->\nÚnico\n<!-- Página original: 2 -->") ]}
    first = asyncio.run(handler.execute(doc, [fragment], artifacts))
    second = asyncio.run(handler.execute(doc, [fragment], artifacts))
    path = Path(second["consolidation"]["path"])
    assert path.read_text(encoding="utf-8").count("Único") == 1
    assert first["consolidation"]["markdown_sha256"] == second["consolidation"]["markdown_sha256"]
    metadata = json.loads((path.parent / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["original_filename"] == "source.pdf"
    assert metadata["page_count"] == 2
    assert metadata["consolidation_status"] == "completado"


def test_txt_generates_canonical_markdown_without_pdf_conversion(tmp_path):
    from app.ingestion.service import IngestionService
    from app.ingestion.schemas import IngestionStage
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    service = IngestionService(settings=settings)
    received = service.receive("notas.txt", "text/plain", "Línea 1\n\nLínea 2".encode("utf-8"))
    assert received.document.page_count is None
    assert received.fragments[0].status == ProcessingStatus.COMPLETED
    artifacts = service.repository.get_artifacts(received.document.document_id)
    result = MarkdownConsolidator(tmp_path).consolidate(received.document, received.fragments, artifacts)
    canonical = Path(result["consolidation"]["path"])
    assert canonical.read_text(encoding="utf-8") == "Línea 1\n\nLínea 2\n"
    assert canonical.parent.joinpath("original.txt").is_file()


def test_document_folder_uses_original_filename_and_migrates_legacy_uuid_folder(tmp_path):
    from app.ingestion.naming import document_storage_dir

    doc = make_doc(tmp_path)
    legacy = tmp_path / "documents" / doc.document_id
    legacy.mkdir(parents=True)
    (legacy / "document.md").write_text("contenido previo", encoding="utf-8")

    target = document_storage_dir(tmp_path, doc.filename, doc.document_id)

    assert target.name == "source_" + doc.document_id[:8]
    assert (target / "document.md").read_text(encoding="utf-8") == "contenido previo"
    assert not legacy.exists()
