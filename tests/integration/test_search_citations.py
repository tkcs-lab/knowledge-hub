"""search hits carry the citation fields of plan 111 (3.10)."""

from __future__ import annotations

import psycopg
import pytest

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.mcp.server import Deps
from tests.support.bearer import TestBearerResolver
from tests.support.blobs import MemoryBlobStore
from tests.support.mcp_client import HOST
from tests.support.pg import FRESH_DB
from tests.support.principals import alice_all
from tests.support.processed import add_processed_doc
from tests.support.seed import add_chunked_doc

pytestmark = pytest.mark.integration


@pytest.fixture
def app_settings(db_settings, tmp_path):
    key = tmp_path / "cursor.key"
    key.write_bytes(b"k" * 32)
    return db_settings.model_copy(update={"env": "test", "allowed_hosts": HOST, "cursor_key_file": key})


@pytest.fixture
def deps(app_settings, kh_config, app_pool, indexer_pool) -> Deps:
    return Deps(
        settings=app_settings, config=kh_config, app_pool=app_pool, indexer_pool=indexer_pool,
        embedder=FakeEmbedder(), bearer=TestBearerResolver(kh_config), blobs=MemoryBlobStore(),
    )


async def test_hit_of_a_processed_document_carries_its_page(mcp_client, seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        doc, rendition = add_processed_doc(
            conn, chunk_text="quokka manual", heading_path="Safety > Valves", page_from=3, page_to=4
        )
    res = await mcp_client.call(alice_all, "search", {"query": "quokka manual"})
    assert not res.is_error, res.text
    hit = next(h for h in res.data["hits"] if h["id"] == f"doc:{doc}")
    assert hit["content_type"] == "application/pdf"
    assert hit["rendition"] == rendition and hit["extraction"] == "passed"
    assert (hit["page_from"], hit["page_to"]) == (3, 4)
    assert hit["heading_path"] == "Safety > Valves"


async def test_degraded_accepted_hit_says_so(mcp_client, seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        doc, _ = add_processed_doc(conn, chunk_text="wombat scan", state="degraded", accepted_by="ann@x")
    res = await mcp_client.call(alice_all, "search", {"query": "wombat scan"})
    hit = next(h for h in res.data["hits"] if h["id"] == f"doc:{doc}")
    assert hit["extraction"] == "degraded"


async def test_native_hit_has_null_page(mcp_client, seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        doc = add_chunked_doc(conn, "platypus note", audience="all")
    res = await mcp_client.call(alice_all, "search", {"query": "platypus note"})
    assert not res.is_error, res.text
    hit = next(h for h in res.data["hits"] if h["id"] == f"doc:{doc}")
    assert hit["content_type"] == "text/markdown"
    assert hit["rendition"] is None and hit["extraction"] is None
    assert hit["page_from"] is None and hit["page_to"] is None
    assert hit["heading_path"] == ""
