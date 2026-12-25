"""WebSocket chat: the router must see only the turns before the current question."""

import json
import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.database import Base, ChatMessage, ChatSession
from app.models.schemas import TurnPlan


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):
    return "JSON"


class AsyncShim:
    """Just enough of AsyncSession on top of a real SQLite session."""

    def __init__(self, engine):
        self._session = Session(engine, expire_on_commit=False)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self._session.close()

    async def get(self, model, key):
        return self._session.get(model, key)

    async def execute(self, statement):
        return self._session.execute(statement)

    def add(self, obj):
        self._session.add(obj)

    async def flush(self):
        self._session.flush()

    async def commit(self):
        self._session.commit()


class OneQueryWebSocket:
    def __init__(self, query: str):
        self._query = query

    async def accept(self):
        pass

    async def receive_text(self):
        return json.dumps({"type": "query", "query": self._query, "settings": {}})

    async def send_json(self, payload):
        pass

    async def close(self):
        pass


@pytest.mark.asyncio
async def test_history_excludes_the_turn_being_answered(monkeypatch):
    import asyncio

    from app.api.routes import chat
    from app.workers import prefect_flows

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[ChatSession.__table__, ChatMessage.__table__])

    @asynccontextmanager
    async def fake_get_async_session():
        async with AsyncShim(engine) as session:
            yield session

    monkeypatch.setattr("app.database.get_async_session", fake_get_async_session)
    monkeypatch.setattr("app.database.AsyncSessionLocal", lambda: AsyncShim(engine))
    monkeypatch.setattr(chat, "get_redis", AsyncMock())
    monkeypatch.setattr(chat, "_stream_from_redis", AsyncMock())
    monkeypatch.setattr("app.services.streaming.get_redis", AsyncMock())
    monkeypatch.setattr("app.services.streaming.publish_event", AsyncMock())
    monkeypatch.setattr(prefect_flows, "get_run_logger", MagicMock())
    router = AsyncMock(return_value=TurnPlan(needs_retrieval=True, search_queries=["q"]))
    monkeypatch.setattr("app.core.agent.router.plan_turn", router)

    # Run only the planning step of the flow that the route launches.
    async def fake_flow(*, settings_dict, **kwargs):
        await prefect_flows.plan_turn_task.fn(**kwargs)

    monkeypatch.setattr(prefect_flows, "rag_query_flow", fake_flow)

    session_id = str(uuid.uuid4())

    async def ask(query: str) -> str:
        await chat.websocket_chat(OneQueryWebSocket(query), session_id)
        others = asyncio.all_tasks() - {asyncio.current_task()}
        await asyncio.gather(*others)
        return router.await_args.kwargs["history_transcript"]

    assert await ask("What is the Overmind?") == ""
    second = await ask("And the Supermind?")
    assert "User: What is the Overmind?" in second
    assert "And the Supermind?" not in second


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tokens, expected_line",
    [
        (["The Overmind ", "is"], "Assistant: The Overmind is\n  (answer interrupted: incomplete)"),
        ([], "Assistant: \n  (answer interrupted: incomplete)"),
    ],
)
async def test_failed_stream_keeps_partial_answer(monkeypatch, tokens, expected_line):
    from app.models.schemas import ChatMessageResponse
    from app.services.chat import format_history_transcript, get_conversation_history
    from app.workers import prefect_flows

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[ChatSession.__table__, ChatMessage.__table__])
    session_id, message_id = uuid.uuid4(), uuid.uuid4()
    with Session(engine) as db:
        db.add(ChatSession(id=session_id))
        db.add(ChatMessage(id=message_id, session_id=session_id, role="assistant"))
        db.commit()

    @asynccontextmanager
    async def fake_get_async_session():
        async with AsyncShim(engine) as session:
            yield session

    async def failing_stream(*args, **kwargs):
        for token in tokens:
            yield token
        raise RuntimeError("LLM connection dropped")

    # What a client refetching on the "error" event would find in the database.
    saved_at_error_event = []

    async def record_event(redis, message_id_str, event_type, data):
        if event_type == "error":
            with Session(engine) as db:
                saved_at_error_event.append(db.get(ChatMessage, message_id).is_failed)

    monkeypatch.setattr("app.database.get_async_session", fake_get_async_session)
    monkeypatch.setattr("app.services.chat.stream_answer", failing_stream)
    monkeypatch.setattr("app.services.streaming.get_redis", AsyncMock())
    monkeypatch.setattr("app.services.streaming.publish_token", AsyncMock())
    monkeypatch.setattr("app.services.streaming.publish_event", record_event)
    monkeypatch.setattr(prefect_flows, "get_run_logger", MagicMock())

    with pytest.raises(RuntimeError, match="LLM connection dropped"):
        await prefect_flows.stream_llm_task.fn(
            message_id=str(message_id), query="q", context_dicts=[], history_transcript=""
        )

    async with AsyncShim(engine) as db:
        history = await get_conversation_history(db, session_id)
    [message] = history
    response = ChatMessageResponse.model_validate(message)

    assert response.content == "".join(tokens)
    assert response.is_failed
    assert not response.is_complete
    assert saved_at_error_event == [True]
    assert format_history_transcript(history) == expected_line
