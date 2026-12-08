"""``build_deps`` over the test cluster, the app, the worker task and ``kh serve`` refusing bad settings."""

from __future__ import annotations

import asyncio
import logging

import httpx
import psycopg
import pytest
from psycopg.types.json import Jsonb

from knowledge_hub.app import build_app
from knowledge_hub.auth.bearer import BearerResolver
from knowledge_hub.cli import main
from knowledge_hub.config import KhConfig
from knowledge_hub.deps import build_deps, close_deps
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.mcp.server import Deps
from tests.support.principals import KH_CONFIG


@pytest.fixture
def wiring_settings(db_settings):
    return db_settings.model_copy(
        update={
            "env": "test",
            "embed_provider": "fake",
        }
    )


async def test_build_deps_returns_working_dependencies(wiring_settings, caplog):
    with caplog.at_level(logging.INFO, logger="knowledge_hub.deps"):
        deps = await build_deps(wiring_settings, KhConfig())
    try:
        for pool in (deps.app_pool, deps.indexer_pool):
            async with pool.connection() as conn:
                cur = await conn.execute("SELECT 1")
                assert (await cur.fetchone())[0] == 1
        assert isinstance(deps.embedder, FakeEmbedder)
        assert deps.blobs is None
        assert deps.worker is not None
        assert deps.processing_worker is None  # no converter settings
        assert isinstance(deps.bearer, BearerResolver)
        assert deps.oauth is None
        assert deps.membership is not None
        assert any(
            r.getMessage().startswith("auth paths: oauth=") and "keys=on" in r.getMessage()
            for r in caplog.records
        )
    finally:
        await close_deps(deps)


async def test_app_from_build_deps_answers_healthz(wiring_settings):
    deps = await build_deps(wiring_settings, KhConfig())
    app = build_app(wiring_settings, deps)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
                resp = await http.get("/healthz")
        assert resp.status_code == 200
        assert resp.text == "ok"
    finally:
        await close_deps(deps)


async def test_webhook_route_is_gone(wiring_settings):
    deps = await build_deps(wiring_settings, KhConfig())
    app = build_app(wiring_settings, deps)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            assert (await http.post("/webhooks/forgejo", content=b"{}")).status_code == 404
    finally:
        await close_deps(deps)


async def test_lifespan_runs_the_worker_and_stops_it(wiring_settings, fresh_db, app_pool, indexer_pool):
    with psycopg.connect(fresh_db.admin_dsn("kh_fresh"), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload) VALUES ('embed_record', %s)",
            (Jsonb({"id": "00000000-0000-0000-0000-000000000000"}),),  # no such record: the job is done
        )
    worker = Worker(
        indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, None, chunker_version=1, poll_seconds=0.05
    )
    deps = Deps(
        settings=wiring_settings, config=KH_CONFIG, app_pool=app_pool, indexer_pool=indexer_pool,
        worker=worker,
    )
    app = build_app(wiring_settings, deps)
    async with app.router.lifespan_context(app):
        for _ in range(100):
            with psycopg.connect(fresh_db.admin_dsn("kh_fresh"), autocommit=True) as conn:
                state = conn.execute("SELECT state FROM kh.index_jobs").fetchone()[0]
            if state == "done":
                break
            await asyncio.sleep(0.05)
        assert state == "done"
    assert worker._stop.is_set()  # the lifespan asked the worker to stop


def test_serve_with_invalid_setting_exits_2(monkeypatch, capsys):
    monkeypatch.setenv("KH_ENV", "prod")
    monkeypatch.setenv("KH_EMBED_PROVIDER", "fake")
    assert main(["serve"]) == 2
    assert "KH_EMBED_PROVIDER" in capsys.readouterr().err
