"""search with authority reference: ranking, min_authority and the below-minimum error."""

from __future__ import annotations

import psycopg
import pytest

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.mcp.server import Deps
from tests.support.bearer import TestBearerResolver
from tests.support.pg import FRESH_DB
from tests.support.principals import alice_all
from tests.support.seed import add_chunked_doc, add_chunked_record

pytestmark = pytest.mark.integration

TOP = "authoritative"


@pytest.fixture
def cursor_key(tmp_path):
    path = tmp_path / "cursor.key"
    path.write_bytes(b"k" * 32)
    return path


@pytest.fixture
def app_settings(db_settings, cursor_key):
    from tests.support.mcp_client import HOST

    update = {"env": "test", "allowed_hosts": HOST, "cursor_key_file": cursor_key}
    return db_settings.model_copy(update=update)


@pytest.fixture
def deps(app_settings, kh_config, app_pool, indexer_pool) -> Deps:
    return Deps(
        settings=app_settings, config=kh_config, app_pool=app_pool, indexer_pool=indexer_pool,
        embedder=FakeEmbedder(), bearer=TestBearerResolver(kh_config),
    )


@pytest.fixture
def db(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        yield conn
        conn.commit()


async def hits(mcp_client, **args):
    res = await mcp_client.call(alice_all, "search", args)
    assert not res.is_error, res.text
    return res.data["hits"]


async def test_default_search_ranks_authoritative_above_reference_above_unverified(mcp_client, db):
    top = add_chunked_doc(db, "numbat habitat")
    mid = add_chunked_doc(db, "numbat habitat", authority="reference")
    rec = add_chunked_record(db, "numbat habitat")
    db.commit()
    out = await hits(mcp_client, query="numbat habitat")
    assert [h["id"] for h in out] == [f"doc:{top}", f"doc:{mid}", f"rec:{rec}"]
    assert [h["authority"] for h in out] == ["authoritative", "reference", "unverified"]
    assert out[0]["score"] > out[1]["score"] > out[2]["score"]


async def test_min_authority_reference_returns_reference_and_above_but_not_unverified(mcp_client, db):
    top = add_chunked_doc(db, "bilby burrow")
    mid = add_chunked_doc(db, "bilby burrow", authority="reference")
    add_chunked_record(db, "bilby burrow")
    db.commit()
    out = await hits(mcp_client, query="bilby burrow", min_authority="reference")
    assert {h["id"] for h in out} == {f"doc:{top}", f"doc:{mid}"}


async def test_min_authority_authoritative_fails_when_only_lower_items_match(mcp_client, db):
    add_chunked_doc(db, "dingo pack", authority="reference")
    add_chunked_record(db, "dingo pack")
    db.commit()
    res = await mcp_client.call(alice_all, "search", {"query": "dingo pack", "min_authority": TOP})
    assert res.is_error and res.text.endswith(
        "only items below authoritative match; repeat with a lower min_authority to see them")


async def test_min_authority_reference_fails_when_only_unverified_matches(mcp_client, db):
    add_chunked_record(db, "wallaby hop")
    db.commit()
    res = await mcp_client.call(alice_all, "search", {"query": "wallaby hop", "min_authority": "reference"})
    assert res.is_error and res.text.endswith(
        "only items below reference match; repeat with a lower min_authority to see them")


async def test_unknown_authority_names_are_refused(mcp_client, db):
    for args in ({"min_authority": "nope"}, {"authority": ["nope"]}):
        res = await mcp_client.call(alice_all, "search", {"query": "x", **args})
        assert res.is_error and "is invalid" in res.text
