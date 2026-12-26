"""The /metrics endpoint: token check, job states, no leaks."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import replace

import httpx
import psycopg
import pytest

from knowledge_hub.app import build_app
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.mcp.server import Deps
from knowledge_hub.metrics import METRICS
from tests.integration.test_process_revision import (
    admin,  # noqa: F401  (fixture)
    blobs,  # noqa: F401  (fixture)
    drain,
    fake,  # noqa: F401  (fixture)
    lane,
    main_lane,
    policies,  # noqa: F401  (fixture)
    submit_pdf,
)
from tests.support.bearer import TestBearerResolver
from tests.support.principals import alice_all

TOKEN = "metrics-secret-token"
SECRET = "hook-secret"


@pytest.fixture(autouse=True)
def fresh_metrics():
    METRICS.reset()
    yield
    METRICS.reset()


@pytest.fixture
def app_settings(app_settings, tmp_path):
    key = tmp_path / "cursor.key"
    key.write_bytes(b"k" * 32)
    tok = tmp_path / "metrics.token"
    tok.write_text(TOKEN + "\n")
    return app_settings.model_copy(
        update={"cursor_key_file": key, "metrics_token_file": tok}
    )


@pytest.fixture
def deps(app_settings, kh_config, app_pool, indexer_pool):
    return Deps(
        settings=app_settings, config=kh_config, app_pool=app_pool, indexer_pool=indexer_pool,
        embedder=FakeEmbedder(), bearer=TestBearerResolver(kh_config),
    )


async def scrape(http, token=TOKEN):
    headers = {"authorization": f"Bearer {token}"} if token is not None else {}
    return await http.get("/metrics", headers=headers)


async def test_scrape_lists_every_job_state(mcp_client):
    r = await scrape(mcp_client.http)
    assert r.status_code == 200
    for state in ("queued", "running", "done", "failed"):
        assert f'kh_index_jobs{{state="{state}"}} 0' in r.text


async def test_queued_jobs_are_counted(mcp_client, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn("kh_fresh"), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.index_jobs (kind, payload) VALUES ('embed_record', '{}')")
    text = (await scrape(mcp_client.http)).text
    assert 'kh_index_jobs{state="queued"} 1' in text
    assert "kh_webhook_events_total" not in text


async def test_rejected_bearer_is_counted(mcp_client):
    res = await mcp_client.call(alice_all, "anything", {}, token="not-a-token")
    assert res.status == 401
    text = (await scrape(mcp_client.http)).text
    assert re.search(r'kh_auth_rejections_total\{code="[a-z_]+"\} 1', text)


async def test_tool_call_counters_are_rendered():
    METRICS.tool_call("search", "ok", 0.25)
    text = METRICS.render()
    assert 'kh_tool_calls_total{tool="search",outcome="ok"} 1' in text
    assert re.search(r'kh_tool_seconds_sum\{tool="search"\} 0\.25', text)


@pytest.mark.parametrize("token", [None, "wrong", "", TOKEN + "x"])
async def test_metrics_needs_the_token(mcp_client, token):
    assert (await scrape(mcp_client.http, token)).status_code == 401


async def test_non_bearer_scheme_is_refused(mcp_client):
    r = await mcp_client.http.get("/metrics", headers={"authorization": f"Basic {TOKEN}"})
    assert r.status_code == 401


async def test_metrics_text_leaks_nothing(mcp_client):
    await mcp_client.call(alice_all, "anything", {}, token="junk")
    text = (await scrape(mcp_client.http)).text
    assert "@" not in text
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", text)
    for secret in ("alice", "bob", "mgmt", "kb-all", "audience", TOKEN, SECRET):
        assert secret not in text.replace("kh_", "")


async def test_route_absent_without_token_file(app_settings, deps):
    settings = app_settings.model_copy(update={"metrics_token_file": None})
    app = build_app(settings, deps)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as http:
        assert (await http.get("/metrics", headers={"authorization": f"Bearer {TOKEN}"})).status_code == 404


async def test_empty_token_file_never_authenticates(app_settings, deps, tmp_path):
    empty = tmp_path / "empty.token"
    empty.write_text("\n")
    settings = app_settings.model_copy(update={"metrics_token_file": empty})
    app = build_app(settings, deps)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as http:
        for auth in ("Bearer ", "Bearer", ""):
            assert (await http.get("/metrics", headers={"authorization": auth})).status_code == 401


def test_label_values_come_from_fixed_sets():
    METRICS.auth_rejection("alice@example.org")
    METRICS.tool_call("t", "doc:123", 0.0)
    text = METRICS.render()
    assert 'code="other"' in text and 'outcome="error"' in text
    assert "alice" not in text and "doc:" not in text


async def test_rendition_metrics_exported(
    mcp_client, admin, fresh_db, policies, blobs, fake, indexer_pool  # noqa: F811
):
    submit_pdf(admin, fresh_db, b"%PDF-1.7 metrics")
    assert await drain(lane(indexer_pool, blobs, fake)) == 1
    await drain(main_lane(indexer_pool, blobs))
    text = (await scrape(mcp_client.http)).text
    assert 'kh_renditions_total{state="passed"} 1' in text
    assert re.search(r"^kh_conversion_seconds_count 1$", text, re.M)
    assert re.search(r"^kh_conversion_seconds_sum [0-9.]+$", text, re.M)


async def test_upload_metrics_exported(mcp_client):
    resp = await mcp_client.http.post(
        "/ingest/upload", content=b"%PDF-1.7", headers={"content-type": "application/pdf"}
    )
    assert resp.status_code == 401
    text = (await scrape(mcp_client.http)).text
    assert 'kh_uploads_total{result="refused"} 1' in text


async def test_text_recovery_metric_counts_each_conversion_once(
    mcp_client, admin, fresh_db, policies, blobs, indexer_pool  # noqa: F811
):
    from tests.support.fake_converter import FakeConverter

    for n, mode in enumerate(("recovered", "incomplete", "not_recovered", "success")):
        submit_pdf(admin, fresh_db, b"%PDF-1.7 recovery " + bytes([65 + n]), ref=f"drive:specs/r{n}")
        assert await drain(lane(indexer_pool, blobs, FakeConverter(mode))) == 1
    text = (await scrape(mcp_client.http)).text
    assert 'kh_text_recovery_total{outcome="recovered"} 1' in text
    assert 'kh_text_recovery_total{outcome="not_recovered"} 2' in text  # incomplete and still unreadable


def test_upload_and_rendition_labels_come_from_fixed_sets():
    METRICS.upload_result("key:abc")
    METRICS.rendition_final("weird")
    text = METRICS.render()
    assert 'result="other"' in text and 'state="other"' in text
    assert "abc" not in text


def test_text_recovery_counts_by_outcome_from_a_fixed_set():
    METRICS.text_recovery("recovered")
    METRICS.text_recovery("not_recovered")
    METRICS.text_recovery("secret.pdf")
    text = METRICS.render()
    for outcome in ("recovered", "not_recovered", "other"):
        assert f'kh_text_recovery_total{{outcome="{outcome}"}} 1' in text
    assert "secret" not in text


def test_bucket_rows_and_histogram_header():
    METRICS.tool_call("search", "ok", 0.3)
    text = METRICS.render()
    assert "# TYPE kh_tool_seconds histogram" in text
    assert 'kh_tool_seconds_bucket{tool="search",le="0.25"} 0' in text
    assert 'kh_tool_seconds_bucket{tool="search",le="0.5"} 1' in text
    assert 'kh_tool_seconds_bucket{tool="search",le="1.0"} 1' in text
    assert 'kh_tool_seconds_bucket{tool="search",le="+Inf"} 1' in text


async def test_tool_outside_the_allowlist_is_denied(mcp_client, caplog):
    restricted = replace(alice_all, tools=frozenset({"list_labels"}))
    with caplog.at_level(logging.INFO, logger="knowledge_hub.audit"):
        await mcp_client.call(restricted, "search", {"query": "x"})
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.name == "knowledge_hub.audit"]
    assert [(line["tool"], line["outcome"]) for line in lines] == [("search", "denied")]
    text = (await scrape(mcp_client.http)).text
    assert 'kh_tool_calls_total{tool="search",outcome="denied"} 1' in text
    assert 'kh_tool_seconds_bucket{tool="search",le="+Inf"} 0' not in text


async def test_search_writes_one_audit_line(mcp_client, caplog):
    with caplog.at_level(logging.INFO, logger="knowledge_hub.audit"):
        res = await mcp_client.call(alice_all, "search", {"query": "quokka secret phrase"})
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.name == "knowledge_hub.audit"]
    assert len(lines) == 1
    assert lines[0]["tool"] == "search" and lines[0]["outcome"] == "ok"
    assert lines[0]["count"] == len(res.data["hits"])
    assert "quokka" not in caplog.text
