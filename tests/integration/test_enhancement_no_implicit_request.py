"""Repeating a downstream stage never starts an enhancement (plan 163, 3.8, the owner's decision).

Under ``enhancement.mode: automatic`` only the ingestion of a new revision and the retries of that job ask
for an enhancement. Rederive (stored and legacy recognition), reassess, reindex, ``kh reprocess`` of a
published text (full run, retry-failed, new attempt) and a policy switched on later leave ``kh.enhancements``
empty; the stage commands also call ``recognize`` zero times. An explicit request still queues one row.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from knowledge_hub.admin import enhancement_cmd, reprocess_cmd
from knowledge_hub.indexer import process_revision as pr
from tests.integration.test_enhancement_route_jobs import (
    admin as _admin,
)
from tests.integration.test_enhancement_route_jobs import (
    automatic,
    config,
    enhancement_rows,
    mark_local,
    put_probe,
    ready_lane,
)
from tests.integration.test_enhancement_route_jobs import blobs as _blobs
from tests.integration.test_enhancement_route_jobs import enhance as _enhance
from tests.integration.test_enhancement_route_jobs import native as _native
from tests.integration.test_enhancement_route_jobs import policies as _policies
from tests.integration.test_process_revision import drain, submit_pdf
from tests.integration.test_processing_stages import queue_job, retry_now
from tests.support.fake_converter import FakeConverter

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies
blobs = _blobs
native = _native
enhance = _enhance


async def published(admin, fresh_db, blobs, native, enhance, indexer_pool, tmp_path, data=b"%PDF-1.7 once"):
    """A lane with an approved route under ``automatic``, and one document ingested: exactly one row."""
    automatic(admin)
    mark_local(admin)
    put_probe(admin)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path)
    got = submit_pdf(admin, fresh_db, data)
    await drain(worker)
    assert len(enhancement_rows(admin)) == 1
    admin.execute("DELETE FROM kh.enhancements")  # what follows must create none
    native.counts.clear()
    enhance.counts.clear()
    return worker, got


def nothing_requested(admin, enhance) -> None:
    assert enhancement_rows(admin) == []
    assert enhance.counts["recognize"] == 0 and set(enhance.counts) <= {"ready"}


@pytest.mark.parametrize("start", ["derive", "assess", "index"])
async def test_a_repeated_stage_requests_no_enhancement_under_automatic(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, start
):
    worker, got = await published(admin, fresh_db, blobs, native, enhance, indexer_pool, tmp_path)
    queue_job(admin, got["revision_id"], start=start)
    await drain(worker)
    nothing_requested(admin, enhance)
    assert native.counts["recognize"] == 0


async def test_a_rederive_from_a_legacy_recognition_requests_no_enhancement(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path
):
    worker, got = await published(admin, fresh_db, blobs, native, enhance, indexer_pool, tmp_path)
    doc = got["document_id"]
    # the stored native reading becomes a registered legacy recognition: the fingerprint no longer matches
    native.recognition_input["pipeline"] = "other"
    admin.execute(
        "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile,"
        " effective, versions, state, pages, diagnostics, artifacts, native_sha256, result_id)"
        " SELECT gen_random_uuid(), document_id, sha256, 'legacy-fp', 0, 'legacy', 'legacy-v1', '{}'::jsonb,"
        " versions, 'succeeded', '[]'::jsonb, '{\"backfill\": \"0.13.1\"}'::jsonb, artifacts, native_sha256,"
        " 'legacy-result' FROM kh.recognitions WHERE document_id = %s", (doc,)
    )
    queue_job(admin, got["revision_id"], start="derive")
    await drain(worker)
    nothing_requested(admin, enhance)
    assert native.counts["recognize"] == 0


async def test_backfill_registers_recognitions_and_asks_for_nothing(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path
):
    """The registration is the database and the blob store alone: it takes no converter client."""
    from knowledge_hub.processing import backfill

    worker, _ = await published(admin, fresh_db, blobs, native, enhance, indexer_pool, tmp_path)
    await backfill.apply(indexer_pool, blobs, limit=None)
    assert enhancement_rows(admin) == [] and native.counts["recognize"] == 0


@pytest.mark.parametrize("how", ["full", "retry_failed", "new_attempt"])
async def test_kh_reprocess_of_a_published_text_requests_no_enhancement(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, db_settings, how
):
    worker, got = await published(admin, fresh_db, blobs, native, enhance, indexer_pool, tmp_path)
    doc = uuid.UUID(got["document_id"])
    flags: dict[str, Any] = {"full": {}, "retry_failed": {"retry_failed": True},
                             "new_attempt": {"new_attempt": True}}[how]
    legacy = FakeConverter().client()
    queued = await reprocess_cmd.reprocess(db_settings, legacy, doc=doc, **flags)
    assert queued == 1
    (payload,) = [p for (p,) in admin.execute(
        "SELECT payload FROM kh.index_jobs WHERE kind = 'process_revision' AND state = 'queued'")]
    assert payload["reprocess"] is True
    await drain(worker)
    assert enhancement_rows(admin) == []
    assert enhance.counts["recognize"] == 0


async def test_a_retry_of_a_reprocess_job_of_a_published_text_requests_nothing(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, monkeypatch
):
    worker, got = await published(admin, fresh_db, blobs, native, enhance, indexer_pool, tmp_path)
    queue_job(admin, got["revision_id"], reprocess=True)
    calls: list[int] = []
    original = pr._index_and_ready

    async def crash_once(*a, **kw):  # noqa: ANN002, ANN003
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("crash")
        return await original(*a, **kw)

    monkeypatch.setattr(pr, "_index_and_ready", crash_once)
    await drain(worker)
    retry_now(admin)
    await drain(worker)
    assert len(calls) >= 2
    nothing_requested(admin, enhance)


async def test_a_policy_switched_on_later_requests_nothing_for_published_texts(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, db_settings
):
    mark_local(admin)
    put_probe(admin)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path)
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 switched later")
    await drain(worker)  # the policy is off: the text is published, no row
    assert enhancement_rows(admin) == []
    automatic(admin)
    outdate_renditions(admin)  # so that the reprocess has something to convert
    queued = await reprocess_cmd.reprocess(
        db_settings, FakeConverter().client(), doc=uuid.UUID(got["document_id"]))
    assert queued == 1 and len(queued_payloads(admin)) == 1
    queue_job(admin, got["revision_id"], start="derive")
    queue_job(admin, got["revision_id"], start="assess")
    await drain(worker)
    nothing_requested(admin, enhance)


def queued_payloads(admin) -> list[dict]:
    return [p for (p,) in admin.execute(
        "SELECT payload FROM kh.index_jobs WHERE kind = 'process_revision' AND state = 'queued'")]


def outdate_renditions(admin) -> None:
    """A changed setting or a new converter: no rendition has the current configuration hash."""
    admin.execute("UPDATE kh.renditions SET config_hash = 'outdated', config = config - 'base_hash'")


async def held_pending(admin, fresh_db, blobs, native, enhance, indexer_pool, tmp_path, data):
    """A pending revision held by the policy whose native run succeeded, under ``on_request``: no row."""
    admin.execute("UPDATE kh.policies SET enhancement = 'on_request', enhancement_profile = %s,"
                  " provisional = 'hold' WHERE name = 'auto'", ("granite-full",))
    mark_local(admin)
    put_probe(admin)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path,
                              kh_config=config(mode="on_request"))
    got = submit_pdf(admin, fresh_db, data)
    await drain(worker)
    assert enhancement_rows(admin) == []
    (state,) = admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s",
                             (got["revision_id"],)).fetchone()
    assert state == "pending"
    assert admin.execute("SELECT count(*) FROM kh.renditions WHERE state = 'passed'").fetchone()[0] == 1
    admin.execute("UPDATE kh.policies SET enhancement = 'automatic' WHERE name = 'auto'")  # later
    native.counts.clear()
    return worker, got


@pytest.mark.parametrize("how", ["full", "retry_failed", "new_attempt", "retry_incomplete"])
async def test_kh_reprocess_of_a_held_pending_text_requests_nothing_under_a_later_automatic_policy(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, db_settings, how, monkeypatch
):
    worker, got = await held_pending(admin, fresh_db, blobs, native, enhance, indexer_pool, tmp_path,
                                     b"%PDF-1.7 held pending")
    if how == "retry_incomplete":
        seen: list[str] = []
        real = reprocess_cmd._wanted
        monkeypatch.setattr(reprocess_cmd, "_wanted",
                            lambda r, h, **kw: (seen.append(h), real(r, h, **kw))[1])
        await reprocess_cmd.reprocess(  # what configuration hash would the command look for?
            db_settings, FakeConverter().client(), doc=uuid.UUID(got["document_id"]), dry_run=True)
        admin.execute("UPDATE kh.renditions SET config_hash = %s, config = config - 'base_hash'", (seen[0],))
        admin.execute("UPDATE kh.renditions SET quality = coalesce(quality, '{}'::jsonb)"
                      " || '{\"metrics\": {\"enrichment\": {\"status\": \"failed\"}}}'::jsonb")
    elif how != "new_attempt":
        outdate_renditions(admin)
    flags: dict[str, Any] = {"full": {}, "retry_failed": {"retry_failed": True},
                             "new_attempt": {"new_attempt": True},
                             "retry_incomplete": {"retry_incomplete": True}}[how]
    queued = await reprocess_cmd.reprocess(
        db_settings, FakeConverter().client(), doc=uuid.UUID(got["document_id"]), **flags)
    assert queued == 1
    (payload,) = queued_payloads(admin)
    assert payload["reprocess"] is True
    await drain(worker)
    assert enhancement_rows(admin) == []
    assert enhance.counts["recognize"] == 0


@pytest.mark.parametrize("how", ["full", "retry_failed"])
async def test_a_rerun_of_a_failed_pending_ingestion_requests_exactly_once(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, db_settings, how
):
    admin.execute("UPDATE kh.policies SET enhancement = 'automatic', enhancement_profile = %s,"
                  " provisional = 'hold' WHERE name = 'auto'", ("granite-full",))
    mark_local(admin)
    put_probe(admin)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path)
    native.script("recognize", "wrong_hash")  # the ingestion fails: the rendition is failed, the text pending
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 failed ingestion")
    await drain(worker)
    assert [x for (x,) in admin.execute("SELECT state FROM kh.renditions").fetchall()] == ["failed"]
    admin.execute("DELETE FROM kh.enhancements")  # what the rerun asks for is counted on its own
    admin.execute("DELETE FROM kh.index_jobs WHERE state <> 'done'")
    if how == "full":
        outdate_renditions(admin)  # a failed rendition of the current hash is left alone without retry_failed
    flags: dict[str, Any] = {"full": {}, "retry_failed": {"retry_failed": True}}[how]
    queued = await reprocess_cmd.reprocess(
        db_settings, FakeConverter().client(), doc=uuid.UUID(got["document_id"]), **flags)
    assert queued == 1
    (payload,) = queued_payloads(admin)
    assert "reprocess" not in payload
    assert admin.execute("SELECT ingest_revision_id::text FROM kh.index_jobs WHERE state = 'queued'"
                         ).fetchone()[0] == got["revision_id"]  # the database marked it, not the command
    await drain(worker)
    assert len(enhancement_rows(admin)) == 1


async def failed_ingestion(admin, fresh_db, blobs, native, enhance, indexer_pool, tmp_path):
    """Under automatic, a first revision whose native run failed: pending, no text, the jobs cleared."""
    admin.execute("UPDATE kh.policies SET enhancement = 'automatic', enhancement_profile = %s,"
                  " provisional = 'hold' WHERE name = 'auto'", ("granite-full",))
    mark_local(admin)
    put_probe(admin)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path)
    native.script("recognize", "wrong_hash")
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 unmarked producer")
    await drain(worker)
    admin.execute("DELETE FROM kh.enhancements")
    admin.execute("DELETE FROM kh.index_jobs WHERE state <> 'done'")
    return worker, got


@pytest.mark.parametrize("payload", [{}, {"attempt": 0}, {"new_attempt": True}])
async def test_a_job_without_the_ingestion_mark_requests_nothing_even_for_an_eligible_revision(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, payload
):
    """Review finding F26: a payload that lacks every repeat key is no authorization. A job queued as 0.13.1
    wrote it, or by any producer other than the migrator definers, has no ``ingest_revision_id``."""
    worker, got = await failed_ingestion(admin, fresh_db, blobs, native, enhance, indexer_pool, tmp_path)
    queue_job(admin, got["revision_id"], **payload)
    await drain(worker)
    assert admin.execute("SELECT count(*) FROM kh.renditions WHERE state = 'passed'").fetchone()[0] == 1
    assert enhancement_rows(admin) == []


async def test_a_mark_for_another_revision_requests_nothing(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path
):
    worker, got = await failed_ingestion(admin, fresh_db, blobs, native, enhance, indexer_pool, tmp_path)
    admin.execute(
        "INSERT INTO kh.index_jobs (kind, payload, ingest_revision_id) VALUES ('process_revision', %s::jsonb,"
        " gen_random_uuid())", (f'{{"revision_id": "{got["revision_id"]}"}}',))
    await drain(worker)
    assert enhancement_rows(admin) == []


def test_the_worker_role_cannot_write_the_ingestion_mark(fresh_db, admin):
    import psycopg
    from psycopg import errors

    from tests.support.pg import FRESH_DB

    with psycopg.connect(fresh_db.dsn("kh_indexer", FRESH_DB), autocommit=True) as conn:
        (job,) = conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload) VALUES ('process_revision', '{}'::jsonb) RETURNING id"
        ).fetchone()
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("INSERT INTO kh.index_jobs (kind, payload, ingest_revision_id)"
                         " VALUES ('process_revision', '{}'::jsonb, gen_random_uuid())")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("UPDATE kh.index_jobs SET ingest_revision_id = gen_random_uuid() WHERE id = %s",
                         (job,))
        # the other columns stay writable
        conn.execute("UPDATE kh.index_jobs SET state = 'done' WHERE id = %s", (job,))


# --- what still requests: exactly one row -----------------------------------------------------------------


async def test_a_new_document_and_a_new_revision_of_a_published_one_request_once_each(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path
):
    automatic(admin)
    mark_local(admin)
    put_probe(admin)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path)
    first = submit_pdf(admin, fresh_db, b"%PDF-1.7 ingest one")
    await drain(worker)
    assert [str(d) for d, *_ in enhancement_rows(admin)] == [first["document_id"]]
    second = submit_pdf(admin, fresh_db, b"%PDF-1.7 ingest two")  # the same reference: a new revision
    assert second["document_id"] == first["document_id"] and second["revision_id"] != first["revision_id"]
    await drain(worker)
    assert len(enhancement_rows(admin)) == 2
    assert len({fp for _d, _s, fp, _b in enhancement_rows(admin)}) == 1  # one row per original
    assert len(admin.execute("SELECT DISTINCT sha256 FROM kh.enhancements").fetchall()) == 2
    other = submit_pdf(admin, fresh_db, b"%PDF-1.7 ingest three", ref="drive:specs/other")
    await drain(worker)
    assert len(enhancement_rows(admin)) == 3 and other["document_id"] != first["document_id"]


@pytest.mark.parametrize("how", ["retry", "lease"])
async def test_an_ingestion_job_that_crashed_after_publishing_requests_once_when_retried(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, monkeypatch, how
):
    """A crash after the native publication and before the enhancement admission: the job is retried (a
    failure) or claimed again when its lease ends (the worker died). Either way it is the same row, with the
    mark ``kh.submit_revision`` wrote, so exactly one request follows."""
    automatic(admin)
    mark_local(admin)
    put_probe(admin)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path)
    real = pr._request_enhancement
    calls: list[int] = []

    async def crash_before_asking(*a, **kw):  # noqa: ANN002, ANN003
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the worker died after publishing")
        return await real(*a, **kw)

    monkeypatch.setattr(pr, "_request_enhancement", crash_before_asking)
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 crash retry")
    await drain(worker)
    assert enhancement_rows(admin) == []
    (published_revision,) = admin.execute(
        "SELECT published_revision FROM kh.documents WHERE id = %s", (got["document_id"],)).fetchone()
    assert str(published_revision) == got["revision_id"]  # published before the crash
    if how == "lease":  # the process died: the row stays running until its lease ends
        admin.execute("UPDATE kh.index_jobs SET state = 'running', lease_until = now() - interval '1 second'"
                      " WHERE state = 'failed'")
    else:
        retry_now(admin)
    await drain(worker)
    assert [str(d) for d, *_ in enhancement_rows(admin)] == [got["document_id"]]
    retry_now(admin)
    await drain(worker)
    assert len(enhancement_rows(admin)) == 1


async def test_an_explicit_request_still_queues_one_row(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, db_settings
):
    worker, got = await published(admin, fresh_db, blobs, native, enhance, indexer_pool, tmp_path)
    queue_job(admin, got["revision_id"], start="derive")
    await drain(worker)
    assert enhancement_rows(admin) == []
    answer = await enhancement_cmd.do_request(db_settings, "boss@example.org", uuid.UUID(got["document_id"]))
    assert answer["result"] == "queued" and len(enhancement_rows(admin)) == 1
