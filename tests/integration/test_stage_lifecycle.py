"""Move, withdrawal, group removal and the stage tables (plan 163, 3.3, 3.7 and 3.12; migration 0036)."""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.processing import builds
from knowledge_hub.revisions.object_queue import drain
from tests.integration.test_build_tables import (
    add_build,
    add_staged,
    grant_row,
    insert,
    set_state,
    verification_row,
)
from tests.integration.test_index_builds import Recording, make_doc
from tests.integration.test_stage_tables import add_assessment, add_rendition
from tests.support.blobs import MemoryBlobStore
from tests.support.pg import FRESH_DB
from tests.support.seed import add_policy

pytestmark = pytest.mark.integration

FEED_SUB = "key:feed-1"


def uid() -> str:
    return str(uuid.uuid4())


@pytest.fixture
def admin(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        for name in ("all", "hr"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        add_policy(conn, "wf-all", "all")
        add_policy(conn, "wf-hr", "hr")
        yield conn


# --------------------------------------------------------------------------- helpers shared with the purge


def add_attempt(conn, doc: str, original: str, attempt: int, state: str, artifacts: dict) -> str:
    """A recognition attempt with the files it named; written running, then finished (a trigger freezes
    it)."""
    rid = uid()
    conn.execute(
        "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile,"
        " artifacts) VALUES (%s, %s, %s, 'fp-1', %s, 'native', 'native-standard', %s::jsonb)",
        (rid, doc, original, attempt, json.dumps(artifacts)),
    )
    if state != "running":
        conn.execute(
            "UPDATE kh.recognitions SET state = %s, result_id = %s, finished_at = now() WHERE id = %s",
            (state, f"res-{rid}", rid),
        )
    return rid


async def add_stages(conn, blobs, doc: str, original: str, *, enhancement: str = "queued",
                     lease: bool = False) -> dict:
    """Every stage row a document can have, with stored files: a succeeded attempt and its rendition
    (assessment, a ready build with staged rows and a grant, a building build with a staged row), an
    abandoned attempt that named a file, a partial attempt whose file no row names, an enhancement, a
    promotion and a verification with content hashes, and a waiting build_index job."""
    prefix = f"derived/{doc}"
    files = {
        "native": f"{prefix}/recognitions/a0/native.json.gz",
        "abandoned": f"{prefix}/recognitions/a1/page-1.json",
        "partial": f"{prefix}/recognitions/a2/page-1.json",
    }
    good = add_attempt(conn, doc, original, 0, "succeeded", {"document": {"key": files["native"]}})
    abandoned = add_attempt(conn, doc, original, 1, "abandoned", {"pages": [{"key": files["abandoned"]}]})
    partial = add_attempt(conn, doc, original, 2, "partial", {})
    rendition = add_rendition(conn, doc, original, good)
    for key in json.loads(conn.execute("SELECT artifacts::text FROM kh.renditions WHERE id = %s",
                                       (rendition,)).fetchone()[0]).values():
        files[key["key"]] = key["key"]
    for key in files.values():
        await blobs.put(key, b"confidential", "application/octet-stream")
    assessment = add_assessment(conn, rendition)
    ready = add_build(conn, doc, rendition)
    for n in range(2):
        add_staged(conn, doc, ready, n)
    set_state(conn, ready, "ready")
    conn.execute(*insert("candidate_grants", {**grant_row(ready), "expires_at": "2099-01-01"}))
    building = add_build(conn, doc, rendition, fingerprint="ix-2")
    add_staged(conn, doc, building, 0)
    conn.execute(
        "INSERT INTO kh.enhancements (document_id, sha256, fingerprint, requested_by, state, lease_until,"
        " lease_token) VALUES (%s, %s, 'fp-vlm', 'pat@example.test', %s,"
        " CASE WHEN %s THEN now() + interval '10 minutes' END, CASE WHEN %s THEN gen_random_uuid() END)",
        (doc, original, enhancement, lease, lease),
    )
    conn.execute(*insert("promotions", {
        "id": uid(), "document_id": doc, "action": "reject", "person": "pat@example.test",
        "evidence": json.dumps({"excerpt": "confidential"}), "sha256": original, "fingerprint": "fp-vlm",
        "derivation_id": "der-x", "reason": "the table is wrong", "to_rendition": rendition,
    }))
    conn.execute(*insert("verifications", verification_row(doc, rendition_id=rendition)))
    conn.execute("INSERT INTO kh.index_jobs (kind, payload) VALUES ('build_index', %s::jsonb)",
                 (json.dumps({"document_id": doc, "rendition_id": rendition}),))
    return {"recognitions": [good, abandoned, partial], "rendition": rendition, "assessment": assessment,
            "builds": [ready, building], "files": sorted(files.values())}


def stage_counts(conn, doc: str) -> dict[str, int]:
    """Rows of the document in each table of plan 163 that holds rows per document."""
    one = lambda sql: conn.execute(sql, (doc,)).fetchone()[0]  # noqa: E731
    return {
        "recognitions": one("SELECT count(*) FROM kh.recognitions WHERE document_id = %s"),
        "renditions": one("SELECT count(*) FROM kh.renditions WHERE document_id = %s"),
        "assessments": one("SELECT count(*) FROM kh.assessments a JOIN kh.recognitions g"
                           " ON g.id = a.recognition_id WHERE g.document_id = %s"),
        "index_builds": one("SELECT count(*) FROM kh.index_builds WHERE document_id = %s"),
        "staged_chunks": one("SELECT count(*) FROM kh.staged_chunks WHERE document_id = %s"),
        "candidate_grants": one("SELECT count(*) FROM kh.candidate_grants c JOIN kh.index_builds b"
                                " ON b.id = c.build_id WHERE b.document_id = %s"),
        "enhancements": one("SELECT count(*) FROM kh.enhancements WHERE document_id = %s"),
        "verifications": one("SELECT count(*) FROM kh.verifications WHERE document_id = %s"),
        "build_jobs": one("SELECT count(*) FROM kh.index_jobs WHERE kind = 'build_index'"
                          " AND payload ->> 'document_id' = %s::text"),
        "chunks": one("SELECT count(*) FROM kh.chunks WHERE document_id = %s"),
    }


def objects_of(blobs, doc: str) -> list[str]:
    return sorted(k for k in blobs.objects if str(doc) in k)


def sha_of(conn, rendition: str) -> str:
    return conn.execute("SELECT sha256 FROM kh.renditions WHERE id = %s", (rendition,)).fetchone()[0]


def feed_withdraw(cluster, admin, doc: str) -> int:
    """kh.withdraw_source_documents as a hub key of the document's own policy."""
    add_policy(admin, "feed-docs", "all", kind="document", sources=["seed"])
    admin.execute("UPDATE kh.documents SET policy = 'feed-docs' WHERE id = %s", (doc,))
    ref = admin.execute("SELECT source_ref FROM kh.documents WHERE id = %s", (doc,)).fetchone()[0]
    with psycopg.connect(cluster.dsn("kh_app", FRESH_DB), autocommit=True) as conn:
        conn.execute(
            "SELECT set_config('kh.audiences', 'all', false),"
            " set_config('kh.principal_type', 'n8n_workflow', false),"
            " set_config('kh.sub', %s, false), set_config('kh.policy', 'feed-docs', false)",
            (FEED_SUB,),
        )
        return conn.execute("SELECT kh.withdraw_source_documents('seed', ARRAY[%s])", (ref,)).fetchone()[0]


def admin_withdraw(cluster, doc: str) -> int:
    with psycopg.connect(cluster.dsn("kh_migrator", FRESH_DB), autocommit=True) as conn:
        return conn.execute("SELECT kh.admin_withdraw_documents(ARRAY[%s]::uuid[])", (doc,)).fetchone()[0]


def admin_purge(cluster, doc: str) -> int:
    with psycopg.connect(cluster.dsn("kh_migrator", FRESH_DB), autocommit=True) as conn:
        return conn.execute("SELECT kh.admin_purge_documents(ARRAY[%s]::uuid[])", (doc,)).fetchone()[0]


def move(cluster, doc: str, to: str = "hr") -> str:
    with psycopg.connect(cluster.dsn("kh_migrator", FRESH_DB), autocommit=True) as conn:
        return conn.execute("SELECT kh.move_document(%s, 'all', %s, false, false)", (doc, to)).fetchone()[0]


class Hooked(Recording):
    """An embedder that runs ``hook`` once while it embeds: after the build began, before rows are
    stored."""

    def __init__(self, hook):
        super().__init__()
        self.hook = hook

    async def embed(self, texts):
        if self.hook is not None:
            hook, self.hook = self.hook, None
            hook()
        return await super().embed(texts)


# --------------------------------------------------------------------------- withdrawal


@pytest.mark.parametrize("who", ["feed", "administrator"])
async def test_a_withdrawal_deletes_every_build_and_cancels_the_open_enhancement(admin, fresh_db, who):
    blobs = MemoryBlobStore()
    doc, active = add_processed_doc_with_build(admin)
    got = await add_stages(admin, blobs, doc, sha_of(admin, active), enhancement="running", lease=True)
    admin.execute("INSERT INTO kh.index_jobs (kind, payload, state, attempts, lease_until)"
                  " VALUES ('build_index', %s::jsonb, 'running', 1, now() + interval '10 minutes')",
                  (json.dumps({"document_id": doc, "rendition_id": got["rendition"]}),))
    before = stage_counts(admin, doc)
    assert (before["index_builds"], before["staged_chunks"], before["candidate_grants"]) == (3, 4, 1)
    n = feed_withdraw(fresh_db, admin, doc) if who == "feed" else admin_withdraw(fresh_db, doc)
    assert n == 1
    after = stage_counts(admin, doc)
    # every build goes, the active one included, with its staged rows and grants; the chunks go too
    assert (after["index_builds"], after["staged_chunks"], after["candidate_grants"], after["chunks"]) == (
        0, 0, 0, 0)
    # the waiting build_index job goes; the running one ends on its own (it finds the document withdrawn)
    assert admin.execute("SELECT state FROM kh.index_jobs WHERE kind = 'build_index'").fetchall() == [
        ("running",)]
    # the enhancement is cancelled and keeps its lease, so a purge waits for it
    assert admin.execute("SELECT state, reason, lease_until > now(), lease_token IS NOT NULL"
                         " FROM kh.enhancements WHERE document_id = %s", (doc,)).fetchall() == [
        ("cancelled", "withdrawn", True, True)]
    # a withdrawal is not a purge: the results and their history stay until then
    for table in ("recognitions", "renditions", "assessments", "verifications"):
        assert after[table] == before[table], table
    assert objects_of(blobs, doc) == sorted(got["files"])


async def test_a_withdrawal_leaves_other_documents_alone(admin, fresh_db):
    blobs = MemoryBlobStore()
    doc, active = add_processed_doc_with_build(admin)
    other, other_active = add_processed_doc_with_build(admin)
    await add_stages(admin, blobs, other, sha_of(admin, other_active))
    before = stage_counts(admin, other)
    assert admin_withdraw(fresh_db, doc) == 1
    assert stage_counts(admin, other) == before
    assert admin.execute("SELECT state FROM kh.enhancements WHERE document_id = %s", (other,)).fetchall() == [
        ("queued",)]


def add_processed_doc_with_build(admin, audience: str = "all") -> tuple[str, str]:
    """A published document whose active rendition has an active build of one staged row."""
    from tests.support.processed import add_processed_doc

    doc, rendition = add_processed_doc(admin, audience=audience)
    build = add_build(admin, doc, rendition)
    add_staged(admin, doc, build, 0)
    set_state(admin, build, "ready")
    set_state(admin, build, "active")
    return doc, rendition


# --------------------------------------------------------------------------- move


async def test_a_move_deletes_every_build_cancels_enhancements_and_queues_a_build(
    admin, fresh_db, indexer_pool
):
    blobs = MemoryBlobStore()
    doc, rendition, _ref = await make_doc(admin, indexer_pool, blobs)
    first = await builds.build_index(indexer_pool, blobs, FakeEmbedder(1024), document_id=doc,
                                     rendition_id=rendition)
    assert first["action"] == "refreshed"
    got = await add_stages(admin, blobs, doc, sha_of(admin, rendition), enhancement="waiting_runtime")
    admin.execute("DELETE FROM kh.index_jobs")
    assert move(fresh_db, doc) == "all"
    counts = stage_counts(admin, doc)
    assert (counts["index_builds"], counts["staged_chunks"], counts["candidate_grants"]) == (0, 0, 0)
    assert admin.execute("SELECT state, reason FROM kh.enhancements WHERE document_id = %s", (doc,)
                         ).fetchall() == [("cancelled", "moved")]
    # the moved chunks stay, relabelled, until the new build is active
    assert {r[0] for r in admin.execute("SELECT audience FROM kh.chunks WHERE document_id = %s",
                                        (doc,)).fetchall()} == {"hr"}
    jobs = admin.execute("SELECT kind, payload FROM kh.index_jobs").fetchall()
    assert jobs == [("build_index", {"document_id": doc, "rendition_id": rendition})]
    # a second move back does not queue a second job for the same rendition
    with psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB), autocommit=True) as conn:
        conn.execute("SELECT kh.move_document(%s, 'hr', 'all', false, false)", (doc,))
    assert admin.execute("SELECT count(*) FROM kh.index_jobs").fetchone() == (1,)
    admin.execute("SELECT kh.move_document(%s, 'all', 'hr')", (doc,))
    done = await builds.build_index(indexer_pool, blobs, FakeEmbedder(1024), **jobs[0][1])
    assert done["action"] == "refreshed"
    assert admin.execute("SELECT state, audience FROM kh.index_builds WHERE document_id = %s", (doc,)
                         ).fetchall() == [("active", "hr")]
    assert {r[0] for r in admin.execute("SELECT audience FROM kh.chunks WHERE document_id = %s",
                                        (doc,)).fetchall()} == {"hr"}
    assert got["recognitions"]  # the results themselves stay


async def test_a_move_during_a_build_stores_nothing_and_the_queued_build_follows(
    admin, fresh_db, indexer_pool
):
    blobs = MemoryBlobStore()
    doc, rendition, _ref = await make_doc(admin, indexer_pool, blobs)
    admin.execute("DELETE FROM kh.index_jobs")
    embedder = Hooked(lambda: move(fresh_db, doc))
    assert await builds.build(indexer_pool, blobs, embedder, document_id=doc, rendition_id=rendition) is None
    assert stage_counts(admin, doc)["staged_chunks"] == 0
    assert stage_counts(admin, doc)["index_builds"] == 0
    ((payload,),) = admin.execute("SELECT payload FROM kh.index_jobs WHERE kind = 'build_index'").fetchall()
    done = await builds.build_index(indexer_pool, blobs, FakeEmbedder(1024), **payload)
    assert done["action"] == "refreshed"
    assert admin.execute("SELECT state, audience FROM kh.index_builds WHERE document_id = %s", (doc,)
                         ).fetchall() == [("active", "hr")]
    assert {r[0] for r in admin.execute("SELECT audience FROM kh.chunks WHERE document_id = %s",
                                        (doc,)).fetchall()} == {"hr"}


def test_a_move_of_a_text_that_was_never_converted_queues_index_document(admin, fresh_db):
    from tests.support.seed import add_doc

    doc = add_doc(admin)
    rev = admin.execute("SELECT published_revision FROM kh.documents WHERE id = %s", (doc,)).fetchone()[0]
    assert move(fresh_db, doc) == "all"
    assert admin.execute("SELECT kind, payload ->> 'revision_id' FROM kh.index_jobs").fetchall() == [
        ("index_document", str(rev))]


# ------------------------------------------------------------------- withdrawal or purge during a build


@pytest.mark.parametrize("purge", [False, True], ids=["withdrawal", "purge"])
async def test_a_withdrawal_or_purge_while_build_index_embeds_leaves_no_row(
    admin, fresh_db, indexer_pool, purge
):
    blobs = MemoryBlobStore()
    doc, rendition, _ref = await make_doc(admin, indexer_pool, blobs)

    def gone():
        assert admin_withdraw(fresh_db, doc) == 1
        if purge:
            assert admin_purge(fresh_db, doc) == 1

    out = await builds.build_index(indexer_pool, blobs, Hooked(gone), document_id=doc, rendition_id=rendition)
    assert out == {"action": "none"}
    counts = stage_counts(admin, doc)
    assert (counts["staged_chunks"], counts["chunks"], counts["index_builds"]) == (0, 0, 0)
    assert admin.execute("SELECT count(*) FROM kh.staged_chunks").fetchone() == (0,)
    assert admin.execute("SELECT count(*) FROM kh.chunks WHERE document_id = %s", (doc,)).fetchone() == (0,)


# --------------------------------------------------------------------------- group removal


async def test_group_removal_deletes_every_stage_row_and_object(admin, fresh_db, indexer_pool):
    blobs = MemoryBlobStore()
    doc, active = add_processed_doc_with_build(admin, audience="hr")
    keep, keep_active = add_processed_doc_with_build(admin)
    await add_stages(admin, blobs, doc, sha_of(admin, active))
    await add_stages(admin, blobs, keep, sha_of(admin, keep_active))
    kept = stage_counts(admin, keep)
    kept_files = objects_of(blobs, keep)
    with psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB), autocommit=True) as conn:
        conn.execute("DELETE FROM kh.documents WHERE audience = 'hr'")  # what kh group remove does
    counts = stage_counts(admin, doc)
    assert {k: v for k, v in counts.items() if k != "build_jobs"} == dict.fromkeys(
        (k for k in counts if k != "build_jobs"), 0)
    q = "SELECT count(*) FROM kh.promotions WHERE document_id = %s"
    assert admin.execute(q, (doc,)).fetchone() == (0,)
    result = await drain(indexer_pool, blobs)
    assert result.failed == 0
    assert objects_of(blobs, doc) == []
    assert objects_of(blobs, keep) == kept_files and stage_counts(admin, keep) == kept


# --------------------------------------------------------------------------- the append-only guard


async def test_only_a_purged_document_loses_the_content_of_its_promotions_and_its_verifications(admin):
    blobs = MemoryBlobStore()
    doc, active = add_processed_doc_with_build(admin)
    await add_stages(admin, blobs, doc, sha_of(admin, active))
    scrub = ("UPDATE kh.promotions SET evidence = '{}', reason = NULL, sha256 = NULL, derivation_id = NULL"
             " WHERE document_id = %s")

    def state_of(query):
        try:
            with admin.transaction():
                admin.execute(query, (doc,))
                raise psycopg.errors.QueryCanceled
        except psycopg.errors.QueryCanceled:
            return None
        except psycopg.Error as exc:
            return exc.sqlstate

    assert state_of(scrub) == "P0K14"
    assert state_of("DELETE FROM kh.verifications WHERE document_id = %s") == "P0K14"
    admin.execute("UPDATE kh.documents SET state = 'withdrawn', withdrawn_at = now(), purged_at = now()"
                  " WHERE id = %s", (doc,))
    assert state_of(scrub) is None
    assert state_of("DELETE FROM kh.verifications WHERE document_id = %s") is None
    # anything else stays append-only
    for change in ("person = 'someone@example.test'", "action = 'promote'", "fingerprint = NULL"):
        assert state_of(f"UPDATE kh.promotions SET {change} WHERE document_id = %s") == "P0K14", change
    assert state_of("DELETE FROM kh.promotions WHERE document_id = %s") == "P0K14"
