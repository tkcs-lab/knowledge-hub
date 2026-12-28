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
from tests.support.seed import add_chunked_doc, add_chunked_record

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


@pytest.fixture
def db(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        yield conn


async def _read_on(deps, tmp_path):
    session, secret = tmp_path / "session.key", tmp_path / "oidc.secret"
    session.write_bytes(b"s" * 48)
    secret.write_text("s")
    deps.settings = deps.settings.model_copy(update={
        "public_url": "https://hub.example.test/", "oidc_issuer": "https://idp.example.test",
        "oidc_client_id": "cid", "oidc_client_secret_file": secret, "session_key_file": session,
        "web_app": True, "read_page": True})
    assert deps.settings.read_enabled


async def test_hit_of_a_published_document_carries_citation_fields(mcp_client, db, fresh_db, deps, tmp_path):
    doc = add_chunked_doc(db, "numbat guide", title="Numbat guide")
    db.commit()
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as admin:
        rank = admin.execute("SELECT rank FROM kh.authority WHERE name = 'authoritative'").fetchone()[0]
    res = await mcp_client.call(alice_all, "search", {"query": "numbat guide"})
    assert not res.is_error, res.text
    hit = next(h for h in res.data["hits"] if h["id"] == f"doc:{doc}")
    assert isinstance(hit["revision"], int) and hit["updated_at"]
    assert isinstance(hit["published_at"], str)  # seeded revisions carry no decision time
    assert hit["authority_rank"] == rank and hit["lifecycle"] == "current"
    assert hit["citation"].startswith("Numbat guide") and hit["hub_url"] == ""
    await _read_on(deps, tmp_path)
    res = await mcp_client.call(alice_all, "search", {"query": "numbat guide"})
    hit = next(h for h in res.data["hits"] if h["id"] == f"doc:{doc}")
    assert hit["hub_url"] == f"https://hub.example.test/read/doc:{doc}"
    assert hit["citation"].endswith(hit["hub_url"])


async def test_hit_of_a_record_has_no_revision(mcp_client, db):
    rec = add_chunked_record(db, "bilby standup", title="Standup")
    db.commit()
    res = await mcp_client.call(alice_all, "search", {"query": "bilby standup"})
    hit = next(h for h in res.data["hits"] if h["id"] == f"rec:{rec}")
    assert hit["revision"] is None and hit["published_at"] == "" and hit["updated_at"] == ""
    assert hit["lifecycle"] == "current" and "record 2026-01-02" in hit["citation"]


async def test_superseded_document_has_that_lifecycle(mcp_client, db):
    new = add_chunked_doc(db, "unrelated successor words", embed=False)
    old = add_chunked_doc(db, "dingo handbook", superseded_by=new)
    db.commit()
    res = await mcp_client.call(alice_all, "search", {"query": "dingo handbook", "include_outdated": True})
    hit = next(h for h in res.data["hits"] if h["id"] == f"doc:{old}")
    assert hit["lifecycle"] == "superseded"


async def test_limit_is_capped_by_the_setting(mcp_client, db, deps):
    deps.settings = deps.settings.model_copy(update={"mcp_max_hits": 3})
    for n in range(6):
        add_chunked_doc(db, f"echidna fact {n}")
    db.commit()
    res = await mcp_client.call(alice_all, "search", {"query": "echidna fact", "limit": 500})
    assert not res.is_error, res.text
    assert len(res.data["hits"]) == 3


def _mark_ai(conn, doc: str) -> None:
    conn.execute("UPDATE kh.chunks SET locator = '{\"ai\": true}'::jsonb WHERE document_id = %s", (doc,))


async def test_hit_of_a_description_is_marked_ai_generated(mcp_client, seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        doc, _ = add_processed_doc(conn, chunk_text="axolotl valve diagram", page_from=5, page_to=5)
        _mark_ai(conn, doc)
    res = await mcp_client.call(alice_all, "search", {"query": "axolotl valve diagram"})
    assert not res.is_error, res.text
    hit = next(h for h in res.data["hits"] if h["id"] == f"doc:{doc}")
    assert hit["ai_generated"] is True and hit["page_from"] == 5


async def test_native_hit_is_not_marked_ai_generated(mcp_client, seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        native, _ = add_processed_doc(conn, chunk_text="capybara native text")
        text_doc = add_chunked_doc(conn, "capybara plain note", audience="all")
    res = await mcp_client.call(alice_all, "search", {"query": "capybara"})
    assert not res.is_error, res.text
    hits = {h["id"]: h for h in res.data["hits"]}
    assert hits[f"doc:{native}"]["ai_generated"] is False
    assert hits[f"doc:{text_doc}"]["ai_generated"] is False
