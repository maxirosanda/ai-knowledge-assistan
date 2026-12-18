"""Evidence-grounded RAG chat endpoint."""
from fastapi import APIRouter, Depends, HTTPException
from app.schemas.chat import ChatRequest, ChatResponse
from app.services.openai_service import ChatProviderError
from app.services.vector_store import VectorStoreError
from app.services.rag_service import RAGService, get_rag_service

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("", response_model=ChatResponse)
async def chat(payload: ChatRequest, service: RAGService = Depends(get_rag_service)) -> ChatResponse:
    try:
        return await service.answer(payload.question, top_k=payload.top_k)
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
