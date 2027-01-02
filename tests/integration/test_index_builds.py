"""Index builds: a rendition's chunk file is embedded into kh.staged_chunks beside the active index
(plan 163, 3.3 and 3.7)."""

from __future__ import annotations

import asyncio
import gzip
import json
import uuid

import psycopg
import pytest

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.embed.ollama import EmbeddingUnavailable
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.processing import builds, fingerprints
from knowledge_hub.processing.artifacts import write_artifact
from tests.support.blobs import MemoryBlobStore
from tests.support.pg import FRESH_DB
from tests.support.principals import KH_CONFIG
from tests.support.processed import add_processed_doc
from tests.support.seed import add_policy

pytestmark = pytest.mark.integration


def make_chunks(n: int = 3) -> list[dict]:
    return [
        {
            "text": f"chunk text {i}",
            "embed_text": f"Heading {i}\n\nchunk text {i}",
            "headings": ["Heading", f"Part {i}"],
            "page_from": i + 1,
            "page_to": i + 1,
            "boxes": [[1.0, 2.0, 3.0, 4.0]],
            "table": False,
        }
        for i in range(n)
    ]


class Recording(FakeEmbedder):
    def __init__(self, *, allowed=lambda audience: True):
        super().__init__(1024)
        self.seen: list[str] = []
        self.allowed = allowed

    def may_embed(self, audience):
        return self.allowed(audience)

    async def embed(self, texts):
        self.seen.extend(texts)
        return await super().embed(texts)


class Down(Recording):
    up = False

    async def embed(self, texts):
        if not self.up:
            raise EmbeddingUnavailable("unreachable")
        return await super().embed(texts)


@pytest.fixture
def admin(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        for name in ("all", "hr"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        add_policy(conn, "wf-all", "all")
        add_policy(conn, "wf-hr", "hr")
        yield conn


async def make_doc(admin, indexer_pool, blobs, chunks=None, audience="all"):
    """A published document with an active rendition whose chunk file is stored; identity written."""
    chunks = make_chunks() if chunks is None else chunks
    doc, rendition = add_processed_doc(admin, audience=audience)
    key = f"derived/{doc}/sha/cfg/chunks-{uuid.uuid4().hex}.json.gz"
    ref = await write_artifact(blobs, key, gzip.compress(json.dumps(chunks).encode()), "application/gzip")
    admin.execute(
        "UPDATE kh.renditions SET artifacts = artifacts || %s::jsonb WHERE id = %s",
        (json.dumps({"chunks": ref}), rendition),
    )
    await builds.write_identity(indexer_pool, FakeEmbedder(1024), "fake")
    return doc, rendition, ref


def staged(admin, build_id):
    return admin.execute(
        "SELECT ordinal, text, embedding IS NOT NULL, embedding_model, embed_sha256"
        " FROM kh.staged_chunks WHERE build_id = %s ORDER BY ordinal",
        (build_id,),
    ).fetchall()


def build_row(admin, build_id):
    return admin.execute(
        "SELECT state, embedded, chunks, chunks_sha256, embedding_model, dimension FROM kh.index_builds"
        " WHERE id = %s",
        (build_id,),
    ).fetchone()


def chunk_snapshot(admin, doc):
    return admin.execute(
        "SELECT id, ordinal, text, content_sha, embedding::text, rendition_id FROM kh.chunks"
        " WHERE document_id = %s ORDER BY ordinal",
        (doc,),
    ).fetchall()


async def test_build_stores_exact_rows_and_vectors_and_embeds_the_embed_text(admin, indexer_pool):
    blobs, emb = MemoryBlobStore(), Recording()
    doc, rendition, _ref = await make_doc(admin, indexer_pool, blobs)
    chunks = make_chunks()
    got = await builds.build(indexer_pool, blobs, emb, document_id=doc, rendition_id=rendition)
    assert got is not None and got.state == "ready" and got.embedded is True and got.chunks == 3
    assert emb.seen == [c["embed_text"] for c in chunks]  # one by one, in order
    rows = staged(admin, got.id)
    assert [r[0] for r in rows] == [0, 1, 2]
    assert all(r[2] and r[3] == "fake" for r in rows)
    assert [r[4] for r in rows] == [builds._sha(c["embed_text"]) for c in chunks]
    assert [r[1] for r in rows] == [c["text"] for c in chunks]
    state, embedded, n, digest, model, dim = build_row(admin, got.id)
    assert (state, embedded, n, model, dim) == ("ready", True, 3, "fake", 1024)
    assert digest == fingerprints.chunks_sha256(chunks)
    assert admin.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 3


async def test_a_build_leaves_kh_chunks_unchanged(admin, indexer_pool):
    blobs = MemoryBlobStore()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)
    before = chunk_snapshot(admin, doc)
    assert len(before) == 1
    await builds.build(indexer_pool, blobs, Recording(), document_id=doc, rendition_id=rendition)
    assert chunk_snapshot(admin, doc) == before
    assert admin.execute("SELECT count(*) FROM kh.chunks").fetchone()[0] == 1


async def test_second_call_returns_the_same_build_and_embeds_nothing(admin, indexer_pool):
    blobs, emb = MemoryBlobStore(), Recording()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)
    first = await builds.build(indexer_pool, blobs, emb, document_id=doc, rendition_id=rendition)
    seen = len(emb.seen)
    second = await builds.build(indexer_pool, blobs, emb, document_id=doc, rendition_id=rendition)
    assert second.id == first.id and second.state == "ready"
    assert len(emb.seen) == seen
    assert admin.execute("SELECT count(*) FROM kh.index_builds").fetchone()[0] == 1


async def test_two_concurrent_calls_give_one_build_and_one_set_of_rows(admin, indexer_pool):
    blobs = MemoryBlobStore()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)
    a, b = await asyncio.gather(
        *(builds.build(indexer_pool, blobs, Recording(), document_id=doc, rendition_id=rendition)
          for _ in range(2))
    )
    assert a.id == b.id and a.state == b.state == "ready"
    assert admin.execute("SELECT count(*) FROM kh.index_builds").fetchone()[0] == 1
    assert admin.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 3


async def test_local_only_group_without_provider_is_not_embedded(admin, indexer_pool):
    blobs, emb = MemoryBlobStore(), Recording(allowed=lambda audience: audience != "hr")
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs, audience="hr")
    got = await builds.build(indexer_pool, blobs, emb, document_id=doc, rendition_id=rendition)
    assert got.state == "ready" and got.embedded is False
    assert emb.seen == []
    rows = staged(admin, got.id)
    assert len(rows) == 3 and not any(r[2] for r in rows) and all(r[3] is None for r in rows)
    assert build_row(admin, got.id)[4:] == (None, None)


class Tamper:
    """A trigger on kh.staged_chunks that alters each row right after it is written."""

    def __init__(self, admin, sql):
        self.admin, self.sql = admin, sql

    def __enter__(self):
        self.admin.execute(
            "CREATE FUNCTION kh.test_tamper() RETURNS trigger LANGUAGE plpgsql AS $f$ BEGIN "
            f"{self.sql} RETURN NEW; END $f$"
        )
        self.admin.execute(
            "CREATE TRIGGER test_tamper BEFORE INSERT ON kh.staged_chunks"
            " FOR EACH ROW EXECUTE FUNCTION kh.test_tamper()"
        )

    def __exit__(self, *exc):
        self.admin.execute("DROP TRIGGER test_tamper ON kh.staged_chunks")
        self.admin.execute("DROP FUNCTION kh.test_tamper()")


@pytest.mark.parametrize(
    "sql",
    [
        "NEW.embed_sha256 := repeat('0', 64);",  # a changed row
        "NEW.text := left(NEW.text, 5);",  # a cut string
        "NEW.heading_path := '';",
    ],
)
async def test_a_row_that_differs_from_the_chunk_file_is_index_mismatch(admin, indexer_pool, sql):
    blobs = MemoryBlobStore()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)
    with Tamper(admin, sql), pytest.raises(builds.IndexMismatch) as exc:
        await builds.build(indexer_pool, blobs, Recording(), document_id=doc, rendition_id=rendition)
    assert exc.value.code == "index_mismatch"
    state, *_ = admin.execute("SELECT state FROM kh.index_builds").fetchone()
    assert state == "failed"
    assert admin.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 0
    assert len(chunk_snapshot(admin, doc)) == 1


async def test_a_chunk_file_with_another_hash_than_the_assessed_one_is_index_mismatch(admin, indexer_pool):
    blobs = MemoryBlobStore()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)
    rec = admin.execute("SELECT recognition_id FROM kh.renditions WHERE id = %s", (rendition,)).fetchone()
    assert rec[0] is None
    admin.execute("ALTER TABLE kh.assessments DISABLE TRIGGER USER")
    admin.execute("ALTER TABLE kh.assessments ALTER COLUMN recognition_id DROP NOT NULL")
    admin.execute(
        "INSERT INTO kh.assessments (id, rendition_id, recognition_id, result_id, derivation_id,"
        " chunks_sha256, quality_version, applicable, outcome)"
        " VALUES (gen_random_uuid(), %s, NULL, 'r', 'd', %s, 1, ARRAY['derived'], 'clear')",
        (rendition, "f" * 64),
    )
    with pytest.raises(builds.IndexMismatch):
        await builds.build(indexer_pool, blobs, Recording(), document_id=doc, rendition_id=rendition)
    assert admin.execute("SELECT state FROM kh.index_builds").fetchone()[0] == "failed"
    assert admin.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 0


async def test_a_staged_text_without_an_assessment_never_becomes_ready(admin, indexer_pool):
    """Review finding F11: only a legacy result (no derivation) may build without an assessment."""
    blobs = MemoryBlobStore()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)
    admin.execute("UPDATE kh.renditions SET derivation_id = 'derivation-x' WHERE id = %s", (rendition,))
    with pytest.raises(builds.IndexMismatch, match="without an assessment"):
        await builds.build(indexer_pool, blobs, Recording(), document_id=doc, rendition_id=rendition)
    assert admin.execute("SELECT state FROM kh.index_builds").fetchone()[0] == "failed"
    assert admin.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 0


async def test_a_legacy_result_without_an_assessment_still_builds(admin, indexer_pool):
    blobs = MemoryBlobStore()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)
    row = admin.execute("SELECT derivation_id FROM kh.renditions WHERE id = %s", (rendition,)).fetchone()
    assert row[0] is None
    got = await builds.build(indexer_pool, blobs, Recording(), document_id=doc, rendition_id=rendition)
    assert got is not None and got.state == "ready"


async def test_an_assessment_of_another_derivation_is_index_mismatch(admin, indexer_pool):
    blobs = MemoryBlobStore()
    doc, rendition, ref = await make_doc(admin, indexer_pool, blobs)
    admin.execute("UPDATE kh.renditions SET derivation_id = 'derivation-x' WHERE id = %s", (rendition,))
    admin.execute("ALTER TABLE kh.assessments DISABLE TRIGGER USER")
    admin.execute("ALTER TABLE kh.assessments ALTER COLUMN recognition_id DROP NOT NULL")
    admin.execute(
        "INSERT INTO kh.assessments (id, rendition_id, recognition_id, result_id, derivation_id,"
        " chunks_sha256, quality_version, applicable, outcome)"
        " VALUES (gen_random_uuid(), %s, NULL, 'r', 'derivation-y', %s, 1, ARRAY['derived'], 'clear')",
        (rendition, ref["sha256"]),
    )
    with pytest.raises(builds.IndexMismatch, match="another derivation"):
        await builds.build(indexer_pool, blobs, Recording(), document_id=doc, rendition_id=rendition)
    assert admin.execute("SELECT state FROM kh.index_builds").fetchone()[0] == "failed"


async def test_a_failure_leaves_failed_without_rows_and_a_retry_starts_again(admin, indexer_pool):
    blobs = MemoryBlobStore()
    doc, rendition, ref = await make_doc(admin, indexer_pool, blobs)
    good = blobs.objects[ref["key"]][0]
    blobs.tamper(ref["key"], good + b"x")  # no longer the stored hash
    with pytest.raises(Exception):  # noqa: B017
        await builds.build(indexer_pool, blobs, Recording(), document_id=doc, rendition_id=rendition)
    build_id, state = admin.execute("SELECT id, state FROM kh.index_builds").fetchone()
    assert state == "failed"
    assert admin.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 0
    blobs.tamper(ref["key"], good)
    again = await builds.build(indexer_pool, blobs, Recording(), document_id=doc, rendition_id=rendition)
    assert again.id == str(build_id) and again.state == "ready"
    assert len(staged(admin, str(build_id))) == 3


async def test_outage_leaves_the_build_building_and_recovery_finishes_it(admin, indexer_pool):
    blobs, emb = MemoryBlobStore(), Down()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)
    with pytest.raises(EmbeddingUnavailable):
        await builds.build(indexer_pool, blobs, emb, document_id=doc, rendition_id=rendition)
    build_id, state = admin.execute("SELECT id, state FROM kh.index_builds").fetchone()
    assert state == "building"
    assert admin.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 0
    emb.up = True
    got = await builds.build(indexer_pool, blobs, emb, document_id=doc, rendition_id=rendition)
    assert got.id == str(build_id) and got.state == "ready"
    assert len(staged(admin, str(build_id))) == 3


class Hook(Recording):
    """Runs ``act`` while the texts are being embedded."""

    def __init__(self, act):
        super().__init__()
        self.act = act

    async def embed(self, texts):
        self.act()
        return await super().embed(texts)


async def test_withdrawn_while_embedding_stores_nothing(admin, indexer_pool):
    blobs = MemoryBlobStore()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)
    emb = Hook(lambda: admin.execute("UPDATE kh.documents SET state = 'withdrawn' WHERE id = %s", (doc,)))
    assert await builds.build(indexer_pool, blobs, emb, document_id=doc, rendition_id=rendition) is None
    assert admin.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 0
    assert len(chunk_snapshot(admin, doc)) == 1


async def test_moved_to_another_group_while_embedding_stores_nothing(admin, indexer_pool):
    blobs = MemoryBlobStore()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)
    emb = Hook(lambda: admin.execute("UPDATE kh.documents SET audience = 'hr' WHERE id = %s", (doc,)))
    assert await builds.build(indexer_pool, blobs, emb, document_id=doc, rendition_id=rendition) is None
    assert admin.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 0
    assert admin.execute("SELECT state FROM kh.index_builds").fetchone()[0] == "failed"


async def test_purged_while_embedding_stores_nothing(admin, indexer_pool):
    blobs = MemoryBlobStore()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)

    def purge():
        admin.execute("DELETE FROM kh.chunks WHERE document_id = %s", (doc,))
        admin.execute("DELETE FROM kh.documents WHERE id = %s", (doc,))

    assert await builds.build(
        indexer_pool, blobs, Hook(purge), document_id=doc, rendition_id=rendition
    ) is None
    assert admin.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 0
    assert admin.execute("SELECT count(*) FROM kh.index_builds").fetchone()[0] == 0


async def test_rebuild_from_artifact_builds_the_active_rendition(admin, indexer_pool):
    blobs = MemoryBlobStore()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)
    got = await builds.rebuild_from_artifact(indexer_pool, blobs, Recording(), doc)
    assert got.rendition_id == rendition and got.state == "ready"
    admin.execute("UPDATE kh.documents SET active_rendition = NULL WHERE id = %s", (doc,))
    assert await builds.rebuild_from_artifact(indexer_pool, blobs, Recording(), doc) is None


async def test_empty_chunk_file_gives_an_empty_ready_build(admin, indexer_pool):
    blobs = MemoryBlobStore()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs, chunks=[])
    got = await builds.build(indexer_pool, blobs, Recording(), document_id=doc, rendition_id=rendition)
    assert got.state == "ready" and got.chunks == 0


async def test_build_index_job_builds_and_an_outage_leaves_it_building(admin, indexer_pool):
    blobs, emb = MemoryBlobStore(), Down()
    doc, rendition, _ = await make_doc(admin, indexer_pool, blobs)
    admin.execute("DELETE FROM kh.index_identity")
    admin.execute("DELETE FROM kh.index_jobs")
    job = admin.execute(
        "INSERT INTO kh.index_jobs (kind, payload) VALUES ('build_index', %s::jsonb) RETURNING id",
        (json.dumps({"document_id": doc}),),
    ).fetchone()[0]
    worker = Worker(indexer_pool, None, emb, KH_CONFIG, blobs, embed_provider="fake")
    assert await worker.run_once() is True
    identity = admin.execute(
        "SELECT provider, model, dimension, schema_version FROM kh.index_identity"
    ).fetchone()
    assert identity == ("fake", "fake", 1024, builds.INDEX_SCHEMA_VERSION)
    assert admin.execute("SELECT state, attempts FROM kh.index_jobs WHERE id = %s", (job,)).fetchone() == (
        "queued", 0)
    assert admin.execute("SELECT state FROM kh.index_builds").fetchone()[0] == "building"
    emb.up = True
    admin.execute("UPDATE kh.index_jobs SET run_after = now() WHERE id = %s", (job,))
    assert await worker.run_once() is True
    assert admin.execute("SELECT state FROM kh.index_jobs WHERE id = %s", (job,)).fetchone()[0] == "done"
    # the job ends as plan 163, 3.7 says: the build of the active rendition refreshes the index (p19)
    assert admin.execute("SELECT state, chunks FROM kh.index_builds").fetchone() == ("active", 3)
