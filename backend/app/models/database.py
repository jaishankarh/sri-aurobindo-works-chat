"""
SQLAlchemy ORM models for documents, chunks, and chat sessions/messages.

Knowledge-graph entities and relations are NOT modelled here — they live
natively in Neo4j (see app/core/graph/neo4j_client.py).
"""

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from pgvector.sqlalchemy import Vector
from sqlalchemy import ARRAY, DateTime, Float, ForeignKey, String, Text, false
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.config import settings


def _utcnow() -> datetime:
    # Evaluated per row in Python rather than with SQL now(), which returns the
    # transaction start time: a user message and its assistant placeholder are
    # saved in one transaction and must still sort in order by created_at.
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Declarative base; init_db() creates every table registered on it."""


class Document(Base):
    """A source PDF. Deduplicated by the SHA-256 of its contents."""

    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(Text)
    author: Mapped[Optional[str]] = mapped_column(Text)
    file_path: Mapped[str] = mapped_column(Text)
    file_hash: Mapped[str] = mapped_column(String(64), unique=True)
    language: Mapped[str] = mapped_column(String(16), default="en")
    category: Mapped[str] = mapped_column(String(32), default="prose")
    page_count: Mapped[int] = mapped_column(default=0)
    is_processed: Mapped[bool] = mapped_column(default=False)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    chunks: Mapped[list["Chunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", passive_deletes=True
    )


class Chunk(Base):
    """A passage of a document with its embeddings and position on the page."""

    __tablename__ = "chunks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    page_number: Mapped[int]
    # [x0, y0, x1, y1]. A native array, not JSONB: vector_store.py reads this
    # through raw SQL, where asyncpg returns JSONB as an undecoded string.
    bbox: Mapped[Optional[list[float]]] = mapped_column(ARRAY(Float))
    language_tag: Mapped[str] = mapped_column(String(16), default="en", index=True)
    chunk_type: Mapped[str] = mapped_column(String(32), default="prose")
    iast_text: Mapped[Optional[str]] = mapped_column(Text)
    sanskrit_glossary: Mapped[Optional[dict[str, str]]] = mapped_column(JSONB(none_as_null=True))
    # Searched exactly (no HNSW/IVFFlat index): approximate indexes apply the
    # document/language filters after the index scan and can drop valid matches.
    dense_embedding: Mapped[Optional[list[float]]] = mapped_column(Vector(settings.EMBEDDING_DIM))
    # {token_id: weight} from BGE-M3's lexical_weights
    sparse_embedding: Mapped[Optional[dict[str, float]]] = mapped_column(JSONB(none_as_null=True))

    document: Mapped["Document"] = relationship(back_populates="chunks")


class ChatSession(Base):
    """A conversation, with the retrieval settings it was started with."""

    __tablename__ = "chat_sessions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    settings: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", passive_deletes=True
    )


class ChatMessage(Base):
    """
    One user or assistant turn.

    An answer still streaming has is_complete and is_failed both False. One whose
    generation failed has is_failed True and keeps whatever text had arrived.
    """

    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text, default="")
    citations: Mapped[Optional[list[dict[str, Any]]]] = mapped_column(JSONB(none_as_null=True))
    is_complete: Mapped[bool] = mapped_column(default=False)
    is_failed: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    session: Mapped["ChatSession"] = relationship(back_populates="messages")
