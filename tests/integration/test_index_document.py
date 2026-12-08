"""index_document: chunks follow the published revision, pending ones are not searchable (plan 3.5, 3.6)."""

from __future__ import annotations

import asyncio
import hashlib
from types import SimpleNamespace

import httpx
import psycopg
import pytest

from knowledge_hub.app import build_app
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.mcp.server import Deps
from knowledge_hub.revisions.store import BlobIntegrityError, submit
from tests.support.bearer import TestBearerResolver
from tests.support.blobs import MemoryBlobStore
from tests.support.mcp_client import BASE_URL, HOST, McpClient
from tests.support.pg import FRESH_DB
from tests.support.principals import KH_CONFIG, alice_all

pytestmark = pytest.mark.integration

KEY_SUB = "n8n-token:feed"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def add_policy(conn, name: str, **over) -> None:
    row = dict(name=name, audience="all", kind="document", sources=["drive"], scope=[],
               content_types=["text/markdown"], authority="reference", max_authority="authoritative",
               labels=[], operations=["create", "update", "withdraw"], publish="auto", on_update="publish",
               reduced_authority=None, on_source_delete="withdraw", approver_group="mgmt")
    row.update(over)
    cols = list(row)
    conn.execute(f"INSERT INTO kh.policies ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
                 list(row.values()))


async def key_call(cluster, blobs, policy: str, settings):
    """A tool call as a hub key bound to ``policy`` (kh_app, n8n_workflow)."""
    conn = await psycopg.AsyncConnection.connect(cluster.dsn("kh_app", FRESH_DB), autocommit=True)
    await conn.execute(
        "SELECT set_config('kh.audiences', 'all', false),"
        " set_config('kh.principal_type', 'n8n_workflow', false),"
        " set_config('kh.sub', %s, false), set_config('kh.policy', %s, false)", (KEY_SUB, policy))
    return conn, SimpleNamespace(conn=conn, deps=SimpleNamespace(blobs=blobs, settings=settings))


async def submit_doc(
    cluster, blobs, settings, body: bytes, policy: str = "auto", ref: str = "drive:a", **rev
):
    conn, call = await key_call(cluster, blobs, policy, settings)
    try:
        fields = dict(policy=policy, content_type="text/markdown", title="Spec", labels=[],
                      review_by="2027-01-01", supersedes=[], derived_from=[], authority="",
                      source_revision="r1", source_url="", summary="")
        fields.update(rev)
        return await submit(call, {"source": "drive", "source_ref": ref}, fields, body)
    finally:
        await conn.close()


@pytest.fixture
def blobs() -> MemoryBlobStore:
    return MemoryBlobStore()


@pytest.fixture
def admin(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        add_policy(conn, "auto")
        add_policy(conn, "slow", publish="approval", on_update="approval")
        yield conn


def worker(indexer_pool, blobs) -> Worker:
    return Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1)


def chunks(admin, doc: str) -> list[tuple]:
    return admin.execute(
        "SELECT revision_id::text, text, authority, audience FROM kh.chunks"
        " WHERE document_id = %s ORDER BY ordinal",
        (doc,)).fetchall()


async def drain(w: Worker) -> int:
    n = 0
    while await w.run_once():
        n += 1
    return n


async def test_publication_replaces_chunks(admin, fresh_db, blobs, app_settings, indexer_pool):
    w = worker(indexer_pool, blobs)
    one = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nalpha rollout plan", title="Spec v1")
    await drain(w)
    rows = chunks(admin, one.document_id)
    assert rows and all(r[0] == one.revision_id and "alpha" in r[1] for r in rows)
    assert all(r[2:] == ("reference", "all") for r in rows)
    two = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nbeta rollout plan", title="Spec v2")
    assert two.document_id == one.document_id and two.state == "published"
    await drain(w)
    rows = chunks(admin, one.document_id)
    assert rows and all(r[0] == two.revision_id and "beta" in r[1] for r in rows)
    jobs = admin.execute("SELECT state FROM kh.index_jobs WHERE kind = 'index_document'").fetchall()
    assert jobs == [("done",), ("done",)]


async def test_a_stale_job_changes_nothing(admin, fresh_db, blobs, app_settings, indexer_pool):
    one = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nalpha")
    await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nbeta")
    await drain(worker(indexer_pool, blobs))  # job 1 names a retired revision and is skipped
    rows = chunks(admin, one.document_id)
    assert rows and all("beta" in r[1] for r in rows)


async def test_a_tampered_blob_fails_the_job_and_leaves_the_chunks(
    admin, fresh_db, blobs, app_settings, indexer_pool
):
    one = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nalpha")
    w = worker(indexer_pool, blobs)
    await drain(w)
    two = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nbeta")
    key = admin.execute(
        "SELECT blob_key FROM kh.document_revisions WHERE id = %s", (two.revision_id,)).fetchone()[0]
    blobs.tamper(key, b"# Spec\n\nforged")
    await drain(w)
    state, err = admin.execute(
        "SELECT state, last_error FROM kh.index_jobs ORDER BY id DESC LIMIT 1").fetchone()
    assert state == "failed" and BlobIntegrityError.__name__ in err
    assert all(r[0] == one.revision_id and "alpha" in r[1] for r in chunks(admin, one.document_id))


async def test_pending_revision_not_searchable(
    admin, fresh_db, blobs, app_settings, indexer_pool, kh_config, app_pool, tmp_path
):
    res = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nquokka migration", policy="slow")
    assert res.state == "pending"
    w = worker(indexer_pool, blobs)
    queued = "SELECT count(*) FROM kh.index_jobs WHERE kind = 'index_document'"
    assert admin.execute(queued).fetchone() == (0,)  # a pending revision queues nothing
    # even a job that names the pending revision indexes nothing
    admin.execute("INSERT INTO kh.index_jobs (kind, payload) VALUES ('index_document', jsonb_build_object("
                  "'revision_id', %s::text))", (res.revision_id,))
    await drain(w)
    assert chunks(admin, res.document_id) == []
    key = tmp_path / "cursor.key"
    key.write_bytes(b"k" * 32)
    settings = app_settings.model_copy(update={"env": "test", "allowed_hosts": HOST, "cursor_key_file": key})
    deps = Deps(settings=settings, config=kh_config, app_pool=app_pool, indexer_pool=indexer_pool,
                embedder=FakeEmbedder(), bearer=TestBearerResolver(kh_config))
    app = build_app(settings, deps)
    started, stop = asyncio.Event(), asyncio.Event()

    async def lifespan() -> None:
        async with app.router.lifespan_context(app):
            started.set()
            await stop.wait()

    task = asyncio.create_task(lifespan())
    await asyncio.wait_for(started.wait(), 10)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE_URL) as http:
            out = await McpClient(http, deps.bearer).call(alice_all, "search", {"query": "quokka migration"})
    finally:
        stop.set()
        await task
    assert "quokka" not in out.text
    assert out.is_error or out.data["hits"] == []


async def test_native_revision_path_unchanged(admin, fresh_db, blobs, app_settings, indexer_pool):
    """A native revision gets no rendition: its chunks carry no rendition, pages or locator."""
    one = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nalpha rollout plan")
    await drain(worker(indexer_pool, blobs))
    rows = admin.execute(
        "SELECT rendition_id, page_from, page_to, locator FROM kh.chunks WHERE document_id = %s",
        (one.document_id,)).fetchall()
    assert rows and all(r == (None, None, None, {}) for r in rows)
    assert admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s",
                         (one.document_id,)).fetchone() == (None,)
