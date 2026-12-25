"""
Pydantic schemas for API requests/responses and the internal RAG pipeline.

The API-facing shapes are mirrored in frontend/src/types/index.ts — keep the
two in sync.
"""

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ──────────────────────────── Citations ──────────────────────────────────────


class BoundingBox(BaseModel):
    """PDF-space bounding box (bottom-left origin)."""

    x0: float
    y0: float
    x1: float
    y1: float
    page_number: int


class Citation(BaseModel):
    """A source passage backing a claim, precise enough to highlight in the PDF."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    file_path: str
    page_number: int
    text_excerpt: str
    bbox: BoundingBox
    language_tag: str
    relevance_score: float


# ──────────────────────────── Settings & retrieval ───────────────────────────


class UserSettings(BaseModel):
    """Per-session settings sent by the frontend with every query."""

    alpha: float = Field(default=0.7, ge=0.0, le=1.0)  # 1.0 = dense, 0.0 = sparse
    top_k: int = Field(default=5, ge=1, le=20)
    graph_hops: int = Field(default=2, ge=0, le=5)
    language_filter: list[str] = Field(default_factory=lambda: ["en", "fr", "sa"])
    # Strings, not UUIDs: model_dump() of this goes straight into a JSONB column.
    selected_document_ids: list[str] = Field(default_factory=list)
    llm_model: str = "llama3.2"


class RetrievalSettings(BaseModel):
    """Settings for one hybrid_retrieve() call. A filter of None means no filter."""

    alpha: float = Field(default=0.7, ge=0.0, le=1.0)
    top_k: int = Field(default=5, ge=1, le=20)
    graph_hops: int = Field(default=2, ge=0, le=5)
    language_filter: Optional[list[str]] = None
    document_filter: Optional[list[uuid.UUID]] = None


class RetrievedContext(BaseModel):
    """A chunk returned by any retrieval channel."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    file_path: str
    text: str
    page_number: int
    bbox: Optional[list[float]] = None  # [x0, y0, x1, y1]
    language_tag: str = "en"
    chunk_type: str = "prose"
    relevance_score: float = 0.0  # no upper bound: sparse dot products can exceed 1
    retrieval_source: Literal["vector", "keyword", "graph", "rrf"] = "vector"


class TurnPlan(BaseModel):
    """The router's decision for one conversational turn."""

    needs_retrieval: bool = True
    search_queries: list[str] = Field(default_factory=list)
    reasoning: str = ""


# ──────────────────────────── Chat ───────────────────────────────────────────


class ChatRequest(BaseModel):
    query: str = Field(min_length=1)
    session_id: Optional[uuid.UUID] = None  # None starts a new session
    settings: UserSettings = Field(default_factory=UserSettings)


class ChatMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    session_id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    citations: list[Citation] = Field(default_factory=list)
    is_complete: bool
    is_failed: bool = False
    created_at: Optional[datetime] = None

    @field_validator("citations", mode="before")
    @classmethod
    def _null_citations_to_empty(cls, v: object) -> object:
        # User messages and unfinished answers have NULL citations in the DB.
        return [] if v is None else v

    @field_validator("is_failed", mode="before")
    @classmethod
    def _unset_is_failed_to_false(cls, v: object) -> object:
        # The column default only applies once the row is inserted.
        return False if v is None else v


# ──────────────────────────── Documents & ingestion ──────────────────────────


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    author: Optional[str] = None
    language: str
    category: str
    file_path: str
    page_count: int
    is_processed: bool
    ingested_at: datetime


class IngestionRequest(BaseModel):
    file_path: str
    title: Optional[str] = None
    author: Optional[str] = None
    force_reingest: bool = False


class IngestionStatus(BaseModel):
    status: str  # queued | parsing | embedding | storing | graphing | done
    progress: float = Field(default=0.0, ge=0.0, le=1.0)
    message: str = ""


# ──────────────────────────── Knowledge graph ────────────────────────────────


class EntityType(BaseModel):
    """An LLM-proposed entity type; only the name is relied on downstream."""

    name: str
    description: str = ""
    examples: list[str] = Field(default_factory=list)


class RelationType(BaseModel):
    """An LLM-proposed relation type; only the name is relied on downstream."""

    name: str
    description: str = ""
    source_types: list[str] = Field(default_factory=list)
    target_types: list[str] = Field(default_factory=list)


class DocumentGraphSchema(BaseModel):
    """The ontology generated for one document, used to constrain extraction."""

    document_id: uuid.UUID
    entity_types: list[EntityType] = Field(default_factory=list)
    relation_types: list[RelationType] = Field(default_factory=list)
    generation_prompt: str = ""
