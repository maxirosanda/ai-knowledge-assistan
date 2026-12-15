"""Request and response contracts for the chat API."""
from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=12000, description="Pregunta del usuario")


class ChatResponse(BaseModel):
    answer: str = Field(min_length=1)
    model: str
