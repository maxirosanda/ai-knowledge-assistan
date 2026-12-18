import asyncio
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.ingestion.schemas import DocumentRecord, DocumentType
from app.ingestion.naming import document_storage_dir, document_folder_name
from app.ingestion.semantic_chunking import (
    OpenAISemanticChunker, SemanticChunkingError, SemanticChunkingOutput,
    ProposedChunk, SemanticChunkingStageHandler, reconstruct_markdown, markdown_blocks,
)


class FakeResponses:
    def __init__(self, parsed=None, status="completed", output=None):
        self.parsed, self.status, self.output = parsed, status, output or []
        self.calls = []

    async def parse(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(output_parsed=self.parsed, status=self.status, output=self.output,
                               incomplete_details=None)


class FakeClient:
    def __init__(self, responses):
        self.responses = responses


def make_chunk(ids, title="Tema", path=None, start=None, end=None):
    return ProposedChunk(block_ids=ids, section_title=title, section_path=path or ["Tema"],
                         page_start=start, page_end=end, overlap_context=False, warnings=[])


def setup_document(tmp_path, markdown, document_id="doc-1", page_count=1, filename="tema.pdf"):
    doc_dir = tmp_path / "documents" / document_folder_name(filename, document_id)
    doc_dir.mkdir(parents=True, exist_ok=True)
    (doc_dir / "document.md").write_text(markdown, encoding="utf-8")
    (doc_dir / "metadata.json").write_text(json.dumps({
        "document_id": document_id, "original_filename": filename, "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "markdown_sha256": hashlib.sha256(markdown.encode()).hexdigest(),
    }), encoding="utf-8")
    document = DocumentRecord(document_id=document_id, filename=filename,
        document_type=DocumentType.PDF if filename.endswith(".pdf") else DocumentType.TXT,
        mime_type="application/pdf" if filename.endswith(".pdf") else "text/plain",
        size_bytes=len(markdown), sha256="abc", page_count=page_count,
        source_path="/tmp/original.pdf")
    return doc_dir, document


def test_markdown_blocks_are_lossless_for_fences_tables_and_page_markers():
    markdown = (
        "<!-- Página original: 1 -->\n# Tema\n\nPárrafo uno.\ncontinúa.\n\n"
        "| A | B |\n|---|---|\n| 1 | 2 |\n\n"
        "```python\nprint('hola')\n\nprint('mundo')\n```\n\nFin.\n"
    )
    blocks = markdown_blocks(markdown)
    assert "".join(block["content"] for block in blocks) == markdown
    assert len(blocks) >= 4
    code_block = next(block["content"] for block in blocks if "```python" in block["content"])
    assert "print('mundo')" in code_block


def test_block_ids_produce_exact_chunks_and_reconstruction(tmp_path):
    markdown = "# Tema\n\nTexto exacto.\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"
    blocks = markdown_blocks(markdown)
    parsed = SemanticChunkingOutput(chunks=[
        make_chunk([blocks[0]["block_id"], blocks[1]["block_id"]], "Tema", ["Tema"]),
        make_chunk([block["block_id"] for block in blocks[2:]], "Tabla", ["Tema", "Tabla"]),
    ])
    fake = FakeResponses(parsed)
    settings = Settings(ingestion_storage_dir=tmp_path, openai_api_key="test")
    handler = SemanticChunkingStageHandler(settings, FakeClient(fake))
    doc_dir, document = setup_document(tmp_path, markdown)
    output = asyncio.run(handler.execute(document, [], {}))
    saved = json.loads((doc_dir / "chunks.json").read_text(encoding="utf-8"))
    assert output["content_validated"] is True
    assert [item["chunk_index"] for item in saved["chunks"]] == [1, 2]
    assert reconstruct_markdown(doc_dir / "chunks.json", "doc-1", 1) == markdown
    assert fake.calls[0]["text_format"] is SemanticChunkingOutput
    request = fake.calls[0]["input"][1]["content"]
    assert '"block_id": "B000001"' in request


def test_rejects_missing_duplicate_or_reordered_block_ids(tmp_path):
    markdown = "# A\n\nTexto A.\n\n# B\n\nTexto B.\n"
    blocks = markdown_blocks(markdown)
    invalid = SemanticChunkingOutput(chunks=[
        make_chunk([blocks[0]["block_id"], blocks[2]["block_id"]]),
        make_chunk([blocks[2]["block_id"]]),
    ])
    settings = Settings(ingestion_storage_dir=tmp_path, openai_api_key="test")
    handler = SemanticChunkingStageHandler(settings, FakeClient(FakeResponses(invalid)))
    doc_dir, document = setup_document(tmp_path, markdown)
    with pytest.raises(SemanticChunkingError, match="asignación semántica"):
        asyncio.run(handler.execute(document, [], {}))
    assert not (doc_dir / "chunks.json").exists()


def test_page_ranges_are_derived_from_original_markers(tmp_path):
    markdown = "<!-- Página original: 1 -->\n# Tema\n\nTexto.\n\n<!-- Página original: 2 -->\nMás texto.\n"
    blocks = markdown_blocks(markdown)
    proposed = SemanticChunkingOutput(chunks=[make_chunk([b["block_id"] for b in blocks], start=1, end=99)])
    settings = Settings(ingestion_storage_dir=tmp_path, openai_api_key="test")
    handler = SemanticChunkingStageHandler(settings, FakeClient(FakeResponses(proposed)))
    doc_dir, document = setup_document(tmp_path, markdown, page_count=2)
    asyncio.run(handler.execute(document, [], {}))
    saved = json.loads((doc_dir / "chunks.json").read_text(encoding="utf-8"))
    assert saved["chunks"][0]["page_start"] == 1
    assert saved["chunks"][0]["page_end"] == 2
    assert saved["chunks"][0]["warnings"]


def test_single_block_document_is_supported(tmp_path):
    markdown = "Texto breve sin títulos."
    blocks = markdown_blocks(markdown)
    parsed = SemanticChunkingOutput(chunks=[make_chunk([blocks[0]["block_id"]], title=None, path=[])])
    handler = SemanticChunkingStageHandler(Settings(ingestion_storage_dir=tmp_path, openai_api_key="test"),
                                           FakeClient(FakeResponses(parsed)))
    doc_dir, document = setup_document(tmp_path, markdown, filename="nota.txt", page_count=None)
    result = asyncio.run(handler.execute(document, [], {}))
    assert result["total_chunks"] == 1
    assert reconstruct_markdown(doc_dir / "chunks.json", document.document_id, 1) == markdown


def test_incomplete_response_is_rejected():
    chunker = OpenAISemanticChunker(Settings(openai_api_key="test"), FakeClient(FakeResponses(None, status="incomplete")))
    with pytest.raises(SemanticChunkingError, match="incompleta"):
        asyncio.run(chunker.chunk("contenido"))


def test_refusal_is_rejected():
    refusal = SimpleNamespace(type="message", content=[SimpleNamespace(type="refusal")])
    chunker = OpenAISemanticChunker(Settings(openai_api_key="test"), FakeClient(FakeResponses(None, output=[refusal])))
    with pytest.raises(SemanticChunkingError, match="rechazó"):
        asyncio.run(chunker.chunk("contenido"))


def test_page_schema_rejects_inverted_range():
    with pytest.raises(ValueError):
        ProposedChunk(block_ids=["B000001"], section_title=None, section_path=[], page_start=3,
                      page_end=2, overlap_context=False, warnings=[])


def test_timeout_is_reported_as_retryable_semantic_timeout():
    class TimeoutResponses:
        async def parse(self, **kwargs):
            raise type("APITimeoutError", (Exception,), {})("Request timed out")
    chunker = OpenAISemanticChunker(Settings(openai_api_key="test", ingestion_chunking_timeout_seconds=600),
                                   FakeClient(TimeoutResponses()))
    with pytest.raises(SemanticChunkingError) as error:
        asyncio.run(chunker.chunk("# Documento\n\nTexto"))
    assert error.value.code == "openai_timeout"


def test_reconstruction_rejects_missing_indices(tmp_path):
    path = tmp_path / "chunks.json"
    path.write_text(json.dumps({"document": {}, "chunks": []}), encoding="utf-8")
    with pytest.raises(SemanticChunkingError):
        reconstruct_markdown(path, "doc", 1)
