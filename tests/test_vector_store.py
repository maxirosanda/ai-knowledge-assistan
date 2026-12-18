import asyncio
from types import SimpleNamespace

import pytest

from app.services.vector_store import OpenAIEmbeddingService, PineconeVectorStore, deterministic_vector_id


class FakeIndex:
    def __init__(self):
        self.deleted = []
        self.upserts = []
        self.queries = []

    def delete(self, **kwargs):
        self.deleted.append(kwargs)

    def upsert(self, **kwargs):
        self.upserts.append(kwargs)

    def query(self, **kwargs):
        self.queries.append(kwargs)
        return SimpleNamespace(matches=[SimpleNamespace(id="v1", score=0.91, metadata={"content": "texto"})])


class FakeEmbeddingsEndpoint:
    async def create(self, model, input, dimensions, encoding_format):
        assert model == "text-embedding-3-small"
        assert dimensions == 1536
        return SimpleNamespace(data=[SimpleNamespace(index=i, embedding=[float(i)] * 1536) for i, _ in enumerate(input)])


class FakeOpenAI:
    embeddings = FakeEmbeddingsEndpoint()


@pytest.mark.asyncio
async def test_embedding_service_uses_expected_model_and_dimension():
    service = OpenAIEmbeddingService("", client=FakeOpenAI())
    vectors = await service.embed_texts(["uno", "dos"])
    assert len(vectors) == 2
    assert len(vectors[0]) == 1536


@pytest.mark.asyncio
async def test_pinecone_upsert_batches_and_replaces_document():
    index = FakeIndex()
    store = PineconeVectorStore("", "index", "documentos", index=index)
    records = [{"id": f"id{i}", "values": [0.0] * 1536, "metadata": {"document_id": "doc-1"}} for i in range(3)]
    count = await store.upsert(records, batch_size=2)
    assert count == 3
    assert index.deleted == [{"namespace": "documentos", "filter": {"document_id": {"$eq": "doc-1"}}}]
    assert [len(call["vectors"]) for call in index.upserts] == [2, 1]


@pytest.mark.asyncio
async def test_pinecone_search_with_top_k_and_filter():
    index = FakeIndex()
    store = PineconeVectorStore("", "index", "documentos", index=index)
    result = await store.search([0.0] * 1536, top_k=7, filters={"document_id": {"$eq": "doc-1"}})
    assert result["matches"][0]["id"] == "v1"
    assert index.queries[0]["top_k"] == 7
    assert index.queries[0]["filter"] == {"document_id": {"$eq": "doc-1"}}


def test_deterministic_vector_id_is_stable_and_content_sensitive():
    a = deterministic_vector_id("doc", 1, "hash-a")
    assert a == deterministic_vector_id("doc", 1, "hash-a")
    assert a != deterministic_vector_id("doc", 1, "hash-b")
