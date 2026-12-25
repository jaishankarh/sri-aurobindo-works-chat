"""Tests for the ORM models and API schemas (no database required)."""

import json
import uuid
from datetime import datetime, timezone

from app.models.database import Base, ChatMessage
from app.models.schemas import (
    ChatMessageResponse,
    ChatRequest,
    RetrievalSettings,
    RetrievedContext,
    UserSettings,
)


def test_only_relational_tables_live_in_postgres():
    """Graph entities/relations belong in Neo4j, never in Postgres."""
    assert set(Base.metadata.tables) == {
        "documents", "chunks", "chat_sessions", "chat_messages",
    }


def test_user_settings_dump_is_json_serializable():
    """Routes store model_dump() directly in the JSONB settings column."""
    doc_id = str(uuid.uuid4())
    dumped = UserSettings(selected_document_ids=[doc_id]).model_dump()
    assert json.loads(json.dumps(dumped)) == dumped
    # ...and retrieval turns the same ids into real UUIDs.
    settings = RetrievalSettings(document_filter=dumped["selected_document_ids"])
    assert settings.document_filter == [uuid.UUID(doc_id)]


def test_chat_request_needs_only_a_query():
    request = ChatRequest(query="What is the Supermind?")
    assert request.session_id is None
    assert request.settings == UserSettings()


def test_message_with_null_citations_serializes_as_empty_list():
    message = ChatMessage(
        id=uuid.uuid4(), session_id=uuid.uuid4(), role="user", content="Hi",
        citations=None, is_complete=True, created_at=datetime.now(timezone.utc),
    )
    assert ChatMessageResponse.model_validate(message).citations == []


def test_context_survives_json_round_trip_with_sparse_score_above_one():
    """Prefect tasks pass contexts as JSON; sparse scores are unbounded."""
    ctx = RetrievedContext(
        chunk_id=uuid.uuid4(), document_id=uuid.uuid4(), document_title="Savitri",
        file_path="/x.pdf", text="…", page_number=1, relevance_score=1.4,
        retrieval_source="keyword",
    )
    assert RetrievedContext(**ctx.model_dump(mode="json")) == ctx
