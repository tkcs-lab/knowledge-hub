"""The enhancement lane (plan 163, 3.8): the second recognition, its candidate and its stops.

The native lane runs against one fake converter, the enhancement lane against another whose recognition can
be held "in the model" (``hold``) and whose runtime can be away (``ready_flag``). Scenarios: "Both results are
kept", "Worker dies", "Cancel", "Drained is not finished upstream" and "Group becomes local-only during an
enhancement".
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from starlette.responses import JSONResponse

from knowledge_hub.admin import reprocess_cmd
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.embed.ollama import EmbeddingUnavailable
from knowledge_hub.enhancement import queue
from knowledge_hub.enhancement import route as r
from knowledge_hub.enhancement.worker import EnhancementLane
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.processing import assessment as verdicts
from knowledge_hub.processing import fingerprints
from knowledge_hub.processing.frames import FrameLimits, decode, gunzip
from knowledge_hub.processing.profiles import ProfilesConfig
from knowledge_hub.settings import load_settings
from tests.integration.test_enhancement_route_jobs import (
    ENHANCED,
    NATIVE,
    ROUTE,
    EnhanceStages,
    NativeStages,
    automatic,
    client,
    config,
    profile_row,
    put_probe,
    ready_lane,
)
from tests.integration.test_process_revision import PDF, drain, submit_pdf
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_processing_stages import WriteOnceBlobs
from tests.integration.test_rendition_definers import policies as _policies
from tests.support.pg import FRESH_DB

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies

# a route that is good for a group that is not local-only, and not for one that is
PLAIN = ROUTE.model_copy(update={"confidential": False})
KH = config(local_only=False)
PROFILES = ProfilesConfig(defaults={PDF: NATIVE})
BIG = 1 << 28
BEAT = 0.05


class ModelStages(EnhanceStages):
    """The enhancement converter with a model behind it.

    ``hold`` keeps the next ``held`` recognitions "in the model" until it is set; ``computing`` says whether
    the model still works on one. ``die_on_page_2`` answers page 2 with a model error and takes the runtime
    away. ``full_evidence`` measures every check of the vlm pipeline as passed, for the exact text sent.
    ``cancel_unreachable`` answers the cancel route with 503; ``broken_answer`` a recognition.
    ``ready_reason`` is the gate's reason of a not-ready answer (the runtime is away: ``unreachable``);
    ``ready_down`` answers ``/v2/ready`` with 503, a readiness answer that did not come.
    """

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.hold = asyncio.Event()
        self.hold.set()
        self.held = 0
        self.entered = asyncio.Event()
        self.computing = 0
        self.ready_flag = True
        self.die_on_page_2 = False
        self.full_evidence = False
        self.cancel_unreachable = False
        self.broken_answer = False
        self.ready_reason = "unreachable"
        self.ready_down = False

    def hold_next(self, n: int = 1) -> None:
        self.hold.clear()
        self.held = n
        self.entered.clear()

    async def _compute(self) -> None:
        self.computing += 1
        try:
            await self.hold.wait()
        finally:
            self.computing -= 1

    def _ready(self, outcome: str):  # noqa: ANN202
        if self.ready_down:
            return JSONResponse({"code": "stage_unavailable"}, status_code=503)
        reason = "ok" if self.ready_flag else self.ready_reason
        return JSONResponse({"ready": self.ready_flag, "reason": reason,
                             "configuration_hash": self.configuration_hash})

    async def _recognize(self, request, outcome):  # noqa: ANN001, ANN202
        if self.held > 0:
            self.held -= 1
            # the model computes on its own: a request that is cancelled does not stop it
            work = asyncio.create_task(self._compute())
            self.entered.set()
            await asyncio.shield(work)
        if self.broken_answer:  # the request broke (a timeout, a reset): the converter may still work
            return JSONResponse({"code": "stage_unavailable"}, status_code=503)
        if self.die_on_page_2:
            self.ready_flag = False
            outcome = "partial"
        return await super()._recognize(request, outcome)

    async def _evidence(self, request, outcome):  # noqa: ANN001, ANN202
        if not self.full_evidence:
            return await super()._evidence(request, outcome)
        body = await request.body()
        names = frozenset({"original", "markdown", "chunks", "native0", "native1"})
        _, parts = decode(body, FrameLimits(1 << 20, 5, BIG, BIG), names)
        self.counts["evidence_full"] += 1
        chunks = json.loads(gunzip(parts["chunks"], BIG))
        checks = verdicts.applicable_checks(PDF, "vlm")
        manifest = {
            "measurements": [{"check": c, "version": 1, "status": "pass", "items": []} for c in checks],
            "markdown_sha256": hashlib.sha256(parts["markdown"]).hexdigest(),
            "chunks_sha256": fingerprints.sha256_hex(fingerprints.canonical(chunks)),
        }
        return self._reply(manifest, [])

    async def _cancel(self, request):  # noqa: ANN001, ANN202
        if self.cancel_unreachable:
            self.counts["cancel"] += 1
            return JSONResponse({"code": "stage_unavailable"}, status_code=503)
        return await super()._cancel(request)


class OutageEmbedder(FakeEmbedder):
    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise EmbeddingUnavailable("the embedding service is away")


class FlakyPool:
    """The kh_indexer pool, until ``down``: then every connection fails as an unreachable database."""

    def __init__(self, pool: Any) -> None:
        self.pool = pool
        self.down = False

    def connection(self) -> Any:
        if self.down:
            raise psycopg.OperationalError("the database cannot be reached")
        return self.pool.connection()


@pytest.fixture
def blobs() -> WriteOnceBlobs:
    return WriteOnceBlobs()


@pytest.fixture
def native() -> NativeStages:
    return NativeStages()


@pytest.fixture
def model() -> ModelStages:
    return ModelStages()


@pytest.fixture
def migrator(fresh_db):
    with psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB), autocommit=True) as conn:
        yield conn


def control(migrator, action: str, target: Any = None) -> dict:
    return migrator.execute(
        "SELECT kh.enhancement_control_set(%s, %s, 'admin:boss@example.org', '')", (action, target)
    ).fetchone()[0]


class World:
    def __init__(self, admin, native_worker: Worker, context: r.RouteContext, doc: str, sha: str) -> None:
        self.admin = admin
        self.native_worker = native_worker
        self.context = context
        self.doc = doc
        self.sha = sha

    def lane(self, pool: Any, blobs: Any, embedder: Any = None, **kw: Any) -> EnhancementLane:
        kw.setdefault("heartbeat_seconds", BEAT)
        return EnhancementLane(pool, blobs, embedder or FakeEmbedder(1024), KH, self.context,
                               profiles=PROFILES, **kw)

    def row(self) -> dict:
        cur = self.admin.execute(
            "SELECT id, state, attempts, upstream, converter_child, lease_token, reason, fingerprint"
            " FROM kh.enhancements WHERE document_id = %s", (self.doc,))
        names = [d.name for d in cur.description]
        return dict(zip(names, cur.fetchone(), strict=True))

    def recognitions(self, kind: str) -> list[dict]:
        cur = self.admin.execute(
            "SELECT id, state, result_id, native_sha256, fingerprint, artifacts, pages, finished_at"
            " FROM kh.recognitions WHERE document_id = %s AND kind = %s ORDER BY created_at",
            (self.doc, kind))
        names = [d.name for d in cur.description]
        return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]

    def candidates(self) -> list[tuple]:
        return self.admin.execute(
            "SELECT r.id, r.state, r.origin FROM kh.renditions r WHERE r.document_id = %s"
            " AND r.origin = 'enhanced' ORDER BY r.created_at", (self.doc,)).fetchall()

    def active(self) -> tuple:
        return self.admin.execute(
            "SELECT d.active_rendition, r.origin FROM kh.documents d"
            " JOIN kh.renditions r ON r.id = d.active_rendition WHERE d.id = %s", (self.doc,)).fetchone()

    def promotions(self) -> int:
        return self.admin.execute(
            "SELECT count(*) FROM kh.promotions WHERE document_id = %s", (self.doc,)).fetchone()[0]

    def expire(self, seconds: int = 300) -> None:
        self.admin.execute(
            "UPDATE kh.enhancements SET lease_until = now() - make_interval(secs => %s)"
            " WHERE document_id = %s AND state = 'running'", (seconds, self.doc))

    def due(self) -> None:
        self.admin.execute("UPDATE kh.enhancements SET not_before = now() WHERE document_id = %s",
                           (self.doc,))


def builder(indexer_pool: Any, blobs: Any) -> Worker:
    """The job worker that runs build_index jobs."""
    return Worker(indexer_pool, None, FakeEmbedder(1024), KH, blobs, chunker_version=1,
                  kinds=("build_index",))


async def world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path: Path, *, promotion="review",
                data: bytes = b"%PDF-1.7 enhancement lane") -> World:
    """A published native text of a policy that enhances automatically, and its queued enhancement."""
    automatic(admin)
    admin.execute("UPDATE kh.policies SET promotion = %s WHERE name = 'auto'", (promotion,))
    put_probe(admin, PLAIN)
    context = r.RouteContext(client=client(model, tmp_path, "enhance"), route=PLAIN)
    worker = await ready_lane(admin, indexer_pool, blobs, native, model, tmp_path, context=context,
                              kh_config=KH)
    got = submit_pdf(admin, fresh_db, data)
    await drain(worker)
    model.counts.clear()
    w = World(admin, worker, context, got["document_id"], hashlib.sha256(data).hexdigest())
    assert w.row()["state"] == "queued" and w.row()["fingerprint"] == profile_row(admin, ENHANCED)[2]
    assert w.active()[1] == "native"
    return w


async def started(lane: EnhancementLane, model: ModelStages) -> asyncio.Task:
    """Run the lane until its recognition is "in the model"."""
    task = asyncio.create_task(lane.run_once())
    async with asyncio.timeout(10):
        await model.entered.wait()
    return task


async def wait_done(task: asyncio.Task) -> Any:
    async with asyncio.timeout(10):
        return await task


def nothing_stored(w: World) -> None:
    """No enhanced result and no candidate; an attempt of a dead run may be recorded as abandoned."""
    assert {x["state"] for x in w.recognitions("enhanced")} <= {"abandoned"} and w.candidates() == []
    assert all(x["result_id"] is None for x in w.recognitions("enhanced"))
    assert w.active()[1] == "native"


# --------------------------------------------------------------------------- Both results are kept


async def test_both_results_are_kept(admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path):
    """Scenario "Both results are kept": a review policy promotes nothing; both recognitions keep their own
    identity and the native one is byte for byte unchanged."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    (before,) = w.recognitions("native")
    native_bytes = blobs.objects[before["artifacts"]["document"]["key"]]
    native_text = w.active()[0]
    assert await w.lane(indexer_pool, blobs).run_once() is True
    (after,) = w.recognitions("native")
    assert after == before and blobs.objects[before["artifacts"]["document"]["key"]] == native_bytes
    (enhanced,) = w.recognitions("enhanced")
    assert enhanced["state"] == "succeeded" and enhanced["id"] != before["id"]
    assert enhanced["result_id"] != before["result_id"] and enhanced["fingerprint"] != before["fingerprint"]
    # the same verified original read twice: the fake model answers the same document
    assert enhanced["native_sha256"] == before["native_sha256"]
    ((candidate, state, origin),) = w.candidates()
    assert origin == "enhanced" and state == "passed"
    assert w.active() == (native_text, "native")  # promotion: review holds it for a person
    assert w.promotions() == 0
    (build_state,) = admin.execute(
        "SELECT state FROM kh.index_builds WHERE rendition_id = %s", (candidate,)).fetchone()
    assert build_state == "ready"
    row = w.row()
    assert (row["state"], row["upstream"], row["converter_child"], row["lease_token"]) == (
        "succeeded", "completed", None, None)
    assert model.counts["recognize"] == 1 and model.counts["derive"] == 1 and model.counts["evidence"] == 1


async def test_a_policy_with_auto_promotes_without_a_person(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path, promotion="auto")
    model.full_evidence = True
    assert await w.lane(indexer_pool, blobs).run_once() is True
    ((candidate, _, _),) = w.candidates()
    assert w.active() == (candidate, "enhanced")
    (rule, person) = admin.execute(
        "SELECT rule, person FROM kh.promotions WHERE document_id = %s AND action = 'promote'", (w.doc,)
    ).fetchone()
    assert rule == "auto" and person is None


async def test_auto_promotion_after_an_embedding_outage(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """The lane cannot embed: the candidate waits for a build_index job, which promotes it when it is ready,
    through auto.try_promote and never kh.rendition_ready."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path, promotion="auto")
    model.full_evidence = True
    assert await w.lane(indexer_pool, blobs, OutageEmbedder(1024)).run_once() is True
    ((candidate, state, _),) = w.candidates()
    assert state == "passed" and w.active()[1] == "native" and w.row()["state"] == "succeeded"
    (job_payload,) = admin.execute(
        "SELECT payload FROM kh.index_jobs WHERE kind = 'build_index' AND state = 'queued'").fetchone()
    assert job_payload["rendition_id"] == str(candidate)
    assert await drain(builder(indexer_pool, blobs)) == 1
    assert w.active() == (candidate, "enhanced")


async def test_a_review_policy_promotes_nothing_after_a_build_index_job(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path, promotion="review")
    model.full_evidence = True
    await w.lane(indexer_pool, blobs, OutageEmbedder(1024)).run_once()
    assert await drain(builder(indexer_pool, blobs)) == 1
    assert w.active()[1] == "native" and len(w.candidates()) == 1
    assert w.promotions() == 0


# --------------------------------------------------------------------------- Cancel


async def test_cancel_a_running_request(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path, migrator
):
    """Scenarios "Cancel" and "Drained is not finished upstream": the converter ends its child while the
    model still computes; the row is cancelled, stores nothing, and the upstream request is unconfirmed."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.hold_next()
    task = await started(w.lane(indexer_pool, blobs), model)
    assert control(migrator, "cancel", w.row()["id"])["ok"] is True
    assert await wait_done(task) is True
    row = w.row()
    assert (row["state"], row["lease_token"], row["converter_child"], row["upstream"]) == (
        "cancelled", None, "terminated", "unconfirmed")
    assert model.counts["cancel"] == 1 and model.computing == 1  # the model server still computes
    nothing_stored(w)
    control(migrator, "pause")
    async with indexer_pool.connection() as conn:
        st = await queue.status(conn)
    assert st["drained"] is True and st["converter_child"] == "terminated"
    assert st["unconfirmed"]["runs"] == 1
    model.hold.set()


async def test_cancel_a_waiting_request(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path, migrator
):
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    assert control(migrator, "cancel", w.row()["id"])["ok"] is True
    assert await w.lane(indexer_pool, blobs).run_once() is False
    assert w.row()["state"] == "cancelled" and model.counts["recognize"] == 0
    nothing_stored(w)


async def test_an_unreachable_converter_leaves_the_child_unknown(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path, migrator
):
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.cancel_unreachable = True
    model.hold_next()
    task = await started(w.lane(indexer_pool, blobs), model)
    control(migrator, "cancel", w.row()["id"])
    await wait_done(task)
    row = w.row()
    assert (row["state"], row["converter_child"], row["upstream"]) == ("cancelled", "unknown", "unconfirmed")
    nothing_stored(w)
    model.hold.set()


async def test_a_broken_recognition_request_cancels_the_converter_job(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """The request timed out or broke while the runtime is ready: the converter job is cancelled (nobody
    would check it any more), the attempt is used and nothing is stored."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.broken_answer = True
    assert await w.lane(indexer_pool, blobs).run_once() is True
    row = w.row()
    assert (row["state"], row["attempts"], row["converter_child"], row["upstream"]) == (
        "queued", 1, "terminated", "unconfirmed")
    assert model.counts["cancel"] == 1
    nothing_stored(w)


async def test_the_heartbeat_after_the_end_removes_nothing(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """The lease ends with the stored end; a heartbeat that would come later must not read that as a
    revocation and remove the candidate."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    lane = w.lane(indexer_pool, blobs, heartbeat_seconds=0.001)
    assert await lane.run_once() is True
    await asyncio.sleep(0.05)
    assert w.row()["state"] == "succeeded" and len(w.candidates()) == 1
    assert [x["state"] for x in w.recognitions("enhanced")] == ["succeeded"]


# --------------------------------------------------------------------------- Worker dies


async def test_worker_dies(admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path):
    """Scenario "Worker dies": a worker that stopped beating loses its lease; another takes the request after
    it and gives one result, and the late answer of the first stores nothing."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.hold_next()
    dead = w.lane(indexer_pool, blobs, heartbeat_seconds=3600)  # it never beats again
    first = await started(dead, model)
    w.expire()
    assert await w.lane(indexer_pool, blobs).run_once() is True  # reaps, claims and runs
    model.hold.set()  # the first one's answer arrives late
    await wait_done(first)
    succeeded = [x for x in w.recognitions("enhanced") if x["state"] == "succeeded"]
    assert len(succeeded) == 1 and len(w.candidates()) == 1
    row = w.row()
    assert (row["state"], row["attempts"], row["converter_child"]) == ("succeeded", 1, "unknown")
    assert model.counts["recognize"] == 2


async def test_a_reaped_run_followed_by_a_successful_retry_stays_unconfirmed_upstream(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """The lane passes ``kept_unconfirmed`` to ``finish``: the retry succeeds, yet the first run's unconfirmed
    upstream request is never erased, and its time is the retry's contact."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.hold_next()
    dead = w.lane(indexer_pool, blobs, heartbeat_seconds=3600)
    first = await started(dead, model)
    admin.execute("UPDATE kh.enhancements SET upstream_at = now() - interval '1 hour' WHERE document_id = %s",
                  (w.doc,))
    (earlier,) = admin.execute("SELECT upstream_at FROM kh.enhancements").fetchone()
    w.expire()
    assert await w.lane(indexer_pool, blobs).run_once() is True  # reaped, claimed again, succeeded
    model.hold.set()
    await wait_done(first)
    row = w.row()
    assert (row["state"], row["upstream"]) == ("succeeded", "unconfirmed")
    (later,) = admin.execute("SELECT upstream_at FROM kh.enhancements").fetchone()
    assert later > earlier


# --------------------------------------------------------------------------- the input changes


async def test_a_new_original_meanwhile(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.hold_next()
    task = await started(w.lane(indexer_pool, blobs), model)
    admin.execute("UPDATE kh.policies SET publish = 'approval', on_update = 'approval' WHERE name = 'auto'")
    submit_pdf(admin, fresh_db, b"%PDF-1.7 a newer original")
    await wait_done(task)
    row = w.row()
    assert row["state"] == "cancelled" and row["lease_token"] is None
    assert row["reason"] in ("new_original", "cancelled")
    nothing_stored(w)
    model.hold.set()


async def test_withdrawal_during_the_run(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path, migrator
):
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.hold_next()
    task = await started(w.lane(indexer_pool, blobs), model)
    withdrawn = migrator.execute("SELECT kh.admin_withdraw_documents(ARRAY[%s]::uuid[])", (w.doc,))
    assert withdrawn.fetchone() == (1,)
    await wait_done(task)
    row = w.row()
    assert (row["state"], row["lease_token"], row["converter_child"]) == ("cancelled", None, "terminated")
    assert w.recognitions("enhanced") == [] and w.candidates() == []
    model.hold.set()


async def test_the_runtime_dies_on_page_2(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """A page with an inference error while /v2/ready is false: the row waits for the runtime, uses no
    attempt and stores nothing; when the runtime is back the same row runs."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.die_on_page_2 = True
    lane = w.lane(indexer_pool, blobs)
    assert await lane.run_once() is True
    row = w.row()
    assert (row["state"], row["attempts"], row["reason"], row["upstream"]) == (
        "waiting_runtime", 0, "runtime_not_ready", "unconfirmed")
    nothing_stored(w)
    assert await lane.run_once() is False  # not due, and the breaker waits
    model.die_on_page_2, model.ready_flag = False, True
    w.due()
    lane.breaker.record(True)
    assert await lane.run_once() is True
    assert w.row()["state"] == "succeeded" and len(w.candidates()) == 1


async def test_native_conversion_goes_on_while_the_queue_waits_or_is_paused(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path, migrator
):
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    lane = w.lane(indexer_pool, blobs)
    control(migrator, "pause")
    submit_pdf(admin, fresh_db, b"%PDF-1.7 second", ref="drive:specs/q")
    native.counts.clear()
    assert await drain(w.native_worker) == 1 and native.counts["recognize"] == 1
    assert await lane.run_once() is False
    control(migrator, "resume")
    model.ready_flag = False  # the runtime is away: the lane waits, the native lane does not
    submit_pdf(admin, fresh_db, b"%PDF-1.7 third", ref="drive:specs/t")
    assert await drain(w.native_worker) == 1 and native.counts["recognize"] == 2
    assert await lane.run_once() is False
    assert model.counts["recognize"] == 0
    assert {s for (s,) in admin.execute("SELECT state FROM kh.enhancements").fetchall()} == {"queued"}


# --------------------------------------------------------------------------- Group becomes local-only


async def test_group_becomes_local_only_during_an_enhancement(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """Scenario "Group becomes local-only during an enhancement": the route is not approved for a local-only
    group; the next heartbeat stops the run, the converter ends the child and nothing is stored."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.hold_next()
    lane = w.lane(indexer_pool, blobs)
    task = await started(lane, model)
    admin.execute("UPDATE kh.groups SET local_only = true WHERE name = 'all'")
    await wait_done(task)
    row = w.row()
    assert (row["state"], row["reason"], row["converter_child"], row["attempts"]) == (
        "queued", "route_not_confidential", "terminated", 1)
    nothing_stored(w)
    model.hold.set()
    w.due()
    assert await lane.run_once() is True  # claimed, refused before any page
    assert model.counts["recognize"] == 1 and w.row()["reason"] == "route_not_confidential"
    nothing_stored(w)


async def test_killed_while_pages_are_sent_then_local_only(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """The worker is killed while pages are sent, and the group is marked local-only: no page arrives after
    the lease."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.hold_next()
    killed = w.lane(indexer_pool, blobs, heartbeat_seconds=3600)
    task = await started(killed, model)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await wait_done(task)
    admin.execute("UPDATE kh.groups SET local_only = true WHERE name = 'all'")
    leases = model.counts["lease"]
    await asyncio.sleep(BEAT * 4)
    assert model.counts["lease"] == leases  # nobody renews the converter's lease any more
    w.expire()
    assert await w.lane(indexer_pool, blobs).run_once() is True
    row = w.row()
    assert row["state"] == "queued" and row["reason"] == "route_not_confidential"
    assert model.counts["recognize"] == 1
    nothing_stored(w)
    model.hold.set()


async def test_the_database_cannot_be_read_while_pages_are_sent_then_local_only(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """The check cannot read the database: the run stops and the converter ends the child; nothing can be
    written, so the lease runs out, and after it the local-only group gets no page."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.hold_next()
    flaky = FlakyPool(indexer_pool)
    task = await started(w.lane(flaky, blobs), model)
    flaky.down = True
    await wait_done(task)
    assert model.counts["cancel"] == 1
    assert w.row()["state"] == "running"  # nothing could be written: the lease runs out
    flaky.down = False
    admin.execute("UPDATE kh.groups SET local_only = true WHERE name = 'all'")
    w.expire()
    assert await w.lane(indexer_pool, blobs).run_once() is True
    assert w.row()["state"] == "queued" and model.counts["recognize"] == 1
    nothing_stored(w)
    model.hold.set()


async def test_the_route_is_checked_before_the_first_page(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    admin.execute("UPDATE kh.groups SET local_only = true WHERE name = 'all'")
    assert await w.lane(indexer_pool, blobs).run_once() is True
    row = w.row()
    assert (row["state"], row["reason"], row["upstream"]) == (
        "queued", "route_not_confidential", "not_contacted")
    assert model.counts["recognize"] == 0
    nothing_stored(w)


# ------------------------------------------- Availability is not authorization (fix-6, IR03)


async def test_a_failed_second_hop_during_a_run_stops_further_pages(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """The conformance probe passed and the gate still reports its hash, but the security check of the route
    fails now: the next heartbeat stops the run, the converter ends the child (no further page), nothing is
    stored, and no later claim sends a page while the condition fails."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.hold_next()
    lane = w.lane(indexer_pool, blobs)
    task = await started(lane, model)
    model.ready_flag, model.ready_reason = False, "upstream_key_not_required"
    await wait_done(task)
    row = w.row()
    assert (row["state"], row["reason"], row["converter_child"]) == (
        "queued", "upstream_unprotected", "terminated")
    assert model.counts["cancel"] == 1
    nothing_stored(w)
    model.hold.set()
    w.due()
    lane.breaker.record(True)
    assert await lane.run_once() is False  # not ready: nothing is claimed
    assert model.counts["recognize"] == 1
    nothing_stored(w)


@pytest.mark.parametrize("how", ["missed", "busy"])
async def test_a_missed_or_busy_readiness_answer_does_not_stop_a_run_in_flight(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path, how
):
    """The single-threaded runtime may not answer readiness while it infers a page (``busy``: the gate says
    ``timeout`` with its hash), or the answer may not come at all (``missed``): the run goes on."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.hold_next()
    lane = w.lane(indexer_pool, blobs)
    task = await started(lane, model)
    if how == "missed":
        model.ready_down = True
    else:
        model.ready_flag, model.ready_reason = False, "timeout"
    await asyncio.sleep(BEAT * 6)
    assert not task.done() and model.counts["cancel"] == 0 and w.row()["state"] == "running"
    model.ready_down, model.ready_flag = False, True
    model.hold.set()
    await wait_done(task)
    assert w.row()["state"] == "succeeded" and len(w.candidates()) == 1


async def test_a_readiness_that_stays_missing_past_the_grace_stops_the_run_and_waits_without_an_attempt(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path, monkeypatch
):
    from knowledge_hub.enhancement import worker as lane_module

    monkeypatch.setattr(lane_module, "IDENTITY_GRACE_SECONDS", BEAT * 2)
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    model.hold_next()
    lane = w.lane(indexer_pool, blobs)
    task = await started(lane, model)
    model.ready_down = True
    await wait_done(task)
    row = w.row()
    assert (row["state"], row["attempts"], row["reason"], row["converter_child"]) == (
        "waiting_runtime", 0, "runtime_not_ready", "terminated")
    nothing_stored(w)
    model.hold.set()


async def test_the_first_check_needs_the_identity_now(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path, monkeypatch
):
    """Readiness said ready at the claim, then no answer at the first check: no page leaves without a
    confirmed hash; the row waits for the runtime and uses no attempt."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    lane = w.lane(indexer_pool, blobs)

    async def ready_at_the_claim() -> bool:
        return True

    monkeypatch.setattr(lane, "runtime_ready", ready_at_the_claim)
    model.ready_down = True
    assert await lane.run_once() is True
    row = w.row()
    assert (row["state"], row["attempts"], row["upstream"]) == ("waiting_runtime", 0, "not_contacted")
    assert model.counts["recognize"] == 0
    nothing_stored(w)


# ------------------------------------------------------------- Model behind the enhancement route changes


@pytest.fixture
def env(fresh_db, monkeypatch, tmp_path):
    config = tmp_path / "kh.yaml"
    config.write_text("admins: []\n")
    monkeypatch.setenv("KH_CONFIG_FILE", str(config))
    monkeypatch.setenv("KH_DB_HOST", str(fresh_db.sock))
    monkeypatch.setenv("KH_DB_PORT", "5432")
    monkeypatch.setenv("KH_DB_NAME", FRESH_DB)


async def test_a_new_model_behind_the_route_keeps_the_fingerprint_and_outdates_nothing(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path, env
):
    """Scenario "Model behind the enhancement route changes" (processing-profiles): the fingerprint stays,
    the earlier enhanced result is not outdated, and ``kh reprocess --new-attempt`` queues a new attempt."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    fingerprint = w.row()["fingerprint"]
    assert await w.lane(indexer_pool, blobs).run_once() is True
    (enhanced,) = w.recognitions("enhanced")
    ((candidate, candidate_state, _),) = w.candidates()
    assert enhanced["fingerprint"] == fingerprint and candidate_state == "passed"

    changed = PLAIN.model_copy(update={"model": "granite-next"})
    assert changed.route_hash != PLAIN.route_hash
    put_probe(admin, changed)  # the administrator probes the new route
    context = r.RouteContext(client=client(model, tmp_path, "enhance"), route=changed)
    await ready_lane(admin, indexer_pool, blobs, native, model, tmp_path, context=context, kh_config=KH)
    assert profile_row(admin, ENHANCED)[2] == fingerprint  # the fingerprint of the profile stays the same

    # nothing earlier is marked outdated: same recognition, same candidate, same state, same active text
    assert w.recognitions("enhanced") == [enhanced]
    assert w.candidates() == [(candidate, "passed", "enhanced")]
    assert w.active()[1] == "native"
    assert admin.execute("SELECT count(*) FROM kh.renditions WHERE document_id = %s AND state = 'superseded'",
                         (w.doc,)).fetchone()[0] == 0
    async with indexer_pool.connection() as conn:
        again = await queue.request(conn, w.doc, w.sha, fingerprint, origin="manual",
                                    requested_by="admin:boss@example.org", max_queued=10)
    assert again["result"] == "exists"  # no second result for the same fingerprint by itself

    # an administrator asks for a new attempt
    doc = uuid.UUID(w.doc)
    settings = load_settings()
    assert await reprocess_cmd.reprocess(settings, None, doc=doc, new_attempt=True, dry_run=True) == 1
    assert await reprocess_cmd.reprocess(settings, None, doc=doc, new_attempt=True) == 1
    (revision,) = admin.execute(
        "SELECT published_revision FROM kh.documents WHERE id = %s", (w.doc,)).fetchone()
    payloads = [p for (p,) in admin.execute(
        "SELECT payload FROM kh.index_jobs WHERE kind = 'process_revision' AND state = 'queued'").fetchall()]
    assert {"revision_id": str(revision), "new_attempt": True, "reprocess": True} in payloads


# ------------------------------------------------- fix-9 B: the stored fingerprint follows the route model


async def test_a_changed_route_model_after_the_profile_state_was_written_runs_under_the_new_identity(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """kh.profile_state was written under the old identity and the request carries its fingerprint; the
    model behind the route changes (no hub restart): the lane's run follows the new identity, the stored
    row follows too, and a repeated request finds this row, not a cancelled one."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    old = w.row()["fingerprint"]
    model.recognition_input = {**model.recognition_input,
                               "route_model": {"configured": {"model": "granite-next"}}}
    assert await w.lane(indexer_pool, blobs).run_once() is True
    row = w.row()
    assert row["state"] == "succeeded" and row["fingerprint"] != old
    assert profile_row(admin, ENHANCED)[2] == row["fingerprint"]  # the stored row follows the identity
    (enhanced,) = w.recognitions("enhanced")
    assert enhanced["fingerprint"] == row["fingerprint"]
    async with indexer_pool.connection() as conn:
        again = await queue.request(conn, w.doc, w.sha, profile_row(admin, ENHANCED)[2], origin="manual",
                                    requested_by="admin:boss@example.org", max_queued=10)
    assert again["result"] == "exists" and again["id"] == str(row["id"]) and again["state"] == "succeeded"


async def test_a_request_for_a_profile_that_changed_since_is_still_cancelled(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """A row whose fingerprint is no longer the stored one asked for an earlier profile: profile_changed."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    admin.execute("UPDATE kh.profile_state SET recognition_fingerprint = %s WHERE profile = %s",
                  ("f" * 64, ENHANCED))
    model.recognition_input = {**model.recognition_input, "pipeline": "vlm-changed"}
    assert await w.lane(indexer_pool, blobs).run_once() is True
    row = w.row()
    assert (row["state"], row["reason"]) == ("cancelled", "profile_changed")
    nothing_stored(w)
    assert profile_row(admin, ENHANCED)[2] not in ("f" * 64, row["fingerprint"])  # it follows the converter


async def test_the_profile_state_is_written_again_when_the_converter_was_not_listening_at_the_start(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path, monkeypatch
):
    """The start race: the converter restarts with the hub and is not yet listening at the hub's start."""
    from knowledge_hub.indexer import worker as worker_module

    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    old = profile_row(admin, ENHANCED)[2]
    model.recognition_input = {**model.recognition_input,
                               "route_model": {"configured": {"model": "granite-next"}}}
    model.script("resolve", "down")  # not yet listening
    monkeypatch.setattr(worker_module, "PROFILE_STATE_RETRY_SECONDS", 0.0)
    hub = w.native_worker
    hub.poll_seconds = 0.01
    task = asyncio.create_task(hub.run_forever())
    try:
        async with asyncio.timeout(10):
            while profile_row(admin, ENHANCED)[2] == old:
                await asyncio.sleep(0.02)
    finally:
        hub.stop()
        await asyncio.wait_for(task, 10)
    assert model.counts["resolve"] >= 2


async def test_a_route_model_that_changes_during_the_recognition_runs_again_under_the_new_identity(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """fix-9 D: the converter refuses with configuration_changed before any page; the row uses an attempt and
    its next run resolves again and runs under the new identity (the guide's and the spec's statement)."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    old = w.row()["fingerprint"]
    lane = w.lane(indexer_pool, blobs)
    model.hold_next()
    task = await started(lane, model)
    model.recognition_input = {**model.recognition_input,
                               "route_model": {"configured": {"model": "granite-next"}}}
    model.hold.set()
    assert await wait_done(task) is True
    row = w.row()
    assert (row["state"], row["reason"], row["attempts"]) == ("queued", "configuration_changed", 1)
    w.due()
    assert await lane.run_once() is True
    row = w.row()
    assert row["state"] == "succeeded" and row["fingerprint"] != old


async def test_the_recognition_names_the_configuration_hash_the_run_confirmed(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """fix-9 G: the converter puts it on every page, and the gate refuses a page once its own hash differs,
    so the bridge of a missing readiness answer never carries a page over a real configuration change."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    assert await w.lane(indexer_pool, blobs).run_once() is True
    (sent,) = [x["manifest"] for x in model.requests if x["route"] == "recognize"]
    assert sent["approved_configuration_hash"] == model.configuration_hash


async def test_a_runtime_that_drops_the_run_after_pages_three_times_uses_an_attempt(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """fix-9 J: each end after the upstream contact is counted; the third in a row uses an attempt, so the
    same pages are not sent for ever. An offline runtime before any page uses none (see above)."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    lane = w.lane(indexer_pool, blobs)
    seen = []
    for _ in range(queue.AWAY_LIMIT):
        model.die_on_page_2, model.ready_flag = True, True
        w.due()
        lane.breaker.record(True)
        assert await lane.run_once() is True
        row = w.row()
        seen.append((row["state"], row["attempts"], row["reason"]))
    assert seen == [("waiting_runtime", 0, "runtime_not_ready")] * (queue.AWAY_LIMIT - 1) + [
        ("queued", 1, "runtime_unavailable")]
    assert admin.execute("SELECT away_after_contact FROM kh.enhancements WHERE document_id = %s",
                         (w.doc,)).fetchone()[0] == 0
    nothing_stored(w)


async def test_evidence_that_never_answers_is_stored_as_unavailable_on_the_last_attempt(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """fix-9 K: without final the enhanced text would end without an assessment, never to be reviewed."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    lane = w.lane(indexer_pool, blobs, max_attempts=2)
    model.script("evidence", "down", "down")
    assert await lane.run_once() is True
    row = w.row()
    assert (row["state"], row["attempts"]) == ("queued", 1)  # not the last attempt: nothing is stored
    w.due()
    assert await lane.run_once() is True
    assert w.row()["state"] == "succeeded"
    ((candidate, _, _),) = w.candidates()
    checks = admin.execute("SELECT outcome, checks FROM kh.assessments WHERE rendition_id = %s",
                           (candidate,)).fetchall()
    assert [c[0] for c in checks] == ["uncertain"]
    assert "evidence_unavailable" in json.dumps(checks[0][1])


async def test_a_busy_converter_uses_no_attempt_however_often(
    admin, fresh_db, policies, blobs, native, model, indexer_pool, tmp_path
):
    """A busy refusal took no page, so it does not count towards the limit of dropped runs."""
    w = await world(admin, fresh_db, indexer_pool, blobs, native, model, tmp_path)
    lane = w.lane(indexer_pool, blobs)
    model.script("recognize", *["busy"] * queue.AWAY_LIMIT)
    for _ in range(queue.AWAY_LIMIT):
        w.due()
        lane.breaker.record(True)
        assert await lane.run_once() is True
        row = w.row()
        assert (row["state"], row["attempts"]) == ("waiting_runtime", 0)
