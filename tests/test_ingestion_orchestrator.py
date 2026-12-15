import asyncio
from hashlib import sha256
from app.core.config import get_settings
from app.ingestion.service import IngestionService
from app.ingestion.orchestrator import IngestionOrchestrator
from app.ingestion.schemas import IngestionStage, ProcessingStatus


class Handler:
    def __init__(self):
        self.calls = 0
    async def execute(self, document, fragments, artifacts):
        self.calls += 1
        return {"conversions": [{
            "document_id": document.document_id, "fragment_id": x.fragment_id,
            "fragment_order": x.order, "page_start": x.page_start, "page_end": x.page_end,
            "markdown": "Texto convertido", "markdown_sha256": sha256(b"Texto convertido").hexdigest()
        } for x in fragments]}


def test_completed_stage_is_not_repeated(tmp_path):
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    service = IngestionService(settings=settings)
    response = service.receive("sample.txt", "text/plain", b"Texto")
    handler = Handler()
    orchestrator = IngestionOrchestrator(service.repository,
        handlers={IngestionStage.MARKDOWN_CONVERSION: handler},
        max_retries=0, backoff_seconds=0.01)
    asyncio.run(orchestrator.run_stage(response.document.document_id, IngestionStage.MARKDOWN_CONVERSION))
    asyncio.run(orchestrator.run_stage(response.document.document_id, IngestionStage.MARKDOWN_CONVERSION))
    assert handler.calls == 1
    fragment = service.repository.get_fragments(response.document.document_id)[0]
    assert fragment.status == ProcessingStatus.COMPLETED


def test_retry_targets_only_failed_stages(tmp_path):
    settings = get_settings().model_copy(update={"ingestion_storage_dir": tmp_path})
    service = IngestionService(settings=settings)
    response = service.receive("sample.txt", "text/plain", b"Texto")
    orchestrator = IngestionOrchestrator(service.repository, max_retries=0)
    asyncio.run(orchestrator.run_stage(response.document.document_id, IngestionStage.MARKDOWN_CONVERSION))
    retried = asyncio.run(orchestrator.retry_failed(response.document.document_id))
    assert retried == [IngestionStage.MARKDOWN_CONVERSION]
