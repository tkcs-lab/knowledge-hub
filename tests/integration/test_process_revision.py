"""The process_revision job, rendition chunks in index_document and the processing lane (plan 111, 3.7)."""

from __future__ import annotations

import hashlib
import json
import uuid
from types import SimpleNamespace

import httpx
import pytest

from knowledge_hub.deps import make_converter_client
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.mcp.server import Deps
from knowledge_hub.processing.client import ConverterClient
from knowledge_hub.processing.config import ProcessingConfig, config_hash
from tests.integration.test_publish_definers import admin as _admin
from tests.integration.test_publish_definers import review_conn
from tests.integration.test_rendition_definers import key_sub, policy_key
from tests.integration.test_rendition_definers import policies as _policies
from tests.integration.test_submit_definer import submit
from tests.support.bearer import TestBearerResolver
from tests.support.blobs import MemoryBlobStore
from tests.support.fake_converter import DESCRIPTION, INFO, TOKEN, FakeConverter
from tests.support.principals import KH_CONFIG, alice_all
from tests.support.processed import make_upload

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies

PDF = "application/pdf"
CFG = ProcessingConfig(ocr_lang="eng+hun", max_pages=100, max_tokens=512, document_timeout=600)


@pytest.fixture
def blobs() -> MemoryBlobStore:
    return MemoryBlobStore()


@pytest.fixture
def fake() -> FakeConverter:
    return FakeConverter()


@pytest.fixture
def deps(app_settings, kh_config, app_pool, indexer_pool, blobs) -> Deps:
    return Deps(settings=app_settings, config=kh_config, app_pool=app_pool, indexer_pool=indexer_pool,
                bearer=TestBearerResolver(kh_config), blobs=blobs, embedder=FakeEmbedder(1024))


def lane(indexer_pool, blobs, fake: FakeConverter, client: ConverterClient | None = None,
         describe_groups: frozenset[str] = frozenset()) -> Worker:
    return Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                  kinds=("process_revision",), converter=client or fake.client(), processing_config=CFG,
                  describe_groups=describe_groups)


def main_lane(indexer_pool, blobs) -> Worker:
    return Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                  kinds=("index_document",))


async def drain(w: Worker) -> int:
    n = 0
    while await w.run_once():
        n += 1
    return n


def submit_pdf(admin, cluster, data: bytes, policy: str = "auto", ref: str = "drive:specs/p", **rev) -> dict:
    upload = make_upload(admin, key_sub=key_sub(policy), policy=policy, audience="all", content_type=PDF,
                         data=data)
    with policy_key(cluster, policy) as key:
        return submit(key, ref=ref, policy=policy, upload=str(upload), blob_key="",
                      sha256=hashlib.sha256(data).hexdigest(), size=len(data), content_type=PDF, **rev)


def renditions(admin, doc: str) -> list[tuple]:
    return admin.execute("SELECT state, quality, job_id FROM kh.renditions WHERE document_id = %s"
                         " ORDER BY created_at", (doc,)).fetchall()


def chunk_rows(admin, doc: str) -> list[tuple]:
    return admin.execute(
        "SELECT text, heading_path, page_from, page_to, locator, rendition_id, audience FROM kh.chunks"
        " WHERE document_id = %s ORDER BY ordinal", (doc,)).fetchall()


async def publish(admin, fresh_db, blobs, indexer_pool, fake, data=b"%PDF-1.7 e2e", **kw) -> dict:
    got = submit_pdf(admin, fresh_db, data, **kw)
    await drain(lane(indexer_pool, blobs, fake))
    await drain(main_lane(indexer_pool, blobs))
    return got


async def test_auto_policy_publishes_after_a_passed_rendition_end_to_end(
    admin, fresh_db, policies, blobs, fake, indexer_pool, mcp_client
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 e2e")
    assert got["processing"] is True and got["state"] == "pending"
    assert await drain(lane(indexer_pool, blobs, fake)) == 1
    # the index is built and published by the conversion itself (plan 163, 3.7): no second job
    assert await drain(main_lane(indexer_pool, blobs)) == 0
    assert [s for s, _q, _j in renditions(admin, got["document_id"])] == ["passed"]
    res = await mcp_client.call(alice_all, "search", {"query": "leltárt"})
    assert not res.is_error, res.text
    assert any("őrző" in h["snippet"] for h in res.data["hits"]), res.text
    doc = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{got['document_id']}"})
    assert not doc.is_error, doc.text


async def test_auto_policy_does_not_publish_before_conversion(
    admin, fresh_db, policies, blobs, fake, indexer_pool, mcp_client
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 early")
    doc = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{got['document_id']}"})
    assert doc.is_error and "not found" in doc.text.lower()
    assert await drain(main_lane(indexer_pool, blobs)) == 0  # the process job is not the main lane's


async def test_partial_conversion_is_held(admin, fresh_db, policies, blobs, fake, indexer_pool):
    fake.mode = "partial"
    got = await publish(admin, fresh_db, blobs, indexer_pool, fake)
    ((state, quality, _job),) = renditions(admin, got["document_id"])
    assert state == "degraded" and quality["reasons"] == ["partial", "page"]
    # the converter's message ("page 2 failed") is not stored: it could quote the document
    (diagnostics,) = admin.execute("SELECT diagnostics FROM kh.renditions WHERE document_id = %s",
                                   (got["document_id"],)).fetchone()
    assert diagnostics["errors"] == [{"category": "page", "message": "a page could not be converted"}]
    assert admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s",
                         (got["revision_id"],)).fetchone() == ("pending",)
    assert chunk_rows(admin, got["document_id"]) == []


async def test_converter_503_retries_job(admin, fresh_db, policies, blobs, fake, indexer_pool):
    fake.mode = "convert503"
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 flaky")
    w = lane(indexer_pool, blobs, fake)
    assert await w.run_once() is True
    ((state, _q, _j),) = renditions(admin, got["document_id"])
    assert state == "queued"
    job = admin.execute("SELECT state, attempts, last_error FROM kh.index_jobs"
                        " WHERE kind = 'process_revision'").fetchone()
    assert job[0] == "failed" and job[1] == 1 and "ConverterUnavailable" in job[2]
    fake.mode = "success"
    admin.execute("UPDATE kh.index_jobs SET run_after = now() WHERE kind = 'process_revision'")
    assert await w.run_once() is True
    assert [s for s, _q, _j in renditions(admin, got["document_id"])] == ["passed"]
    assert admin.execute("SELECT state FROM kh.index_jobs WHERE kind = 'process_revision'"
                         ).fetchone() == ("done",)


async def test_last_unavailable_attempt_fails_the_rendition(
    admin, fresh_db, policies, blobs, fake, indexer_pool
):
    fake.mode = "convert503"
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 down")
    admin.execute("UPDATE kh.index_jobs SET attempts = 4 WHERE kind = 'process_revision'")
    assert await lane(indexer_pool, blobs, fake).run_once() is True
    ((state, quality, _j),) = renditions(admin, got["document_id"])
    assert state == "failed" and quality["reasons"] == ["converter_error"]
    assert admin.execute("SELECT state, attempts FROM kh.index_jobs WHERE kind = 'process_revision'"
                         ).fetchone() == ("failed", 5)
    assert admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s",
                         (got["revision_id"],)).fetchone() == ("pending",)


def other_job(admin, lease: str) -> int:
    return admin.execute(
        "INSERT INTO kh.index_jobs (kind, payload, state, attempts, lease_until)"
        f" VALUES ('process_revision', '{{}}', 'running', 1, now() + interval '{lease}') RETURNING id"
    ).fetchone()[0]


def seed_rendition(admin, got: dict, data: bytes, fake: FakeConverter, job: int) -> str:
    rid = str(uuid.uuid4())
    admin.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, job_id)"
        " VALUES (%s, %s, %s, %s, 'docling', 'running', %s)",
        (rid, got["document_id"], hashlib.sha256(data).hexdigest(), config_hash(CFG, fake.info), job))
    return rid


async def test_rendition_owned_by_live_job_is_skipped(admin, fresh_db, policies, blobs, fake, indexer_pool):
    data = b"%PDF-1.7 owned"
    got = submit_pdf(admin, fresh_db, data)
    owner = other_job(admin, "1 hour")
    seed_rendition(admin, got, data, fake, owner)
    assert await lane(indexer_pool, blobs, fake).run_once() is True
    assert fake.calls == []
    assert renditions(admin, got["document_id"])[0][0] == "running"


async def test_rendition_of_dead_job_is_taken_over(admin, fresh_db, policies, blobs, fake, indexer_pool):
    data = b"%PDF-1.7 dead"
    got = submit_pdf(admin, fresh_db, data)
    owner = other_job(admin, "-1 minute")
    seed_rendition(admin, got, data, fake, owner)
    assert await lane(indexer_pool, blobs, fake).run_once() is True
    assert len(fake.calls) == 1
    ((state, _q, job),) = renditions(admin, got["document_id"])
    assert state == "passed" and job != owner


async def test_reindex_without_rendition_id_uses_active_rendition(
    admin, fresh_db, policies, blobs, fake, indexer_pool
):
    got = await publish(admin, fresh_db, blobs, indexer_pool, fake)
    before = chunk_rows(admin, got["document_id"])
    assert before
    admin.execute("DELETE FROM kh.chunks WHERE document_id = %s", (got["document_id"],))
    admin.execute("INSERT INTO kh.index_jobs (kind, payload) VALUES ('index_document',"
                  " jsonb_build_object('revision_id', %s::text))", (got["revision_id"],))
    await drain(main_lane(indexer_pool, blobs))
    assert chunk_rows(admin, got["document_id"]) == before


async def test_move_document_reindexes_processed_document(
    admin, fresh_db, policies, blobs, fake, indexer_pool
):
    admin.execute("INSERT INTO kh.groups (name) VALUES ('ops') ON CONFLICT DO NOTHING")
    got = await publish(admin, fresh_db, blobs, indexer_pool, fake)
    before = chunk_rows(admin, got["document_id"])
    admin.execute("SELECT kh.move_document(%s, 'all', 'ops')", (got["document_id"],))
    await drain(main_lane(indexer_pool, blobs))
    after = chunk_rows(admin, got["document_id"])
    assert len(after) == len(before) and {r[6] for r in after} == {"ops"}
    assert [r[:6] for r in after] == [r[:6] for r in before]


async def test_converter_failure_marks_rendition_failed(admin, fresh_db, policies, blobs, fake, indexer_pool):
    fake.mode = "failure"
    got = await publish(admin, fresh_db, blobs, indexer_pool, fake)
    ((state, quality, _job),) = renditions(admin, got["document_id"])
    assert state == "failed" and quality["reasons"] == ["corrupt"]
    assert admin.execute("SELECT artifacts FROM kh.renditions").fetchone() == ({},)
    assert admin.execute("SELECT count(*) FROM kh.audit_events WHERE action = 'rendition_failed'"
                         ).fetchone() == (1,)
    assert chunk_rows(admin, got["document_id"]) == []


async def test_converter_timeout_fails_the_rendition_with_timeout_total(
    admin, fresh_db, policies, blobs, fake, indexer_pool
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/info":
            return httpx.Response(200, json=INFO)
        raise httpx.ReadTimeout("slow", request=request)

    client = ConverterClient("http://converter.test", TOKEN, transport=httpx.MockTransport(handler))
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 slow")
    await drain(lane(indexer_pool, blobs, fake, client))
    ((state, quality, _job),) = renditions(admin, got["document_id"])
    assert state == "failed" and quality["reasons"] == ["timeout_total"]
    assert admin.execute("SELECT detail FROM kh.audit_events WHERE action = 'rendition_failed'"
                         ).fetchone()[0]["reasons"] == ["timeout_total"]


async def test_rendition_deleted_while_converting_queues_the_artifacts(
    admin, fresh_db, policies, blobs, fake, indexer_pool
):
    inner = httpx.ASGITransport(app=fake.app)

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/convert":
            admin.execute("DELETE FROM kh.renditions")  # a purge removes it while the converter works
        return await inner.handle_async_request(request)

    client = ConverterClient("http://converter.test", TOKEN, transport=httpx.MockTransport(handler))
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 gone")
    await drain(lane(indexer_pool, blobs, fake, client))
    assert admin.execute("SELECT count(*) FROM kh.renditions").fetchone() == (0,)
    keys = sorted(k for (k,) in admin.execute(
        "SELECT value FROM kh.object_deletions WHERE kind = 'key' AND document_id = %s", (got["document_id"],)
    ).fetchall())
    assert len(keys) == 3 and set(keys) <= set(blobs.objects)
    assert admin.execute(
        "SELECT count(*) FROM kh.index_jobs WHERE kind = 'index_document'").fetchone() == (0,)


async def test_same_content_reuses_rendition(admin, fresh_db, policies, blobs, fake, indexer_pool):
    data = b"%PDF-1.7 same"
    first = await publish(admin, fresh_db, blobs, indexer_pool, fake, data=data)
    second = submit_pdf(admin, fresh_db, data, title="Spec renamed")
    assert second["document_id"] == first["document_id"] and second["state"] == "pending"
    await drain(lane(indexer_pool, blobs, fake))
    await drain(main_lane(indexer_pool, blobs))
    assert len(fake.calls) == 1  # no second conversion for the same content
    assert len(renditions(admin, first["document_id"])) == 1
    assert admin.execute("SELECT published_revision FROM kh.documents WHERE id = %s",
                         (first["document_id"],)).fetchone() == (uuid.UUID(second["revision_id"]),)
    assert chunk_rows(admin, first["document_id"])


async def test_table_chunk_keeps_its_header(admin, fresh_db, policies, blobs, fake, indexer_pool):
    got = await publish(admin, fresh_db, blobs, indexer_pool, fake)
    tables = [r for r in chunk_rows(admin, got["document_id"]) if r[4]["table"]]
    assert tables and all(r[0].startswith("Tétel | Db") for r in tables)


async def test_chunks_carry_pages_and_locator(admin, fresh_db, policies, blobs, fake, indexer_pool):
    got = await publish(admin, fresh_db, blobs, indexer_pool, fake)
    rows = chunk_rows(admin, got["document_id"])
    assert [(r[1], r[2], r[3]) for r in rows] == [("Jelentés", 1, 1), ("Jelentés", 2, 2)]
    assert rows[0][4] == {"table": None, "boxes": [[1, 72.0, 700.0, 520.0, 680.0]]}
    assert rows[1][4]["table"] == "#/tables/0"
    active = admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s",
                           (got["document_id"],)).fetchone()[0]
    assert {r[5] for r in rows} == {active}
    assert json.dumps(rows[0][0]) and "őrző" in rows[0][0]


def settings_with(tmp_path, token: bytes | None, url: str | None = "http://kh-convert:8090"):
    path = tmp_path / f"token{uuid.uuid4().hex}"
    if token is not None:
        path.write_bytes(token)
    return SimpleNamespace(processing_enabled=url is not None, converter_url=url, converter_token_file=path,
                           converter_timeout_seconds=900, converter_max_response_bytes=67108864)


def test_converter_client_needs_a_token_file_of_32_bytes(tmp_path):
    assert make_converter_client(settings_with(tmp_path, None, url=None)) is None
    assert isinstance(make_converter_client(settings_with(tmp_path, b"k" * 32 + b"\n")), ConverterClient)
    with pytest.raises(ValueError, match="cannot be read"):
        make_converter_client(settings_with(tmp_path, None))
    with pytest.raises(ValueError, match="at least 32 bytes"):
        make_converter_client(settings_with(tmp_path, b"short\n"))


# --- picture descriptions (plan 130, 3.4) ---

LISTED = frozenset({"all"})
AI_ONLY_REASONS = ["ai_only", "ai_descriptions"]


async def process(admin, fresh_db, blobs, indexer_pool, fake, groups=LISTED, data=b"%PDF-1.7 pic") -> dict:
    got = submit_pdf(admin, fresh_db, data)
    await drain(lane(indexer_pool, blobs, fake, describe_groups=groups))
    return got


def rendition_row(admin, doc: str, n: int = 0) -> tuple:
    return admin.execute(
        "SELECT state, quality, diagnostics, artifacts, config, config_hash, versions FROM kh.renditions"
        " WHERE document_id = %s ORDER BY created_at", (doc,)).fetchall()[n]


def plain_hash() -> str:
    return config_hash(CFG, dict(INFO))


async def test_disabled_changes_nothing(admin, fresh_db, policies, blobs, indexer_pool):
    """No listed group: a converter that offers descriptions is asked for none and the hash is today's."""
    fake = FakeConverter("described")
    got = await process(admin, fresh_db, blobs, indexer_pool, fake, groups=frozenset())
    assert [c["params"].get("describe") for c in fake.calls] == [None]
    state, quality, diagnostics, _art, config, h, versions = rendition_row(admin, got["document_id"])
    assert (state, quality["reasons"]) == ("passed", [])
    assert h == plain_hash() and "picture_description" not in versions
    assert "enrichment" not in quality["metrics"] and "enrichment" not in diagnostics
    assert config["base_hash"] == h and config["attempt"] == 0
    await drain(main_lane(indexer_pool, blobs))
    assert all("ai" not in r[4] for r in chunk_rows(admin, got["document_id"]))


async def test_group_not_listed(admin, fresh_db, policies, blobs, indexer_pool):
    """The document's audience is not in the list: converted as before, with today's hash."""
    fake = FakeConverter("described")
    got = await process(admin, fresh_db, blobs, indexer_pool, fake, groups=frozenset({"hr"}))
    assert "describe" not in fake.calls[0]["params"]
    state, quality, _d, _a, _c, h, _v = rendition_row(admin, got["document_id"])
    assert (state, quality["reasons"], h) == ("passed", [], plain_hash())


async def test_converter_without_the_feature_converts_without_descriptions(
    admin, fresh_db, policies, blobs, indexer_pool
):
    fake = FakeConverter("success")
    got = await process(admin, fresh_db, blobs, indexer_pool, fake)
    assert "describe" not in fake.calls[0]["params"]
    assert rendition_row(admin, got["document_id"])[5] == plain_hash()


async def test_listed_group_gets_marked_descriptions(admin, fresh_db, policies, blobs, indexer_pool):
    fake = FakeConverter("described")
    got = await process(admin, fresh_db, blobs, indexer_pool, fake)
    doc = got["document_id"]
    assert fake.calls[0]["params"]["describe"] == "1"
    state, quality, diagnostics, artifacts, config, h, versions = rendition_row(admin, doc)
    assert state == "passed" and quality["reasons"] == ["ai_descriptions"]
    assert h != plain_hash() and versions["picture_description"]["model"] == "vlm-test"
    assert config["base_hash"] == h and config["attempt"] == 0
    assert quality["metrics"]["enrichment"] == {
        "status": "complete", "described": 1, "skipped": 0, "failed": 0}
    assert quality["metrics"]["described_images"] == ["p" * 64]
    # the diagnostics name the model and the outcome of each picture, never a description
    assert diagnostics["enrichment"]["model"] == "vlm-test"
    assert diagnostics["enrichment"]["items"][0]["outcome"] == "described"
    assert "pump" not in json.dumps(diagnostics) and "pump" not in json.dumps(quality)
    # every artifact carries the hash of its bytes (plan 163, 3.4)
    for name in ("content.md", "document.json.gz", "chunks.json.gz"):
        key = {"content.md": "markdown", "document.json.gz": "document", "chunks.json.gz": "chunks"}[name]
        leaf = artifacts[key]["key"].rsplit("/", 1)[1]
        assert leaf.endswith(f"-{name}") and len(leaf) == 16 + 1 + len(name)
    # a passed result is live at once, and the AI chunk is flagged in its locator
    await drain(main_lane(indexer_pool, blobs))
    rows = chunk_rows(admin, doc)
    flagged = [r for r in rows if r[4].get("ai")]
    assert [r[0] for r in flagged] == [DESCRIPTION] and len(rows) == 3
    assert all("ai" not in r[4] for r in rows if r not in flagged)
    assert admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s",
                         (got["revision_id"],)).fetchone() == ("published",)


async def test_native_artifacts_carry_the_hash_of_their_bytes_also_without_descriptions(
    admin, fresh_db, policies, blobs, indexer_pool
):
    got = await process(admin, fresh_db, blobs, indexer_pool, FakeConverter("success"))
    artifacts = rendition_row(admin, got["document_id"])[3]
    for name, key in (("content.md", "markdown"), ("document.json.gz", "document"),
                      ("chunks.json.gz", "chunks")):
        folder, leaf = artifacts[key]["key"].rsplit("/", 1)
        data = blobs.objects[artifacts[key]["key"]][0]
        assert folder.endswith(f"/{plain_hash()}")
        assert leaf == f"{hashlib.sha256(data).hexdigest()[:16]}-{name}"


async def test_text_free_picture_is_held(admin, fresh_db, policies, blobs, indexer_pool):
    fake = FakeConverter("ai_only")
    got = await process(admin, fresh_db, blobs, indexer_pool, fake)
    state, quality, *_ = rendition_row(admin, got["document_id"])
    assert (state, quality["reasons"]) == ("degraded", AI_ONLY_REASONS)
    assert quality["metrics"]["chars"] == 0
    assert admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s",
                         (got["revision_id"],)).fetchone() == ("pending",)
    await drain(main_lane(indexer_pool, blobs))
    assert chunk_rows(admin, got["document_id"]) == []


def rendition_id(admin, doc: str, n: int = 0) -> str:
    return str(admin.execute("SELECT id FROM kh.renditions WHERE document_id = %s ORDER BY created_at",
                             (doc,)).fetchall()[n][0])


def digest(admin, rev: str) -> str:
    return admin.execute("SELECT digest FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone()[0]


async def test_approving_an_ai_only_proposal_publishes_its_description(
    admin, fresh_db, policies, blobs, indexer_pool
):
    got = await process(admin, fresh_db, blobs, indexer_pool, FakeConverter("ai_only"))
    doc, rev = got["document_id"], got["revision_id"]
    with review_conn(fresh_db) as review:
        review.execute("SELECT kh.publish_revision(%s, %s, '', %s, true)",
                       (rev, digest(admin, rev), rendition_id(admin, doc)))
    # the approval itself writes the chunks of the build (plan 163, 3.7): no index job follows
    assert await drain(main_lane(indexer_pool, blobs)) == 0
    ((text, _h, _pf, _pt, locator, *_),) = chunk_rows(admin, doc)
    assert text == DESCRIPTION and locator["ai"] is True
    assert admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone() == (
        "published",)


async def test_rejecting_an_ai_only_proposal_publishes_nothing(
    admin, fresh_db, policies, blobs, indexer_pool
):
    got = await process(admin, fresh_db, blobs, indexer_pool, FakeConverter("ai_only"))
    doc, rev = got["document_id"], got["revision_id"]
    with review_conn(fresh_db) as review:
        review.execute("SELECT kh.decide_revision(%s, %s, 'rejected', 'no')", (rev, digest(admin, rev)))
    assert await drain(main_lane(indexer_pool, blobs)) == 0
    assert chunk_rows(admin, doc) == []
    state = admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone()
    assert state == ("rejected",)
    active = admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s", (doc,)).fetchone()
    assert active == (None,)


def reprocess(admin, rev: str) -> None:
    admin.execute("INSERT INTO kh.index_jobs (kind, payload) VALUES ('process_revision', %s::jsonb)",
                  (json.dumps({"revision_id": rev}),))


async def test_reprocess_while_the_model_is_down_keeps_the_published_rendition(
    admin, fresh_db, policies, blobs, indexer_pool
):
    fake = FakeConverter("described")
    got = await process(admin, fresh_db, blobs, indexer_pool, fake)
    await drain(main_lane(indexer_pool, blobs))
    doc, rev = got["document_id"], got["revision_id"]
    before = chunk_rows(admin, doc)
    active = admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s", (doc,)).fetchone()
    # a new model revision is a new configuration; the model is unreachable
    fake.info["picture_description"] = {**fake.info["picture_description"], "model_revision": "r2"}
    fake.mode = "enrichment_failed"
    reprocess(admin, rev)
    await drain(lane(indexer_pool, blobs, fake, describe_groups=LISTED))
    await drain(main_lane(indexer_pool, blobs))
    assert len(fake.calls) == 2
    state, quality, diagnostics, *_ = rendition_row(admin, doc, 1)
    assert (state, quality["reasons"]) == ("degraded", ["enrichment_incomplete"])
    assert quality["metrics"]["enrichment"]["status"] == "failed"
    assert diagnostics["enrichment"]["items"][0]["outcome"] == "unreachable"
    now = admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s", (doc,)).fetchone()
    assert now == active
    assert chunk_rows(admin, doc) == before and any(r[4].get("ai") for r in before)
    kept = admin.execute("SELECT state FROM kh.renditions WHERE id = %s", (active[0],)).fetchone()
    assert kept == ("passed",)


async def test_failed_enrichment_without_earlier_descriptions_passes(
    admin, fresh_db, policies, blobs, indexer_pool
):
    got = await process(admin, fresh_db, blobs, indexer_pool, FakeConverter("enrichment_failed"))
    state, quality, *_ = rendition_row(admin, got["document_id"])
    assert (state, quality["reasons"]) == ("passed", [])
    assert quality["metrics"]["enrichment"]["status"] == "failed"


async def test_enrichment_metrics_are_counted(admin, fresh_db, policies, blobs, indexer_pool):
    from knowledge_hub.metrics import METRICS

    METRICS.reset()
    await process(admin, fresh_db, blobs, indexer_pool, FakeConverter("described"))
    out = METRICS.render()
    assert 'kh_enrichment_total{status="complete"} 1' in out
    assert 'kh_enrichment_pictures_total{outcome="described"} 1' in out
    assert 'kh_enrichment_tokens_total{kind="prompt"} 400' in out
    assert 'kh_enrichment_tokens_total{kind="completion"} 60' in out
    assert "kh_enrichment_seconds_count 1" in out and 'kh_enrichment_seconds_bucket{le="10.0"} 1' in out
    METRICS.reset()


# --- picture descriptions and local-only groups (plan 128 with plan 130, merge-main-2) ---

def _local_config():
    groups = {**KH_CONFIG.groups, "all": KH_CONFIG.groups["all"].model_copy(update={"local_only": True})}
    return KH_CONFIG.model_copy(update={"groups": groups})


def local_lane(indexer_pool, blobs, fake: FakeConverter, config=None) -> Worker:
    return Worker(indexer_pool, None, FakeEmbedder(1024), config or KH_CONFIG, blobs, chunker_version=1,
                  kinds=("process_revision",), converter=fake.client(), processing_config=CFG,
                  describe_groups=LISTED)


async def test_a_group_marked_in_kh_yaml_is_never_described(admin, fresh_db, policies, blobs, indexer_pool):
    """A local-only audience sends no picture to the model, even listed and before setup applies the mark."""
    fake = FakeConverter("described")
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 local yaml")
    await drain(local_lane(indexer_pool, blobs, fake, _local_config()))
    assert [c["params"].get("describe") for c in fake.calls] == [None]
    state, quality, diagnostics, _a, _c, h, versions = rendition_row(admin, got["document_id"])
    assert (state, quality["reasons"], h) == ("passed", [], plain_hash())
    assert "picture_description" not in versions and "enrichment" not in diagnostics


async def test_a_group_marked_in_the_database_is_never_described(
    admin, fresh_db, policies, blobs, indexer_pool
):
    """The applied flag alone (kh.yaml unmarked, not yet declassified) also keeps the pictures local."""
    fake = FakeConverter("described")
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 local db")
    admin.execute("UPDATE kh.groups SET local_only = true WHERE name = 'all'")
    await drain(local_lane(indexer_pool, blobs, fake))
    assert [c["params"].get("describe") for c in fake.calls] == [None]
    assert rendition_row(admin, got["document_id"])[5] == plain_hash()


# --- unreadable text (plan 142, 3.1) ---

from tests.integration.test_publish_definers import error_of  # noqa: E402

CLEAN_PAGE_TEXT = "abcdefghi"  # what the fake's clean pages are made of


def revision_state(admin, rev: str) -> str:
    return admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone()[0]


def count(admin, table: str, doc: str) -> int:
    return admin.execute(f"SELECT count(*) FROM kh.{table} WHERE document_id = %s", (doc,)).fetchone()[0]


@pytest.mark.parametrize("policy", ["auto", "manual"])
async def test_mostly_unreadable_document_fails_and_publishes_nothing(
    admin, fresh_db, policies, blobs, indexer_pool, policy
):
    fake = FakeConverter("unreadable")
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 broken fonts", policy=policy)
    await drain(lane(indexer_pool, blobs, fake))
    await drain(main_lane(indexer_pool, blobs))
    doc, rev = got["document_id"], got["revision_id"]
    ((state, quality, _job),) = renditions(admin, doc)
    assert state == "failed" and quality["reasons"] == ["unreadable_text"]
    integrity = quality["metrics"]["text_integrity"]
    assert integrity["gate"] == 1 and integrity["share"] == 0.6084
    assert integrity["replacement_chars"] == 5065 and integrity["affected_pages"] == [1, 2, 3, 4, 5]
    assert admin.execute("SELECT artifacts FROM kh.renditions").fetchone() == ({},)
    assert revision_state(admin, rev) == "pending"
    assert chunk_rows(admin, doc) == []
    assert admin.execute("SELECT config -> 'quality_gate' FROM kh.renditions").fetchone() == (1,)
    rid = rendition_id(admin, doc)
    for accept in (False, True):
        with review_conn(fresh_db) as review:
            sqlstate, _msg = error_of(lambda accept=accept: review.execute(
                "SELECT kh.publish_revision(%s, %s, '', %s, %s)", (rev, digest(admin, rev), rid, accept)))
        assert sqlstate == "P0K15"
    assert revision_state(admin, rev) == "pending"


async def test_damage_on_one_page_fails_with_the_page(admin, fresh_db, policies, blobs, indexer_pool):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 one bad page")
    await drain(lane(indexer_pool, blobs, FakeConverter("unreadable_page")))
    doc = got["document_id"]
    ((state, quality, _job),) = renditions(admin, doc)
    assert state == "failed" and quality["reasons"] == ["unreadable_text"]
    integrity = quality["metrics"]["text_integrity"]
    assert integrity["affected_pages"] == [7] and integrity["affected_page_count"] == 1
    assert integrity["affected_chunks"] == 1
    # no text of the document in the stored figures or the diagnostics
    (diagnostics,) = admin.execute("SELECT diagnostics FROM kh.renditions WHERE document_id = %s",
                                   (doc,)).fetchone()
    stored = json.dumps([quality, diagnostics], ensure_ascii=False)
    assert CLEAN_PAGE_TEXT not in stored and "Jelentés" not in stored and "\ufffd" not in stored


async def test_a_little_damage_is_held_with_some_unreadable_text(
    admin, fresh_db, policies, blobs, indexer_pool
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 a little damage")
    await drain(lane(indexer_pool, blobs, FakeConverter("some_unreadable")))
    await drain(main_lane(indexer_pool, blobs))
    doc = got["document_id"]
    ((state, quality, _job),) = renditions(admin, doc)
    assert state == "degraded" and quality["reasons"] == ["some_unreadable_text"]
    assert quality["metrics"]["text_integrity"]["replacement_chars"] == 30
    assert revision_state(admin, got["revision_id"]) == "pending"
    assert chunk_rows(admin, doc) == []


async def test_an_unreadable_update_keeps_the_published_revision(
    admin, fresh_db, policies, blobs, indexer_pool
):
    fake = FakeConverter()
    first = await publish(admin, fresh_db, blobs, indexer_pool, fake, data=b"%PDF-1.7 version one")
    doc = first["document_id"]
    published = admin.execute(
        "SELECT published_revision, active_rendition FROM kh.documents WHERE id = %s", (doc,)).fetchone()
    chunks_before = chunk_rows(admin, doc)
    assert chunks_before and published[1] is not None
    fake.mode = "unreadable"
    second = await publish(admin, fresh_db, blobs, indexer_pool, fake, data=b"%PDF-1.7 version two")
    assert second["document_id"] == doc
    states = [s for s, _q, _j in renditions(admin, doc)]
    assert states == ["passed", "failed"]
    assert admin.execute(
        "SELECT published_revision, active_rendition FROM kh.documents WHERE id = %s", (doc,)
    ).fetchone() == published
    assert chunk_rows(admin, doc) == chunks_before
    assert revision_state(admin, second["revision_id"]) == "pending"
    assert revision_state(admin, first["revision_id"]) == "published"


async def test_the_failed_check_does_not_touch_the_revision(admin, fresh_db, policies, blobs, indexer_pool):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 untouched")
    query = "SELECT blob_key, sha256, digest FROM kh.document_revisions WHERE id = %s"
    before = admin.execute(query, (got["revision_id"],)).fetchone()
    await drain(lane(indexer_pool, blobs, FakeConverter("unreadable")))
    assert admin.execute(query, (got["revision_id"],)).fetchone() == before


async def test_an_answer_with_invalid_text_fails_with_invalid_encoding(
    admin, fresh_db, policies, blobs, fake, indexer_pool
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/info":
            return httpx.Response(200, json=INFO)
        return httpx.Response(200, content=b'{"markdown": "titkos \xff"}')

    client = ConverterClient("http://converter.test", TOKEN, transport=httpx.MockTransport(handler))
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 bad bytes")
    await drain(lane(indexer_pool, blobs, fake, client))
    ((state, quality, _job),) = renditions(admin, got["document_id"])
    assert state == "failed" and quality["reasons"] == ["invalid_encoding"]
    (diagnostics,) = admin.execute("SELECT diagnostics FROM kh.renditions").fetchone()
    assert "titkos" not in json.dumps(diagnostics)


# --- recovery of broken text layers (plan 142, 3.3) ---


async def test_a_repaired_text_is_recorded_and_publishes_with_the_mark(
    admin, fresh_db, policies, blobs, indexer_pool
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 repaired")
    await drain(lane(indexer_pool, blobs, FakeConverter("repaired")))
    await drain(main_lane(indexer_pool, blobs))
    ((state, quality, _job),) = renditions(admin, got["document_id"])
    assert state == "passed" and quality["reasons"] == ["text_repaired"]
    assert quality["metrics"]["text_repair"] == {
        "symbols": 3, "hyphens": 0, "soft_hyphens": 0, "skipped": 0, "failures": 0,
        "pages": [1], "page_count": 1,
    }
    assert quality["metrics"]["text_integrity"]["unreadable_pages"] == []
    assert revision_state(admin, got["revision_id"]) == "published"


async def test_a_doubtful_table_is_recorded_published_and_answered_with_the_flag(
    admin, fresh_db, policies, blobs, indexer_pool, mcp_client
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 tables")
    await drain(lane(indexer_pool, blobs, FakeConverter("tables")))
    await drain(main_lane(indexer_pool, blobs))
    doc = got["document_id"]
    ((state, quality, _job),) = renditions(admin, doc)
    assert state == "passed" and quality["reasons"] == ["table_unclear"]
    assert quality["metrics"]["table_structure"] == {
        "unclear": 1, "marks": 4, "unclear_marks": 0, "skipped": 0, "failures": 0, "not_split": 0,
        "unclear_pages": [3], "unclear_page_count": 1,
    }
    assert revision_state(admin, got["revision_id"]) == "published"
    rendition = admin.execute("SELECT id FROM kh.renditions WHERE document_id = %s", (doc,)).fetchone()
    active = admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s", (doc,)).fetchone()
    assert active == rendition
    res = await mcp_client.call(alice_all, "search", {"query": "Tétel Db őrző"})
    assert not res.is_error, res.text
    hits = [h for h in res.data["hits"] if "Db" in h["snippet"]]
    assert hits and all(h["table_uncertain"] is True for h in hits), res.text
    read = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc}"})
    assert not read.is_error, read.text
    assert read.data["table_uncertain"] is True, read.text


async def test_a_recovered_page_is_recorded_and_publishes_with_the_mark(
    admin, fresh_db, policies, blobs, indexer_pool
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 recovered")
    await drain(lane(indexer_pool, blobs, FakeConverter("recovered")))
    await drain(main_lane(indexer_pool, blobs))
    ((state, quality, _job),) = renditions(admin, got["document_id"])
    assert state == "passed" and quality["reasons"] == ["text_recovered"]
    assert quality["metrics"]["text_recovery"] == {
        "method": "page_ocr", "pages": [1], "page_count": 1, "incomplete_pages": [], "outcome": "recovered"}
    assert revision_state(admin, got["revision_id"]) == "published"


async def test_recovery_loses_text_holds_the_rendition_and_records_the_page(
    admin, fresh_db, policies, blobs, indexer_pool
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 recovery loses text")
    await drain(lane(indexer_pool, blobs, FakeConverter("incomplete")))
    await drain(main_lane(indexer_pool, blobs))
    ((state, quality, _job),) = renditions(admin, got["document_id"])
    assert state == "degraded" and quality["reasons"] == ["recovery_incomplete"]
    recovery = quality["metrics"]["text_recovery"]
    assert recovery["incomplete_pages"] == [1] and recovery["outcome"] == "not_recovered"
    assert revision_state(admin, got["revision_id"]) == "pending"
    assert chunk_rows(admin, got["document_id"]) == []


async def test_recovery_fails_when_the_text_is_still_unreadable(
    admin, fresh_db, policies, blobs, indexer_pool
):
    fake = FakeConverter("success")
    first = await publish(admin, fresh_db, blobs, indexer_pool, fake, data=b"%PDF-1.7 version one")
    doc = first["document_id"]
    published = admin.execute(
        "SELECT published_revision, active_rendition FROM kh.documents WHERE id = %s", (doc,)).fetchone()
    chunks_before = chunk_rows(admin, doc)
    fake.mode = "not_recovered"
    data = b"%PDF-1.7 version two"
    second = await publish(admin, fresh_db, blobs, indexer_pool, fake, data=data)
    states = [s for s, _q, _j in renditions(admin, doc)]
    assert states == ["passed", "failed"]
    quality = renditions(admin, doc)[1][1]
    assert quality["reasons"] == ["unreadable_text"]
    recovery = quality["metrics"]["text_recovery"]
    assert recovery["outcome"] == "not_recovered" and recovery["pages"] == [1, 2, 3, 4, 5]
    assert admin.execute(
        "SELECT published_revision, active_rendition FROM kh.documents WHERE id = %s", (doc,)
    ).fetchone() == published
    assert chunk_rows(admin, doc) == chunks_before
    assert revision_state(admin, second["revision_id"]) == "pending"
    assert admin.execute("SELECT sha256 FROM kh.document_revisions WHERE id = %s",
                         (second["revision_id"],)).fetchone() == (hashlib.sha256(data).hexdigest(),)


async def test_an_answer_without_ocr_replaced_is_an_old_converter(
    admin, fresh_db, policies, blobs, fake, indexer_pool
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 old converter")
    await drain(lane(indexer_pool, blobs, fake))
    ((_state, quality, _job),) = renditions(admin, got["document_id"])
    assert "text_recovery" not in quality["metrics"]
