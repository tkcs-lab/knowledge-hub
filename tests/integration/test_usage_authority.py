"""Usage by authority (plan 109, 3.8): the stored minimum and the outranked count."""

from __future__ import annotations

import psycopg
import pytest
from psycopg.rows import dict_row

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.mcp.server import Deps
from tests.support.bearer import TestBearerResolver
from tests.support.pg import FRESH_DB
from tests.support.principals import alice_all
from tests.support.seed import add_doc, add_record, add_usage

pytestmark = pytest.mark.integration


@pytest.fixture
def db(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        yield conn
        conn.commit()


@pytest.fixture
def app_settings(db_settings, tmp_path):
    from tests.support.mcp_client import HOST

    key = tmp_path / "cursor.key"
    key.write_bytes(b"k" * 32)
    return db_settings.model_copy(update={"env": "test", "allowed_hosts": HOST, "cursor_key_file": key})


@pytest.fixture
def deps(app_settings, kh_config, app_pool, indexer_pool) -> Deps:
    return Deps(
        settings=app_settings, config=kh_config, app_pool=app_pool, indexer_pool=indexer_pool,
        embedder=FakeEmbedder(), bearer=TestBearerResolver(kh_config),
    )


def _who(n: int) -> str:
    return f"{n:032x}"


def _events(fresh_db) -> list[dict]:
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), row_factory=dict_row) as conn:
        return conn.execute("SELECT * FROM kh.usage_events ORDER BY at, id").fetchall()


async def test_search_event_stores_minimum_authority(mcp_client, db, fresh_db):
    for args in (
        {"query": "wombat"},  # empty: the lowest rank
        {"query": "wombat", "min_authority": "reference"},
        {"query": "wombat", "min_authority": "authoritative"},
    ):
        await mcp_client.call(alice_all, "search", args)
    assert [r["min_authority"] for r in _events(fresh_db)] == ["unverified", "reference", "authoritative"]


async def test_record_outranking_authoritative_documents(mcp_client, db):
    rec = add_record(db, title="ledger")
    auth = f"doc:{add_doc(db, authority='authoritative')}"
    ref = f"doc:{add_doc(db, authority='reference')}"
    add_usage(db, who=_who(1), owner_keys=[ref, f"rec:{rec}", auth])  # only a reference doc above it
    add_usage(db, who=_who(2), owner_keys=[auth, f"rec:{rec}"])  # an authoritative doc above it
    add_usage(db, who=_who(3), owner_keys=[f"rec:{rec}"])
    db.commit()
    res = await mcp_client.call(alice_all, "usage", {"view": "records"})
    assert not res.is_error, res.text
    [item] = res.data["items"]
    assert item["outranked_authoritative"] == 2
    assert item["searches"] == 3
    assert item["related_docs"] == [auth]
