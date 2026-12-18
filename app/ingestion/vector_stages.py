"""Embedding and Pinecone indexing pipeline stages."""
import logging
from typing import Any
from app.services.vector_store import OpenAIEmbeddingService, PineconeVectorStore, deterministic_vector_id

logger = logging.getLogger(__name__)


class EmbeddingsStageHandler:
    def __init__(self, settings, embeddings: OpenAIEmbeddingService | None = None):
        self.settings = settings
        self.embeddings = embeddings or OpenAIEmbeddingService(settings.openai_api_key, batch_size=settings.embedding_batch_size, model=settings.openai_embedding_model, dimension=settings.openai_embedding_dimension)

    async def execute(self, document, fragments, artifacts: dict[str, Any]) -> dict[str, Any]:
        chunks = artifacts.get("semantic_chunks") or []
        if not chunks:
            raise RuntimeError("No hay chunks semánticos para vectorizar.")
        vectors = await self.embeddings.embed_texts([item["content"] for item in chunks])
        records = []
        for chunk, vector in zip(chunks, vectors):
            metadata = {
                "document_id": document.document_id,
                "filename": document.filename,
                "page_start": chunk.get("page_start"),
                "page_end": chunk.get("page_end"),
                "chunk_index": int(chunk.get("chunk_index", chunk.get("order", 1))),
                "chunk_id": str(chunk.get("chunk_id", "")),
                "content_hash": str(chunk.get("content_hash", "")),
                "content": chunk["content"],
            }
            metadata = {k: v for k, v in metadata.items() if v is not None and v != ""}
            vector_id = deterministic_vector_id(document.document_id, metadata["chunk_index"], metadata.get("content_hash") or __import__("hashlib").sha256(chunk["content"].encode()).hexdigest())
            records.append({"id": vector_id, "values": vector, "metadata": metadata})
        logger.info("Embeddings generados (document_id=%s, chunks=%d, model=%s, dimension=%d).", document.document_id, len(records), self.embeddings.MODEL, self.embeddings.DIMENSION)
        return {"embeddings": records, "embedding_model": self.embeddings.MODEL, "embedding_dimension": self.embeddings.DIMENSION}


class PineconeIndexingStageHandler:
    def __init__(self, settings, store: PineconeVectorStore | None = None):
        self.store = store or PineconeVectorStore(settings.pinecone_api_key, settings.pinecone_index_name, settings.pinecone_namespace)
        self._batch_size = settings.pinecone_upsert_batch_size

    async def execute(self, document, fragments, artifacts: dict[str, Any]) -> dict[str, Any]:
        records = artifacts.get("embeddings") or []
        if not records:
            raise RuntimeError("No hay embeddings para indexar.")
        count = await self.store.upsert(records, batch_size=self.store_batch_size)
        return {"indexed_vectors": count, "pinecone_namespace": self.store.namespace, "indexing_status": "completado"}

    @property
    def store_batch_size(self):
        return self._batch_size

class ContentValidationStageHandler:
    async def execute(self, document, fragments, artifacts: dict[str, Any]) -> dict[str, Any]:
        if artifacts.get("content_validated") is not True or not artifacts.get("semantic_chunks"):
            raise RuntimeError("Los chunks no superaron la validación de integridad.")
        return {"content_validation_status": "completado"}
