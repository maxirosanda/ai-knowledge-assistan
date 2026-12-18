from io import BytesIO
from pathlib import Path
import zipfile

import httpx
import pytest
from pypdf import PdfWriter

from app.core.config import get_settings
from app.ingestion.ilovepdf import (
    ILovePDFClient, ILovePDFSplitter, ILovePDFAuthenticationError,
    ILovePDFTimeoutError, ILovePDFDownloadError, ILovePDFResponseError,
)
from app.ingestion.schemas import DocumentRecord, DocumentType
from app.ingestion.planning import make_page_ranges


def pdf_bytes(pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=612, height=792)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def make_zip_in_provider_order(counts: list[int]) -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        # Intentionally unrelated names: implementation must not sort by filename.
        for index, count in enumerate(counts):
            archive.writestr(f"unexpected-name-{len(counts)-index:02d}.pdf", pdf_bytes(count))
    return output.getvalue()


class FakeClient:
    def __init__(self, payload: bytes):
        self.payload = payload
        self.calls = []
    async def start(self):
        self.calls.append("start")
        return "api11.ilovepdf.com", "task-id"
    async def upload(self, server, task, source):
        self.calls.append("upload")
        return "remote-file.pdf"
    async def process(self, server, task, server_filename, original_name):
        self.calls.append("process")
    async def download(self, server, task):
        self.calls.append("download")
        return self.payload
    async def delete_task(self, server, task):
        self.calls.append("delete")


def document(tmp_path: Path, pages: int) -> DocumentRecord:
    source = tmp_path / "source.pdf"
    source.write_bytes(pdf_bytes(pages))
    return DocumentRecord(
        document_id=f"doc-{pages}", filename="source.pdf", document_type=DocumentType.PDF,
        mime_type="application/pdf", size_bytes=source.stat().st_size, sha256="a" * 64,
        page_count=pages, source_path=str(source),
    )


@pytest.mark.parametrize("pages", [4, 6, 7, 10])
@pytest.mark.asyncio
async def test_splitter_preserves_ranges_order_and_exact_page_coverage(tmp_path, pages):
    ranges = make_page_ranges(pages, 3)
    fake = FakeClient(make_zip_in_provider_order([end-start+1 for start, end in ranges]))
    splitter = ILovePDFSplitter(get_settings().model_copy(update={"ilovepdf_public_key": "test-public", "ilovepdf_secret_key": "test-secret"}), fake)
    fragments = await splitter.split(document(tmp_path, pages), tmp_path / "fragments")

    assert [(f.page_start, f.page_end) for f in fragments] == ranges
    assert [f.fragment_index for f in fragments] == list(range(1, len(ranges)+1))
    assert all(f.total_fragments == len(ranges) for f in fragments)
    assert [f.order for f in fragments] == list(range(1, len(ranges)+1))
    covered = [page for fragment in fragments for page in range(fragment.page_start, fragment.page_end+1)]
    assert covered == list(range(1, pages+1))
    assert all(Path(f.source_path).is_file() for f in fragments)
    assert fake.calls == ["start", "upload", "process", "download", "delete"]


@pytest.mark.parametrize("pages", [1, 3])
@pytest.mark.asyncio
async def test_up_to_three_pages_never_calls_ilovepdf(tmp_path, pages):
    fake = FakeClient(b"unused")
    splitter = ILovePDFSplitter(get_settings().model_copy(update={"ilovepdf_public_key": "test-public", "ilovepdf_secret_key": "test-secret"}), fake)
    fragments = await splitter.split(document(tmp_path, pages), tmp_path / "fragments")
    assert len(fragments) == 1
    assert (fragments[0].page_start, fragments[0].page_end) == (1, pages)
    assert fragments[0].fragment_index == fragments[0].total_fragments == 1
    assert fake.calls == []


@pytest.mark.asyncio
async def test_authentication_error_is_typed_and_not_retried():
    calls = 0
    async def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"message": "invalid key"})
    settings = get_settings().model_copy(update={"ilovepdf_public_key": "public", "ilovepdf_secret_key": "secret", "ilovepdf_max_retries": 3})
    client = ILovePDFClient(settings, httpx.MockTransport(handler))
    with pytest.raises(ILovePDFAuthenticationError):
        await client.start()
    assert calls == 1


@pytest.mark.asyncio
async def test_timeout_is_retried_then_returned_as_typed_error():
    calls = 0
    async def handler(request):
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("simulated timeout")
    settings = get_settings().model_copy(update={"ilovepdf_public_key": "public", "ilovepdf_secret_key": "secret", "ilovepdf_max_retries": 1, "ilovepdf_backoff_seconds": 0.001})
    client = ILovePDFClient(settings, httpx.MockTransport(handler))
    with pytest.raises(ILovePDFTimeoutError):
        await client.start()
    assert calls == 2


@pytest.mark.asyncio
async def test_unexpected_start_response_is_typed():
    async def handler(request):
        return httpx.Response(200, json={"unexpected": True})
    settings = get_settings().model_copy(update={"ilovepdf_public_key": "public", "ilovepdf_secret_key": "secret"})
    client = ILovePDFClient(settings, httpx.MockTransport(handler))
    with pytest.raises(ILovePDFResponseError):
        await client.start()


@pytest.mark.asyncio
async def test_incomplete_download_is_rejected_and_partial_files_removed(tmp_path):
    fake = FakeClient(b"not-a-zip-and-not-a-pdf")
    splitter = ILovePDFSplitter(get_settings().model_copy(update={"ilovepdf_public_key": "test-public", "ilovepdf_secret_key": "test-secret"}), fake)
    with pytest.raises(ILovePDFDownloadError):
        await splitter.split(document(tmp_path, 4), tmp_path / "fragments")
    assert list((tmp_path / "fragments").glob("*.pdf")) == []
    assert fake.calls[-1] == "delete"


@pytest.mark.asyncio
async def test_fragment_count_mismatch_is_rejected(tmp_path):
    fake = FakeClient(make_zip_in_provider_order([3]))
    splitter = ILovePDFSplitter(get_settings().model_copy(update={"ilovepdf_public_key": "test-public", "ilovepdf_secret_key": "test-secret"}), fake)
    with pytest.raises(ILovePDFDownloadError):
        await splitter.split(document(tmp_path, 7), tmp_path / "fragments")

@pytest.mark.asyncio
async def test_ingestion_service_persists_split_fragments_and_stage_state(tmp_path, monkeypatch):
    from app.ingestion import service as service_module
    from app.ingestion.service import IngestionService
    from app.ingestion.schemas import IngestionStage, ProcessingStatus

    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path, "ilovepdf_secret_key": "test-secret"})
    fake = FakeClient(make_zip_in_provider_order([3, 3, 1]))
    splitter = ILovePDFSplitter(settings, fake)
    monkeypatch.setattr(service_module, "ILovePDFSplitter", lambda _settings: splitter)
    service = IngestionService(settings=settings)
    received = service.receive("ten-pages.pdf", "application/pdf", pdf_bytes(7))

    completed = await service.split_pdf(received.document.document_id)
    split_state = next(stage for stage in completed.state.stages if stage.stage == IngestionStage.SPLITTING)
    assert split_state.status == ProcessingStatus.COMPLETED
    assert [(f.page_start, f.page_end) for f in completed.fragments] == [(1, 3), (4, 6), (7, 7)]
    assert completed.state.total_fragments == 3
    assert completed.document.fragment_ids == [fragment.fragment_id for fragment in completed.fragments]


@pytest.mark.asyncio
async def test_ingestion_service_persists_typed_auth_failure(tmp_path, monkeypatch):
    from app.ingestion import service as service_module
    from app.ingestion.service import IngestionService
    from app.ingestion.schemas import IngestionStage, IngestionErrorCode, ProcessingStatus

    class FailingSplitter:
        async def split(self, document, fragment_dir):
            raise ILovePDFAuthenticationError("Credenciales rechazadas")

    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path, "ilovepdf_secret_key": "bad-secret"})
    monkeypatch.setattr(service_module, "ILovePDFSplitter", lambda _settings: FailingSplitter())
    service = IngestionService(settings=settings)
    received = service.receive("four-pages.pdf", "application/pdf", pdf_bytes(4))
    result = await service.split_pdf(received.document.document_id)
    split_state = next(stage for stage in result.state.stages if stage.stage == IngestionStage.SPLITTING)
    assert result.document.status == ProcessingStatus.FAILED
    assert split_state.error.code == IngestionErrorCode.ILOVEPDF_AUTHENTICATION_FAILED


def test_missing_api_key_fails_fast_with_actionable_configuration_error():
    from app.ingestion.ilovepdf import ILovePDFConfigurationError
    settings = get_settings().model_copy(update={"ilovepdf_public_key": "public", "ilovepdf_secret_key": "   "})
    with pytest.raises(ILovePDFConfigurationError, match="ILOVEPDF_PUBLIC_KEY"):
        ILovePDFClient(settings)


@pytest.mark.asyncio
async def test_ingestion_service_marks_missing_api_key_as_failed_and_exposes_safe_message(tmp_path):
    from app.ingestion.service import IngestionService
    from app.ingestion.schemas import IngestionStage, IngestionErrorCode, ProcessingStatus

    settings = get_settings().model_copy(update={
        "ingestion_storage_dir": tmp_path,
        "ilovepdf_secret_key": "",
    })
    service = IngestionService(settings=settings)
    received = service.receive("four-pages.pdf", "application/pdf", pdf_bytes(4))
    result = await service.split_pdf(received.document.document_id)

    split_state = next(stage for stage in result.state.stages if stage.stage == IngestionStage.SPLITTING)
    assert result.state.status == ProcessingStatus.FAILED
    assert split_state.status == ProcessingStatus.FAILED
    assert split_state.error.code == IngestionErrorCode.ILOVEPDF_NOT_CONFIGURED
    assert "ILOVEPDF_SECRET_KEY" in split_state.error.message
    assert "" == settings.ilovepdf_secret_key


@pytest.mark.asyncio
async def test_capabilities_reports_missing_configuration_without_exposing_secret(tmp_path):
    from app.ingestion.api import get_ingestion_capabilities
    from app.ingestion.service import IngestionService

    settings = get_settings().model_copy(update={
        "ingestion_storage_dir": tmp_path,
        "ilovepdf_secret_key": "",
    })
    payload = await get_ingestion_capabilities(IngestionService(settings=settings))
    assert payload["ilovepdf_configured"] is False
    assert payload["fragment_pages"] == 3
    assert "ILOVEPDF_SECRET_KEY" in payload["message"]
    assert "private-key-value" not in str(payload)


def test_client_uses_official_bearer_jwt_with_both_project_keys():
    import jwt as pyjwt
    settings = get_settings().model_copy(update={
        "ilovepdf_public_key": "public-project-id",
        "ilovepdf_secret_key": "a-test-secret-key-that-is-long-enough-for-hs256",
    })
    client = ILovePDFClient(settings)
    headers = client._headers()
    assert headers["Authorization"].startswith("Bearer ")
    token = headers["Authorization"].removeprefix("Bearer ")
    payload = pyjwt.decode(token, settings.ilovepdf_secret_key, algorithms=["HS256"],
                           options={"verify_exp": False, "verify_nbf": False})
    assert payload["jti"] == "public-project-id"
    assert payload["iss"] == ""
    assert payload["aud"] == ""
    assert "secret" not in str(headers).lower()


@pytest.mark.asyncio
async def test_process_uses_documented_fixed_range_contract():
    captured = {}
    async def handler(request):
        captured["authorization"] = request.headers.get("Authorization", "")
        captured["payload"] = request.read().decode()
        return httpx.Response(200, json={"status": "TaskSuccess"})
    settings = get_settings().model_copy(update={
        "ilovepdf_public_key": "test-public",
        "ilovepdf_secret_key": "a-test-secret-key-that-is-long-enough-for-hs256",
    })
    client = ILovePDFClient(settings, httpx.MockTransport(handler))
    await client.process("api11.ilovepdf.com", "task-123", "server-file.pdf", "original.pdf")
    import json
    body = json.loads(captured["payload"])
    assert captured["authorization"].startswith("Bearer ")
    assert body["tool"] == "split"
    assert body["split_mode"] == "fixed_range"
    assert body["fixed_range"] == 3
    assert body["files"] == [{"server_filename": "server-file.pdf", "filename": "original.pdf"}]
