"""OpenAI embeddings and Pinecone Serverless integration for RAG."""
import asyncio
import hashlib
import logging
from typing import Any

logger = logging.getLogger(__name__)


class VectorStoreError(RuntimeError):
    """Safe, user-facing vector storage error (never includes credentials)."""


class OpenAIEmbeddingService:
    MODEL = "text-embedding-3-small"
    DIMENSION = 1536

    def __init__(self, api_key: str, client: Any | None = None, batch_size: int = 100, model: str = MODEL, dimension: int = DIMENSION):
        if model != self.MODEL or dimension != self.DIMENSION:
            raise ValueError("La ingesta y la consulta requieren text-embedding-3-small con dimensión 1536.")
        self.api_key = api_key
        self.client = client
        self.batch_size = batch_size
        self.model = model
        self.dimension = dimension

    async def _get_client(self):
        if self.client is None:
            if not self.api_key:
                raise VectorStoreError("OPENAI_API_KEY no está configurada.")
            try:
                from openai import AsyncOpenAI
                self.client = AsyncOpenAI(api_key=self.api_key, max_retries=2)
            except ImportError as exc:
                raise VectorStoreError("Falta instalar el paquete openai.") from exc
        return self.client

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if any(not isinstance(t, str) or not t.strip() for t in texts):
            raise ValueError("No se pueden generar embeddings para textos vacíos.")
        client = await self._get_client()
        vectors: list[list[float]] = []
        try:
            for start in range(0, len(texts), self.batch_size):
                batch = texts[start:start + self.batch_size]
                response = await client.embeddings.create(model=self.model, input=batch, dimensions=self.dimension, encoding_format="float")
                data = sorted(response.data, key=lambda item: item.index)
                if len(data) != len(batch):
                    raise VectorStoreError("OpenAI devolvió una cantidad inesperada de embeddings.")
                for item in data:
                    vector = list(item.embedding)
                    if len(vector) != self.dimension:
                        raise VectorStoreError("La dimensión del embedding no coincide con 1536.")
                    vectors.append(vector)
        except VectorStoreError:
            raise
        except Exception as exc:
            logger.exception("Falló la generación de embeddings (modelo=%s, textos=%d).", self.MODEL, len(texts))
            raise VectorStoreError("No se pudieron generar los embeddings. Revisá los logs del servidor.") from exc
        return vectors

    async def embed_query(self, query: str) -> list[float]:
        return (await self.embed_texts([query]))[0]


class PineconeVectorStore:
    def __init__(self, api_key: str, index_name: str, namespace: str = "documentos", client: Any | None = None, index: Any | None = None):
        self.api_key, self.index_name, self.namespace = api_key, index_name, namespace
        self.client, self.index = client, index

    def _connect(self):
        if self.index is not None:
            return self.index
        if not self.api_key or not self.index_name:
            raise VectorStoreError("PINECONE_API_KEY y PINECONE_INDEX_NAME deben estar configurados.")
        try:
            from pinecone import Pinecone
            self.client = self.client or Pinecone(api_key=self.api_key)
            description = self.client.describe_index(self.index_name)
            dimension = getattr(description, "dimension", None)
            if dimension is not None and dimension != OpenAIEmbeddingService.DIMENSION:
                raise VectorStoreError(f"El índice Pinecone debe tener dimensión {OpenAIEmbeddingService.DIMENSION}; tiene {dimension}.")
            self.index = self.client.Index(self.index_name)
            return self.index
        except VectorStoreError:
            raise
        except Exception as exc:
            logger.exception("No se pudo conectar o validar el índice Pinecone (index=%s).", self.index_name)
            raise VectorStoreError("No se pudo conectar o validar el índice Pinecone. Revisá configuración y logs.") from exc

    async def upsert(self, records: list[dict[str, Any]], batch_size: int = 100) -> int:
        if not records:
            return 0
        index = self._connect()
        try:
            # Reemplazo lógico por documento: evita vectores obsoletos cuando cambia el número de chunks.
            doc_ids = sorted({str(r["metadata"]["document_id"]) for r in records})
            for document_id in doc_ids:
                await asyncio.to_thread(index.delete, namespace=self.namespace, filter={"document_id": {"$eq": document_id}})
            for start in range(0, len(records), batch_size):
                await asyncio.to_thread(index.upsert, vectors=records[start:start + batch_size], namespace=self.namespace)
            logger.info("Pinecone upsert completado (index=%s, namespace=%s, vectors=%d).", self.index_name, self.namespace, len(records))
            return len(records)
        except Exception as exc:
            logger.exception("Falló el upsert en Pinecone (index=%s, namespace=%s).", self.index_name, self.namespace)
            raise VectorStoreError("No se pudieron guardar los vectores en Pinecone. Revisá los logs del servidor.") from exc

    async def search(self, vector: list[float], top_k: int = 5, filters: dict[str, Any] | None = None) -> dict[str, Any]:
        if top_k < 1 or top_k > 100:
            raise ValueError("top_k debe estar entre 1 y 100.")
        if len(vector) != OpenAIEmbeddingService.DIMENSION:
            raise ValueError("La consulta debe usar embeddings de dimensión 1536.")
        index = self._connect()
        try:
            result = await asyncio.to_thread(index.query, vector=vector, top_k=top_k, namespace=self.namespace, filter=filters, include_metadata=True)
            matches = getattr(result, "matches", None)
            if matches is None and isinstance(result, dict):
                matches = result.get("matches", [])
            return {"matches": [self._match_dict(m) for m in (matches or [])]}
        except Exception as exc:
            logger.exception("Falló la búsqueda Pinecone (index=%s, namespace=%s).", self.index_name, self.namespace)
            raise VectorStoreError("Falló la búsqueda semántica. Revisá los logs del servidor.") from exc

    @staticmethod
    def _match_dict(match: Any) -> dict[str, Any]:
        if isinstance(match, dict):
            return match
        return {"id": getattr(match, "id", None), "score": getattr(match, "score", None), "metadata": getattr(match, "metadata", {})}


def deterministic_vector_id(document_id: str, chunk_index: int, content_hash: str) -> str:
    """Stable ID for the same document/chunk content; content changes produce a new ID."""
    raw = f"{document_id}:{chunk_index}:{content_hash}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
