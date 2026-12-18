import asyncio
from pathlib import Path
from types import SimpleNamespace

import fitz
import pytest

from app.ingestion.markdown_converter import (
    MarkdownConversionError, OpenAIMarkdownConverter, MarkdownConversionStageHandler, normalize_model_markdown,
)
from app.ingestion.schemas import DocumentRecord, DocumentFragment
from app.core.config import get_settings


class FakeResponses:
    def __init__(self, output=None, error=None):
        self.output = output
        self.error = error
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(output_text=self.output)


class FakeClient:
    def __init__(self, output=None, error=None):
        self.responses = FakeResponses(output, error)


def make_pdf(path: Path, pages=1):
    pdf = fitz.open()
    for number in range(1, pages + 1):
        page = pdf.new_page(width=900, height=650)
        page.insert_text((40, 40), f"Página {number}: título y texto técnico", fontsize=16)
        # Tabla-like grid, formula, chart axes/curve, and circuit-like schematic.
        for x in (40, 160, 280): page.draw_line((x, 90), (x, 160))
        for y in (90, 125, 160): page.draw_line((40, y), (280, y))
        page.insert_text((45, 185), "V = R · I", fontsize=12)
        page.draw_line((350, 160), (350, 80), width=2)
        page.draw_line((350, 160), (500, 160), width=2)
        page.draw_polyline([fitz.Point(355, 150), fitz.Point(390, 130), fitz.Point(430, 105), fitz.Point(490, 85)], width=2)
        page.draw_rect(fitz.Rect(570, 100, 640, 140), width=2)
        page.insert_text((575, 125), "R1", fontsize=10)
        page.draw_line((500, 120), (570, 120), width=2)
    pdf.save(path)
    pdf.close()


def setup(tmp_path, output=None, error=None):
    pdf_path = tmp_path / "sample_fragment.pdf"
    make_pdf(pdf_path, 3)
    settings = get_settings().model_copy(update={
        "openai_api_key": "test-key",
        "ingestion_markdown_model": "gpt-4o",
        "ingestion_markdown_prompt_path": Path(__file__).parents[1] / "app/ingestion/prompts/pdf_to_markdown_v1.md",
        "ingestion_markdown_render_dpi": 120,
    })
    client = FakeClient(output, error)
    converter = OpenAIMarkdownConverter(settings, client=client)
    document = DocumentRecord(
        document_id="doc-1", filename="manual.pdf", document_type="pdf", mime_type="application/pdf",
        size_bytes=1, sha256="abc", page_count=3, source_path=str(pdf_path),
    )
    fragment = DocumentFragment(
        fragment_id="frag-1", document_id="doc-1", order=1, fragment_index=1, total_fragments=1,
        page_start=4, page_end=6, source_path=str(pdf_path), source_hash="abc",
    )
    return converter, client, document, fragment


def valid_md():
    return "\n\n".join(f"<!-- Página original: {n} -->\n## Página {n}\nTexto y tabla.\n\n**Descripción visual añadida por el modelo:**\nDiagrama, curva y esquema visibles." for n in (4, 5, 6))


def test_sends_all_page_images_and_text_and_saves_markdown(tmp_path):
    converter, client, document, fragment = setup(tmp_path, valid_md())
    result = asyncio.run(converter.convert(document, fragment))
    assert result.status == "completado"
    assert result.prompt_version == "1.0.0"
    assert result.markdown_path and Path(result.markdown_path).is_file()
    request_content = client.responses.calls[0]["input"][0]["content"]
    assert sum(item["type"] == "input_image" for item in request_content) == 3
    assert sum(item["type"] == "input_text" for item in request_content) >= 5
    assert [int(x) for x in __import__("re").findall(r"Página original: (\d+)", result.markdown)] == [4, 5, 6]


def test_rejects_empty_response(tmp_path):
    converter, _, document, fragment = setup(tmp_path, "  ")
    with pytest.raises(MarkdownConversionError, match="vacía"):
        asyncio.run(converter.convert(document, fragment))


def test_rejects_incomplete_or_out_of_order_pages(tmp_path):
    converter, _, document, fragment = setup(tmp_path, "<!-- Página original: 4 -->\nTexto\n<!-- Página original: 6 -->\nTexto")
    with pytest.raises(MarkdownConversionError, match="no representa todas las páginas"):
        asyncio.run(converter.convert(document, fragment))


def test_accepts_explicitly_unreadable_content_with_warning(tmp_path):
    md = valid_md().replace("Texto y tabla.", "[texto ilegible]")
    converter, _, document, fragment = setup(tmp_path, md)
    result = asyncio.run(converter.convert(document, fragment))
    assert any("ilegible" in warning for warning in result.warnings)


def test_maps_openai_error_to_safe_conversion_error(tmp_path):
    converter, _, document, fragment = setup(tmp_path, error=RuntimeError("provider down"))
    with pytest.raises(MarkdownConversionError, match="Falló la solicitud"):
        asyncio.run(converter.convert(document, fragment))


def test_renders_original_pdf_using_fragment_original_page_range(tmp_path):
    original = tmp_path / "original.pdf"
    make_pdf(original, 9)
    rendered = OpenAIMarkdownConverter._render_pages(original, 4, 6, 100)
    assert [item[0] for item in rendered] == [4, 5, 6]
    assert all(item[1].startswith(f"Página {number}:") for item, number in zip(rendered, (4, 5, 6)))


def test_normalize_outer_markdown_fence_only():
    wrapped = "```markdown\n# Título\n\nTexto.\n```"
    assert normalize_model_markdown(wrapped) == "# Título\n\nTexto.\n"


def test_normalize_preserves_legitimate_inner_code_fence():
    source = "# Código\n\n```python\nprint('hola')\n```"
    assert normalize_model_markdown(source) == source
