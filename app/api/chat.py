"""Evidence-grounded chat endpoint backed by the specialist LangGraph."""
import logging
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, Request

from app.agents.state import create_initial_state
from app.core.config import get_settings
from app.schemas.chat import ChatRequest, ChatResponse, ChatSource
from app.services.openai_service import ChatProviderError
from app.services.vector_store import VectorStoreError
from app.services.rag_service import RAGService, get_rag_service

router = APIRouter(prefix="/api/chat", tags=["chat"])
logger = logging.getLogger(__name__)


@router.post("", response_model=ChatResponse)
async def chat(payload: ChatRequest, request: Request, service: RAGService = Depends(get_rag_service)) -> ChatResponse:
    settings = get_settings()
    conversation_id = payload.conversation_id or uuid4()
    # Namespace the client-provided UUID by the authenticated account. A UUID
    # copied from another account can therefore never address its checkpoint.
    owner = str(request.state.user["sub"])
    thread_id = f"{owner}:{conversation_id}"
    if settings.rag_agent_enabled and all(hasattr(service, name) for name in ("retrieval", "context_builder", "chat")):
        try:
            from app.agents.supervisor import build_rag_graph
            checkpointer = getattr(request.app.state, "langgraph_checkpointer", None)
            if checkpointer is None:
                raise RuntimeError("El checkpointer de LangGraph no está inicializado")
            graph = build_rag_graph(service, max_iterations=settings.rag_agent_max_iterations, checkpointer=checkpointer)
            initial = create_initial_state(payload.question, top_k=payload.top_k)
            state = await graph.ainvoke(
                initial,
                config={
                    "configurable": {"thread_id": thread_id},
                    "recursion_limit": 8 + (settings.rag_agent_max_iterations * 6),
                },
            )
            validation = state.get("validation")
            approved = bool(
                validation
                and validation.status == "approved"
                and validation.recommendation == "respond"
            )
            sources = [
                ChatSource(
                    id=source.id,
                    filename=source.filename,
                    page_start=source.page_start,
                    page_end=source.page_end,
                    chunk_index=source.chunk_index,
                    score=source.score,
                )
                for source in state.get("sources", [])
            ]
            return ChatResponse(
                answer=state.get("final_answer") or "No se pudo generar una respuesta validada.",
                sources=sources,
                evidence_status="sufficient" if approved else "insufficient",
                trace=state.get("trace", []),
                conversation_id=conversation_id,
            )
        except Exception:
            # Do not silently fall back: a checkpoint read/write failure must be visible.
            logger.exception("Falló la ejecución RAG con persistencia LangGraph.")
            raise HTTPException(status_code=503, detail="No se pudo recuperar o guardar el estado de la conversación. Revisá el almacenamiento SQLite del servidor.") from None

    try:
        legacy = await service.answer(payload.question, top_k=payload.top_k)
        # Rebuild the response explicitly so conversation_id is always serialized,
        # including when the service returns a pre-existing ChatResponse instance.
        return ChatResponse(
            answer=legacy.answer,
            sources=legacy.sources,
            evidence_status=legacy.evidence_status,
            trace=legacy.trace,
            conversation_id=conversation_id,
        )
    except ChatProviderError as exc:
        mapping = {
            "not_configured": (503, "El servicio de IA no está configurado"),
            "authentication": (502, "No se pudo autenticar con el proveedor de IA"),
            "rate_limit": (429, "El servicio de IA alcanzó su límite. Intentá nuevamente más tarde"),
            "timeout": (504, "El servicio de IA demoró demasiado en responder"),
            "connection": (503, "No se pudo conectar con el servicio de IA"),
            "provider_unavailable": (503, "El servicio de IA no está disponible temporalmente"),
            "provider_error": (502, "No se pudo procesar la consulta"),
            "empty_response": (502, "El servicio de IA devolvió una respuesta vacía"),
        }
        status, message = mapping.get(exc.kind, (502, "No se pudo procesar la consulta"))
        raise HTTPException(status_code=status, detail=message) from None
    except VectorStoreError:
        raise HTTPException(status_code=503, detail="No se pudo recuperar la evidencia documental. Revisá la configuración y los logs del servidor.") from None
