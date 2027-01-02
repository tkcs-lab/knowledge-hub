"""Migration 0035 and the worker: a text and its index are published in one transaction (plan 163, 3.7).

Scenarios: "Search during a change", "Embedding is unavailable", "Approval waits for the index" (here at
the definer, in test_rest_reviews.py through the review API), "Withdrawal during indexing", a metadata-only
approval and a restored authority that reuse the active build, and parallel activations, an approval and a
move without a deadlock.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid

import psycopg
import pytest

import tests.integration.test_process_revision as tp
import tests.integration.test_rendition_definers as rd
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.embed.ollama import EmbeddingUnavailable
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.processing import builds
from knowledge_hub.search.sql import SearchFilters, build_search_query
from tests.integration.test_publish_definers import BOSS, error_of, key_conn, review_conn
from tests.integration.test_submit_definer import submit
from tests.support.pg import FRESH_DB
from tests.support.principals import KH_CONFIG
from tests.support.processed import add_ready_build

pytestmark = pytest.mark.integration

admin = rd.admin
policies = rd.policies
blobs = tp.blobs
fake = tp.fake

PDF = "application/pdf"
CHECKED = json.dumps({"metrics": {"text_integrity": {"gate": 1}}})
PARTS = 4  # chunks per version in the switching test


# --------------------------------------------------------------------------- helpers


def add_version(admin, doc: str, data: bytes, tag: str, parts: int = PARTS) -> str:
    """A passed and checked rendition of ``data`` with a ready build of ``parts`` chunks that name ``tag``."""
    rid = str(uuid.uuid4())
    admin.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, quality,"
        " artifacts, finished_at) VALUES (%s, %s, %s, %s, 'docling', 'passed', %s::jsonb, '{}', now())",
        (rid, doc, hashlib.sha256(data).hexdigest(), uuid.uuid4().hex, CHECKED),
    )
    add_ready_build(admin, doc, rid, texts=tuple(f"alpha {tag} part{k}" for k in range(parts)))
    return rid


def app_conn(cluster, audiences: str = "all"):
    conn = psycopg.connect(cluster.dsn("kh_app", FRESH_DB), autocommit=True)
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false),"
        " set_config('kh.principal_type', 'claude_client', false),"
        " set_config('kh.sub', 'u:alice@example.test', false), set_config('kh.policy', '', false)",
        (audiences,),
    )
    return conn


def search_hits(conn, query: str) -> list[tuple]:
    """(document, rendition, text) of each hit of the hub's search statement, as kh_app."""
    authorities = [a for (a,) in conn.execute("SELECT name FROM kh.authority").fetchall()]
    sql, params = build_search_query(
        SearchFilters(query=query, query_vector=None, embedding_model=FakeEmbedder.model,
                      authorities=authorities)
    )
    rows = conn.execute(sql, params).fetchall()
    cols = [c.name for c in conn.cursor().execute(sql, params).description]
    out = []
    for row in rows:
        hit = dict(zip(cols, row, strict=True))
        if hit["id"] is not None:
            out.append((str(hit["document_id"]), str(hit["rendition_id"]), hit["text"]))
    return out


def chunks_of(admin, doc: str) -> list[tuple]:
    return admin.execute(
        "SELECT revision_id::text, rendition_id::text, text, authority, audience FROM kh.chunks"
        " WHERE document_id = %s ORDER BY ordinal", (doc,)).fetchall()


def doc_state(admin, doc: str) -> tuple:
    return admin.execute(
        "SELECT state, published_revision::text, active_rendition::text, audience FROM kh.documents"
        " WHERE id = %s", (doc,)).fetchone()


def active_build(admin, doc: str) -> str | None:
    row = admin.execute("SELECT id::text FROM kh.index_builds WHERE document_id = %s AND state = 'active'",
                        (doc,)).fetchone()
    return None if row is None else row[0]


def build_jobs(admin, rendition: str) -> list[str]:
    return [s for (s,) in admin.execute(
        "SELECT state FROM kh.index_jobs WHERE kind = 'build_index' AND payload ->> 'rendition_id' = %s",
        (rendition,)).fetchall()]


def published_doc(admin, cluster, data: bytes, tag: str, policy: str = "auto",
                  ref: str = "drive:specs/p") -> tuple[str, str, str]:
    """A document published by kh.rendition_ready; returns (document, revision, rendition)."""
    got = rd.submit_pdf(admin, cluster, policy, data, ref=ref)
    rendition = add_version(admin, got["document_id"], data, tag)
    if policy == "auto":
        assert rd.ready(cluster, rendition)["action"] == "published"
    else:
        with review_conn(cluster) as review:
            review.execute("SELECT kh.publish_revision(%s, %s, '', %s, false)",
                           (got["revision_id"], rd.digest_of(admin, got["revision_id"]), rendition))
    return got["document_id"], got["revision_id"], rendition


# --------------------------------------------------------------------------- Search during a change


def test_search_during_a_change_sees_one_text(admin, fresh_db, policies):
    """200 searches and reads in threads during 20 switches: each sees all chunks of exactly one text."""
    data = b"%PDF switching"
    doc, rev, first = published_doc(admin, fresh_db, data, "v0")
    tags = {first: "v0"}
    errors: list[str] = []
    done = {"search": 0, "read": 0}
    lock = threading.Lock()
    stop = threading.Event()

    def reader(kind: str) -> None:
        with app_conn(fresh_db) as conn:
            while not stop.is_set():
                try:
                    if kind == "search":
                        hits = [h for h in search_hits(conn, "alpha") if h[0] == doc]
                        if len(hits) != 1:
                            raise AssertionError(f"search saw {len(hits)} hits")
                        _doc, rendition, text = hits[0]
                        if tags.get(rendition) is None or tags[rendition] not in text:
                            raise AssertionError(f"hit {text!r} of {rendition}")
                    else:
                        # one statement, one snapshot: the published text and its chunks
                        pub, rows = conn.execute(
                            "SELECT kh.published_revision(%s), (SELECT array_agg(ARRAY[rendition_id::text,"
                            " text] ORDER BY ordinal) FROM kh.chunks WHERE document_id = %s)",
                            (doc, doc)).fetchone()
                        active = pub["rendition"]["id"]
                        if pub["index_ready"] is not True or not rows or len(rows) != PARTS:
                            raise AssertionError(f"read saw {len(rows or [])} chunks")
                        if {r[0] for r in rows} != {active} or any(tags[active] not in r[1] for r in rows):
                            raise AssertionError(f"read saw a mix: {rows}")
                except AssertionError as exc:
                    errors.append(f"{kind}: {exc}")
                with lock:
                    done[kind] += 1

    threads = [threading.Thread(target=reader, args=(k,)) for k in ("search", "read") * 2]
    for t in threads:
        t.start()
    try:
        while sum(done.values()) < 8:  # the readers are running before the first switch
            time.sleep(0.01)
        at_start = sum(done.values())
        for i in range(1, 21):
            rendition = add_version(admin, doc, data, f"v{i}")
            tags[rendition] = f"v{i}"
            assert rd.ready(fresh_db, rendition) == {"action": "activated", "revision": rev}
            time.sleep(0.02)
        during = sum(done.values()) - at_start
        deadline = time.monotonic() + 60
        while sum(done.values()) < 200 and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        stop.set()
        for t in threads:
            t.join()
    assert sum(done.values()) >= 200 and min(done.values()) > 0
    assert during >= 20, during  # searches and reads ran while the text switched
    assert errors == []
    assert {r[2] for r in chunks_of(admin, doc)} == {f"alpha v20 part{k}" for k in range(PARTS)}
    assert admin.execute("SELECT count(*) FROM kh.index_builds WHERE document_id = %s AND state = 'retired'",
                         (doc,)).fetchone() == (20,)


# --------------------------------------------------------------------------- Approval waits for the index


def test_approval_waits_for_the_index(admin, fresh_db, policies):
    data = b"%PDF approval"
    doc, rev, old = published_doc(admin, fresh_db, data, "old", policy="manual")
    before = chunks_of(admin, doc)
    update = rd.submit_pdf(admin, fresh_db, "manual", b"%PDF approval v2")
    new = rd.add_rendition(admin, doc, b"%PDF approval v2", "passed")
    admin.execute("DELETE FROM kh.index_builds WHERE rendition_id = %s", (new,))
    dig = rd.digest_of(admin, update["revision_id"])
    with review_conn(fresh_db) as review:
        view = review.execute("SELECT kh.revision_view(%s)", (update["revision_id"],)).fetchone()[0]
        assert view["index_ready"] is False and view["assessment"] == "not_assessed"
        assert view["hold_reason"] is None and view["candidate"] is None
        assert error_of(lambda: review.execute("SELECT kh.publish_revision(%s, %s, '', %s, false)",
                                               (update["revision_id"], dig, new)))[0] == "P0K17"
        # nothing changed: the published text and its index stay
        assert rd.revision(admin, update["revision_id"])[0] == "pending"
        assert doc_state(admin, doc)[1:3] == (rev, old) and chunks_of(admin, doc) == before
        # the person asks for the build; a second request queues nothing more
        assert review.execute("SELECT kh.request_index_build(%s, %s)",
                              (update["revision_id"], new)).fetchone() == (True,)
        assert review.execute("SELECT kh.request_index_build(%s, %s)",
                              (update["revision_id"], new)).fetchone() == (False,)
    assert build_jobs(admin, new) == ["queued"]
    with review_conn(fresh_db, sub="u:stranger@example.test") as other:
        assert error_of(lambda: other.execute("SELECT kh.request_index_build(%s, %s)",
                                              (update["revision_id"], new)))[0] == "P0K13"
    add_ready_build(admin, doc, new, texts=("the approved text",))
    with review_conn(fresh_db) as review:
        assert review.execute("SELECT kh.revision_view(%s)", (update["revision_id"],)).fetchone()[0][
            "index_ready"] is True
        review.execute("SELECT kh.publish_revision(%s, %s, '', %s, false)", (update["revision_id"], dig, new))
    assert doc_state(admin, doc)[1:3] == (update["revision_id"], new)
    assert [(r[0], r[1], r[2]) for r in chunks_of(admin, doc)] == [
        (update["revision_id"], new, "the approved text")]


def test_rendition_ready_waits_for_the_index_and_queues_one_build(admin, fresh_db, policies):
    data = b"%PDF awaiting"
    got = rd.submit_pdf(admin, fresh_db, "auto", data)
    rendition = rd.add_rendition(admin, got["document_id"], data)
    admin.execute("DELETE FROM kh.index_builds WHERE rendition_id = %s", (rendition,))
    assert rd.ready(fresh_db, rendition) == {"action": "awaiting_index", "revision": got["revision_id"]}
    assert rd.ready(fresh_db, rendition)["action"] == "awaiting_index"
    assert build_jobs(admin, rendition) == ["queued"]
    assert rd.revision(admin, got["revision_id"])[0] == "pending"
    assert chunks_of(admin, got["document_id"]) == []
    # a build of another group or of another index identity does not fit
    add_ready_build(admin, got["document_id"], rendition, audience="hr")
    assert rd.ready(fresh_db, rendition)["action"] == "awaiting_index"
    add_ready_build(admin, got["document_id"], rendition, texts=("fits",))
    assert rd.ready(fresh_db, rendition)["action"] == "published"
    assert [r[2] for r in chunks_of(admin, got["document_id"])] == ["fits"]


def test_an_enhanced_rendition_publishes_only_as_the_active_one(admin, fresh_db, policies):
    data = b"%PDF enhanced"
    got = rd.submit_pdf(admin, fresh_db, "manual", data)
    doc = got["document_id"]
    rendition = rd.add_rendition(admin, doc, data)
    admin.execute("SET session_replication_role = replica")  # the origin is set by a trigger only
    try:
        admin.execute("UPDATE kh.renditions SET origin = 'enhanced' WHERE id = %s", (rendition,))
    finally:
        admin.execute("SET session_replication_role = origin")
    assert rd.ready(fresh_db, rendition) == {"action": "none"}
    with review_conn(fresh_db) as review:
        view = review.execute("SELECT kh.revision_view(%s)", (got["revision_id"],)).fetchone()[0]
        assert view["processing"] is None
        assert error_of(lambda: review.execute(
            "SELECT kh.publish_revision(%s, %s, '', %s, false)",
            (got["revision_id"], rd.digest_of(admin, got["revision_id"]), rendition)))[0] == "P0K15"


# --------------------------------------------------------------------------- reuse of the active build


def test_a_restored_authority_reuses_the_active_build(admin, fresh_db, policies):
    with key_conn(fresh_db, "reduced") as key:
        assert submit(key, ref="drive:specs/r", policy="reduced", body="v1")["state"] == "published"
    data = b"%PDF restore"
    got = rd.submit_pdf(admin, fresh_db, "reduced", data, ref="drive:specs/r")
    doc = got["document_id"]
    rendition = add_version(admin, doc, data, "restore", parts=2)
    done = rd.ready(fresh_db, rendition)
    assert done["action"] == "published"
    build = active_build(admin, doc)
    assert {(r[0], r[3]) for r in chunks_of(admin, doc)} == {(got["revision_id"], "unverified")}
    restore = done["restore_revision_id"]
    with review_conn(fresh_db) as review:
        view = review.execute("SELECT kh.revision_view(%s)", (restore,)).fetchone()[0]
        assert view["processing"]["rendition"] == rendition and view["index_ready"] is True
        review.execute("SELECT kh.publish_revision(%s, %s, '', %s, false)",
                       (restore, rd.digest_of(admin, restore), rendition))
    assert doc_state(admin, doc)[1:3] == (restore, rendition)
    assert active_build(admin, doc) == build
    assert [(r[0], r[1], r[3]) for r in chunks_of(admin, doc)] == [(restore, rendition, "reference")] * 2
    assert admin.execute("SELECT count(*) FROM kh.index_builds WHERE document_id = %s",
                         (doc,)).fetchone() == (1,)


async def test_a_metadata_only_approval_reuses_the_active_rendition(
    admin, fresh_db, policies, blobs, fake, indexer_pool
):
    got = await tp.publish(admin, fresh_db, blobs, indexer_pool, fake)
    doc = got["document_id"]
    rendition, build = doc_state(admin, doc)[2], active_build(admin, doc)
    old_chunks = chunks_of(admin, doc)
    assert old_chunks and len(fake.calls) == 1
    # the converter changed since: a metadata-only revision still converts nothing
    fake.info = {**fake.info, "docling": "9.9.9"}
    update = tp.submit_pdf(admin, fresh_db, b"%PDF-1.7 e2e", title="A new title")
    assert update["document_id"] == doc and update["state"] == "pending"
    assert await tp.drain(tp.lane(indexer_pool, blobs, fake)) == 1
    assert len(fake.calls) == 1
    assert doc_state(admin, doc)[1:3] == (update["revision_id"], rendition)
    assert active_build(admin, doc) == build
    assert [(r[0], r[1], r[2]) for r in chunks_of(admin, doc)] == [
        (update["revision_id"], rendition, r[2]) for r in old_chunks]
    title = admin.execute("SELECT title FROM kh.documents WHERE id = %s", (doc,)).fetchone()
    assert title == ("A new title",)


# --------------------------------------------------------------------------- Embedding is unavailable


class DownEmbedder(FakeEmbedder):
    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise EmbeddingUnavailable("the embedding service is down")


async def test_embedding_is_unavailable_keeps_the_old_text(
    admin, fresh_db, policies, blobs, fake, indexer_pool
):
    got = await tp.publish(admin, fresh_db, blobs, indexer_pool, fake)
    doc, rev = got["document_id"], got["revision_id"]
    _state, _pub, old, _aud = doc_state(admin, doc)
    old_chunks = chunks_of(admin, doc)
    update = tp.submit_pdf(admin, fresh_db, b"%PDF-1.7 e2e update")
    down = Worker(indexer_pool, None, DownEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                  kinds=("process_revision",), converter=fake.client(), processing_config=tp.CFG)
    assert await tp.drain(down) == 1
    (new,) = [str(r) for (r,) in admin.execute(
        "SELECT id FROM kh.renditions WHERE document_id = %s AND id <> %s", (doc, old)).fetchall()]
    # the conversion is finished and kept; the publication waits for the index
    assert admin.execute("SELECT state FROM kh.renditions WHERE id = %s", (new,)).fetchone() == ("passed",)
    assert admin.execute("SELECT state FROM kh.index_builds WHERE rendition_id = %s",
                         (new,)).fetchall() == [("building",)]
    assert rd.revision(admin, update["revision_id"])[0] == "pending"
    assert doc_state(admin, doc)[1:3] == (rev, old) and chunks_of(admin, doc) == old_chunks
    with app_conn(fresh_db) as app:
        assert {h[1] for h in search_hits(app, "leltárt") if h[0] == doc} == {old}
    assert build_jobs(admin, new) == ["queued"]
    # the build job waits for the service without using its attempts
    index_lane = Worker(indexer_pool, None, DownEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                        kinds=("build_index",))
    assert await index_lane.run_once() is True
    assert admin.execute("SELECT state, attempts FROM kh.index_jobs WHERE kind = 'build_index'"
                         " AND payload ->> 'rendition_id' = %s", (new,)).fetchone() == ("queued", 0)
    assert doc_state(admin, doc)[1:3] == (rev, old) and chunks_of(admin, doc) == old_chunks
    # the service is back: the build publishes the update and its index together
    admin.execute("UPDATE kh.index_jobs SET run_after = now() WHERE kind = 'build_index'")
    up = Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                kinds=("build_index",))
    assert await tp.drain(up) == 1
    assert doc_state(admin, doc)[1:3] == (update["revision_id"], new)
    assert {(r[0], r[1]) for r in chunks_of(admin, doc)} == {(update["revision_id"], new)}
    with app_conn(fresh_db) as app:
        assert {h[1] for h in search_hits(app, "leltárt") if h[0] == doc} == {new}


# --------------------------------------------------------------------------- Withdrawal during indexing


def withdraw(cluster, who: str, doc: str, ref: str) -> None:
    if who == "feed":
        with rd.policy_key(cluster, "auto") as key:
            assert key.execute("SELECT kh.withdraw_source_documents('drive', ARRAY[%s])",
                               (ref,)).fetchone() == (1,)
    else:
        with psycopg.connect(cluster.dsn("kh_migrator", FRESH_DB), autocommit=True) as mig:
            assert mig.execute("SELECT kh.admin_withdraw_documents(ARRAY[%s]::uuid[])",
                               (doc,)).fetchone() == (1,)


@pytest.mark.parametrize("who", ["feed", "admin"])
async def test_withdrawal_during_indexing_of_an_update(
    admin, fresh_db, policies, blobs, fake, indexer_pool, monkeypatch, who
):
    """The build of an update is ready; the document is withdrawn before kh.rendition_ready runs."""
    ref = f"drive:specs/w-{who}"
    got = await tp.publish(admin, fresh_db, blobs, indexer_pool, fake, ref=ref)
    doc = got["document_id"]
    assert chunks_of(admin, doc)
    tp.submit_pdf(admin, fresh_db, b"%PDF-1.7 e2e withdrawn update", ref=ref)
    real = builds.rendition_ready
    seen: list[dict] = []

    async def withdrawn_first(pool, rendition_id):
        built = admin.execute("SELECT state FROM kh.index_builds WHERE rendition_id = %s",
                              (rendition_id,)).fetchall()
        assert built == [("ready",)]
        withdraw(fresh_db, who, doc, ref)
        seen.append(await real(pool, rendition_id))
        return seen[-1]

    monkeypatch.setattr(builds, "rendition_ready", withdrawn_first)
    assert await tp.drain(tp.lane(indexer_pool, blobs, fake)) == 1
    assert seen == [{"action": "none"}]
    assert doc_state(admin, doc)[0] == "withdrawn"
    assert chunks_of(admin, doc) == []
    with app_conn(fresh_db) as app:
        assert [h for h in search_hits(app, "leltárt") if h[0] == doc] == []


@pytest.mark.parametrize("who", ["feed", "admin"])
async def test_withdrawal_during_a_refresh_of_the_index(
    admin, fresh_db, policies, blobs, fake, indexer_pool, monkeypatch, who
):
    """A build_index job of the active rendition (kh reindex) ends after the document was withdrawn."""
    ref = f"drive:specs/r-{who}"
    got = await tp.publish(admin, fresh_db, blobs, indexer_pool, fake, ref=ref)
    doc = got["document_id"]
    admin.execute("UPDATE kh.index_identity SET schema_version = 2")  # a model change: a new build
    admin.execute("INSERT INTO kh.index_jobs (kind, payload) VALUES ('build_index', %s::jsonb)",
                  (json.dumps({"document_id": doc}),))
    real = builds.settle
    seen: list[dict] = []

    async def withdrawn_first(pool, b):
        assert b.state == "ready"
        withdraw(fresh_db, who, doc, ref)
        seen.append(await real(pool, b))
        return seen[-1]

    monkeypatch.setattr(builds, "settle", withdrawn_first)
    lane = Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                  kinds=("build_index",))
    lane._identity_written = True  # keep the changed identity of this test
    assert await tp.drain(lane) == 1
    assert seen == [{"action": "none"}]
    assert chunks_of(admin, doc) == []
    with app_conn(fresh_db) as app:
        assert [h for h in search_hits(app, "leltárt") if h[0] == doc] == []


# --------------------------------------------------------------------------- no deadlock


def test_two_activations_an_approval_and_a_move_in_parallel_do_not_deadlock(admin, fresh_db, policies):
    admin.execute("INSERT INTO kh.groups (name) VALUES ('hr') ON CONFLICT DO NOTHING")
    outcomes: list[str] = []
    for round_ in range(5):
        data = f"%PDF parallel {round_}".encode()
        doc, _rev, _first = published_doc(admin, fresh_db, data, f"r{round_}", policy="manual",
                                          ref=f"drive:specs/par{round_}")
        update = rd.submit_pdf(admin, fresh_db, "manual", data + b" v2", ref=f"drive:specs/par{round_}")
        pending = add_version(admin, doc, data + b" v2", f"p{round_}")
        one, two = add_version(admin, doc, data, f"a{round_}"), add_version(admin, doc, data, f"b{round_}")
        dig = rd.digest_of(admin, update["revision_id"])
        barrier = threading.Barrier(4)
        errors: list[BaseException] = []

        def run(kind: str, doc=doc, update=update, pending=pending, one=one, two=two, dig=dig,
                barrier=barrier, errors=errors) -> None:
            try:
                if kind in ("one", "two"):
                    with psycopg.connect(fresh_db.dsn("kh_indexer", FRESH_DB), autocommit=True) as conn:
                        barrier.wait()
                        conn.execute("SELECT kh.rendition_ready(%s)", (one if kind == "one" else two,))
                elif kind == "approve":
                    with review_conn(fresh_db, sub=BOSS) as conn:
                        barrier.wait()
                        conn.execute("SELECT kh.publish_revision(%s, %s, '', %s, false)",
                                     (update["revision_id"], dig, pending))
                else:
                    with psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB), autocommit=True) as conn:
                        barrier.wait()
                        conn.execute("SELECT kh.move_document(%s, 'all', 'hr')", (doc,))
            except BaseException as exc:  # noqa: BLE001  (collected and checked below)
                errors.append(exc)

        threads = [threading.Thread(target=run, args=(k,)) for k in ("one", "two", "approve", "move")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
            assert not t.is_alive()
        codes = [getattr(e, "sqlstate", repr(e)) for e in errors]
        # the move first makes the builds of 'all' unfit: the approval then waits for the index
        assert set(codes) <= {"P0K17"}, codes
        assert "40P01" not in codes
        outcomes.extend(codes)
        state, _pub, active, audience = doc_state(admin, doc)
        assert state == "published" and audience == "hr"
        rows = chunks_of(admin, doc)
        assert rows and {r[1] for r in rows} == {active} and {r[4] for r in rows} == {"hr"}


# --------------------------------------------------------------------------- After the upgrade


async def test_pending_revisions_get_builds_at_the_start_of_the_worker(
    admin, fresh_db, policies, blobs, fake, indexer_pool
):
    """A pending revision with a usable rendition and no build gets one build job, then is approved."""
    got = await tp.publish(admin, fresh_db, blobs, indexer_pool, fake, policy="manual")
    doc = got["document_id"]
    review = tp.submit_pdf(admin, fresh_db, b"%PDF-1.7 upgrade", policy="manual", ref="drive:specs/q")
    down = Worker(indexer_pool, None, DownEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                  kinds=("process_revision",), converter=fake.client(), processing_config=tp.CFG)
    assert await tp.drain(down) >= 1
    (rendition,) = [str(r) for (r,) in admin.execute(
        "SELECT id FROM kh.renditions WHERE document_id = %s", (review["document_id"],)).fetchall()]
    # what the old release left: a usable rendition, no build, no job
    admin.execute("DELETE FROM kh.index_builds WHERE rendition_id = %s", (rendition,))
    admin.execute("DELETE FROM kh.index_jobs WHERE kind = 'build_index'")
    converted_before = admin.execute("SELECT count(*) FROM kh.index_jobs WHERE kind = 'process_revision'"
                                     " AND state <> 'done'").fetchone()
    worker = Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                    kinds=("build_index",))
    assert await worker.queue_pending_builds() == 1
    assert build_jobs(admin, rendition) == ["queued"]
    assert await worker.queue_pending_builds() == 0  # idempotent: the job waits
    assert admin.execute("SELECT count(*) FROM kh.index_jobs WHERE kind = 'process_revision'"
                         " AND state <> 'done'").fetchone() == converted_before  # no converter is called
    assert rd.revision(admin, review["revision_id"])[0] == "pending"
    assert await tp.drain(worker) == 1
    assert build_jobs(admin, rendition) == ["done"]
    assert await worker.queue_pending_builds() == 0  # a fitting build exists now
    with review_conn(fresh_db) as conn:
        digest = rd.digest_of(admin, review["revision_id"])
        conn.execute("SELECT kh.publish_revision(%s, %s, '', %s, false)",
                     (review["revision_id"], digest, rendition))
    assert doc_state(admin, review["document_id"])[1:3] == (review["revision_id"], rendition)
    assert chunks_of(admin, review["document_id"])
    assert doc


# --------------------------------------------------------------------------- The largest document


CHUNKS = 5000  # the largest allowed document (plan 163, 3.7)
LIMIT_SECONDS = 30


async def test_the_activation_of_5000_chunks_takes_less_than_30_seconds(
    admin, fresh_db, policies, indexer_pool
):
    data = b"%PDF largest"
    got = rd.submit_pdf(admin, fresh_db, "auto", data)
    doc = got["document_id"]
    rendition = str(uuid.uuid4())
    admin.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, quality,"
        " artifacts, finished_at) VALUES (%s, %s, %s, %s, 'docling', 'passed', %s::jsonb, '{}', now())",
        (rendition, doc, hashlib.sha256(data).hexdigest(), uuid.uuid4().hex, CHECKED),
    )
    texts = tuple(f"section {n} " + "lorem ipsum dolor sit amet " * 20 for n in range(CHUNKS))
    build = add_ready_build(admin, doc, rendition, texts=texts, state="building")
    # real size: every row carries a 1024-dimensional vector, so the vector index is part of the time
    admin.execute(
        "UPDATE kh.staged_chunks s SET embedding = (SELECT array_agg((random() - 0.5)::real)"
        " FROM generate_series(1, 1024) g WHERE g > s.ordinal * 0)::vector, embedding_model = 'fake'"
        " WHERE s.build_id = %s", (build,))
    admin.execute("UPDATE kh.index_builds SET embedded = true, embedding_model = 'fake', dimension = 1024,"
                  " state = 'ready' WHERE id = %s", (build,))
    started = time.monotonic()
    done = await builds.rendition_ready(indexer_pool, rendition)
    seconds = time.monotonic() - started
    print(f"activation of {CHUNKS} chunks: {seconds:.2f} s (limit {LIMIT_SECONDS} s)")
    assert done["action"] == "published"
    assert admin.execute("SELECT count(*) FROM kh.chunks WHERE document_id = %s",
                         (doc,)).fetchone() == (CHUNKS,)
    assert active_build(admin, doc) == build
    assert seconds < LIMIT_SECONDS


async def test_a_staged_text_without_assessment_gets_no_build_job_at_the_start(
    admin, fresh_db, policies, blobs, fake, indexer_pool
):
    """fix-9 L: a rendition with a derivation and no assessment would fail its build for ever: no job."""
    review = tp.submit_pdf(admin, fresh_db, b"%PDF-1.7 unassessed", policy="manual", ref="drive:specs/u")
    down = Worker(indexer_pool, None, DownEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                  kinds=("process_revision",), converter=fake.client(), processing_config=tp.CFG)
    assert await tp.drain(down) >= 1
    (rendition,) = [str(r) for (r,) in admin.execute(
        "SELECT id FROM kh.renditions WHERE document_id = %s", (review["document_id"],)).fetchall()]
    admin.execute("DELETE FROM kh.index_builds WHERE rendition_id = %s", (rendition,))
    admin.execute("DELETE FROM kh.index_jobs WHERE kind = 'build_index'")
    admin.execute("DELETE FROM kh.assessments WHERE rendition_id = %s", (rendition,))
    admin.execute("UPDATE kh.renditions SET derivation_id = 'derivation-u' WHERE id = %s", (rendition,))
    worker = Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                    kinds=("build_index",))
    assert await worker.queue_pending_builds() == 0
    assert build_jobs(admin, rendition) == []
