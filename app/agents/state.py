"""Typed shared state and validated payloads for the RAG workflow.

The state itself is a TypedDict (LangGraph-compatible). Nested values are
Pydantic models so data crossing node boundaries is validated explicitly.
"""
from __future__ import annotations

from math import isfinite
from operator import add
from uuid import uuid4
from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RetrievedDocument(StrictModel):
    """A Pinecone match retaining its original text and provenance."""

    id: str = Field(min_length=1)
    content: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    document_id: str | None = None
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    chunk_index: int | None = Field(default=None, ge=0)
    score: float

    @field_validator("score")
    @classmethod
    def score_must_be_finite(cls, value: float) -> float:
        if not isfinite(value):
            raise ValueError("score debe ser finito")
        return value

    @model_validator(mode="after")
    def pages_must_be_ordered(self) -> "RetrievedDocument":
        if self.page_start is not None and self.page_end is not None and self.page_end < self.page_start:
            raise ValueError("page_end no puede ser menor que page_start")
        return self


class SourceReference(StrictModel):
    """Citation metadata; document content is intentionally not duplicated."""

    id: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    chunk_index: int | None = Field(default=None, ge=0)
    score: float

    @field_validator("score")
    @classmethod
    def score_must_be_finite(cls, value: float) -> float:
        if not isfinite(value):
            raise ValueError("score debe ser finito")
        return value


class Claim(StrictModel):
    """One answer claim and the exact retrieved evidence IDs cited for it."""

    id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    source_ids: list[str] = Field(default_factory=list)


class AnalysisResult(StrictModel):
    """Structured Analyst output; summary is not private chain-of-thought."""

    draft_answer: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    claims: list[Claim] = Field(default_factory=list)


ValidationStatus = Literal[
    "pending", "approved", "needs_revision", "needs_evidence", "rejected"
]
ValidationRecommendation = Literal["respond", "retrieve", "abstain"]


class ValidationIssue(StrictModel):
    claim_id: str | None = None
    reason: str = Field(min_length=1)
    action: str = Field(min_length=1)
    source_ids: list[str] = Field(default_factory=list)


class ValidationResult(StrictModel):
    """Validator verdict plus the Supervisor-facing routing recommendation."""

    status: ValidationStatus = "pending"
    recommendation: ValidationRecommendation = "abstain"
    feedback: str = ""
    issues: list[ValidationIssue] = Field(default_factory=list)
    validated_claim_ids: list[str] = Field(default_factory=list)


class WorkflowError(StrictModel):
    """Safe error record. Never store credentials or raw provider exceptions."""

    code: str = Field(min_length=1)
    node: str = Field(min_length=1)
    message: str = Field(min_length=1)
    recoverable: bool
    iteration: int = Field(ge=0)
    run_id: str = ""


NextAction = Literal[
    "decide", "retrieve", "analyze", "validate", "revise", "finish", "abstain"
]


class RAGState(TypedDict):
    """Shared state contract. Nodes return partial dictionaries only."""

    question: str
    top_k: int
    run_id: str
    conversation_history: Annotated[list[dict[str, str]], add]
    retrieval_query: str
    retrieved_documents: list[RetrievedDocument]
    sources: list[SourceReference]
    analysis: AnalysisResult | None
    validation: ValidationResult | None
    final_answer: str | None
    next_action: NextAction
    iteration_count: int
    retrieval_count: int
    revision_count: int
    validation_count: int
    errors: Annotated[list[WorkflowError], add]
    trace: Annotated[list[str], add]


def create_initial_state(question: str, top_k: int = 5) -> RAGState:
    """Create a clean state without provider clients, secrets, or embeddings."""
    normalized_question = question.strip()
    if not normalized_question:
        raise ValueError("La pregunta no puede estar vacía.")
    if len(normalized_question) > 12000:
        raise ValueError("La pregunta supera el máximo permitido.")
    if not 1 <= top_k <= 20:
        raise ValueError("top_k debe estar entre 1 y 20.")
    return {
        "question": normalized_question,
        "top_k": top_k,
        "run_id": str(uuid4()),
        "conversation_history": [{"role": "user", "content": normalized_question}],
        "retrieval_query": normalized_question,
        "retrieved_documents": [],
        "sources": [],
        "analysis": None,
        "validation": None,
        "final_answer": None,
        "next_action": "decide",
        "iteration_count": 0,
        "retrieval_count": 0,
        "revision_count": 0,
        "validation_count": 0,
        "errors": [],
        "trace": [],
    }
