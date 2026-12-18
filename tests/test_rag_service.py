import pytest
from types import SimpleNamespace

from app.services.rag_service import ContextBuilder, RAGService, RetrievalService


class FakeEmbeddings:
    def __init__(self): self.queries = []
    async def embed_query(self, question):
        self.queries.append(question)
        return [0.0] * 1536


class FakeStore:
    def __init__(self, matches): self.matches, self.calls = matches, []
    async def search(self, vector, top_k):
        self.calls.append((vector, top_k))
        return {"matches": self.matches}


class FakeChat:
    def __init__(self): self.calls = []
    async def generate_answer(self, question, context=None):
        self.calls.append((question, context))
        return "La ley de Ohm establece V = I · R."


@pytest.mark.asyncio
async def test_rag_answers_question_with_relevant_evidence_and_sources():
    embeddings = FakeEmbeddings()
    store = FakeStore([
        {"id": "chunk-1", "score": 0.91, "metadata": {
            "content": "La ley de Ohm establece que V = I · R.",
            "filename": "teoria_circuitos.md", "page_start": 12, "page_end": 12, "chunk_index": 3,
        }},
        {"id": "irrelevant", "score": 0.10, "metadata": {"content": "Texto irrelevante", "filename": "otro.md"}},
    ])
    chat = FakeChat()
    service = RAGService(RetrievalService(embeddings, store, min_score=0.25), ContextBuilder(), chat)

    result = await service.answer("¿Qué establece la ley de Ohm?", top_k=4)

    assert result.evidence_status == "sufficient"
    assert result.answer == "La ley de Ohm establece V = I · R."
    assert len(result.sources) == 1
    assert result.sources[0].filename == "teoria_circuitos.md"
    assert result.sources[0].page_start == 12
    assert "V = I · R" in chat.calls[0][1]
    assert "Texto irrelevante" not in chat.calls[0][1]
    assert embeddings.queries == ["¿Qué establece la ley de Ohm?"]
    assert store.calls[0][1] == 4


@pytest.mark.asyncio
async def test_rag_reports_insufficient_evidence_without_calling_llm():
    embeddings = FakeEmbeddings()
    store = FakeStore([])
    chat = FakeChat()
    service = RAGService(RetrievalService(embeddings, store), ContextBuilder(), chat)

    result = await service.answer("¿Cuál es el contenido del documento inexistente?")

    assert result.evidence_status == "insufficient"
    assert result.sources == []
    assert "No encontré evidencia suficiente" in result.answer
    assert chat.calls == []


def test_context_builder_respects_character_limit_and_does_not_create_sources_without_content():
    builder = ContextBuilder(max_chars=100)
    context, sources = builder.build([
        {"id": "one", "score": 0.8, "content": "x" * 500, "metadata": {"filename": "a.pdf", "page_start": 1}},
        {"id": "empty", "score": 0.9, "content": " ", "metadata": {"filename": "b.pdf"}},
    ])
    assert len(context) <= 100
    assert len(sources) == 1



def test_rag_service_uses_same_namespace_as_ingestion(monkeypatch):
    """Regression: retrieval must query the namespace configured for ingestion."""
    from types import SimpleNamespace
    import app.services.rag_service as rag_module

    settings = SimpleNamespace(
        openai_api_key="test-key",
        embedding_batch_size=10,
        openai_embedding_model="text-embedding-3-small",
        openai_embedding_dimension=1536,
        pinecone_api_key="pinecone-test",
        pinecone_index_name="test-index",
        pinecone_namespace="documents",
        openai_model="gpt-test",
        openai_timeout_seconds=10,
        rag_min_score=0.25,
        rag_context_max_chars=18000,
    )

    class FakeEmbeddings:
        def __init__(self, *args, **kwargs):
            pass

    class FakeStore:
        def __init__(self, api_key, index_name, namespace):
            self.namespace = namespace

    class FakeChat:
        def __init__(self, settings):
            pass

    monkeypatch.setattr(rag_module, "get_settings", lambda: settings)
    monkeypatch.setattr(rag_module, "OpenAIEmbeddingService", FakeEmbeddings)
    monkeypatch.setattr(rag_module, "PineconeVectorStore", FakeStore)
    monkeypatch.setattr(rag_module, "OpenAIChatService", FakeChat)
    monkeypatch.setattr(rag_module, "_service", None)

    service = rag_module.get_rag_service()

    assert service.retrieval.store.namespace == settings.pinecone_namespace
    assert service.retrieval.store.namespace == "documents"
