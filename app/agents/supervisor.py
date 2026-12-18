"""Deterministic Supervisor and bounded LangGraph workflow."""
from __future__ import annotations

import logging
from typing import Any, Callable

from langgraph.graph import END, START, StateGraph

from app.agents.nodes import create_analyst_node, create_retriever_node, create_validator_node
from app.agents.state import RAGState, ValidationResult
from app.services.rag_service import RAGService

logger = logging.getLogger(__name__)


def create_supervisor_node(max_iterations: int) -> Callable[[RAGState], dict[str, Any]]:
    """Choose a bounded next action; no LLM is used for routing decisions."""
    limit = max(1, min(int(max_iterations), 5))

    def supervisor(state: RAGState) -> dict[str, Any]:
        iteration = int(state.get("iteration_count", 0))
        validation = state.get("validation")
        if validation is not None and not isinstance(validation, ValidationResult):
            validation = ValidationResult.model_validate(validation)

        errors = state.get("errors", [])
        recent_errors = [
            error for error in errors
            if error.run_id == state.get("run_id", "") and error.iteration >= iteration and error.code not in {"NO_EVIDENCE", "EMPTY_EVIDENCE_CONTEXT"}
        ]
        failed_nodes = {error.node for error in recent_errors}
        if failed_nodes.intersection({"retriever", "analyst", "validator"}):
            action = "abstain"
            reason = "Se produjo un error en un nodo especialista; se evita publicar una respuesta no validada."
        elif validation and validation.status == "approved" and validation.recommendation == "respond":
            action, reason = "finish", "La respuesta fue aprobada por Validator."
        elif validation and (validation.status == "rejected" or validation.recommendation == "abstain"):
            action, reason = "abstain", "La evidencia no permite responder de forma confiable."
        elif validation and validation.recommendation == "retrieve":
            if iteration < limit:
                action, reason = "retrieve", "Validator solicitó evidencia adicional."
            else:
                action, reason = "abstain", "Se alcanzó el límite de recuperaciones sin evidencia suficiente."
        elif validation and validation.status == "needs_revision":
            # This graph intentionally has no revision node; do not create an unbounded analyst loop.
            action, reason = "abstain", "La validación solicitó una revisión que no forma parte del flujo configurado."
        elif not state.get("retrieved_documents") and iteration == 0:
            action, reason = "retrieve", "Inicio del flujo RAG."
        else:
            action, reason = "abstain", "No existe una decisión validada para continuar."

        updates: dict[str, Any] = {
            "next_action": action,
            "trace": [f"supervisor[{iteration}]: {action} — {reason}"],
        }
        if action == "retrieve":
            updates["iteration_count"] = iteration + 1
            # A new evidence round invalidates prior analysis and validation.
            updates["analysis"] = None
            updates["validation"] = None
        return updates

    return supervisor


def _finalizer(state: RAGState) -> dict[str, Any]:
    validation = state.get("validation")
    approved = validation is not None and validation.status == "approved" and validation.recommendation == "respond"
    analysis = state.get("analysis")
    if approved and analysis is not None:
        answer = analysis.draft_answer
    else:
        answer = (
            "No puedo responder con suficiente respaldo en los documentos indexados. "
            "La evidencia recuperada no alcanzó el nivel necesario para validar una respuesta."
        )
    return {
        "final_answer": answer,
        "conversation_history": [{"role": "assistant", "content": answer}],
        "next_action": "finish" if approved else "abstain",
        "trace": ["finalizer: respuesta validada" if approved else "finalizer: abstención segura"],
    }


def _route(state: RAGState) -> str:
    action = state.get("next_action", "abstain")
    return action if action in {"retrieve", "finish", "abstain"} else "abstain"


def build_rag_graph(rag_service: RAGService, max_iterations: int = 2, checkpointer=None):
    """Compile START -> Supervisor -> specialists -> Supervisor bounded graph."""
    limit = max(1, min(int(max_iterations), 5))
    builder = StateGraph(RAGState)
    builder.add_node("supervisor", create_supervisor_node(limit))
    retriever = create_retriever_node(rag_service)
    analyst = create_analyst_node(rag_service)
    validator = create_validator_node(rag_service)

    def tracked(node_name: str, node: Callable[[RAGState], Any]):
        async def run(state: RAGState) -> dict[str, Any]:
            update = await node(state)
            result = dict(update)
            result["trace"] = [f"{node_name}[{state.get('iteration_count', 0)}]"]
            if node_name == "retriever":
                result["retrieval_count"] = int(state.get("retrieval_count", 0)) + 1
            elif node_name == "validator":
                result["validation_count"] = int(state.get("validation_count", 0)) + 1
            return result
        return run

    builder.add_node("retriever", tracked("retriever", retriever))
    builder.add_node("analyst", tracked("analyst", analyst))
    builder.add_node("validator", tracked("validator", validator))
    builder.add_node("finalizer", _finalizer)

    builder.add_edge(START, "supervisor")
    builder.add_conditional_edges(
        "supervisor",
        _route,
        {"retrieve": "retriever", "finish": "finalizer", "abstain": "finalizer"},
    )
    builder.add_edge("retriever", "analyst")
    builder.add_edge("analyst", "validator")
    builder.add_edge("validator", "supervisor")
    builder.add_edge("finalizer", END)
    return builder.compile(checkpointer=checkpointer)
