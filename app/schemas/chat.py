"""Request and response contracts for evidence-grounded chat."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=12000, description="Pregunta del usuario")
    top_k: int = Field(default=5, ge=1, le=20, description="Cantidad máxima de fragmentos a recuperar")


class ChatSource(BaseModel):
    id: str
    filename: str = "Documento sin nombre"
    page_start: int | None = None
    page_end: int | None = None
    chunk_index: int | None = None
    score: float


class ChatResponse(BaseModel):
    answer: str = Field(min_length=1)
    sources: list[ChatSource] = Field(default_factory=list)
    evidence_status: Literal["sufficient", "insufficient"]
    trace: list[str] = Field(default_factory=list)
