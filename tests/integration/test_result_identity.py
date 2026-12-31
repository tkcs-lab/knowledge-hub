"""Attempts, results and write-once objects (plan 163, 3.4), with a blob store that never replaces an object.

Each test names a case of the plan: a changed original, partial then complete, two different complete
results, two equal ones, a crash before the object, between object and row and after the row, a late first
worker, a job that names an older attempt, a live worker, and ``legacy-v1`` after a crash.
"""

from __future__ import annotations

import httpx
import pytest

from knowledge_hub.processing import stages as staged
from knowledge_hub.processing.stage_client import StageClient
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_process_revision import submit_pdf
from tests.integration.test_processing_stages import (
    WriteOnceBlobs,
    job_row,
    profiles,
    queue_job,
    recognitions,
    rendition_rows,
    retry_now,
    revision_state,
    stage_lane,
)
from tests.integration.test_processing_stages import blobs as _blobs
from tests.integration.test_processing_stages import stages as _stages
from tests.integration.test_rendition_definers import policies as _policies
from tests.support.fake_stages import TOKEN

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies
blobs = _blobs
stages = _stages

PROFILE = "native-quality"


async def context(admin, client: StageClient, got: dict, *, job_id: int | None, **kw) -> staged.StageCtx:
    doc, blob_key, sha, ctype = admin.execute(
        "SELECT document_id, blob_key, sha256, content_type FROM kh.document_revisions WHERE id = %s",
        (got["revision_id"],)).fetchone()
    resolution = await staged.resolve(client, PROFILE, ctype, profiles())
    return staged.StageCtx(document_id=str(doc), sha256=sha, blob_key=blob_key, content_type=ctype,
                           resolution=resolution, job_id=job_id, **kw)


def deps_of(indexer_pool, blobs: WriteOnceBlobs, client: StageClient) -> staged.StageDeps:
    return staged.StageDeps(indexer_pool, blobs, client)


def queued_keys(admin, doc: str) -> set[str]:
    return {k for (k,) in admin.execute(
        "SELECT value FROM kh.object_deletions WHERE kind = 'key' AND document_id = %s", (doc,)).fetchall()}


async def drain_job(admin, indexer_pool, blobs, stages, tmp_path) -> None:
    worker = stage_lane(indexer_pool, blobs, stages, tmp_path)
    while await worker.run_once():
        pass


def no_replacement(blobs: WriteOnceBlobs) -> None:
    """Every object was written once: the store would have raised on a second write of any key."""
    assert len(blobs.puts) == len(set(blobs.puts))
    assert set(blobs.puts) == set(blobs.objects)


# --- a changed original -------------------------------------------------------------------------------------


async def test_a_changed_original_reuses_nothing_of_the_earlier_one(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    first = submit_pdf(admin, fresh_db, b"%PDF-1.7 first original")
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    second = submit_pdf(admin, fresh_db, b"%PDF-1.7 second original")
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    assert first["document_id"] == second["document_id"]
    rec = recognitions(admin, first["document_id"])
    assert len(rec) == 2 and rec[0][3] != rec[1][3] and rec[0][2] != rec[1][2]
    assert {r[0] for r in rec} == {"succeeded"} and stages.counts["recognize"] == 2
    assert len(rendition_rows(admin, first["document_id"])) == 2
    no_replacement(blobs)


# --- partial, then complete ---------------------------------------------------------------------------------


async def test_partial_then_complete_with_equal_bytes_are_two_results(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    stages.script("recognize", "partial", "success")
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 partial first")
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    queue_job(admin, got["revision_id"])
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    partial, complete = recognitions(admin, got["document_id"])
    assert (partial[0], complete[0], complete[1]) == ("partial", "succeeded", 1)
    # the documents are equal byte for byte, the results are not, and neither are the objects
    assert partial[3] == complete[3] and partial[2] != complete[2]
    assert partial[4]["document"]["key"] != complete[4]["document"]["key"]
    assert partial[4]["document"]["sha256"] == complete[4]["document"]["sha256"]
    held, derived = rendition_rows(admin, got["document_id"])
    assert (held[0], held[1]["reasons"], derived[0]) == ("degraded", ["partial_recognition"], "passed")
    assert held[5] != derived[5] and held[2] != derived[2]
    assert revision_state(admin, got["revision_id"]) == "published"
    no_replacement(blobs)


# --- two complete results -----------------------------------------------------------------------------------


async def test_two_complete_attempts_with_different_bytes_keep_both_results(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 two readings")
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    before = dict(blobs.objects)
    stages.script("recognize", "other")
    queue_job(admin, got["revision_id"], new_attempt=True)
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    one, two = recognitions(admin, got["document_id"])
    assert (one[0], two[0]) == ("succeeded", "succeeded") and one[2] != two[2] and one[3] != two[3]
    assert {k: blobs.objects[k] for k in before} == before  # nothing was overwritten
    first, second = rendition_rows(admin, got["document_id"])
    assert str(first[2]) == str(one[6]) and str(second[2]) == str(two[6])
    # each derivation read its own document
    plain = blobs.objects[first[4]["markdown"]["key"]][0].decode()
    assert "-b" not in plain and "-b" in blobs.objects[second[4]["markdown"]["key"]][0].decode()
    assert first[4]["document"] == one[4]["document"] and second[4]["document"] == two[4]["document"]
    no_replacement(blobs)


async def test_two_attempts_with_equal_results_keep_one_object_and_one_rendition(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 equal readings")
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    queue_job(admin, got["revision_id"], new_attempt=True)
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    one, two = recognitions(admin, got["document_id"])
    assert one[2] == two[2] and (one[0], two[0]) == ("succeeded", "succeeded")
    assert two[4] == one[4]  # the second row names the object of the first
    own = f"derived/{got['document_id']}/recognitions/{two[6]}/native.json.gz"
    assert own in blobs.objects and queued_keys(admin, got["document_id"]) == {own}
    assert len(rendition_rows(admin, got["document_id"])) == 1
    assert stages.counts["recognize"] == 2 and stages.counts["derive"] == 1


# --- crashes ------------------------------------------------------------------------------------------------


async def test_a_crash_before_the_object_is_taken_over(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, monkeypatch
):
    real = staged.write_artifact
    calls = {"n": 0}

    async def crash(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("crash before the object")
        return await real(*a, **kw)

    monkeypatch.setattr(staged, "write_artifact", crash)
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 crash one")
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    ((state, *_),) = recognitions(admin, got["document_id"])
    assert state == "running" and blobs.puts == []
    retry_now(admin)
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    old, new = recognitions(admin, got["document_id"])
    assert (old[0], new[0], new[1]) == ("abandoned", "succeeded", 1)
    assert queued_keys(admin, got["document_id"]) >= {
        f"derived/{got['document_id']}/recognitions/{old[6]}/native.json.gz"}
    assert revision_state(admin, got["revision_id"]) == "published"
    no_replacement(blobs)


async def test_a_crash_between_object_and_row_leaves_the_object_for_the_queue(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, monkeypatch
):
    real = staged._finish_recognition
    calls = {"n": 0}

    async def crash(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("crash between object and row")
        return await real(*a, **kw)

    monkeypatch.setattr(staged, "_finish_recognition", crash)
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 crash two")
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    ((state, _a, _r, _n, artifacts, _f, rec_id),) = recognitions(admin, got["document_id"])
    dead = f"derived/{got['document_id']}/recognitions/{rec_id}/native.json.gz"
    assert (state, artifacts) == ("running", {}) and dead in blobs.objects
    retry_now(admin)
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    old, new = recognitions(admin, got["document_id"])
    assert (old[0], new[0]) == ("abandoned", "succeeded")
    assert dead in queued_keys(admin, got["document_id"]) and dead in blobs.objects
    assert new[4]["document"]["key"] != dead
    no_replacement(blobs)


async def test_a_crash_after_the_row_reuses_the_attempt(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, monkeypatch
):
    real = staged.ensure_rendition
    calls = {"n": 0}

    async def crash(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("crash after the row")
        return await real(*a, **kw)

    monkeypatch.setattr(staged, "ensure_rendition", crash)
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 crash three")
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    retry_now(admin)
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    ((state, attempt, *_),) = recognitions(admin, got["document_id"])
    assert (state, attempt) == ("succeeded", 0) and stages.counts["recognize"] == 1
    assert queued_keys(admin, got["document_id"]) == set()
    assert job_row(admin)[0] == "done"


# --- the late worker, the live worker, the named attempt ----------------------------------------------------


async def test_a_first_worker_that_wakes_after_the_take_over_cannot_finish(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 late worker")
    admin.execute("DELETE FROM kh.index_jobs")  # no job of the database is running: both ids are free
    plain = stages.client(tmp_path)
    second: dict[str, staged.Recognition | None] = {}
    inner = httpx.ASGITransport(app=stages.app)

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/recognize" and not second:
            # while worker 1 waits for the converter, worker 2 takes its attempt over and finishes
            ctx = await context(admin, plain, got, job_id=2)
            second["rec"] = await staged.ensure_recognition(deps_of(indexer_pool, blobs, plain), ctx)
        return await inner.handle_async_request(request)

    token = tmp_path / "late.token"
    token.write_text(TOKEN + "\n")
    late = StageClient("http://stages.test", token, transport=httpx.MockTransport(handler))
    ctx = await context(admin, plain, got, job_id=1)
    assert await staged.ensure_recognition(deps_of(indexer_pool, blobs, late), ctx) is None
    old, new = recognitions(admin, got["document_id"])
    assert (old[0], new[0]) == ("abandoned", "succeeded") and second["rec"].id == str(new[6])
    wrote = f"derived/{got['document_id']}/recognitions/{old[6]}/native.json.gz"
    assert wrote in blobs.objects and wrote in queued_keys(admin, got["document_id"])
    assert old[4] == {} and stages.counts["recognize"] == 2
    no_replacement(blobs)


async def test_an_attempt_whose_worker_is_alive_is_not_taken_over(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 live worker")
    admin.execute("UPDATE kh.index_jobs SET state = 'running', lease_until = now() + interval '1 hour'")
    (live,) = admin.execute("SELECT id FROM kh.index_jobs").fetchone()
    client = stages.client(tmp_path)
    owner = await context(admin, client, got, job_id=live)
    claimed = await staged._claim_attempt(indexer_pool, owner)
    assert claimed is not None
    other = await context(admin, client, got, job_id=live + 1000)
    assert await staged.ensure_recognition(deps_of(indexer_pool, blobs, client), other) is None
    ((state, attempt, *_),) = recognitions(admin, got["document_id"])
    assert (state, attempt) == ("running", 0) and stages.counts["recognize"] == 0
    # the same job run again is its own: it takes its attempt over
    again = await staged.ensure_recognition(deps_of(indexer_pool, blobs, client), owner)
    assert again is not None and again.attempt == 1
    assert [r[0] for r in recognitions(admin, got["document_id"])] == ["abandoned", "succeeded"]


async def test_a_job_that_names_an_older_attempt_derives_from_it(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 named attempt")
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    stages.script("recognize", "other")
    queue_job(admin, got["revision_id"], new_attempt=True)
    await drain_job(admin, indexer_pool, blobs, stages, tmp_path)
    older, newer = recognitions(admin, got["document_id"])
    client = stages.client(tmp_path)
    deps = deps_of(indexer_pool, blobs, client)
    assert (await staged.ensure_recognition(deps, await context(admin, client, got, job_id=None))).id == str(
        newer[6])  # no name: the newest succeeded attempt
    named = await context(admin, client, got, job_id=None, recognition_id=str(older[6]))
    rec = await staged.ensure_recognition(deps, named)
    assert rec is not None and rec.id == str(older[6]) and rec.result_id == older[2]
    rendition = await staged.ensure_rendition(deps, named, rec)
    assert rendition is not None and rendition.state == "passed"
    assert str(rendition_rows(admin, got["document_id"])[0][6]) == rendition.id  # the first rendition, reused
    assert stages.counts["recognize"] == 2 and stages.counts["derive"] == 2

