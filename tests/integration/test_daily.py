"""``run_daily`` and ``requeue_embeddings``."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest

from knowledge_hub.jobs.daily import purge_documents, purge_identity, purge_uploads, run_daily
from knowledge_hub.jobs.requeue import requeue_embeddings
from knowledge_hub.jobs.usage import purge_usage
from tests.support.blobs import SEEDED_BODIES, MemoryBlobStore
from tests.support.processed import make_upload
from tests.support.seed import add_chunk, add_doc, add_policy, add_record, add_usage

DB = "kh_fresh"


@pytest.fixture
def world(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(DB), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.groups (name) VALUES ('all')")
    return fresh_db


def conn_for(world):
    return psycopg.connect(world.admin_dsn(DB), autocommit=True)


async def test_stale_flips_both_ways_and_reaches_chunks(world, indexer_pool):
    today = date.today()
    with conn_for(world) as conn:
        past = add_doc(conn, review_by=today - timedelta(days=1), stale=False)
        future = add_doc(conn, review_by=today + timedelta(days=1), stale=True)
        due = add_doc(conn, review_by=today, stale=False)
        ok = add_doc(conn, review_by=today + timedelta(days=30), stale=False)
        add_chunk(conn, document_id=past)
    assert await run_daily(indexer_pool) == 2
    with conn_for(world) as conn:
        got = dict(conn.execute("SELECT id::text, stale FROM kh.documents").fetchall())
        assert got == {past: True, future: False, due: False, ok: False}
        assert conn.execute("SELECT stale FROM kh.chunks").fetchall() == [(True,)]
    assert await run_daily(indexer_pool) == 0


async def test_daily_runs_with_documents_that_have_no_review_date(world, deps, capsys):
    from knowledge_hub.cli import _daily

    deps.blobs = None
    with conn_for(world) as conn:
        undated = add_doc(conn, review_by=None, stale=False)
        lost = add_doc(conn, review_by=None, stale=True)  # was stale, lost its date
        past = add_doc(conn, review_by=date.today() - timedelta(days=1), stale=False)
        ok = add_doc(conn, review_by=date.today() + timedelta(days=30), stale=False)
    assert await _daily(deps) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0].startswith("stale flags changed: 2;")
    assert lines[-1] == "uploads purged: skipped (no blob store)"
    with conn_for(world) as conn:
        got = dict(conn.execute("SELECT id::text, stale FROM kh.documents").fetchall())
    assert got == {undated: False, lost: False, past: True, ok: False}


async def test_requeue_inserts_a_job_per_record_without_chunks(world, indexer_pool):
    with conn_for(world) as conn:
        bare = add_record(conn)
        covered = add_record(conn)
        add_chunk(conn, record_id=covered)
        waiting = add_record(conn)
        conn.execute("DELETE FROM kh.index_jobs")  # the insert trigger queued one per record
        conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload)"
            " VALUES ('embed_record', jsonb_build_object('id', %s::text))",
            (waiting,),
        )
    assert await requeue_embeddings(indexer_pool) == 1
    with conn_for(world) as conn:
        rows = conn.execute("SELECT kind, state, payload ->> 'id' FROM kh.index_jobs ORDER BY id").fetchall()
    assert rows == [("embed_record", "queued", waiting), ("embed_record", "queued", bare)]
    assert await requeue_embeddings(indexer_pool) == 0


async def test_requeue_ignores_a_job_stuck_in_running(world, indexer_pool):
    with conn_for(world) as conn:
        stuck = add_record(conn)
        conn.execute("DELETE FROM kh.index_jobs")
        conn.execute(
            "INSERT INTO kh.index_jobs (kind, state, payload)"
            " VALUES ('embed_record', 'running', jsonb_build_object('id', %s::text))",
            (stuck,),
        )
    assert await requeue_embeddings(indexer_pool) == 1
    with conn_for(world) as conn:
        rows = conn.execute(
            "SELECT state FROM kh.index_jobs WHERE payload ->> 'id' = %s ORDER BY id", (stuck,)
        ).fetchall()
    assert ("queued",) in rows


async def test_purge_usage_deletes_only_events_older_than_the_window(world, indexer_pool):
    now = datetime.now(UTC)
    with conn_for(world) as conn:
        add_usage(conn, at=now - timedelta(days=200))
        keep = add_usage(conn, at=now - timedelta(days=1))
    assert await purge_usage(indexer_pool, 180) == 1
    with conn_for(world) as conn:
        assert conn.execute("SELECT id::text FROM kh.usage_events").fetchall() == [(keep,)]
    assert await purge_usage(indexer_pool, 180) == 0


async def test_daily_prints_the_usage_purge(world, deps, capsys):
    from knowledge_hub.cli import _daily

    deps.blobs = None

    with conn_for(world) as conn:
        add_usage(conn, at=datetime.now(UTC) - timedelta(days=200))
    assert await _daily(deps) == 0
    first, second, third = capsys.readouterr().out.strip().splitlines()
    assert first.endswith(
        "usage events purged: 1; dataset history rows purged: 0; records purged: skipped (no blob store)"
    )
    assert second == "documents purged: skipped (no blob store)"
    assert third == "uploads purged: skipped (no blob store)"


async def test_purge_identity_removes_expired_oauth_state(world, indexer_pool):
    with conn_for(world) as conn:
        conn.execute(
            "INSERT INTO kh.oauth_codes (code_sha256, client_id, email, params, expires_at)"
            " VALUES ('\\x01', 'c', 'a@x.org', '{}', now() - interval '1 minute'),"
            "        ('\\x02', 'c', 'a@x.org', '{}', now() + interval '1 minute')"
        )
    assert await purge_identity(indexer_pool) == 1
    with conn_for(world) as conn:
        assert conn.execute("SELECT count(*) FROM kh.oauth_codes").fetchone() == (1,)
    assert await purge_identity(indexer_pool) == 0


async def test_withdrawn_document_purged_by_daily(world, indexer_pool):
    now = datetime.now(UTC)
    blobs = MemoryBlobStore()
    with conn_for(world) as conn:
        old = add_doc(conn, source="drive", source_ref="old", policy="p", state="withdrawn",
                      withdrawn_at=now - timedelta(days=91), revision=False)
        recent = add_doc(conn, source="drive", source_ref="recent", policy="p", state="withdrawn",
                         withdrawn_at=now - timedelta(days=5), revision=False)
        live = add_doc(conn, source="drive", source_ref="live", policy="p", revision=False)
        out = dict(outdated=True, outdated_at=now, outdated_by="alice")
        named = add_record(conn, replaced_by=f"doc:{old}", **out)
        keep = add_record(conn, replaced_by=f"doc:{live}", **out)
        for doc, n in ((old, 1), (old, 2), (recent, 1), (live, 1)):
            key = f"docs/{doc}/{n}/sha"
            await blobs.put(key, b"text", "text/markdown")
            conn.execute(
                "INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest, state)"
                " VALUES (%s, %s, %s, 'p', 'd', 'retired')",
                (doc, n, key),
            )
    assert await purge_documents(indexer_pool, blobs, 90) == (1, 0)
    assert sorted(blobs.objects) == sorted(f"docs/{d}/1/sha" for d in (recent, live))
    with conn_for(world) as conn:
        assert {r[0] for r in conn.execute("SELECT id::text FROM kh.documents").fetchall()} >= {recent, live}
        assert old not in {r[0] for r in conn.execute("SELECT id::text FROM kh.documents").fetchall()}
        assert conn.execute("SELECT count(*) FROM kh.document_revisions").fetchone() == (2,)
        assert conn.execute(
            "SELECT id::text, replaced_by FROM kh.records ORDER BY replaced_by"
        ).fetchall() == [(named, ""), (keep, f"doc:{live}")]
        assert conn.execute(
            "SELECT action, target, actor_sub FROM kh.audit_events WHERE action = 'purged'"
        ).fetchall() == [("purged", f"doc:{old}", None)]
    assert await purge_documents(indexer_pool, blobs, 90) == (0, 0)


async def test_document_blob_failures_are_counted(world, indexer_pool):
    class Failing(MemoryBlobStore):
        async def delete(self, key):
            raise OSError("down")

    with conn_for(world) as conn:
        doc = add_doc(conn, source="drive", source_ref="old", policy="p", state="withdrawn",
                      withdrawn_at=datetime.now(UTC) - timedelta(days=100), revision=False)
        conn.execute(
            "INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest, state)"
            " VALUES (%s, 1, 'k', 'p', 'd', 'retired')",
            (doc,),
        )
    assert await purge_documents(indexer_pool, Failing(), 90) == (1, 1)


async def test_daily_purges_expired_uploads(world, indexer_pool):
    blobs = MemoryBlobStore()
    common = dict(key_sub="key:k", policy="pdfs", audience="all", content_type="application/pdf")
    with conn_for(world) as conn:
        add_policy(conn, "pdfs", "all", kind="document", content_types=["application/pdf"])
        make_upload(conn, data=b"%PDF-1 expired", expires_in=timedelta(hours=-1), **common)
        live = make_upload(conn, data=b"%PDF-1 live", **common)
        old_used = make_upload(conn, data=b"%PDF-1 old used", consumed=True, **common)
        new_used = make_upload(conn, data=b"%PDF-1 new used", consumed=True, **common)
        used_expired = make_upload(conn, data=b"%PDF-1 used expired", consumed=True,
                                   expires_in=timedelta(hours=-1), **common)
        conn.execute("UPDATE kh.uploads SET consumed_at = now() - interval '8 days' WHERE id = %s",
                     (old_used,))
        keys = dict(conn.execute("SELECT id, blob_key FROM kh.uploads").fetchall())
    for key in keys.values():
        await blobs.put(key, SEEDED_BODIES.pop(key), "application/pdf")
    assert await purge_uploads(indexer_pool, blobs) == (1, 1, 0)
    with conn_for(world) as conn:
        left = {r[0] for r in conn.execute("SELECT id FROM kh.uploads").fetchall()}
    assert left == {live, new_used, used_expired}
    # the expired upload's blob goes; a consumed upload's blob is a revision blob and stays
    assert set(blobs.objects) == {keys[live], keys[old_used], keys[new_used], keys[used_expired]}
    assert await purge_uploads(indexer_pool, blobs) == (0, 0, 0)


async def test_daily_deletes_derived_artifacts_of_purged_documents(world, indexer_pool):
    blobs = MemoryBlobStore()
    now = datetime.now(UTC)
    with conn_for(world) as conn:
        old = add_doc(conn, source="drive", source_ref="old", policy="p", state="withdrawn",
                      withdrawn_at=now - timedelta(days=91), revision=False)
        live = add_doc(conn, source="drive", source_ref="live", policy="p", revision=False)
    kept = [f"derived/{live}/sha/cfg/content.md", f"derived/{old}x/sha/cfg/content.md"]  # not under old/
    gone = [f"derived/{old}/sha/cfg/{name}" for name in ("content.md", "document.json.gz", "chunks.json.gz")]
    for key in (*kept, *gone, f"derived/{old}/sha2/cfg2/content.md"):
        await blobs.put(key, b"x", "text/markdown")
    gone.append(f"derived/{old}/sha2/cfg2/content.md")
    assert await purge_documents(indexer_pool, blobs, 90) == (1, 0)
    assert sorted(blobs.objects) == sorted(kept)
    assert await purge_documents(indexer_pool, blobs, 90) == (0, 0)


async def test_derived_artifact_delete_failures_are_counted(world, indexer_pool):
    class Failing(MemoryBlobStore):
        async def delete(self, key):
            raise OSError("down")

    blobs = Failing()
    with conn_for(world) as conn:
        old = add_doc(conn, source="drive", source_ref="old", policy="p", state="withdrawn",
                      withdrawn_at=datetime.now(UTC) - timedelta(days=100), revision=False)
    await MemoryBlobStore.put(blobs, f"derived/{old}/sha/cfg/content.md", b"x", "text/markdown")
    assert await purge_documents(indexer_pool, blobs, 90) == (1, 1)
