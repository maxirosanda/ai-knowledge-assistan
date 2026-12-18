"""HTTP endpoints for document ingestion lifecycle."""
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import PlainTextResponse
from app.ingestion.service import IngestionService, get_ingestion_service
from app.ingestion.planning import IngestionValidationError
from app.ingestion.schemas import IngestionResponse, IngestionRetryResponse, IngestionEvent, IngestionListResponse
from app.ingestion.orchestrator import IngestionOrchestrator
from app.ingestion.markdown_converter import OpenAIMarkdownConverter, MarkdownConversionStageHandler, MarkdownConversionError
from app.ingestion.schemas import IngestionStage, ConversionResult
from app.ingestion.consolidation import MarkdownConsolidationStageHandler
from app.ingestion.semantic_chunking import SemanticChunkingStageHandler, SemanticChunkingError, reconstruct_markdown
from app.ingestion.naming import document_storage_dir
from app.ingestion.vector_stages import EmbeddingsStageHandler, PineconeIndexingStageHandler, ContentValidationStageHandler
from app.services.vector_store import OpenAIEmbeddingService, PineconeVectorStore, VectorStoreError
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/ingestion", tags=["ingestion"])


def _build_orchestrator(service: IngestionService) -> IngestionOrchestrator:
    converter = OpenAIMarkdownConverter(service.settings)
    return IngestionOrchestrator(
        service.repository,
        handlers={IngestionStage.MARKDOWN_CONVERSION: MarkdownConversionStageHandler(converter),
                  IngestionStage.CONSOLIDATION: MarkdownConsolidationStageHandler(service.settings.ingestion_storage_dir),
                  IngestionStage.SEMANTIC_CHUNKING: SemanticChunkingStageHandler(service.settings),
                  IngestionStage.VALIDATION_OUTPUT: ContentValidationStageHandler(),
                  IngestionStage.EMBEDDINGS: EmbeddingsStageHandler(service.settings),
                  IngestionStage.INDEXING: PineconeIndexingStageHandler(service.settings)},
        concurrency=service.settings.ingestion_max_concurrency,
        timeout_seconds=service.settings.ingestion_timeout_seconds,
        max_retries=service.settings.ingestion_max_retries,
        backoff_seconds=service.settings.ingestion_backoff_seconds,
    )


async def _run_vector_pipeline(orchestrator: IngestionOrchestrator, document_id: str):
    for stage in (IngestionStage.VALIDATION_OUTPUT, IngestionStage.EMBEDDINGS, IngestionStage.INDEXING):
        state = await orchestrator.run_stage(document_id, stage)
        current = next(item for item in state.stages if item.stage == stage)
        if current.status != "completado":
            break


@router.get("/capabilities")
async def get_ingestion_capabilities(service: IngestionService = Depends(get_ingestion_service)):
    """Expose safe feature availability; never return credentials or their contents."""
    return {
        "ilovepdf_configured": bool((service.settings.ilovepdf_public_key or "").strip() and (service.settings.ilovepdf_secret_key or "").strip()),
        "fragment_pages": service.settings.ingestion_fragment_pages,
        "embeddings_configured": bool(service.settings.openai_api_key),
        "pinecone_configured": bool(service.settings.pinecone_api_key and service.settings.pinecone_index_name),
        "embedding_model": service.settings.openai_embedding_model,
        "embedding_dimension": service.settings.openai_embedding_dimension,
        "pinecone_namespace": service.settings.pinecone_namespace,
        "message": None if (service.settings.ilovepdf_secret_key or "").strip() else
            "Faltan configurar ILOVEPDF_PUBLIC_KEY e ILOVEPDF_SECRET_KEY en el archivo .env. Los PDF de más de "
            f"{service.settings.ingestion_fragment_pages} páginas no podrán dividirse. "
            "Los PDF más cortos y los archivos TXT no necesitan iLovePDF.",
    }


@router.post("", response_model=IngestionResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_document(file: UploadFile = File(...),
                          service: IngestionService = Depends(get_ingestion_service)):
    try:
        data = await file.read(service.settings.ingestion_max_file_size_mb * 1024 * 1024 + 1)
        result = service.receive(file.filename, file.content_type, data)
        if result.document.document_type == "pdf":
            if (result.document.page_count or 0) > service.settings.ingestion_fragment_pages:
                result = await service.split_pdf(result.document.document_id)
            # Step 3 starts automatically after successful splitting (or immediately
            # for short PDFs, which are represented as one logical fragment).
            split_state = next((item for item in result.state.stages if item.stage == IngestionStage.SPLITTING), None)
            if split_state and split_state.status == "completado":
                orchestrator = _build_orchestrator(service)
                await orchestrator.run_stage(result.document.document_id, IngestionStage.MARKDOWN_CONVERSION)
                result = service.get(result.document.document_id)
                if next(x for x in result.state.stages if x.stage == IngestionStage.MARKDOWN_CONVERSION).status == "completado":
                    await orchestrator.run_stage(result.document.document_id, IngestionStage.CONSOLIDATION)
                    result = service.get(result.document.document_id)
                    if next(x for x in result.state.stages if x.stage == IngestionStage.CONSOLIDATION).status == "completado":
                        await orchestrator.run_stage(result.document.document_id, IngestionStage.SEMANTIC_CHUNKING)
                        await _run_vector_pipeline(orchestrator, result.document.document_id)
                        result = service.get(result.document.document_id)
        else:
            orchestrator = _build_orchestrator(service)
            await orchestrator.run_stage(result.document.document_id, IngestionStage.CONSOLIDATION)
            result = service.get(result.document.document_id)
            if next(x for x in result.state.stages if x.stage == IngestionStage.CONSOLIDATION).status == "completado":
                await orchestrator.run_stage(result.document.document_id, IngestionStage.SEMANTIC_CHUNKING)
                await _run_vector_pipeline(orchestrator, result.document.document_id)
                result = service.get(result.document.document_id)
        return result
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


@router.post("/{document_id}/stages/markdown-conversion/run", response_model=IngestionResponse)
async def run_markdown_conversion(document_id: str, service: IngestionService = Depends(get_ingestion_service)):
    """Convert every PDF fragment independently, then publish the canonical Markdown."""
    document = service.repository.get_document(document_id)
    if not document:
        raise HTTPException(status_code=404, detail="Documento no encontrado")
    if document.document_type != "pdf":
        raise HTTPException(status_code=415, detail="La conversión visual a Markdown está disponible para PDF")
    state = service.repository.get_state(document_id)
    if not state:
        raise HTTPException(status_code=404, detail="Estado de ingesta no encontrado")
    split_stage = next((x for x in state.stages if x.stage == IngestionStage.SPLITTING), None)
    if split_stage and split_stage.status != "completado":
        raise HTTPException(status_code=409, detail="Primero debe completarse la división de los fragmentos")
    try:
        orchestrator = _build_orchestrator(service)
        await orchestrator.run_stage(document_id, IngestionStage.MARKDOWN_CONVERSION)
        current = service.repository.get_state(document_id)
        conversion_state = next(x for x in current.stages if x.stage == IngestionStage.MARKDOWN_CONVERSION)
        if conversion_state.status == "completado":
            await orchestrator.run_stage(document_id, IngestionStage.CONSOLIDATION)
            current = service.repository.get_state(document_id)
            if next(x for x in current.stages if x.stage == IngestionStage.CONSOLIDATION).status == "completado":
                await orchestrator.run_stage(document_id, IngestionStage.SEMANTIC_CHUNKING)
        return service.get(document_id)
    except MarkdownConversionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except KeyError:
        raise HTTPException(status_code=404, detail="Documento no encontrado") from None


@router.post("/{document_id}/stages/consolidation/run", response_model=IngestionResponse)
async def rebuild_consolidated_markdown(document_id: str, service: IngestionService = Depends(get_ingestion_service)):
    """Rebuild the canonical document from the stored fragment conversions."""
    if not service.repository.get_document(document_id):
        raise HTTPException(status_code=404, detail="Documento no encontrado")
    orchestrator = _build_orchestrator(service)
    await orchestrator.run_stage(document_id, IngestionStage.CONSOLIDATION, force=True)
    return service.get(document_id)


@router.get("/{document_id}/conversions", response_model=list[ConversionResult])
async def get_markdown_conversions(document_id: str, service: IngestionService = Depends(get_ingestion_service)):
    if not service.repository.get_document(document_id):
        raise HTTPException(status_code=404, detail="Documento no encontrado")
    artifacts = service.repository.get_artifacts(document_id)
    return [ConversionResult.model_validate(item) for item in artifacts.get("conversions", [])]


@router.post("/{document_id}/retry", response_model=IngestionRetryResponse)
async def retry_document(document_id: str, service: IngestionService = Depends(get_ingestion_service)):
    try:
        state = service.repository.get_state(document_id)
        if state is None:
            raise KeyError(document_id)
        orchestrator = _build_orchestrator(service)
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


@router.post("/{document_id}/stages/semantic-chunking/run", response_model=IngestionResponse)
async def run_semantic_chunking(document_id: str, service: IngestionService = Depends(get_ingestion_service)):
    """Segment the canonical Markdown with Structured Outputs and validate before embeddings."""
    document = service.repository.get_document(document_id)
    if not document:
        raise HTTPException(status_code=404, detail="Documento no encontrado")
    artifacts = service.repository.get_artifacts(document_id)
    if not artifacts.get("consolidated_markdown"):
        canonical = document_storage_dir(service.settings.ingestion_storage_dir, document.filename, document_id) / "document.md"
        if not canonical.is_file():
            raise HTTPException(status_code=409, detail="Primero debe completarse la consolidación del Markdown")
    orchestrator = _build_orchestrator(service)
    state = await orchestrator.run_stage(document_id, IngestionStage.SEMANTIC_CHUNKING, force=True)
    if next(x for x in state.stages if x.stage == IngestionStage.SEMANTIC_CHUNKING).status == "completado":
        await _run_vector_pipeline(orchestrator, document_id)
        state = service.repository.get_state(document_id)
    stage = next(x for x in state.stages if x.stage == IngestionStage.SEMANTIC_CHUNKING)
    if stage.status != "completado":
        detail = stage.error.message if stage.error else "Falló la segmentación semántica"
        raise HTTPException(status_code=502, detail=detail)
    return service.get(document_id)


@router.get("/{document_id}/chunks")
async def get_semantic_chunks(document_id: str, service: IngestionService = Depends(get_ingestion_service)):
    if not service.repository.get_document(document_id):
        raise HTTPException(status_code=404, detail="Documento no encontrado")
    document = service.repository.get_document(document_id)
    path = document_storage_dir(service.settings.ingestion_storage_dir, document.filename, document_id) / "chunks.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Todavía no existen chunks semánticos")
    import json
    return json.loads(path.read_text(encoding="utf-8"))


@router.get("/{document_id}/reconstruct/{version}", response_class=PlainTextResponse)
async def reconstruct_semantic_document(document_id: str, version: int, service: IngestionService = Depends(get_ingestion_service)):
    if not service.repository.get_document(document_id):
        raise HTTPException(status_code=404, detail="Documento no encontrado")
    document = service.repository.get_document(document_id)
    path = document_storage_dir(service.settings.ingestion_storage_dir, document.filename, document_id) / "chunks.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No existen chunks para reconstruir")
    try:
        return reconstruct_markdown(path, document_id, version)
    except SemanticChunkingError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


class SemanticSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=10000)
    top_k: int = Field(default=5, ge=1, le=100)
    filters: dict = Field(default_factory=dict)


@router.post("/search")
async def semantic_search(payload: SemanticSearchRequest, service: IngestionService = Depends(get_ingestion_service)):
    """Search Pinecone with the exact same embedding model/dimension used by ingestion."""
    try:
        embedder = OpenAIEmbeddingService(service.settings.openai_api_key, batch_size=service.settings.embedding_batch_size, model=service.settings.openai_embedding_model, dimension=service.settings.openai_embedding_dimension)
        store = PineconeVectorStore(service.settings.pinecone_api_key, service.settings.pinecone_index_name, service.settings.pinecone_namespace)
        query_vector = await embedder.embed_query(payload.query)
        result = await store.search(query_vector, top_k=payload.top_k, filters=payload.filters or None)
        return {"model": embedder.MODEL, "dimension": embedder.DIMENSION, "namespace": store.namespace, **result}
    except (VectorStoreError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
