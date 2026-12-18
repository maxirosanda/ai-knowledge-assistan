"""SQLite checkpoint continuity and isolation tests (no provider credentials)."""
from operator import add
from typing import Annotated, TypedDict

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph


class CheckpointState(TypedDict):
    value: str
    events: Annotated[list[str], add]


def _build_test_graph(checkpointer):
    builder = StateGraph(CheckpointState)

    def record(state: CheckpointState):
        return {"events": [state["value"]]}

    builder.add_node("record", record)
    builder.add_edge(START, "record")
    builder.add_edge("record", END)
    return builder.compile(checkpointer=checkpointer)


@pytest.mark.asyncio
async def test_sqlite_checkpoint_continues_same_thread_and_isolates_other_threads(tmp_path):
    database = tmp_path / "langgraph-checkpoints.sqlite3"
    async with AsyncSqliteSaver.from_conn_string(str(database)) as saver:
        graph = _build_test_graph(saver)
        config_a = {"configurable": {"thread_id": "user-a:conversation-a"}}
        config_b = {"configurable": {"thread_id": "user-a:conversation-b"}}

        first = await graph.ainvoke({"value": "primer mensaje", "events": []}, config=config_a)
        second = await graph.ainvoke({"value": "segundo mensaje"}, config=config_a)
        other = await graph.ainvoke({"value": "thread independiente", "events": []}, config=config_b)

        assert first["events"] == ["primer mensaje"]
        assert second["events"] == ["primer mensaje", "segundo mensaje"]
        assert other["events"] == ["thread independiente"]

        snapshot = await graph.aget_state(config_a)
        assert snapshot.values["events"] == ["primer mensaje", "segundo mensaje"]

    # Checkpoints survive closing and reopening the application/checkpointer.
    async with AsyncSqliteSaver.from_conn_string(str(database)) as saver:
        graph = _build_test_graph(saver)
        restored = await graph.aget_state({"configurable": {"thread_id": "user-a:conversation-a"}})
        assert restored.values["events"] == ["primer mensaje", "segundo mensaje"]


def test_chat_request_rejects_non_uuid_conversation_id():
    from pydantic import ValidationError
    from app.schemas.chat import ChatRequest

    with pytest.raises(ValidationError):
        ChatRequest(question="continuar", conversation_id="no-es-un-uuid")
