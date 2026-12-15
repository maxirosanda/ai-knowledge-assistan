"""Ports for specialized stages. Implementations are intentionally deferred."""
from typing import Any, Protocol
from app.ingestion.schemas import DocumentRecord, DocumentFragment, ConversionResult, SemanticChunk


class StageHandler(Protocol):
    async def execute(self, document: DocumentRecord, fragments: list[DocumentFragment],
                      artifacts: dict[str, Any]) -> dict[str, Any]: ...


class PdfSplitter(Protocol):
    async def split(self, document: DocumentRecord, fragments: list[DocumentFragment]) -> list[DocumentFragment]: ...


class MarkdownConverter(Protocol):
    async def convert(self, document: DocumentRecord, fragment: DocumentFragment) -> ConversionResult: ...


class MarkdownConsolidator(Protocol):
    async def consolidate(self, document: DocumentRecord, conversions: list[ConversionResult]) -> str: ...


class SemanticChunker(Protocol):
    async def chunk(self, document: DocumentRecord, markdown: str) -> list[SemanticChunk]: ...


class ContentValidator(Protocol):
    async def validate(self, document: DocumentRecord, chunks: list[SemanticChunk]) -> None: ...


class EmbeddingGenerator(Protocol):
    async def generate(self, chunks: list[SemanticChunk]) -> dict[str, list[float]]: ...


class VectorIndexer(Protocol):
    async def index(self, document: DocumentRecord, chunks: list[SemanticChunk],
                    vectors: dict[str, list[float]]) -> None: ...
