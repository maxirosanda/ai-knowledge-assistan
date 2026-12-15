"""HTTP endpoints for document ingestion lifecycle."""
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from app.ingestion.service import IngestionService, get_ingestion_service
from app.ingestion.planning import IngestionValidationError
from app.ingestion.schemas import IngestionResponse, IngestionRetryResponse, IngestionEvent, IngestionListResponse
from app.ingestion.orchestrator import IngestionOrchestrator

router = APIRouter(prefix="/api/ingestion", tags=["ingestion"])


@router.post("", response_model=IngestionResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_document(file: UploadFile = File(...),
                          service: IngestionService = Depends(get_ingestion_service)):
    try:
        data = await file.read(service.settings.ingestion_max_file_size_mb * 1024 * 1024 + 1)
        return service.receive(file.filename, file.content_type, data)
    except IngestionValidationError as exc:
        status_code = 413 if exc.code == "archivo_demasiado_grande" else 400
        raise HTTPException(status_code=status_code, detail={"code": exc.code, "message": exc.message}) from None
    finally:
        await file.close()


@router.get("", response_model=IngestionListResponse)
async def list_documents(service: IngestionService = Depends(get_ingestion_service)):
    items = [service.get(document.document_id) for document in service.repository.list_documents()]
    return IngestionListResponse(items=items, total=len(items))


@router.get("/{document_id}", response_model=IngestionResponse)
async def get_document(document_id: str, service: IngestionService = Depends(get_ingestion_service)):
    try:
        return service.get(document_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Documento no encontrado") from None


@router.post("/{document_id}/retry", response_model=IngestionRetryResponse)
async def retry_document(document_id: str, service: IngestionService = Depends(get_ingestion_service)):
    try:
        # The executor is wired with no specialized handlers until their implementation prompts.
        state = service.repository.get_state(document_id)
        if state is None:
            raise KeyError(document_id)
        orchestrator = IngestionOrchestrator(
            service.repository, concurrency=service.settings.ingestion_max_concurrency,
            timeout_seconds=service.settings.ingestion_timeout_seconds,
            max_retries=service.settings.ingestion_max_retries,
            backoff_seconds=service.settings.ingestion_backoff_seconds,
        )
        stages = await orchestrator.retry_failed(document_id)
        updated = service.repository.get_state(document_id)
        return IngestionRetryResponse(document_id=document_id, retried_stages=stages,
            state=updated, message="Se reintentaron únicamente las etapas fallidas" if stages else "No hay etapas fallidas para reintentar")
    except KeyError:
        raise HTTPException(status_code=404, detail="Documento no encontrado") from None


@router.get("/{document_id}/events", response_model=list[IngestionEvent])
async def get_document_events(document_id: str, service: IngestionService = Depends(get_ingestion_service)):
    if not service.repository.get_document(document_id):
        raise HTTPException(status_code=404, detail="Documento no encontrado")
    return service.repository.get_events(document_id)
