"""Request and response contracts for evidence-grounded chat."""
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=12000, description="Pregunta del usuario")
    top_k: int = Field(default=5, ge=1, le=20, description="Cantidad máxima de fragmentos a recuperar")
    conversation_id: UUID | None = Field(default=None, description="Identificador UUID de la conversación; omitilo para iniciar una nueva")

    @field_validator("conversation_id", mode="before")
    @classmethod
    def validate_conversation_id(cls, value):
        """Reject malformed IDs explicitly before Pydantic's normal coercion."""
        if value is None or isinstance(value, UUID):
            return value
        if not isinstance(value, str):
            raise ValueError("conversation_id debe ser un UUID válido")
        try:
            return UUID(value)
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("conversation_id debe ser un UUID válido") from exc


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
    conversation_id: UUID | None = None
