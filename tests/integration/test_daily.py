"""``run_daily`` and ``requeue_embeddings``."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import psycopg
import pytest

from knowledge_hub.jobs import daily
from knowledge_hub.jobs.daily import (
    BuildRow,
    RecognitionRow,
    RenditionRow,
    Snapshot,
    plan_document,
    purge_documents,
    purge_identity,
    purge_orphans,
    purge_processing,
    purge_results,
    purge_uploads,
    run_daily,
)
from knowledge_hub.jobs.requeue import requeue_embeddings
from knowledge_hub.jobs.usage import purge_usage
from tests.integration import test_candidate_promotion as promotion
from tests.integration.test_candidate_promotion import add_recognition as add_native_result
from tests.integration.test_candidate_promotion import add_text
from tests.integration.test_candidate_promotion import world as staged_world
from tests.support.blobs import SEEDED_BODIES, MemoryBlobStore
from tests.support.pg import FRESH_DB
from tests.support.processed import make_upload
from tests.support.seed import add_chunk, add_doc, add_policy, add_record, add_usage

DB = "kh_fresh"
db = promotion.db  # the fixture of the promotion tests: groups, policies and the index identity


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
    assert lines[-2] == "uploads purged: skipped (no blob store)"
    assert lines[-1] == "processing cleanup: skipped (no blob store)"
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
    first, second, third, fourth = capsys.readouterr().out.strip().splitlines()
    assert first.endswith(
        "usage events purged: 1; dataset history rows purged: 0; records purged: skipped (no blob store)"
    )
    assert second == "documents purged: skipped (no blob store)"
    assert third == "uploads purged: skipped (no blob store)"
    assert fourth == "processing cleanup: skipped (no blob store)"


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


async def test_a_document_a_lease_skips_is_not_counted_as_purged(world, indexer_pool):
    """Review finding F34: kh.documents_purge skips a document with a live lease; the count says 0, and the
    next run, after the lease, purges and counts it."""
    blobs = MemoryBlobStore()
    now = datetime.now(UTC)
    with conn_for(world) as conn:
        old = add_doc(conn, source="drive", source_ref="leased", policy="p", state="withdrawn",
                      withdrawn_at=now - timedelta(days=91), revision=False)
        conn.execute(
            "INSERT INTO kh.enhancements (document_id, sha256, fingerprint, requested_by, state, lease_until,"
            " lease_token) VALUES (%s, %s, 'fp-vlm', 'pat@example.test', 'cancelled',"
            " now() + interval '1 hour', gen_random_uuid())", (old, "a" * 64))
    assert await purge_documents(indexer_pool, blobs, 90) == (0, 0)
    with conn_for(world) as conn:
        assert conn.execute("SELECT count(*) FROM kh.documents WHERE id = %s", (old,)).fetchone() == (1,)
        conn.execute("UPDATE kh.enhancements SET lease_until = now() - interval '1 second'")
    assert await purge_documents(indexer_pool, blobs, 90) == (1, 0)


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


# --------------------------------------------------------------------------- processing results (p37, 3.12)

NOW = datetime(2027, 3, 1, tzinfo=UTC)
CUT = NOW - timedelta(days=30)
OLD = CUT - timedelta(days=10)
YOUNG = CUT + timedelta(days=10)
ORIGINAL, OTHER = "orig-live", "orig-old"


def rendition(id_, *, sha=ORIGINAL, state="superseded", recognition=None, keys=(), at=OLD, active_at=None,
              accepted=False):
    return RenditionRow(id_, sha, state, accepted, active_at, at, at, recognition, frozenset(keys))


def build(id_, rendition_id, *, state="retired", at=OLD, activated=None, granted=False):
    return BuildRow(id_, rendition_id, state, at, activated, granted)


def recognition(id_, *, sha=ORIGINAL, kind="native", state="succeeded", result=None, keys=(), at=OLD):
    return RecognitionRow(id_, sha, kind, state, result or f"res-{id_}", at, at, frozenset(keys))


def snapshot(renditions=(), builds=(), recognitions=(), *, active=None, live=(ORIGINAL,), promotions=(),
             promoted=(), cited=(), compared=()):
    return Snapshot(active, frozenset(live), tuple(renditions), tuple(builds), tuple(recognitions),
                    tuple(promotions), frozenset(promoted), frozenset(cited), tuple(compared))


def removed(plan) -> set[str]:
    return set(plan.renditions) | set(plan.builds) | set(plan.recognitions) | set(plan.attempts)


def test_keys_of_reads_every_key_at_any_depth_and_nothing_else():
    assert daily.keys_of(
        {"markdown": {"key": "a", "sha256": "k"}, "images": [{"key": "b"}, {"key": ""}, {"name": "c"}],
         "document": {"key": 7}, "plain": "d", "deep": {"x": {"y": [{"key": "e"}]}}}
    ) == {"a", "b", "e"}
    assert daily.keys_of({}) == daily.keys_of(None) == daily.keys_of("key") == set()


def test_plan_keeps_the_active_the_newest_retired_and_what_a_person_decided():
    s = snapshot(
        renditions=[
            rendition("active", state="passed", active_at=OLD + timedelta(days=5)),
            rendition("retired-new", active_at=OLD + timedelta(days=3)),
            rendition("retired-old", active_at=OLD + timedelta(days=1)),
            rendition("promoted-once", active_at=OLD + timedelta(days=2)),
            rendition("accepted", state="degraded", sha=OTHER, accepted=True),
            rendition("cited", sha=OTHER),
            rendition("verified", sha=OTHER),
            rendition("nobody", sha=OTHER),
        ],
        builds=[
            build("b-retired-new", "retired-new", activated=OLD + timedelta(days=3)),
            build("b-retired-old", "retired-old", activated=OLD + timedelta(days=1)),
        ],
        active="active",
        promoted=["promoted-once"],
        cited=["cited", "verified"],
    )
    plan = plan_document(s, 1, CUT)
    assert removed(plan) == {"retired-old", "nobody"}  # the build of a removed rendition goes with it
    assert plan.build_total == 1
    assert plan.kept["retired-new"] == "newest_retired" and plan.kept["active"] == "active"
    assert plan.kept["promoted-once"] == "named" and plan.kept["accepted"] == "accepted"
    assert plan.kept["cited"] == plan.kept["verified"] == "named"
    # a second retained retired build keeps the text before it as well
    two = plan_document(s, 2, CUT)
    assert removed(two) == {"nobody"} and two.kept["retired-old"] == "retired_build"


def test_plan_keeps_the_candidates_of_a_live_original_and_removes_those_of_an_old_one():
    s = snapshot(
        renditions=[
            rendition("held", state="passed"),
            rendition("degraded", state="degraded"),
            rendition("failed", state="failed"),
            rendition("running", state="running", sha=OTHER),
            rendition("queued", state="queued", sha=OTHER),
            rendition("old-passed", state="passed", sha=OTHER),
            rendition("old-failed", state="failed", sha=OTHER),
            rendition("young", state="passed", sha=OTHER, at=YOUNG),
        ],
        builds=[
            build("b-held", "held", state="ready"),
            build("b-old", "old-passed", state="ready"),
            build("b-young", "young", state="ready", at=YOUNG),
        ],
    )
    plan = plan_document(s, 1, CUT)
    assert removed(plan) == {"old-passed", "old-failed"} and plan.build_total == 1
    assert {plan.kept[k] for k in ("held", "degraded", "failed")} == {"live_original"}
    assert plan.kept["running"] == plan.kept["queued"] == "in_progress" and plan.kept["young"] == "young"
    assert plan.kept["b-held"] == plan.kept["b-young"] == "ready_of_kept_text"


def test_plan_builds_active_granted_retained_and_young_stay():
    s = snapshot(
        renditions=[rendition("r", state="passed", sha=OTHER, at=YOUNG)],
        builds=[
            build("active", "r", state="active"),
            build("granted", "r", state="ready", granted=True),
            build("retired", "r", state="retired", activated=OLD),
            build("older-retired", "r", state="retired", activated=OLD - timedelta(days=3)),
            build("failed", "r", state="failed"),
            build("building", "r", state="building"),
            build("young", "r", state="building", at=YOUNG),
            build("ready", "r", state="ready"),
        ],
        active="r",
    )
    plan = plan_document(s, 1, CUT)
    assert set(plan.builds) == {"older-retired", "failed", "building"} and plan.renditions == []
    assert plan.kept["r"] == "active"
    assert [plan.kept[k] for k in ("active", "granted", "retired", "young", "ready")] == [
        "active", "granted", "retired_kept", "young", "ready_of_kept_text"]


def test_plan_recognition_goes_only_with_its_last_rendition():
    s = snapshot(
        renditions=[
            rendition("r1", sha=OTHER, recognition="g-two", keys=["d/1/md", "d/shared.native"]),
            rendition("r2", sha=OTHER, recognition="g-two", keys=["d/2/md", "d/shared.native"]),
            rendition("r3", state="passed", recognition="g-kept", keys=["d/3/md", "d/kept.native"]),
            rendition("r4", sha=OTHER, recognition="g-sibling", keys=["d/4/md", "d/kept.native"]),
        ],
        recognitions=[
            recognition("g-two", sha=OTHER, keys=["d/shared.native"]),
            recognition("g-kept", keys=["d/kept.native"]),
            recognition("g-sibling", sha=OTHER, keys=["d/kept.native"]),  # an equal result: the same file
            recognition("g-bare", state="succeeded"),  # no rendition yet: derivation is waiting for it
            recognition("g-running", state="running"),
            recognition("g-partial", state="partial", keys=["d/partial.native"]),
            recognition("g-failed", state="failed"),
            recognition("g-abandoned", state="abandoned", keys=["d/kept.native"]),
            recognition("g-young", state="partial", at=YOUNG, keys=["d/young.native"]),
        ],
    )
    plan = plan_document(s, 1, CUT)
    assert set(plan.renditions) == {"r1", "r2", "r4"}
    assert set(plan.recognitions) == {"g-two", "g-sibling"}
    assert set(plan.attempts) == {"g-partial", "g-failed", "g-abandoned"}
    # a file that a kept row names is never queued, whoever else named it
    assert plan.keys == ["d/1/md", "d/2/md", "d/4/md", "d/partial.native", "d/shared.native"]


def test_plan_keeps_the_native_result_that_a_kept_text_was_compared_with():
    s = snapshot(
        renditions=[
            rendition("enhanced", state="passed", recognition="g-enh", keys=["d/e.md"]),
            rendition("native", recognition="g-nat", keys=["d/n.md", "d/n.native"]),
        ],
        recognitions=[
            recognition("g-enh", kind="enhanced", keys=["d/e.native"]),
            recognition("g-nat", keys=["d/n.native"], result="res-nat"),
            recognition("g-newer", keys=["d/newer.native"], result="res-newer", at=OLD + timedelta(days=2)),
        ],
        compared=[("enhanced", "res-nat")],
    )
    plan = plan_document(s, 1, CUT)
    assert plan.renditions == ["native"] and plan.recognitions == [] and plan.keys == ["d/n.md"]
    # the newest succeeded native result of a live original stays even when nothing derives from it
    assert plan.attempts == []
    without = snapshot(renditions=s.renditions, recognitions=s.recognitions)
    assert plan_document(without, 1, CUT).recognitions == ["g-nat"]


def test_plan_never_touches_what_something_touched_after_the_cut():
    s = snapshot(
        renditions=[rendition("recent-decision", sha=OTHER), rendition("recent-build", sha=OTHER)],
        builds=[
            build("b1", "recent-decision", state="ready"),
            build("b2", "recent-build", state="ready", at=YOUNG),
        ],
        promotions=[(CUT + timedelta(days=1), frozenset({"b1"}))],
    )
    assert removed(plan_document(s, 1, CUT)) == set()
    assert removed(plan_document(s, 1, CUT + timedelta(days=30))) == {"recent-decision", "recent-build"}


async def expired_result(db, fresh_db, blobs):
    """A published document with a result of an original nobody uses: its text, recognition, index and files
    are due for removal, the active text is not."""
    w = staged_world(db, fresh_db)
    old = {**w, "original": "orig-nobody-uses"}
    rec = add_native_result(db, old, kind="native", fingerprint="fp-old")
    text = add_text(db, old, "old", rec=rec, compared=None)
    keys = [v["key"] for v in db.execute(
        "SELECT artifacts FROM kh.renditions WHERE id = %s", (text["rendition"],)).fetchone()[0].values()]
    for key in keys:
        await blobs.put(key, b"x", "application/octet-stream")
    db.execute("UPDATE kh.index_jobs SET state = 'done' WHERE state IN ('queued', 'running')")
    return w, text, rec, keys


def counts(db) -> tuple:
    return tuple(db.execute(f"SELECT count(*) FROM kh.{t}").fetchone()[0] for t in (
        "renditions", "index_builds", "recognitions", "assessments", "staged_chunks", "object_deletions"))


async def test_a_dry_run_reports_what_a_run_removes_and_changes_nothing(db, fresh_db, indexer_pool):
    blobs = MemoryBlobStore()
    w, text, rec, keys = await expired_result(db, fresh_db, blobs)
    later = datetime.now(UTC) + timedelta(days=40)
    before = (counts(db), sorted(blobs.objects))
    dry = await purge_processing(indexer_pool, blobs, 1, 30, now=later, dry_run=True)
    assert (counts(db), sorted(blobs.objects)) == before
    assert (dry.renditions, dry.builds, dry.recognitions) == (1, 1, 1)
    assert "dry run, nothing changed" in dry.line(True) and "dry run" not in dry.line()
    done = await purge_processing(indexer_pool, blobs, 1, 30, now=later)
    assert (done.renditions, done.builds, done.recognitions, done.attempts) == (1, 1, 1, 0)
    left = {r[0] for r in db.execute("SELECT id::text FROM kh.renditions").fetchall()}
    assert text["rendition"] not in left and w["native"]["rendition"] in left
    assert not set(keys) & set(blobs.objects)
    # the active text and its index are untouched
    assert db.execute("SELECT count(*) FROM kh.chunks WHERE document_id = %s", (w["doc"],)).fetchone()[0] > 0
    again = await purge_processing(indexer_pool, blobs, 1, 30, now=later)
    assert (again.renditions, again.builds, again.recognitions, again.orphans) == (0, 0, 0, 0)


async def test_nothing_of_a_document_with_a_waiting_job_or_a_lease_goes(db, fresh_db, indexer_pool):
    blobs = MemoryBlobStore()
    w, text, rec, keys = await expired_result(db, fresh_db, blobs)
    later = datetime.now(UTC) + timedelta(days=40)
    before = counts(db)
    job = db.execute(
        "INSERT INTO kh.index_jobs (kind, payload) VALUES ('build_index', %s::jsonb) RETURNING id",
        (f'{{"document_id": "{w["doc"]}", "rendition_id": "{text["rendition"]}"}}',),
    ).fetchone()[0]
    out = await purge_results(indexer_pool, 1, 30, now=later)
    assert out.busy == 1 and (out.renditions, out.builds, out.recognitions) == (0, 0, 0)
    assert counts(db) == before
    db.execute("UPDATE kh.index_jobs SET state = 'done' WHERE id = %s", (job,))
    db.execute(
        "INSERT INTO kh.enhancements (document_id, sha256, fingerprint, requested_by, state, lease_until,"
        " lease_token) VALUES (%s, %s, 'fp-vlm', 'pat@example.test', 'cancelled', %s, gen_random_uuid())",
        (w["doc"], w["original"], later + timedelta(hours=1)),
    )
    assert (await purge_results(indexer_pool, 1, 30, now=later)).busy == 1 and counts(db) == before
    # the lease ended: the next run takes it
    out = await purge_results(indexer_pool, 1, 30, now=later + timedelta(hours=2))
    assert out.busy == 0 and out.renditions == 1


async def test_a_plan_that_names_the_active_text_is_refused_and_nothing_is_lost(
    db, fresh_db, indexer_pool, monkeypatch
):
    blobs = MemoryBlobStore()
    w, text, rec, keys = await expired_result(db, fresh_db, blobs)
    real = daily.plan_document

    def greedy(s, keep_builds, cutoff):
        plan = real(s, keep_builds, cutoff)
        plan.renditions.append(s.active)  # a mistake in the rule
        return plan

    monkeypatch.setattr(daily, "plan_document", greedy)
    before = (counts(db), sorted(blobs.objects))
    out = await purge_results(indexer_pool, 1, 30, now=datetime.now(UTC) + timedelta(days=40))
    assert out.errors == 1 and out.renditions == 0
    # the statement refused the active text, so the whole document was left as it was
    assert (counts(db), sorted(blobs.objects)) == before
    active = db.execute("SELECT active_rendition::text FROM kh.documents WHERE id = %s", (w["doc"],))
    assert active.fetchone()[0] == w["native"]["rendition"]


async def test_a_text_that_a_chunk_cites_is_never_deleted_by_the_statement(db, fresh_db, indexer_pool):
    blobs = MemoryBlobStore()
    w, text, rec, keys = await expired_result(db, fresh_db, blobs)
    db.execute("UPDATE kh.chunks SET rendition_id = %s WHERE document_id = %s", (text["rendition"], w["doc"]))
    before = counts(db)
    out = await purge_results(indexer_pool, 1, 30, now=datetime.now(UTC) + timedelta(days=40))
    assert (out.errors, out.renditions) == (0, 0) and counts(db) == before


async def test_objects_without_a_row_go_only_when_nothing_could_be_writing_them(db, fresh_db, indexer_pool):
    blobs = MemoryBlobStore()
    w, text, rec, keys = await expired_result(db, fresh_db, blobs)
    now = datetime.now(UTC) + timedelta(days=40)
    doc, stranger = w["doc"], str(uuid.uuid4())

    async def put(key, age):
        await blobs.put(key, b"x", "application/octet-stream")
        blobs.set_time(key, now - age)
        return key

    stray = await put(f"derived/{doc}/renditions/{uuid.uuid4()}/aaaa-content.md", timedelta(days=2))
    young = await put(f"derived/{doc}/renditions/{uuid.uuid4()}/bbbb-content.md", timedelta(hours=5))
    named = [await put(k, timedelta(days=9)) for k in keys]  # the rows of the old text name these
    elsewhere = [
        await put(f"derived/{stranger}/renditions/{uuid.uuid4()}/x.md", timedelta(days=9)),  # no document
        await put("docs/_in/x/y", timedelta(days=9)),  # not ours to sweep
        await put(f"derived/{doc}", timedelta(days=9)),  # not under a document prefix
    ]
    dry = await purge_orphans(indexer_pool, blobs, now=now, dry_run=True)
    assert dry == 1 and stray in blobs.objects
    assert await purge_orphans(indexer_pool, blobs, now=now) == 1
    await purge_processing(indexer_pool, blobs, 1, 30, now=now - timedelta(days=40))  # drains the queue
    assert stray not in blobs.objects
    assert {young, *named, *elsewhere} <= set(blobs.objects)
    # an attempt that is still running may have written a file its row does not name yet
    run = str(uuid.uuid4())
    db.execute(
        "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile)"
        " VALUES (%s, %s, %s, 'fp-run', 0, 'native', 'p')", (run, doc, w["original"]))
    writing = await put(f"derived/{doc}/recognitions/{run}/native.json.gz", timedelta(days=9))
    assert await purge_orphans(indexer_pool, blobs, now=now) == 0 and writing in blobs.objects
    # and one that waits in the queue is not counted twice
    db.execute("UPDATE kh.recognitions SET state = 'abandoned', finished_at = now() WHERE id = %s", (run,))
    db.execute(
        "INSERT INTO kh.object_deletions (kind, value, document_id) VALUES ('key', %s, %s)", (writing, doc)
    )
    assert await purge_orphans(indexer_pool, blobs, now=now) == 0


async def test_daily_dry_run_prints_numbers_and_changes_nothing(world, deps, capsys):
    from knowledge_hub.cli import _daily

    deps.blobs = MemoryBlobStore()
    with conn_for(world) as conn:
        past = add_doc(conn, review_by=date.today() - timedelta(days=1), stale=False)
    assert await _daily(deps, dry_run=True) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out == [
        "processing cleanup (dry run, nothing changed): builds 0; renditions 0; recognitions 0; attempts 0;"
        " objects without a row 0; expired grants 0"
    ]
    with conn_for(world) as conn:
        assert conn.execute("SELECT stale FROM kh.documents WHERE id = %s", (past,)).fetchone() == (False,)
    assert await _daily(deps) == 0  # a real run changes the stale flag
    with conn_for(world) as conn:
        assert conn.execute("SELECT stale FROM kh.documents WHERE id = %s", (past,)).fetchone() == (True,)


def test_the_dry_run_flag_reaches_the_daily_job_and_excludes_every(monkeypatch, capsys):
    from knowledge_hub import cli

    seen: list[bool] = []

    async def fake_daily(_deps, dry_run=False):
        seen.append(dry_run)
        return 0

    async def with_deps(_settings, _config, run):
        return await run("deps")

    monkeypatch.setattr(cli, "_daily", fake_daily)
    monkeypatch.setattr(cli, "_with_deps", with_deps)
    monkeypatch.setattr(cli, "load_settings", lambda: SimpleNamespace(config_file=None))
    monkeypatch.setattr(cli, "load_config", lambda _path: object())
    assert cli.main(["daily", "--dry-run"]) == 0 and cli.main(["daily"]) == 0
    assert seen == [True, False]
    with pytest.raises(SystemExit) as exc:
        cli.main(["daily", "--dry-run", "--every", "60"])
    assert exc.value.code == 2 and "cannot be combined" in capsys.readouterr().err


async def test_only_ended_grants_go_and_kh_indexer_has_no_other_way(db, fresh_db, indexer_pool):
    w = staged_world(db, fresh_db)
    held = promotion.candidate(db, w, "held", fingerprint="fp-held")
    for email, until in (("old@example.test", "now() - interval '1 hour'"), ("new@example.test",
                                                                             "now() + interval '2 days'")):
        db.execute(
            f"INSERT INTO kh.candidate_grants (build_id, email, granted_by, expires_at)"  # noqa: S608
            f" VALUES (%s, %s, 'admin', {until})",
            (held["build"], email),
        )
    left = lambda: sorted(r[0] for r in db.execute("SELECT email FROM kh.candidate_grants").fetchall())  # noqa: E731
    far = datetime.now(UTC) + timedelta(days=400)
    assert await daily.purge_grants(indexer_pool, now=far, dry_run=True) == 1 and len(left()) == 2
    # a later time than the database clock never reaches an unexpired grant
    assert await daily.purge_grants(indexer_pool, now=far) == 1
    assert left() == ["new@example.test"]
    assert await daily.purge_grants(indexer_pool, now=far) == 0
    events = db.execute(
        "SELECT detail FROM kh.audit_events WHERE action = 'candidate_grants_expired'").fetchall()
    assert events == [({"count": 1},)]
    # no direct statement: the right is the function, not the table
    with psycopg.connect(fresh_db.dsn("kh_indexer", FRESH_DB)) as conn:
        for sql in (
            "DELETE FROM kh.candidate_grants",
            "DELETE FROM kh.candidate_grants WHERE expires_at < now()",
            "UPDATE kh.candidate_grants SET expires_at = now() - interval '1 day'",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(sql)
            conn.rollback()
    assert left() == ["new@example.test"]
