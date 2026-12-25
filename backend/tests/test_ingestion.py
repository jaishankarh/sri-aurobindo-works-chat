"""force_reingest must replace a document's chunks and graph, not add to them."""

import uuid
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from app.core.parsing.models import ParsedChunk
from app.models.database import Chunk, Document
from app.services import ingestion


class FakeSession:
    """Holds one already-ingested document and its chunk rows."""

    def __init__(self, document: Document, chunks: list[Chunk]):
        self.document = document
        self.chunks = chunks

    async def execute(self, statement):
        if statement.is_delete:
            assert statement.table.name == "chunks"
            (document_id,) = statement.compile().params.values()
            self.chunks = [c for c in self.chunks if c.document_id != document_id]
            return MagicMock()
        return MagicMock(scalar_one_or_none=MagicMock(return_value=self.document))

    def add(self, obj):
        self.chunks.append(obj)

    async def flush(self):
        pass


@pytest.mark.asyncio
async def test_force_reingest_replaces_chunks_and_graph(tmp_path, monkeypatch):
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    document = Document(id=uuid.uuid4(), title="Book", file_path=str(pdf), file_hash="h")
    other_chunk = Chunk(document_id=uuid.uuid4(), text="another book")
    session = FakeSession(
        document, [Chunk(document_id=document.id, text="old"), other_chunk]
    )
    graph = {document.id.hex: ["old entity"]}

    async def fake_delete_graph(document_id):
        graph.pop(uuid.UUID(document_id).hex, None)

    async def fake_write_graph(entities, relations):
        graph.setdefault(document.id.hex, []).extend(e["label"] for e in entities)

    monkeypatch.setattr(
        ingestion,
        "classify_and_parse",
        lambda path: [ParsedChunk(text="new", page_number=1, chunk_index=0)],
    )
    monkeypatch.setattr(
        ingestion, "embed_texts", AsyncMock(return_value=[{"dense": np.zeros(2)}])
    )
    monkeypatch.setattr(ingestion, "generate_document_schema", AsyncMock())
    monkeypatch.setattr(
        ingestion,
        "extract_graph_elements",
        AsyncMock(
            return_value=([{"id": "e1", "chunk_id": "c1", "label": "new entity"}], [])
        ),
    )
    monkeypatch.setattr(ingestion, "delete_document_graph", fake_delete_graph, raising=False)
    monkeypatch.setattr(ingestion, "write_graph_elements", fake_write_graph)

    await ingestion.ingest_document(session, pdf, force_reingest=True)

    assert sorted(c.text for c in session.chunks) == ["another book", "new"]
    assert graph[document.id.hex] == ["new entity"]
