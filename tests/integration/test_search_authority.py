"""search: ranking and filtering by authority category, and the overdue demotion (plan 3.8)."""

from __future__ import annotations

from datetime import date, timedelta

import psycopg
import pytest

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.mcp.server import Deps
from tests.support.bearer import TestBearerResolver
from tests.support.pg import FRESH_DB
from tests.support.principals import alice_all
from tests.support.seed import add_chunked_doc, add_chunked_record

pytestmark = pytest.mark.integration

AS_OF = date(2026, 6, 1)
BELOW = "only items below {minimum} match; repeat with a lower min_authority to see them"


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


@pytest.fixture
def as_of(monkeypatch):
    monkeypatch.setattr("knowledge_hub.tools.search._today", lambda: AS_OF)


async def search(mcp_client, **args):
    return await mcp_client.call(alice_all, "search", args)


async def hits(mcp_client, **args):
    res = await search(mcp_client, **args)
    assert not res.is_error, res.text
    return res.data["hits"]


async def test_default_search_ranks_by_authority_weight(mcp_client, db):
    top = add_chunked_doc(db, "marsupial mole")
    mid = add_chunked_doc(db, "marsupial mole", authority="reference")
    low = add_chunked_record(db, "marsupial mole")
    db.commit()
    out = await hits(mcp_client, query="marsupial mole")
    assert [h["id"] for h in out] == [f"doc:{top}", f"doc:{mid}", f"rec:{low}"]
    assert out[0]["score"] > out[1]["score"] > out[2]["score"]
    weights = dict(
        db.execute("SELECT name, weight FROM kh.authority").fetchall()
    )
    # equal text and vector give equal fusion, so the score ratio is the weight ratio
    top_weight = weights["authoritative"]
    assert out[1]["score"] / out[0]["score"] == pytest.approx(weights["reference"] / top_weight)
    assert out[2]["score"] / out[0]["score"] == pytest.approx(weights["unverified"] / top_weight)


async def test_only_lower_authority_items_match(mcp_client, db):
    add_chunked_doc(db, "thylacine stripes", authority="reference")
    add_chunked_record(db, "thylacine stripes")
    db.commit()
    res = await search(mcp_client, query="thylacine stripes", min_authority="authoritative")
    assert res.is_error
    assert res.text.endswith(BELOW.format(minimum="authoritative"))
    out = await hits(mcp_client, query="thylacine stripes", min_authority="reference")
    assert len(out) == 1 and out[0]["authority"] == "reference"
    assert len(await hits(mcp_client, query="thylacine stripes")) == 2


async def test_authority_argument_narrows_the_searched_categories(mcp_client, db):
    add_chunked_doc(db, "pademelon hop")
    mid = add_chunked_doc(db, "pademelon hop", authority="reference")
    add_chunked_record(db, "pademelon hop")
    db.commit()
    out = await hits(mcp_client, query="pademelon hop", authority=["reference"])
    assert [h["id"] for h in out] == [f"doc:{mid}"]


async def test_hit_carries_authority(mcp_client, db):
    doc = add_chunked_doc(db, "bettong burrow", authority="reference", source="git", source_url="https://s/d")
    rec = add_chunked_record(db, "bettong burrow", authority="unverified", source="meet")
    db.commit()
    got = {h["id"]: h for h in await hits(mcp_client, query="bettong burrow")}
    assert got[f"doc:{doc}"]["authority"] == "reference"
    assert got[f"doc:{doc}"]["source"] == "git" and got[f"doc:{doc}"]["source_url"] == "https://s/d"
    assert got[f"rec:{rec}"]["authority"] == "unverified" and got[f"rec:{rec}"]["source"] == "meet"
    for hit in got.values():
        assert not {"tier", "repo", "path", "blob_sha"} & hit.keys()


async def test_overdue_document_demoted(mcp_client, db, app_settings, as_of):
    app_settings.review_overdue_half_life_days = 180
    app_settings.review_overdue_floor = 0.2
    fresh = add_chunked_doc(db, "quoll spots", review_by=AS_OF + timedelta(days=30))
    late = add_chunked_doc(db, "quoll spots", review_by=AS_OF - timedelta(days=360))
    db.commit()
    out = {h["id"]: h for h in await hits(mcp_client, query="quoll spots")}
    assert out[f"doc:{late}"]["score"] < out[f"doc:{fresh}"]["score"]
    expected = 0.2 + 0.8 * 0.5**2
    assert out[f"doc:{late}"]["score"] / out[f"doc:{fresh}"]["score"] == pytest.approx(expected)
