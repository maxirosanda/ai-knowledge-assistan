"""Vision-enabled, one-Responses-call-per-fragment PDF to Markdown conversion."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import re
from pathlib import Path
from typing import Any

import fitz

from app.core.config import Settings
from app.ingestion.schemas import ConversionResult, DocumentFragment, DocumentRecord
from app.ingestion.naming import document_folder_name

logger = logging.getLogger(__name__)
PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "pdf_to_markdown_v1.md"
PAGE_MARKER = re.compile(r"<!--\s*Página original:\s*(\d+)\s*-->")


def normalize_model_markdown(markdown: str) -> str:
    """Remove only a whole-response Markdown fence; preserve legitimate inner code fences."""
    value = markdown.strip()
    match = re.fullmatch(r"```(?:markdown|md)\s*\r?\n([\s\S]*?)\r?\n```", value, re.IGNORECASE)
    if match:
        return match.group(1).strip() + "\n"
    return value


class MarkdownConversionError(RuntimeError):
    """Safe conversion failure with a stable machine-readable reason."""
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class OpenAIMarkdownConverter:
    def __init__(self, settings: Settings, client: Any | None = None):
        self.settings = settings
        # Delay client creation until conversion starts so configuration failures
        # are captured by the stage orchestrator and shown in the UI.
        self.client = client
        self.model = settings.ingestion_markdown_model
        self.prompt_path = settings.ingestion_markdown_prompt_path

    def _prompt(self) -> str:
        path = Path(self.prompt_path)
        try:
            prompt = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise MarkdownConversionError("prompt_missing", "No se encontró el prompt de conversión configurado.") from exc
        if not prompt.strip():
            raise MarkdownConversionError("prompt_empty", "El prompt de conversión está vacío.")
        return prompt

    @staticmethod
    def _render_pages(pdf_path: Path, page_start: int | None, page_end: int | None,
                      dpi: int) -> list[tuple[int, str, str]]:
        if not pdf_path.is_file():
            raise MarkdownConversionError("fragment_missing", f"No se encontró el PDF del fragmento: {pdf_path.name}.")
        try:
            with fitz.open(pdf_path) as pdf:
                if pdf.is_encrypted:
                    raise ValueError("PDF protegido con contraseña")
                total_pages = len(pdf)
                if page_start is None or page_end is None:
                    first_index, last_index = 0, total_pages
                    original_start = page_start or 1
                else:
                    expected_count = page_end - page_start + 1
                    # iLovePDF outputs one PDF per fragment; in some legacy records
                    # source_path still points to the complete source PDF.
                    if total_pages == expected_count:
                        first_index, last_index, original_start = 0, total_pages, page_start
                    elif total_pages >= page_end:
                        first_index, last_index, original_start = page_start - 1, page_end, page_start
                    else:
                        raise ValueError(
                            f"El PDF tiene {total_pages} páginas y no permite extraer el rango original {page_start}-{page_end}"
                        )
                rendered = []
                matrix = fitz.Matrix(dpi / 72, dpi / 72)
                for local_index in range(first_index, last_index):
                    page = pdf.load_page(local_index)
                    pixmap = page.get_pixmap(matrix=matrix, alpha=False)
                    image = pixmap.tobytes("png")
                    text = page.get_text("text", sort=True) or ""
                    original_page = original_start + (local_index - first_index)
                    rendered.append((original_page, text, base64.b64encode(image).decode("ascii")))
                return rendered
        except MarkdownConversionError:
            raise
        except Exception as exc:
            logger.exception("Could not render PDF fragment %s", pdf_path)
            raise MarkdownConversionError("pdf_render_failed", f"No se pudo renderizar {pdf_path.name}: {exc}") from exc

    @staticmethod
    def validate_markdown(markdown: str, expected_pages: list[int]) -> list[str]:
        if not isinstance(markdown, str) or not markdown.strip():
            raise MarkdownConversionError("empty_response", "OpenAI devolvió una conversión vacía.")
        found = [int(value) for value in PAGE_MARKER.findall(markdown)]
        if found != expected_pages:
            missing = sorted(set(expected_pages) - set(found))
            duplicated = sorted({page for page in found if found.count(page) > 1})
            raise MarkdownConversionError(
                "incomplete_response",
                f"La conversión no representa todas las páginas en orden. Faltantes: {missing}; duplicadas: {duplicated}; recibidas: {found}.",
            )
        warnings = []
        if re.search(r"\[(?:texto|fórmula|símbolo).*?ilegible.*?\]", markdown, re.IGNORECASE):
            warnings.append("El modelo indicó contenido total o parcialmente ilegible en una o más páginas.")
        if "Descripción visual añadida por el modelo" not in markdown:
            warnings.append("No se detectó una sección explícita de descripción visual; revisar manualmente si el PDF contiene figuras.")
        return warnings

    async def convert(self, document: DocumentRecord, fragment: DocumentFragment) -> ConversionResult:
        if document.document_type != "pdf":
            raise MarkdownConversionError("unsupported_document", "La conversión visual está implementada para fragmentos PDF.")
        if not self.settings.openai_api_key and self.client is None:
            raise MarkdownConversionError("openai_not_configured", "Falta configurar OPENAI_API_KEY en el archivo .env.")
        if self.client is None:
            try:
                from openai import AsyncOpenAI
            except ImportError as exc:
                raise MarkdownConversionError("openai_sdk_missing", "Falta instalar el paquete openai definido en requirements.txt.") from exc
            self.client = AsyncOpenAI(
                api_key=self.settings.openai_api_key,
                timeout=self.settings.openai_timeout_seconds,
                max_retries=0,
            )
        pdf_path = Path(fragment.source_path or "")
        rendered = self._render_pages(pdf_path, fragment.page_start, fragment.page_end,
                                      self.settings.ingestion_markdown_render_dpi)
        if not rendered:
            raise MarkdownConversionError("no_pages", "El fragmento no contiene páginas para convertir.")
        prompt = self._prompt()
        expected_pages = [item[0] for item in rendered]
        page_text = []
        content: list[dict[str, Any]] = [{"type": "input_text", "text": (
            f"Metadatos del fragmento:\n- document_id: {document.document_id}\n"
            f"- fragment_id: {fragment.fragment_id}\n- archivo original: {document.filename}\n"
            f"- páginas originales: {fragment.page_start}-{fragment.page_end}\n"
            f"- prompt_version: {self.settings.ingestion_markdown_prompt_version}\n\n"
            "Texto extraído auxiliar por página (puede contener errores OCR):\n"
        )}]
        for page_number, extracted, image_b64 in rendered:
            page_text.append(f"--- Página original {page_number} ---\n{extracted or '[Sin texto extraíble]'}")
            content.append({"type": "input_text", "text": f"Página original {page_number}: inspeccioná la imagen siguiente y contrastala con el texto auxiliar."})
            content.append({"type": "input_image", "image_url": f"data:image/png;base64,{image_b64}", "detail": "high"})
        content.insert(0, {"type": "input_text", "text": prompt})
        content.insert(2, {"type": "input_text", "text": "\n\n".join(page_text)})
        try:
            response = await self.client.responses.create(
                model=self.model,
                input=[{"role": "user", "content": content}],
            )
            markdown = normalize_model_markdown(getattr(response, "output_text", None) or "")
        except Exception as exc:
            logger.exception("OpenAI Markdown conversion failed for fragment %s", fragment.fragment_id)
            detail = str(exc).strip().replace("\n", " ")[:500]
            raise MarkdownConversionError(
                "openai_request_failed",
                f"Falló la solicitud a OpenAI al convertir el fragmento {fragment.order} (páginas {fragment.page_start}-{fragment.page_end}). "
                f"Detalle técnico: {detail or type(exc).__name__}.",
            ) from exc
        warnings = self.validate_markdown(markdown, expected_pages)
        output_dir = (self.settings.ingestion_storage_dir / "fragments_mardowns" /
                      document_folder_name(document.filename, document.document_id))
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{pdf_path.stem}.md"
        output_path.write_text(markdown.rstrip() + "\n", encoding="utf-8")
        digest = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
        return ConversionResult(
            document_id=document.document_id,
            fragment_id=fragment.fragment_id,
            fragment_order=fragment.order,
            page_start=fragment.page_start,
            page_end=fragment.page_end,
            markdown=markdown,
            markdown_sha256=digest,
            model=self.model,
            status="completado",
            warnings=warnings,
            markdown_path=str(output_path),
            prompt_version=self.settings.ingestion_markdown_prompt_version,
        )


class MarkdownConversionStageHandler:
    def __init__(self, converter: OpenAIMarkdownConverter):
        self.converter = converter

    async def execute(self, document: DocumentRecord, fragments: list[DocumentFragment],
                      artifacts: dict[str, Any]) -> dict[str, Any]:
        existing = {item.get("fragment_id"): item for item in artifacts.get("conversions", [])}
        results: list[dict[str, Any]] = []
        # One independent OpenAI request per fragment, kept in original order.
        for fragment in sorted(fragments, key=lambda item: item.order):
            try:
                result = await self.converter.convert(document, fragment)
            except MarkdownConversionError as exc:
                raise MarkdownConversionError(
                    exc.code,
                    f"Fragmento {fragment.order}/{len(fragments)} (páginas {fragment.page_start}-{fragment.page_end}): {exc}",
                ) from exc
            results.append(result.model_dump(mode="json"))
        return {"conversions": results, "markdown_prompt_version": self.converter.settings.ingestion_markdown_prompt_version}
