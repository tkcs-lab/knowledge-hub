"""search never returns a hit of an audience the caller lacks: documents, records and chunks."""

from __future__ import annotations

import pytest

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.mcp.server import Deps
from tests.support.bearer import TestBearerResolver
from tests.support.mcp_client import HOST
from tests.support.principals import (
    KH_CONFIG,
    alice_all,
    bob_mgmt,
    carol_hr,
    dave_none,
    multi,
    wf_token,
)

pytestmark = pytest.mark.integration

TOP = "authoritative"

CALLERS = [alice_all, bob_mgmt, carol_hr, dave_none, multi, wf_token]


@pytest.fixture
def app_settings(db_settings, tmp_path):
    key = tmp_path / "cursor.key"
    key.write_bytes(b"k" * 32)
    return db_settings.model_copy(update={"env": "test", "allowed_hosts": HOST, "cursor_key_file": key})


@pytest.fixture
def deps(app_settings, kh_config, app_pool, indexer_pool) -> Deps:
    return Deps(
        settings=app_settings, config=kh_config, app_pool=app_pool, indexer_pool=indexer_pool,
        embedder=FakeEmbedder(), bearer=TestBearerResolver(kh_config),
    )


def expected(ids, caller):
    """Owner ids of the seed rows (one document and one record per group) the caller may read."""
    return {
        f"{prefix}:{ids[table][group]}"
        for table, prefix in (("documents", "doc"), ("records", "rec"))
        for group in KH_CONFIG.groups
        if group in caller.audiences
    }


@pytest.mark.parametrize("caller", CALLERS, ids=lambda c: c.sub)
@pytest.mark.parametrize("query", ["chunk", "Doc Rec"])
async def test_a_caller_sees_only_held_audiences(mcp_client, seeded_db, caller, query):
    res = await mcp_client.call(caller, "search", {"query": query, "limit": 50})
    assert not res.is_error, res.text
    got = res.data["hits"]
    assert {h["audience"] for h in got} <= set(caller.audiences)
    if query == "chunk":  # every seeded chunk text holds this word
        assert {h["id"] for h in got} == expected(seeded_db, caller)


@pytest.mark.parametrize("caller", CALLERS, ids=lambda c: c.sub)
async def test_documents_only_search_sees_only_held_documents(mcp_client, seeded_db, caller):
    res = await mcp_client.call(caller, "search", {"query": "chunk", "limit": 50, "min_authority": TOP})
    if not caller.audiences:
        assert not res.is_error and res.data["hits"] == []
        return
    assert not res.is_error, res.text
    assert {h["id"] for h in res.data["hits"]} == {
        f"doc:{seeded_db['documents'][g]}" for g in KH_CONFIG.groups if g in caller.audiences
    }


async def test_dave_none_sees_nothing_anywhere(mcp_client, seeded_db):
    assert dave_none.audiences == frozenset()
    for minimum in ("authoritative", ""):
        for query in ("chunk", "doc", "rec", "Doc all", "hr"):
            res = await mcp_client.call(dave_none, "search", {"query": query, "min_authority": minimum})
            assert not res.is_error, res.text  # not even the below-minimum error: records are invisible too
            assert res.data["hits"] == []


async def test_naming_a_foreign_audience_reveals_nothing(mcp_client, seeded_db):
    for foreign in ("hr", "mgmt", "nonexistent"):
        args = {"query": "chunk", "audience": foreign}
        res = await mcp_client.call(alice_all, "search", args)
        assert not res.is_error and res.data["hits"] == []


async def test_a_foreign_record_does_not_trigger_the_below_minimum_error(mcp_client, seeded_db):
    # bob's mgmt record matches, but alice cannot see it: she gets an empty result, no error
    res = await mcp_client.call(alice_all, "search", {"query": "chunk of record mgmt", "min_authority": TOP})
    assert not res.is_error, res.text
    assert "only items below" not in res.text
    assert all(h["audience"] == "all" for h in res.data["hits"])


async def test_citation_fields_of_unreadable_document_never_returned(mcp_client, seeded_db, fresh_db):
    import psycopg

    from tests.support.pg import FRESH_DB
    from tests.support.processed import add_processed_doc

    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        doc, rendition = add_processed_doc(conn, audience="hr", chunk_text="secretive hr scan", page_from=7)
    for caller in (alice_all, dave_none):
        res = await mcp_client.call(caller, "search", {"query": "secretive hr scan", "limit": 50})
        assert not res.is_error, res.text
        assert res.data["hits"] == [] or all(h["id"] != f"doc:{doc}" for h in res.data["hits"])
        for needle in (rendition, "application/pdf", "Heading", doc):
            assert needle not in res.text
        got = await mcp_client.call(caller, "get_doc", {"id": f"doc:{doc}"})
        assert got.is_error and rendition not in got.text and "application/pdf" not in got.text
    res = await mcp_client.call(carol_hr, "search", {"query": "secretive hr scan"})
    assert res.data["hits"][0]["rendition"] == rendition  # the reader does get them
