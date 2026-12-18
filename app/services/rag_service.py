"""RAG orchestration: retrieval, bounded context construction and grounded generation."""
from typing import Any

from app.core.config import Settings, get_settings
from app.schemas.chat import ChatResponse, ChatSource
from app.services.openai_service import ChatProviderError, OpenAIChatService
from app.services.vector_store import OpenAIEmbeddingService, PineconeVectorStore, VectorStoreError


class RetrievalService:
    """Embeds a question with the ingestion model and searches Pinecone."""
    def __init__(self, embeddings: OpenAIEmbeddingService, store: PineconeVectorStore, min_score: float = 0.25):
        self.embeddings, self.store, self.min_score = embeddings, store, min_score

    async def retrieve(self, question: str, top_k: int) -> list[dict[str, Any]]:
        vector = await self.embeddings.embed_query(question)
        result = await self.store.search(vector, top_k=top_k)
        matches = []
        for match in result.get("matches", []):
            metadata = match.get("metadata") or {}
            content = metadata.get("content")
            score = match.get("score")
            if not isinstance(content, str) or not content.strip() or score is None:
                continue
            try:
                score = float(score)
            except (TypeError, ValueError):
                continue
            if score < self.min_score:
                continue
            matches.append({"id": str(match.get("id") or ""), "score": score, "metadata": metadata, "content": content.strip()})
        return matches


class ContextBuilder:
    """Builds a bounded context and source list from valid, relevant matches."""
    def __init__(self, max_chars: int = 18000):
        self.max_chars = max_chars

    @staticmethod
    def _page_label(metadata: dict[str, Any]) -> str:
        start, end = metadata.get("page_start"), metadata.get("page_end")
        if start is None:
            return ""
        return f"página {start}" if end in (None, start) else f"páginas {start}-{end}"

    def build(self, matches: list[dict[str, Any]]) -> tuple[str, list[ChatSource]]:
        sections: list[str] = []
        sources: list[ChatSource] = []
        remaining = self.max_chars
        for match in matches:
            metadata = match.get("metadata") or {}
            content = match.get("content")
            if not isinstance(content, str) or not content.strip():
                continue
            filename = str(metadata.get("filename") or "Documento sin nombre")
            page_start, page_end = metadata.get("page_start"), metadata.get("page_end")
            chunk_index = metadata.get("chunk_index")
            source_id = match["id"]
            label = f"Fuente {len(sources) + 1} | ID: {source_id}: {filename}"
            page = self._page_label(metadata)
            if page:
                label += f" ({page})"
            if chunk_index is not None:
                label += f", fragmento {chunk_index}"
            block = f"[{label}]\n{content.strip()}"
            if len(block) > remaining:
                if remaining <= len(label) + 20:
                    break
                block = block[:remaining]
            sections.append(block)
            remaining -= len(block) + 2
            sources.append(ChatSource(id=source_id, filename=filename, page_start=page_start, page_end=page_end, chunk_index=chunk_index, score=match["score"]))
            if remaining <= 0:
                break
        return "\n\n".join(sections), sources


class RAGService:
    def __init__(self, retrieval: RetrievalService, context_builder: ContextBuilder, chat: OpenAIChatService):
        self.retrieval, self.context_builder, self.chat = retrieval, context_builder, chat

    async def answer(self, question: str, top_k: int = 5) -> ChatResponse:
        matches = await self.retrieval.retrieve(question, top_k)
        context, sources = self.context_builder.build(matches)
        if not sources:
            return ChatResponse(
                answer="No encontré evidencia suficiente en los documentos indexados para responder esta pregunta. Probá reformularla o incorporar la bibliografía correspondiente.",
                sources=[], evidence_status="insufficient",
            )
        answer = await self.chat.generate_answer(question, context=context)
        return ChatResponse(answer=answer, sources=sources, evidence_status="sufficient")


_service: RAGService | None = None

def get_rag_service() -> RAGService:
    global _service
    if _service is None:
        settings = get_settings()
        if not settings.openai_api_key:
            raise ChatProviderError("not_configured")
        embeddings = OpenAIEmbeddingService(
            settings.openai_api_key,
            batch_size=settings.embedding_batch_size,
            model=settings.openai_embedding_model,
            dimension=settings.openai_embedding_dimension,
        )
        store = PineconeVectorStore(settings.pinecone_api_key, settings.pinecone_index_name, namespace=settings.pinecone_namespace)
        chat = OpenAIChatService(settings)
        _service = RAGService(
            RetrievalService(embeddings, store, min_score=settings.rag_min_score),
            ContextBuilder(max_chars=settings.rag_context_max_chars),
            chat,
        )
    return _service
