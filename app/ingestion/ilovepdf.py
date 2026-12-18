"""iLoveAPI REST adapter for splitting PDFs into fixed page ranges.

Uses only documented iLoveAPI endpoints and keeps credentials server-side.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
import zipfile
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import jwt
import time
from pypdf import PdfReader

from app.core.config import Settings
from app.ingestion.planning import make_page_ranges
from app.ingestion.schemas import DocumentFragment, DocumentRecord
from app.ingestion.naming import fragment_filename, safe_document_stem

logger = logging.getLogger(__name__)


class ILovePDFError(RuntimeError):
    """Base class for safe, typed iLoveAPI errors."""
    code = "ilovepdf_error"
    retryable = False


class ILovePDFConfigurationError(ILovePDFError):
    code = "ilovepdf_not_configured"


class ILovePDFAuthenticationError(ILovePDFError):
    code = "ilovepdf_authentication_failed"


class ILovePDFTimeoutError(ILovePDFError):
    code = "ilovepdf_timeout"
    retryable = True


class ILovePDFResponseError(ILovePDFError):
    code = "ilovepdf_unexpected_response"


class ILovePDFDownloadError(ILovePDFError):
    code = "ilovepdf_incomplete_download"
    retryable = True


class ILovePDFTransientError(ILovePDFError):
    code = "ilovepdf_transient_error"
    retryable = True


class ILovePDFClient:
    """REST client using iLoveAPI official HS256 Bearer JWT authentication."""

    API_BASE = "https://api.ilovepdf.com"

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        if not (settings.ilovepdf_public_key or "").strip() or not (settings.ilovepdf_secret_key or "").strip():
            raise ILovePDFConfigurationError(
                "Falta configurar ILOVEPDF_PUBLIC_KEY e ILOVEPDF_SECRET_KEY en el archivo .env."
            )
        self.settings = settings
        self.transport = transport
        self._token: str | None = None
        self._token_expires_at = 0

    def _headers(self) -> dict[str, str]:
        # iLoveAPI requires a locally signed HS256 JWT; public key is its jti.
        now = int(time.time())
        if self._token is None or now >= self._token_expires_at - 120:
            delay = 5400  # Clock-skew allowance used by the official Python SDK.
            payload = {
                "iss": "", "aud": "", "iat": now - delay, "nbf": now - delay,
                "exp": now + 3600 + delay, "jti": self.settings.ilovepdf_public_key,
            }
            self._token = jwt.encode(payload, self.settings.ilovepdf_secret_key, algorithm="HS256")
            self._token_expires_at = now + 3600
        return {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}

    async def _request(self, method: str, url: str, *, files=None, data=None, json=None,
                       content=None, expected: tuple[int, ...] = (200, 201)) -> httpx.Response:
        last: Exception | None = None
        attempts = self.settings.ilovepdf_max_retries + 1
        for attempt in range(attempts):
            try:
                async with httpx.AsyncClient(timeout=self.settings.ilovepdf_timeout_seconds,
                                             transport=self.transport, follow_redirects=True) as client:
                    response = await client.request(method, url, headers=self._headers(),
                        files=files, data=data, json=json, content=content)
                if response.status_code == 401:
                    raise ILovePDFAuthenticationError("iLovePDF rechazó las credenciales configuradas")
                if response.status_code == 429 or response.status_code >= 500:
                    raise ILovePDFTransientError(f"iLovePDF respondió HTTP {response.status_code}")
                if response.status_code not in expected:
                    raise ILovePDFResponseError(f"iLovePDF respondió HTTP {response.status_code}")
                return response
            except ILovePDFAuthenticationError:
                raise
            except ILovePDFResponseError:
                raise
            except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
                last = ILovePDFTimeoutError("Se agotó el tiempo de espera de iLovePDF")
            except ILovePDFTransientError as exc:
                last = exc
            except httpx.HTTPError:
                last = ILovePDFTransientError("No se pudo establecer comunicación con iLovePDF")
            if attempt < attempts - 1:
                await asyncio.sleep(self.settings.ilovepdf_backoff_seconds * (2 ** attempt))
        if last:
            raise last
        raise ILovePDFResponseError("No se pudo completar la solicitud a iLovePDF")

    async def start(self) -> tuple[str, str]:
        region = self.settings.ilovepdf_region
        url = f"{self.API_BASE}/v1/start/split/{region}" if region else f"{self.API_BASE}/v1/start/split"
        response = await self._request("GET", url)
        try:
            payload = response.json()
            server, task = payload["server"], payload["task"]
            if not isinstance(server, str) or not server.endswith(".ilovepdf.com") or not isinstance(task, str):
                raise ValueError
            return server, task
        except (ValueError, KeyError, TypeError):
            raise ILovePDFResponseError("La respuesta de inicio de tarea no tiene el formato esperado") from None

    async def upload(self, server: str, task: str, source: Path) -> str:
        with source.open("rb") as handle:
            response = await self._request("POST", f"https://{server}/v1/upload",
                data={"task": task}, files={"file": (source.name, handle, "application/pdf")})
        try:
            name = response.json()["server_filename"]
            if not isinstance(name, str) or not name:
                raise ValueError
            return name
        except (ValueError, KeyError, TypeError):
            raise ILovePDFResponseError("La respuesta de carga no contiene server_filename") from None

    async def process(self, server: str, task: str, server_filename: str, original_name: str) -> None:
        body = {
            "task": task,
            "tool": "split",
            "files": [{"server_filename": server_filename, "filename": original_name}],
            "split_mode": "fixed_range",
            "fixed_range": self.settings.ingestion_fragment_pages,
        }
        await self._request("POST", f"https://{server}/v1/process", json=body)

    async def download(self, server: str, task: str) -> bytes:
        response = await self._request("GET", f"https://{server}/v1/download/{task}")
        content = response.content
        if not content:
            raise ILovePDFDownloadError("iLovePDF devolvió una descarga vacía")
        return content

    async def delete_task(self, server: str, task: str) -> None:
        # The official API deletes the task and its uploaded/processed files immediately.
        try:
            await self._request("DELETE", f"https://{server}/v1/task/{task}", expected=(200, 400, 404))
        except ILovePDFError:
            # Cleanup is best-effort and must not hide the primary processing error.
            logger.warning("No se pudo eliminar una tarea remota de iLovePDF")


class ILovePDFSplitter:
    def __init__(self, settings: Settings, client: ILovePDFClient | None = None):
        self.settings = settings
        self.client = client or ILovePDFClient(settings)

    @staticmethod
    def _extract_pdf_members(archive_bytes: bytes) -> list[tuple[str, bytes]]:
        if archive_bytes.startswith(b"%PDF-"):
            return [("single.pdf", archive_bytes)]
        try:
            with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
                members = []
                # Keep ZIP central-directory order; never sort by remote filenames.
                for info in archive.infolist():
                    if info.is_dir() or not info.filename.lower().endswith(".pdf"):
                        continue
                    payload = archive.read(info)
                    if not payload.startswith(b"%PDF-"):
                        raise ILovePDFDownloadError("El paquete contiene un archivo PDF inválido")
                    members.append((Path(info.filename).name, payload))
                if not members:
                    raise ILovePDFDownloadError("El ZIP no contiene fragmentos PDF")
                return members
        except zipfile.BadZipFile:
            raise ILovePDFDownloadError("La descarga no es un ZIP válido") from None

    @staticmethod
    def _page_count(pdf_bytes: bytes) -> int:
        try:
            return len(PdfReader(io.BytesIO(pdf_bytes), strict=True).pages)
        except Exception:
            raise ILovePDFDownloadError("Uno de los fragmentos descargados está incompleto o dañado") from None

    @staticmethod
    def _normalized_page_texts(pdf_bytes: bytes) -> list[str]:
        try:
            reader = PdfReader(io.BytesIO(pdf_bytes), strict=True)
            return [re.sub(r"\s+", " ", page.extract_text() or "").strip() for page in reader.pages]
        except Exception:
            return []

    @classmethod
    def _order_by_original_content(cls, source: Path, members: list[tuple[str, bytes]],
                                   expected_ranges: list[tuple[int, int]]) -> list[tuple[str, bytes]]:
        """Use original page text to recover order when ZIP entry order is not reliable.

        Scanned/image-only PDFs have no extractable text; for those, retain the provider's
        archive order (fixed_range emits outputs in source-page order) and validate counts.
        """
        source_texts = cls._normalized_page_texts(source.read_bytes())
        if not source_texts or any(not text for text in source_texts):
            return members
        indexed: dict[int, tuple[str, bytes]] = {}
        for member in members:
            chunk_texts = cls._normalized_page_texts(member[1])
            if not chunk_texts or any(not text for text in chunk_texts):
                return members
            matches = []
            for index, (start, end) in enumerate(expected_ranges):
                if source_texts[start-1:end] == chunk_texts:
                    matches.append(index)
            if len(matches) != 1 or matches[0] in indexed:
                return members
            indexed[matches[0]] = member
        if len(indexed) != len(expected_ranges):
            return members
        return [indexed[index] for index in range(len(expected_ranges))]

    async def split(self, document: DocumentRecord, fragment_dir: Path) -> list[DocumentFragment]:
        if not document.page_count:
            raise ILovePDFResponseError("No se pudo determinar la cantidad de páginas del PDF")
        source = Path(document.source_path)
        if document.page_count <= self.settings.ingestion_fragment_pages:
            if not source.is_file():
                raise ILovePDFResponseError("No se encontró el PDF original")
            import hashlib
            fragment_dir.mkdir(parents=True, exist_ok=True)
            start, end = 1, document.page_count
            target = fragment_dir / fragment_filename(document.filename, 1, start, end)
            if source.resolve() != target.resolve():
                temporary = target.with_suffix(target.suffix + ".tmp")
                temporary.write_bytes(source.read_bytes())
                temporary.replace(target)
            return [DocumentFragment(
                fragment_id=str(uuid4()), document_id=document.document_id, order=1,
                fragment_index=1, total_fragments=1, page_start=start, page_end=end,
                source_path=str(target), source_hash=hashlib.sha256(target.read_bytes()).hexdigest(),
            )]
        if not source.is_file():
            raise ILovePDFResponseError("No se encontró el PDF original para dividir")
        expected_ranges = make_page_ranges(document.page_count, self.settings.ingestion_fragment_pages)
        server = task = None
        fragment_dir.mkdir(parents=True, exist_ok=True)
        # Remove leftovers from a previous failed attempt before creating deterministic outputs.
        for stale in fragment_dir.glob(f"{safe_document_stem(document.filename)}_fragment_*"):
            if stale.is_file():
                stale.unlink(missing_ok=True)
        try:
            server, task = await self.client.start()
            uploaded_name = await self.client.upload(server, task, source)
            await self.client.process(server, task, uploaded_name, document.filename)
            archive = await self.client.download(server, task)
            members = self._extract_pdf_members(archive)
            if len(members) != len(expected_ranges):
                raise ILovePDFDownloadError("La cantidad de fragmentos descargados no coincide con los rangos esperados")
            # Match extractable page content against the source to avoid depending on
            # provider-generated filenames or ZIP member ordering.
            members = self._order_by_original_content(source, members, expected_ranges)
            counts = [self._page_count(payload) for _, payload in members]
            expected_counts = [end - start + 1 for start, end in expected_ranges]
            if sorted(counts) != sorted(expected_counts):
                raise ILovePDFDownloadError("La descarga no cubre exactamente la cantidad de páginas esperada")

            # iLoveAPI generates outputs in the requested fixed-range sequence. Keep archive
            # order rather than relying on filenames, which are provider-generated and unstable.
            fragment_dir.mkdir(parents=True, exist_ok=True)
            total = len(expected_ranges)
            fragments: list[DocumentFragment] = []
            for index, ((start, end), (_, payload)) in enumerate(zip(expected_ranges, members), start=1):
                actual_pages = self._page_count(payload)
                if actual_pages != end - start + 1:
                    raise ILovePDFDownloadError("El orden o la cantidad de páginas de los fragmentos no es válido")
                target = fragment_dir / fragment_filename(document.filename, index, start, end)
                temporary = target.with_suffix(".pdf.tmp")
                temporary.write_bytes(payload)
                temporary.replace(target)
                fragments.append(DocumentFragment(
                    fragment_id=str(uuid4()), document_id=document.document_id, order=index,
                    fragment_index=index, total_fragments=total, page_start=start, page_end=end,
                    source_path=str(target), source_hash=__import__("hashlib").sha256(payload).hexdigest(),
                ))
            # Coverage invariant: contiguous ranges start at page 1 and end at page_count.
            cursor = 1
            for fragment in fragments:
                if fragment.page_start != cursor:
                    raise ILovePDFDownloadError("Los rangos descargados no son consecutivos")
                cursor = fragment.page_end + 1
            if cursor != document.page_count + 1:
                raise ILovePDFDownloadError("Los fragmentos no cubren todas las páginas originales")
            return fragments
        except httpx.TimeoutException:
            raise ILovePDFTimeoutError("Se agotó el tiempo de espera de iLovePDF") from None
        except Exception:
            # Never leave a partial set that could be mistaken for a complete split.
            for partial in fragment_dir.glob(f"{safe_document_stem(document.filename)}_fragment_*"):
                if partial.is_file():
                    partial.unlink(missing_ok=True)
            raise
        finally:
            if server and task:
                await self.client.delete_task(server, task)
