from types import SimpleNamespace

import pytest

from app.agents.nodes import (
    create_analyst_node,
    create_retriever_node,
    create_validator_node,
)
from app.agents.state import (
    AnalysisResult,
    Claim,
    ValidationIssue,
    ValidationResult,
    create_initial_state,
)
from app.services.openai_service import ChatProviderError
from app.services.rag_service import ContextBuilder


class FakeRetrieval:
    def __init__(self, matches=None, error=None):
        self.matches = matches or []
        self.error = error
        self.calls = []

    async def retrieve(self, query, top_k):
        self.calls.append((query, top_k))
        if self.error:
            raise self.error
        return self.matches


class FakeChat:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    async def generate_structured(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.result


def fake_rag(matches=None, structured_result=None, error=None):
    return SimpleNamespace(
        retrieval=FakeRetrieval(matches=matches, error=error),
        context_builder=ContextBuilder(max_chars=18000),
        chat=FakeChat(result=structured_result, error=error),
    )


def match(vector_id="v1", content="La ley de Ohm establece V = I · R.", score=0.9):
    return {
        "id": vector_id,
        "score": score,
        "content": content,
        "metadata": {
            "filename": "teoria_circuitos.md",
            "document_id": "doc-1",
            "page_start": 12,
            "page_end": 12,
            "chunk_index": 3,
        },
    }


def state_with_evidence():
    state = create_initial_state("¿Qué establece la ley de Ohm?", top_k=4)
    state["retrieved_documents"] = [
        {
            "id": "v1",
            "content": "La ley de Ohm establece V = I · R.",
            "filename": "teoria_circuitos.md",
            "document_id": "doc-1",
            "page_start": 12,
            "page_end": 12,
            "chunk_index": 3,
            "score": 0.9,
        }
    ]
    state["sources"] = []
    state["retrieval_count"] = 1
    return state


@pytest.mark.asyncio
async def test_retriever_returns_only_documents_and_sources_and_reuses_rag_services():
    rag = fake_rag(matches=[match(), match("bad", " ", 0.8)])
    node = create_retriever_node(rag)
    state = create_initial_state("pregunta reformulada", top_k=4)
    state["retrieval_query"] = "consulta optimizada"

    update = await node(state)

    assert set(update) == {"retrieved_documents", "sources"}
    assert rag.retrieval.calls == [("consulta optimizada", 4)]
    assert len(update["retrieved_documents"]) == 1
    assert update["retrieved_documents"][0].id == "v1"
    assert update["sources"][0].filename == "teoria_circuitos.md"
    assert update["sources"][0].page_start == 12


@pytest.mark.asyncio
async def test_retriever_returns_controlled_error_without_exposing_exception():
    rag = fake_rag(error=RuntimeError("secret-token-must-not-leak"))
    node = create_retriever_node(rag)

    update = await node(create_initial_state("pregunta"))

    assert set(update) == {"retrieved_documents", "sources", "errors"}
    assert update["retrieved_documents"] == []
    assert update["errors"][0].node == "retriever"
    assert "secret-token" not in update["errors"][0].message


@pytest.mark.asyncio
async def test_analyst_returns_only_analysis_and_discards_unknown_source_ids():
    rag = fake_rag(structured_result=AnalysisResult(
        draft_answer="La ley de Ohm relaciona tensión, corriente y resistencia.",
        summary="Relación entre magnitudes eléctricas.",
        claims=[Claim(id="C1", text="V = I · R", source_ids=["v1", "invented-source"])],
    ))
    node = create_analyst_node(rag)

    update = await node(state_with_evidence())

    assert set(update) == {"analysis"}
    assert update["analysis"].claims[0].source_ids == ["v1"]
    assert "ID: v1" in rag.chat.calls[0]["user_prompt"]
    assert rag.chat.calls[0]["response_model"] is AnalysisResult


@pytest.mark.asyncio
async def test_analyst_refuses_to_run_without_evidence():
    rag = fake_rag()
    node = create_analyst_node(rag)
    state = create_initial_state("pregunta")

    update = await node(state)

    assert set(update) == {"errors"}
    assert update["errors"][0].code == "NO_EVIDENCE"
    assert rag.chat.calls == []


@pytest.mark.asyncio
async def test_analyst_provider_failure_is_normalized():
    rag = fake_rag(error=ChatProviderError("timeout"))
    node = create_analyst_node(rag)

    update = await node(state_with_evidence())

    assert set(update) == {"errors"}
    assert update["errors"][0].code == "AI_TIMEOUT"
    assert update["errors"][0].recoverable is True


@pytest.mark.asyncio
async def test_validator_approves_only_claims_with_known_sources():
    rag = fake_rag(structured_result=ValidationResult(
        status="approved",
        recommendation="respond",
        feedback="Respaldado.",
        validated_claim_ids=["C1", "invented-claim"],
    ))
    node = create_validator_node(rag)
    state = state_with_evidence()
    state["analysis"] = AnalysisResult(
        draft_answer="La ley de Ohm establece V = I · R.",
        summary="Relación entre tensión, corriente y resistencia.",
        claims=[Claim(id="C1", text="V = I · R", source_ids=["v1"])],
    )

    update = await node(state)

    assert set(update) == {"validation"}
    assert update["validation"].status == "approved"
    assert update["validation"].recommendation == "respond"
    assert update["validation"].validated_claim_ids == ["C1"]


@pytest.mark.asyncio
async def test_validator_downgrades_approval_when_claim_has_no_valid_source():
    rag = fake_rag(structured_result=ValidationResult(
        status="approved",
        recommendation="respond",
        feedback="Todo correcto.",
        validated_claim_ids=["C1"],
    ))
    node = create_validator_node(rag)
    state = state_with_evidence()
    state["analysis"] = AnalysisResult(
        draft_answer="Una afirmación sin fuente.",
        summary="Resumen.",
        claims=[Claim(id="C1", text="Afirmación no citada", source_ids=["ghost-id"])],
    )

    update = await node(state)

    assert update["validation"].status == "needs_evidence"
    assert update["validation"].recommendation == "retrieve"
    assert update["validation"].validated_claim_ids == []
    assert update["validation"].issues


@pytest.mark.asyncio
async def test_validator_recommends_retrieval_when_evidence_is_missing():
    rag = fake_rag()
    node = create_validator_node(rag)
    state = create_initial_state("pregunta")
    state["analysis"] = AnalysisResult(
        draft_answer="Respuesta parcial.",
        summary="Resumen.",
        claims=[Claim(id="C1", text="Afirmación", source_ids=[])],
    )

    update = await node(state)

    assert set(update) == {"validation"}
    assert update["validation"].status == "needs_evidence"
    assert update["validation"].recommendation == "retrieve"
    assert rag.chat.calls == []


@pytest.mark.asyncio
async def test_validator_failure_never_approves_answer_and_records_safe_error():
    rag = fake_rag(error=ChatProviderError("rate_limit"))
    node = create_validator_node(rag)
    state = state_with_evidence()
    state["analysis"] = AnalysisResult(
        draft_answer="Respuesta.",
        summary="Resumen.",
        claims=[Claim(id="C1", text="Afirmación", source_ids=["v1"])],
    )

    update = await node(state)

    assert set(update) == {"validation", "errors"}
    assert update["validation"].status == "needs_evidence"
    assert update["validation"].recommendation == "retrieve"
    assert update["errors"][0].code == "AI_RATE_LIMIT"

@pytest.mark.asyncio
async def test_openai_chat_service_structured_uses_existing_client_and_validates_pydantic():
    from app.services.openai_service import OpenAIChatService

    class Completions:
        def __init__(self):
            self.kwargs = None

        async def parse(self, **kwargs):
            self.kwargs = kwargs
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=AnalysisResult(
                draft_answer="Respuesta respaldada.",
                summary="Síntesis.",
                claims=[Claim(id="C1", text="Hecho", source_ids=["v1"])],
            )))])

    completions = Completions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    settings = SimpleNamespace(openai_api_key="test-key", openai_model="gpt-test")
    service = OpenAIChatService(settings, client=client)

    result = await service.generate_structured(
        system_prompt="system",
        user_prompt="user",
        response_model=AnalysisResult,
    )

    assert isinstance(result, AnalysisResult)
    assert completions.kwargs["model"] == "gpt-test"
    assert completions.kwargs["response_format"] is AnalysisResult

@pytest.mark.asyncio
async def test_validator_preserves_unsupported_claim_issue_and_can_recommend_abstention():
    rag = fake_rag(structured_result=ValidationResult(
        status="rejected",
        recommendation="abstain",
        feedback="La evidencia contradice la afirmación.",
        issues=[ValidationIssue(
            claim_id="C1",
            reason="El fragmento no respalda la afirmación.",
            action="Abstenerse de presentar esta afirmación como un hecho.",
            source_ids=["v1", "unknown-source"],
        )],
        validated_claim_ids=[],
    ))
    node = create_validator_node(rag)
    state = state_with_evidence()
    state["analysis"] = AnalysisResult(
        draft_answer="Respuesta no respaldada.",
        summary="Resumen.",
        claims=[Claim(id="C1", text="Afirmación no respaldada", source_ids=["v1"])],
    )

    update = await node(state)

    validation = update["validation"]
    assert validation.status == "rejected"
    assert validation.recommendation == "abstain"
    assert validation.issues[0].claim_id == "C1"
    assert validation.issues[0].source_ids == ["v1"]
    assert "unknown-source" not in validation.issues[0].source_ids


class SequenceChat(FakeChat):
    def __init__(self, analyses, validations):
        super().__init__()
        self.analyses = list(analyses)
        self.validations = list(validations)

    async def generate_structured(self, **kwargs):
        self.calls.append(kwargs)
        model = kwargs["response_model"]
        if model is AnalysisResult:
            return self.analyses.pop(0)
        return self.validations.pop(0)


def specialist_analysis(source_id="v1"):
    return AnalysisResult(
        draft_answer="La ley de Ohm relaciona tensión, corriente y resistencia.",
        summary="Relación eléctrica.",
        claims=[Claim(id="C1", text="V = I · R", source_ids=[source_id])],
    )


def specialist_validation(status="approved", recommendation="respond"):
    return ValidationResult(
        status=status,
        recommendation=recommendation,
        feedback="Validación de prueba.",
        validated_claim_ids=["C1"] if status == "approved" else [],
    )


@pytest.mark.asyncio
async def test_supervisor_graph_normal_route(monkeypatch):
    from app.agents.supervisor import build_rag_graph
    from app.agents.state import create_initial_state

    rag = fake_rag(matches=[match()], structured_result=None)
    rag.chat = SequenceChat([specialist_analysis()], [specialist_validation()])
    result = await build_rag_graph(rag, max_iterations=2).ainvoke(create_initial_state("pregunta"))
    assert result["final_answer"].startswith("La ley de Ohm")
    assert result["validation"].status == "approved"
    assert result["retrieval_count"] == 1
    assert any(item.startswith("supervisor[1]: finish") for item in result["trace"])


@pytest.mark.asyncio
async def test_supervisor_graph_requests_additional_retrieval_then_responds():
    from app.agents.supervisor import build_rag_graph
    from app.agents.state import create_initial_state

    rag = fake_rag(matches=[match()])
    rag.chat = SequenceChat(
        [specialist_analysis(), specialist_analysis()],
        [specialist_validation("needs_evidence", "retrieve"), specialist_validation()],
    )
    result = await build_rag_graph(rag, max_iterations=2).ainvoke(create_initial_state("pregunta"))
    assert result["retrieval_count"] == 2
    assert result["validation_count"] == 2
    assert result["validation"].status == "approved"
    assert result["final_answer"].startswith("La ley de Ohm")


@pytest.mark.asyncio
async def test_supervisor_graph_abstains_when_iteration_limit_is_reached():
    from app.agents.supervisor import build_rag_graph
    from app.agents.state import create_initial_state

    rag = fake_rag(matches=[match()])
    rag.chat = SequenceChat(
        [specialist_analysis()],
        [specialist_validation("needs_evidence", "retrieve")],
    )
    result = await build_rag_graph(rag, max_iterations=1).ainvoke(create_initial_state("pregunta"))
    assert result["retrieval_count"] == 1
    assert result["next_action"] == "abstain"
    assert result["final_answer"].startswith("No puedo responder")


@pytest.mark.asyncio
async def test_supervisor_graph_abstains_on_specialist_error():
    from app.agents.supervisor import build_rag_graph
    from app.agents.state import create_initial_state

    rag = fake_rag(matches=[match()], error=ChatProviderError("timeout"))
    result = await build_rag_graph(rag, max_iterations=2).ainvoke(create_initial_state("pregunta"))
    assert result["next_action"] == "abstain"
    assert result["final_answer"].startswith("No puedo responder")
    assert result["errors"]
    assert any(item.startswith("retriever[") for item in result["trace"])


class SequenceRetrieval(FakeRetrieval):
    def __init__(self, batches):
        super().__init__()
        self.batches = list(batches)

    async def retrieve(self, query, top_k):
        self.calls.append((query, top_k))
        return self.batches.pop(0)


@pytest.mark.asyncio
async def test_supervisor_retries_when_first_retrieval_has_no_evidence():
    from app.agents.supervisor import build_rag_graph
    from app.agents.state import create_initial_state

    rag = fake_rag()
    rag.retrieval = SequenceRetrieval([[], [match()]])
    rag.chat = SequenceChat([specialist_analysis()], [specialist_validation()])
    result = await build_rag_graph(rag, max_iterations=2).ainvoke(create_initial_state("pregunta"))
    assert result["retrieval_count"] == 2
    assert result["validation"].status == "approved"
    assert result["final_answer"].startswith("La ley de Ohm")
