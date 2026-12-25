"""The same concept mentioned in several chunks must be one graph node."""

import json
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.graph.extractor import extract_graph_elements, merge_graph_elements
from app.core.retrieval.graph_store import get_chunks_for_nodes
from app.models.database import Chunk, Document
from app.models.schemas import DocumentGraphSchema, EntityType, RelationType


def _schema(document_id: uuid.UUID) -> DocumentGraphSchema:
    return DocumentGraphSchema(
        document_id=document_id,
        entity_types=[EntityType(name="State", description="", examples=[])],
        relation_types=[
            RelationType(
                name="LEADS_TO", description="", source_types=[], target_types=[]
            )
        ],
        generation_prompt="",
    )


async def _extract(document_id, chunk_id, entities, relations=()):
    llm = AsyncMock()
    llm.generate.return_value = json.dumps(
        {
            "entities": [
                {"label": label, "type": "State", "description": desc}
                for label, desc in entities
            ],
            "relations": [
                {"source": s, "relation": "LEADS_TO", "target": t} for s, t in relations
            ],
        }
    )
    return await extract_graph_elements(
        "text", chunk_id, document_id, _schema(document_id), llm_client=llm
    )


@pytest.mark.asyncio
async def test_same_name_in_two_chunks_becomes_one_node():
    doc, first, second = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    e1, r1 = await _extract(
        doc, first, [("Overmind", ""), ("Supermind", "Truth")], [("Overmind", "Supermind")]
    )
    e2, r2 = await _extract(
        doc,
        second,
        [("  overmind ", "A plane"), ("Ananda", "")],
        [("Overmind", "Ananda")],  # casing differs from the entity list
    )

    entities, relations = merge_graph_elements(e1 + e2, r1 + r2)

    by_label = {e["label"]: e for e in entities}
    assert sorted(by_label) == ["Ananda", "Overmind", "Supermind"]
    assert by_label["Overmind"]["chunk_ids"] == [str(first), str(second)]
    assert by_label["Overmind"]["description"] == "A plane"
    overmind = by_label["Overmind"]["id"]
    assert [r["source_id"] for r in relations] == [overmind, overmind]


@pytest.mark.asyncio
async def test_documents_and_diacritics_stay_separate():
    doc_a, doc_b = uuid.uuid4(), uuid.uuid4()
    e1, _ = await _extract(doc_a, uuid.uuid4(), [("Brahman", ""), ("Brahmān", "")])
    e2, _ = await _extract(doc_b, uuid.uuid4(), [("Brahman", "")])

    entities, _ = merge_graph_elements(e1 + e2, [])

    assert len(entities) == 3


@pytest.mark.asyncio
async def test_merged_node_resolves_to_its_passages_within_the_limit():
    document = Document(id=uuid.uuid4(), title="Book", file_path="book.pdf")
    chunks = {
        name: Chunk(
            id=uuid.uuid4(),
            document_id=document.id,
            text=name,
            page_number=1,
            language_tag="en",
            chunk_type="prose",
        )
        for name in ("hub-1", "hub-2", "hub-3", "other")
    }
    session = AsyncMock()
    # The database returns rows in no particular order.
    session.execute.return_value = MagicMock(
        all=MagicMock(return_value=[(c, document) for c in reversed(chunks.values())])
    )
    nodes = [
        {"chunk_ids": [str(chunks[n].id) for n in ("hub-1", "hub-2", "hub-3")]},
        {"chunk_ids": [str(chunks["other"].id)]},
    ]

    contexts = await get_chunks_for_nodes(session, nodes, limit=3)

    # Every node gets a passage before a frequent one gets a second.
    assert [c.text for c in contexts] == ["hub-1", "other", "hub-2"]
