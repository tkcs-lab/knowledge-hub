"""search: the keyword fallback when the embedder fails (scenario "Embedder down")."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import httpx
import pytest

from knowledge_hub.config import KhConfig
from knowledge_hub.embed.ollama import EmbeddingError, OllamaEmbedder
from knowledge_hub.mcp.errors import ToolCall
from knowledge_hub.metrics import METRICS
from knowledge_hub.tools import search as search_tool

pytestmark = pytest.mark.unit

SECRET_QUERY = "zebra-secret-query"


class _Cursor:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, sql, params=None):
        self.conn.statements.append((sql, params))

    async def fetchall(self):
        return [
            {
                "id": None, "document_id": None, "total": 0, "low_hits": 0,
                "top_fts_hits": 0, "record_fts_hits": 0,
            }
        ]


class _Conn:
    def __init__(self):
        self.statements = []

    def cursor(self, **_kw):
        return _Cursor(self)


class _Embedder:
    model = "fake"
    dim = 4

    def __init__(self, behaviour):
        self.behaviour = behaviour

    def may_embed(self, audience):
        return True

    async def embed(self, texts):
        if self.behaviour == "down":
            raise EmbeddingError("connection refused")
        if self.behaviour == "slow":
            await asyncio.sleep(60)
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]


@pytest.fixture
def run(monkeypatch):
    seen = {}

    def fake_build(filters):
        seen["vector"] = filters.query_vector
        return "SELECT 1", ()

    async def fake_authority(call, min_authority, authority):
        return ["a"], [], "a", {"a": 1}

    async def fake_published(call, rows):
        return {}

    monkeypatch.setattr(search_tool, "build_search_query", fake_build)
    monkeypatch.setattr(search_tool, "_authority_sets", fake_authority)
    monkeypatch.setattr(search_tool, "_published", fake_published)
    monkeypatch.setattr(search_tool, "EMBED_TIMEOUT_SECONDS", 0.05)
    METRICS.reset()

    async def go(behaviour):
        if behaviour == "unreachable":
            def refuse(req):
                raise httpx.ConnectError("refused", request=req)

            embedder = OllamaEmbedder("http://o", "m", 4, transport=httpx.MockTransport(refuse))
        else:
            embedder = _Embedder(behaviour)
        settings = SimpleNamespace(search_max_offset=100, search_pool=10, search_min_similarity=0.0,
                                   rrf_k=60, stale_weight=1.0, review_overdue_half_life_days=30,
                                   review_overdue_floor=0.1, mcp_max_hits=50)
        deps = SimpleNamespace(settings=settings, config=KhConfig.model_construct(),
                               embedder=embedder)
        caller = SimpleNamespace(sub="s", audiences=frozenset({"all"}))
        call = ToolCall(conn=_Conn(), caller=caller, deps=deps)
        out = await search_tool.search(call, SECRET_QUERY)
        return out, seen

    return go


async def test_embedder_down_returns_keyword_hits(run):
    out, seen = await run("down")
    assert out["mode"] == "keyword"
    assert seen["vector"] is None
    assert out["hits"] == []


async def test_embedder_up_is_hybrid(run):
    out, seen = await run("ok")
    assert out["mode"] == "hybrid"
    assert seen["vector"] is not None


async def test_embed_timeout_falls_back(run):
    out, seen = await run("slow")
    assert out["mode"] == "keyword"
    assert seen["vector"] is None


async def test_fallback_logs_no_query_text(run, caplog):
    with caplog.at_level(logging.WARNING):
        await run("down")
    records = [r for r in caplog.records if "embedder unavailable" in r.getMessage()]
    assert len(records) == 1 and records[0].levelno == logging.WARNING
    assert SECRET_QUERY not in caplog.text


async def test_counter_increments(run):
    await run("down")
    await run("slow")
    await run("ok")
    text = METRICS.render()
    assert "kh_search_keyword_fallback_total 2" in text


async def test_unreachable_ollama_falls_back_and_counts(run):
    out, seen = await run("unreachable")
    assert out["mode"] == "keyword"
    assert seen["vector"] is None
    assert "kh_search_keyword_fallback_total 1" in METRICS.render()
