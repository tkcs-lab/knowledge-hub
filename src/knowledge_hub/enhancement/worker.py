"""The enhancement lane: the second recognition of an original, and its candidate (plan 163, 3.8).

One ``EnhancementLane`` runs beside the native job worker, only in a process with ``KH_WORKERS`` and an
enhancement converter (``deps.py`` builds it for nothing else). It shares no converter and no job with the
native lane, so native conversion never waits for it. One run:

1. Every 15 minutes, and after each finished run, refused requests come back (``queue.admit_refused``).
2. Before a claim the enhancement converter's ``/v2/ready`` is asked behind the circuit breaker; not ready
   claims nothing and uses no attempt.
3. The claimed row is checked (the *check* below) and the enhancement profile resolved on the enhancement
   converter; its recognition fingerprint must be the row's.
4. ``recognize``, ``derive``, ``evidence`` and the build run as for a native result, on the same verified
   original (``processing/stages.py``), with the kind ``enhanced``; the native rows are never touched. The
   outcome is a candidate. When its build is ready, ``auto.try_promote`` asks the database whether it may
   become the text without a person; ``kh.rendition_ready`` is never called for it.

**The check** fails closed. It renews the lease (so a worker that lost its lease stops), reads the document's
state, group, policy and newest original, and decides the route again (``route.decide``, which reads the zone
marks of ``kh.yaml`` and of the database). It runs before any page may leave, after the recognition answered
and before each later stage stores, every ``heartbeat_seconds`` (30) while the run lasts, and before the end
is stored. A refusal, a lost lease or a database that cannot be read stops the run: the converter job is
cancelled and what the run wrote is removed. A withdrawn or gone document, a new original, a changed policy
or profile end the row ``cancelled`` with the reason; a refused route or an unreadable check uses an attempt
and the next claim decides again before any page; a row a person cancelled only loses its lease. When the
database cannot be written, the lease runs out and ``kh.enhancement_reap`` takes the row back.

**Availability is not authorization** (fix-6, IR03). A readiness answer that reports a failed security
condition of the route (``route.classify``) revokes the run at once, whatever an earlier probe said, and the
gate itself refuses every further page while its second hop fails. A readiness answer that is only missing
(the converter or the gate did not answer in time) does not stop a run in flight: it keeps the configuration
hash its first check confirmed for ``IDENTITY_GRACE_SECONDS``; after that the run stops with
``runtime_unavailable`` and waits like an absent runtime, using no attempt. The first check before any page
always needs the hash now.

``upstream`` is set to ``unconfirmed`` before the first request may leave and to ``completed`` only by a
finished run whose answer counts as many full answers as requests. ``converter_child`` is ``terminated`` only
when the converter says so. A page with an inference error while ``/v2/ready`` is false moves the row to
``waiting_runtime`` and stores nothing.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import logging
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from knowledge_hub.embed.ollama import EmbeddingUnavailable
from knowledge_hub.enhancement import auto, queue
from knowledge_hub.enhancement import route as enhancement_route
from knowledge_hub.processing import stages as staged
from knowledge_hub.processing.artifacts import recognition_key
from knowledge_hub.processing.profiles import ProfilesConfig
from knowledge_hub.processing.stage_client import StageBusy, StageUnavailable

log = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 30.0
# how long a run in flight keeps the configuration identity it confirmed when readiness answers without one
# (missed, or the gate did not answer in time); a reported security failure is never bridged (fix-6, IR03)
IDENTITY_GRACE_SECONDS = 180.0
ADMIT_SECONDS = 15 * 60.0
POLL_SECONDS = 5.0
CANCEL_SECONDS = 10.0
# page outcomes that an absent runtime gives (Docling returns such pages instead of failing)
INFERENCE_ERRORS = frozenset({"model_error", "timeout"})

DOCUMENT_GONE = "document_gone"
WITHDRAWN = "withdrawn"
NEW_ORIGINAL = "new_original"
POLICY_CHANGED = "policy_changed"
PROFILE_CHANGED = "profile_changed"
LEASE_LOST = "lease_lost"
DATABASE_UNREADABLE = "database_unreadable"
OWNED_ELSEWHERE = "owned_elsewhere"
# stops after which the row can never run as it is: it ends ``cancelled`` (a person may retry it); any other
# stop (a refused route, an unreadable check) uses an attempt, and the next claim decides again
FINAL_STOPS = frozenset({
    DOCUMENT_GONE, WITHDRAWN, NEW_ORIGINAL, POLICY_CHANGED, PROFILE_CHANGED,
    enhancement_route.ENHANCEMENT_DISABLED, enhancement_route.LOCAL_INSTANCE,
})

_DOCUMENT = """
SELECT d.state, d.policy,
       (SELECT r.sha256 FROM kh.document_revisions r
         WHERE r.document_id = d.id AND r.state IN ('pending', 'published')
         ORDER BY r.number DESC LIMIT 1),
       (SELECT r.blob_key FROM kh.document_revisions r
         WHERE r.document_id = d.id AND r.state IN ('pending', 'published') AND r.sha256 = %s
         ORDER BY r.number DESC LIMIT 1),
       (SELECT r.content_type FROM kh.document_revisions r
         WHERE r.document_id = d.id AND r.state IN ('pending', 'published') AND r.sha256 = %s
         ORDER BY r.number DESC LIMIT 1),
       (SELECT p.enhancement_profile FROM kh.policies p WHERE p.name = d.policy)
  FROM kh.documents d
 WHERE d.id = %s AND d.purged_at IS NULL
"""

# a row to claim now, or a run whose lease ended past the grace (the claim reaps it first); without one the
# runtime's readiness is not asked at all
_CLAIMABLE = (
    "SELECT EXISTS (SELECT 1 FROM kh.enhancements WHERE (state IN ('queued', 'waiting_runtime')"
    " AND not_before <= now()) OR (state = 'running' AND lease_until < now() - make_interval(secs => %s)))"
)

_CANCEL_ROW = """
UPDATE kh.enhancements
   SET state = 'cancelled', reason = %s, lease_until = NULL, lease_token = NULL,
       converter_child = coalesce(%s, converter_child), updated_at = now()
 WHERE id = %s AND lease_token = %s AND state = 'running'
RETURNING id
"""

# the enhancement profile row of kh.profile_state, and its update to what the converter resolved now (fix-9 B)
_STORED_FINGERPRINT = """
SELECT recognition_fingerprint FROM kh.profile_state
 WHERE kind = 'profile' AND profile = %s AND content_type = %s AND converter = 'enhancement'
   FOR UPDATE
"""
_FOLLOW_PROFILE_STATE = """
INSERT INTO kh.profile_state (kind, profile, content_type, converter, problems, effective,
                              recognition_fingerprint, derived_fingerprint)
VALUES ('profile', %s, %s, 'enhancement', '[]'::jsonb, %s::jsonb, %s, %s)
ON CONFLICT (kind, profile, content_type) DO UPDATE
   SET converter = EXCLUDED.converter, problems = EXCLUDED.problems, effective = EXCLUDED.effective,
       recognition_fingerprint = EXCLUDED.recognition_fingerprint,
       derived_fingerprint = EXCLUDED.derived_fingerprint, updated_at = now()
"""
_FOLLOW_ROW = """
UPDATE kh.enhancements SET fingerprint = %s, updated_at = now()
 WHERE id = %s AND lease_token = %s AND state = 'running'
   AND NOT EXISTS (SELECT 1 FROM kh.enhancements o
                    WHERE o.document_id = %s AND o.sha256 = %s AND o.fingerprint = %s)
RETURNING id
"""

_KEY_KEPT = "SELECT EXISTS (SELECT 1 FROM kh.recognitions WHERE artifacts -> 'document' ->> 'key' = %s)"
_CHILD = (
    "UPDATE kh.enhancements SET converter_child = %s, updated_at = now() WHERE id = %s AND lease_token = %s"
)
_ADVISORY = "SELECT pg_advisory_xact_lock(hashtext(%s))"
_QUEUE_KEY = (
    "INSERT INTO kh.object_deletions (kind, value, document_id) VALUES ('key', %s, %s) ON CONFLICT DO NOTHING"
)


class Revoked(Exception):
    """The permission or the input of the run changed, or could not be read: stop and store nothing."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class RuntimeAway(Exception):
    """The runtime is not ready while a page had an inference error: wait, store nothing, use no attempt."""


@dataclass(frozen=True)
class Subject:
    """What the check found for the claimed row."""

    policy: str
    profile: str
    blob_key: str
    content_type: str


@dataclass
class Run:
    """One claimed row and what its run sent and wrote."""

    row: queue.Claimed
    subject: Subject | None = None
    job_id: str | None = None  # the converter job in flight, for renew_lease and cancel
    stopping: asyncio.Task[str | None] | None = None  # the cancel of that job, started by the heartbeat
    requests: int = 0
    answers: int = 0
    attempts: set[str] = field(default_factory=set)  # recognition attempts this run started
    renditions: set[str] = field(default_factory=set)  # renditions this run derived
    revoked: str | None = None
    identity: tuple[str, float] | None = None  # the configuration hash this run confirmed, and when
    kept_unconfirmed: bool = False  # an earlier run's open unconfirmed mark was there at this run's contact
    contacted: bool = False  # this run marked its upstream contact: pages may have left (fix-9 J)


@dataclass(frozen=True)
class _Result:
    """What a run that passed its last check produced."""

    recognition: staged.Recognition
    rendition: staged.Rendition
    build: Any


class _GuardedStages:
    """The enhancement converter's client for one run: every call is preceded by the check, a recognition
    marks the upstream request first and is checked again when it answers, and every job id is kept so the
    heartbeat can renew and a stop can cancel it."""

    def __init__(self, lane: EnhancementLane, run: Run) -> None:
        self._lane = lane
        self._run = run
        self._client = lane.context.client

    async def recognize(self, original: bytes, content_type: str, profile: str, *, job_id: str | None = None,
                        profiles: dict[str, Any] | None = None, **identity: Any) -> Any:
        run = self._run
        await self._lane.check(run)
        if not await self._lane.mark_upstream(run):
            raise Revoked(LEASE_LOST)
        if job_id is not None:
            run.attempts.add(str(uuid.UUID(job_id)))
        run.job_id = job_id
        if run.identity is not None:
            # the gate's hash this run confirmed: the gate refuses each page once its own differs (fix-9 G),
            # so the bridge of a missing readiness answer carries no page over a real configuration change
            identity["approved_configuration_hash"] = run.identity[0]
        # identity: the hash of the resolved recognition input and the route's model in it (IR05)
        got = await self._client.recognize(
            original, content_type, profile, job_id=job_id, profiles=profiles, **identity
        )
        run.job_id = None  # the converter answered: no job of it is left to cancel
        answer = got.answer
        run.requests += answer.model_requests_sent
        run.answers += answer.model_requests_answered
        if any(p.outcome in INFERENCE_ERRORS for p in answer.pages) and not await self._lane.runtime_ready():
            raise RuntimeAway
        await self._lane.check(run)  # the result is stored only while the permission holds
        return got

    async def derive(self, native: bytes, profile: str, token_budget: int, *, job_id: str | None = None,
                     profiles: dict[str, Any] | None = None) -> Any:
        run = self._run
        await self._lane.check(run)
        if job_id is not None:
            run.renditions.add(str(uuid.UUID(job_id)))
        run.job_id = job_id
        got = await self._client.derive(native, profile, token_budget, job_id=job_id, profiles=profiles)
        run.job_id = None
        await self._lane.check(run)
        return got

    async def evidence(self, *args: Any, job_id: str | None = None, **kw: Any) -> Any:
        run = self._run
        await self._lane.check(run)
        run.job_id = job_id
        got = await self._client.evidence(*args, job_id=job_id, **kw)
        run.job_id = None
        await self._lane.check(run)
        return got


class EnhancementLane:
    def __init__(
        self,
        pool: Any,
        blobs: Any,
        embedder: Any,
        config: Any,
        context: enhancement_route.RouteContext,
        *,
        profiles: ProfilesConfig | None = None,
        max_attempts: int = 3,
        lease_seconds: int = queue.DEFAULT_LEASE_SECONDS,
        heartbeat_seconds: float = HEARTBEAT_SECONDS,
        admit_seconds: float = ADMIT_SECONDS,
        poll_seconds: float = POLL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.pool = pool
        self.blobs = blobs
        self.embedder = embedder
        self.config = config
        self.context = context
        self.profiles = profiles if profiles is not None else getattr(config, "processing", None)
        self.max_attempts = max_attempts
        self.lease_seconds = lease_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self.admit_seconds = admit_seconds
        self.poll_seconds = poll_seconds
        self.clock = clock
        self.breaker = queue.Breaker(clock)
        self._next_admit = 0.0
        self._stop = asyncio.Event()

    # -- what the configuration says ---------------------------------------------------------------

    @property
    def local_groups(self) -> frozenset[str]:
        groups = getattr(self.config, "groups", None) or {}
        return frozenset(n for n, g in groups.items() if getattr(g, "local_only", False))

    @property
    def policies(self) -> Mapping[str, Any]:
        return getattr(self.config, "policies", None) or {}

    # -- the check ---------------------------------------------------------------------------------

    async def check(self, run: Run) -> Subject:
        """Renew the lease and decide again; raise ``Revoked`` unless the run may go on."""
        row = run.row
        try:
            async with self.pool.connection() as conn:
                alive = await queue.heartbeat(conn, row.id, row.lease_token, lease_seconds=self.lease_seconds)
                if not alive:
                    raise Revoked(LEASE_LOST)
                cur = await conn.execute(_DOCUMENT, (row.sha256, row.sha256, row.document_id))
                doc = await cur.fetchone()
            subject = self._subject(row, doc)
            decision = await enhancement_route.decide(
                self.pool, self.context, str(row.document_id), local_groups=self.local_groups,
                policies=self.policies, adjust=lambda now: self._identity(run, now),
            )
        except Revoked:
            raise
        except Exception as exc:  # a database or a converter that cannot be read: fail closed
            log.warning("enhancement %s: the check could not read: %s", row.id, type(exc).__name__)
            raise Revoked(DATABASE_UNREADABLE) from exc
        if not decision.ok:
            raise Revoked(decision.code)
        if run.subject is not None and subject != run.subject:
            raise Revoked(POLICY_CHANGED)
        return subject

    def _identity(self, run: Run, now: enhancement_route.RouteNow) -> enhancement_route.RouteNow:
        """Remember the hash a readiness answer confirmed; bridge a missing one for a run in flight only (it
        passed its first check) and only within ``IDENTITY_GRACE_SECONDS`` of the last confirmation."""
        if now.configuration_hash is not None:
            run.identity = (now.configuration_hash, self.clock())
            return now
        if run.subject is None or run.identity is None or now.available:
            return now  # a converter that answers ready without a hash changed its identity: no bridge
        digest, seen = run.identity
        if self.clock() - seen > IDENTITY_GRACE_SECONDS:
            return now
        return enhancement_route.RouteNow(
            available=now.available, route_failed=False, configuration_hash=digest
        )

    def _subject(self, row: queue.Claimed, doc: tuple[Any, ...] | None) -> Subject:
        if doc is None:
            raise Revoked(DOCUMENT_GONE)
        state, policy, newest, blob_key, content_type, profile_db = doc
        if state == "withdrawn":
            raise Revoked(WITHDRAWN)
        if newest != row.sha256 or blob_key is None or content_type is None:
            raise Revoked(NEW_ORIGINAL)
        settings = getattr(self.policies.get(policy), "enhancement", None)
        profile = getattr(settings, "profile", None)
        if not profile or profile != profile_db:
            raise Revoked(POLICY_CHANGED)
        return Subject(policy, profile, blob_key, content_type)

    async def mark_upstream(self, run: Run) -> bool:
        async with self.pool.connection() as conn:
            marked = await queue.mark_upstream_contact(conn, run.row.id, run.row.lease_token)
        run.kept_unconfirmed = run.kept_unconfirmed or marked == "kept"
        run.contacted = run.contacted or marked is not None
        return marked is not None

    async def runtime_ready(self) -> bool:
        client = self.context.client
        if client is None:
            return False
        try:
            return bool((await client.ready()).ready)
        except Exception as exc:
            log.warning("enhancement converter readiness unknown: %s", type(exc).__name__)
            return False

    # -- the loop ----------------------------------------------------------------------------------

    async def admit(self) -> int:
        self._next_admit = self.clock() + self.admit_seconds
        async with self.pool.connection() as conn:
            return await queue.admit_refused(conn, max_queued=self.context.max_queued)

    async def run_once(self) -> bool:
        """Claim and run one row; False when nothing was claimed."""
        if self.clock() >= self._next_admit:
            await self.admit()
        async with self.pool.connection() as conn:
            cur = await conn.execute(_CLAIMABLE, (queue.GRACE_SECONDS,))
            if not (await cur.fetchone())[0]:
                return False
            claimed = await queue.claim_when_ready(
                conn, self.runtime_ready, self.breaker, lease_seconds=self.lease_seconds,
                max_attempts=self.max_attempts,
            )
        if claimed is None:
            return False
        try:
            await self.run(claimed)
        finally:
            with contextlib.suppress(Exception):
                await self.admit()
        return True

    async def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                worked = await self.run_once()
            except Exception:
                log.exception("enhancement lane error")
                worked = False
            if not worked:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), self.poll_seconds)

    def stop(self) -> None:
        self._stop.set()

    # -- one run -----------------------------------------------------------------------------------

    async def run(self, claimed: queue.Claimed) -> None:
        run = Run(claimed)
        with contextlib.suppress(Exception):  # an unreadable database stops the run at its first check
            await self._abandon_stale(claimed)
        work = asyncio.create_task(self._work(run))
        beat = asyncio.create_task(self._heartbeat(run, work))
        failure: Exception | None = None
        result: _Result | None = None
        try:
            result = await work
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                # the lane itself is stopped: end the converter job; the row is left to its lease
                await self._stop_beat(beat)
                with contextlib.suppress(BaseException):
                    await asyncio.wait_for(asyncio.shield(self._cancel_job(run)), CANCEL_SECONDS)
                raise
            # the heartbeat stopped the work: run.revoked says why
        except Exception as exc:
            failure = exc
        finally:
            await self._stop_beat(beat)
        if isinstance(failure, Revoked):
            run.revoked = run.revoked or failure.code
        if run.revoked is not None:
            # whatever the work raised while it was stopped, the stop decides
            await self._revoke(run)
        elif failure is not None:
            await self._failed(run, failure)
        elif result is not None:
            # the heartbeat is stopped before the end is stored: a lease that finish() ends is no revocation
            await self._end(run, result)

    async def _failed(self, run: Run, failure: Exception) -> None:
        """The work ended without a result: wait or use an attempt. A result stored before the failure stays
        (it was made while the permission held), so the next run repeats only the open stage; an absent
        runtime stored nothing (its attempt was dropped)."""
        row = run.row
        child = None
        if not isinstance(failure, RuntimeAway | StageBusy):
            # a timed out or broken request may leave the converter working, with nobody checking it
            child = await self._cancel_job(run)
        try:
            async with self.pool.connection() as conn:
                if child is not None:
                    await conn.execute(_CHILD, (child, row.id, row.lease_token))
                if isinstance(failure, RuntimeAway | StageBusy) or (
                    isinstance(failure, StageUnavailable) and not await self.runtime_ready()
                ):
                    sent = run.contacted and not isinstance(failure, StageBusy)  # busy: no page was taken
                    await queue.wait_for_runtime(conn, row.id, row.lease_token, self.breaker,
                                                 contacted=sent, max_attempts=self.max_attempts)
                    log.info("enhancement %s waits for the runtime", row.id)
                    return
                if isinstance(failure, StageUnavailable):
                    await self._finish(conn, run, "failed", reason=failure.code, child=child)
                    return
                log.error("enhancement %s failed: %s", row.id, failure, exc_info=failure)
                await self._finish(conn, run, "crashed", reason=type(failure).__name__, child=child)
        except Exception:
            log.exception("enhancement %s: the end could not be stored; the lease runs out", row.id)

    @staticmethod
    async def _stop_beat(task: asyncio.Task[None]) -> None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def _heartbeat(self, run: Run, work: asyncio.Task[Any]) -> None:
        """Every ``heartbeat_seconds``: the check (which renews the lease), then the converter's lease."""
        while not work.done():
            await asyncio.sleep(self.heartbeat_seconds)
            if work.done():
                return
            try:
                await self.check(run)
            except Revoked as exc:
                log.warning("enhancement %s stops: %s", run.row.id, exc.code)
                run.revoked = exc.code
                # end the converter job now: the work may need the database to unwind, and pages must stop
                run.stopping = asyncio.create_task(self._cancel_job(run))
                work.cancel()
                return
            if run.job_id is not None and self.context.client is not None:
                try:
                    await self.context.client.renew_lease(run.job_id)
                except Exception as exc:  # a job the converter finished meanwhile; the next check decides
                    log.debug("enhancement %s: converter lease not renewed: %s", run.row.id, exc)

    async def _finish(self, conn: Any, run: Run, outcome: str, *, reason: str | None = None,
                      child: str | None = None) -> bool:
        return await queue.finish(
            conn, run.row.id, run.row.lease_token, outcome, requests=run.requests, answers=run.answers,
            reason=reason, child=child, max_attempts=self.max_attempts,
            kept_unconfirmed=run.kept_unconfirmed,
        )

    async def _work(self, run: Run) -> _Result:
        row = run.row
        subject = run.subject = await self.check(run)
        client = self.context.client
        try:
            resolution = await staged.resolve(
                client, subject.profile, subject.content_type, self.profiles, for_enhancement=True
            )
        except staged.ProfileProblem as exc:
            raise Revoked(PROFILE_CHANGED) from exc
        if resolution.recognition_fingerprint != row.fingerprint:
            row = run.row = await self._follow_identity(run, resolution)
        ctx = staged.StageCtx(
            document_id=str(row.document_id), sha256=row.sha256, blob_key=subject.blob_key,
            content_type=subject.content_type, resolution=resolution, job_id=None, kind="enhanced",
        )
        deps = staged.StageDeps(self.pool, self.blobs, _GuardedStages(self, run), self.embedder)
        recognition = await staged.ensure_recognition(deps, ctx)
        if recognition is None:
            raise Revoked(OWNED_ELSEWHERE)  # the document is gone or another run owns it: the check decides
        rendition = await staged.ensure_rendition(deps, ctx, recognition)
        if rendition is None:
            raise Revoked(OWNED_ELSEWHERE)
        # on the row's last attempt evidence that stays unavailable is stored as such (fix-9 K): the candidate
        # then ends with an assessment a person can review, instead of none for ever
        final = row.attempts + 1 >= self.max_attempts
        staged.require_assessment(await staged.ensure_assessment(deps, ctx, rendition.id, final=final))
        await self.check(run)
        build = None
        if rendition.state in ("passed", "degraded"):
            try:
                build = await staged.ensure_build(deps, ctx.document_id, rendition.id, rendition.state)
            except EmbeddingUnavailable:  # ensure_build queues a build_index job for it
                build = None
        await self.check(run)  # the end is stored only while the permission holds
        return _Result(recognition, rendition, build)

    async def _follow_identity(self, run: Run, resolution: staged.Resolution) -> queue.Claimed:
        """The enhancement converter resolved another fingerprint than the row's (fix-9 B).

        ``kh.profile_state`` is written at the hub's start and by a validation only, so after a changed route
        model (name, revision or runtime) it can still hold the old identity's fingerprint, and every request
        would carry it. The stored row of the profile follows the converter's answer now. A row that was
        requested under the fingerprint stored until now asked for the current profile and follows too: it
        runs under the new identity (no page has left for it under the new one; its old results are never
        reused). A row whose fingerprint was no longer the stored one asked for a profile that changed since:
        ``profile_changed``, as before, and so is a row whose new fingerprint another row of the same original
        already holds."""
        row = run.row
        new = resolution.recognition_fingerprint
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute(_ADVISORY, (f"doc:{row.document_id}",))
            cur = await conn.execute(_STORED_FINGERPRINT, (resolution.profile, resolution.content_type))
            got = await cur.fetchone()
            stored = got[0] if got else None
            await conn.execute(
                _FOLLOW_PROFILE_STATE,
                (resolution.profile, resolution.content_type, json.dumps(resolution.effective), new,
                 resolution.derived_fingerprint),
            )
            followed = False
            if stored == row.fingerprint:
                cur = await conn.execute(
                    _FOLLOW_ROW, (new, row.id, row.lease_token, row.document_id, row.sha256, new)
                )
                followed = await cur.fetchone() is not None
        if not followed:
            raise Revoked(PROFILE_CHANGED)
        log.info("enhancement %s follows the identity of the route's model: %s", row.id, new[:12])
        return dataclasses.replace(row, fingerprint=new)

    async def _end(self, run: Run, result: _Result) -> None:
        """Store the end of a run that passed its last check, then let the database decide a promotion."""
        row, recognition, rendition, build = run.row, result.recognition, result.rendition, result.build
        async with self.pool.connection() as conn:
            if rendition.state == "failed":
                reasons = rendition.quality.get("reasons") or ["failed"]
                await self._finish(conn, run, "failed", reason=str(reasons[0]))
                return
            if recognition.state != "succeeded":
                # a partial result is kept as a candidate, never promoted automatically, and uses an attempt
                await self._finish(conn, run, "failed", reason=f"recognition_{recognition.state}")
                return
            if not await self._finish(conn, run, "succeeded"):
                return
        if build is not None and build.state == "ready":
            answer = await auto.try_promote(self.pool, rendition.id)
            log.info("enhancement %s: candidate %s: %s %s", row.id, rendition.id, answer.get("action"),
                     answer.get("unmet", []))

    # -- stopping ----------------------------------------------------------------------------------

    async def _cancel_job(self, run: Run) -> str | None:
        """Cancel the converter job in flight: ``terminated`` only on the converter's own statement."""
        client = self.context.client
        if run.job_id is None or client is None:
            return None
        try:
            return "terminated" if await client.cancel(run.job_id) else "unknown"
        except Exception as exc:
            log.warning("enhancement %s: the converter did not confirm the end: %s", run.row.id,
                        type(exc).__name__)
            return "unknown"

    async def _revoke(self, run: Run) -> None:
        """The run stops: cancel the converter job, remove what it wrote, end the row as cancelled. When the
        database cannot be written, the lease runs out and ``kh.enhancement_reap`` takes the row back."""
        row = run.row
        code = run.revoked or "cancelled"
        child = await (run.stopping if run.stopping is not None else self._cancel_job(run))
        try:
            await self._discard(run)
            async with self.pool.connection() as conn:
                if code == enhancement_route.RUNTIME_UNAVAILABLE:
                    # no identity is known now: no page may leave, but an absent runtime uses no attempt
                    if child is not None:
                        await conn.execute(_CHILD, (child, row.id, row.lease_token))
                    await queue.wait_for_runtime(conn, row.id, row.lease_token, self.breaker,
                                                 contacted=run.contacted, max_attempts=self.max_attempts)
                    log.info("enhancement %s stopped and waits for the runtime", row.id)
                    return
                done = False
                if code in FINAL_STOPS:
                    async with conn.transaction():
                        cur = await conn.execute(_CANCEL_ROW, (code, child, row.id, row.lease_token))
                        done = await cur.fetchone() is not None
                if not done:
                    # a refused route or an unreadable check uses an attempt and is decided again at the next
                    # claim; a row a person cancelled meanwhile only loses its lease; a lost lease: no change
                    await self._finish(conn, run, "killed", reason=code, child=child)
        except Exception:
            log.exception("enhancement %s: the stop could not be stored; the lease runs out", row.id)
        log.info("enhancement %s cancelled: %s (converter child: %s)", row.id, code, child or "none")

    async def _abandon_stale(self, row: queue.Claimed) -> None:
        """A running attempt of this input belongs to a run that died (this claim is the only run): it is
        ``abandoned`` and its file queued, as a take-over of a native attempt does."""
        doc = str(row.document_id)
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute(_ADVISORY, (f"doc:{doc}",))
            cur = await conn.execute(
                "UPDATE kh.recognitions SET state = 'abandoned', finished_at = now()"
                " WHERE document_id = %s AND sha256 = %s AND fingerprint = %s AND kind = 'enhanced'"
                " AND state = 'running' RETURNING id",
                (doc, row.sha256, row.fingerprint),
            )
            for (attempt_id,) in await cur.fetchall():
                await conn.execute(_QUEUE_KEY, (recognition_key(doc, str(attempt_id)), doc))

    async def _discard(self, run: Run) -> None:
        """Remove the recognitions and renditions this run wrote (never the native ones, never the active
        text), and queue their files for deletion."""
        if not run.attempts and not run.renditions:
            return
        doc = str(run.row.document_id)
        attempts = sorted(run.attempts)
        renditions = sorted(run.renditions)
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute(_ADVISORY, (f"doc:{doc}",))
            # only while this run still holds the row (running, or cancelled by a person): a worker that lost
            # its lease changes nothing, also not what a later run derived from its recognition
            cur = await conn.execute(
                "SELECT 1 FROM kh.enhancements WHERE id = %s AND lease_token = %s FOR UPDATE",
                (run.row.id, run.row.lease_token),
            )
            if await cur.fetchone() is None:
                return
            cur = await conn.execute(
                "DELETE FROM kh.renditions r USING kh.recognitions c"
                " WHERE c.id = r.recognition_id AND c.kind = 'enhanced' AND r.document_id = %s"
                " AND (r.id::text = ANY(%s) OR r.recognition_id::text = ANY(%s))"
                " AND NOT EXISTS (SELECT 1 FROM kh.documents d WHERE d.active_rendition = r.id)"
                " RETURNING r.artifacts",
                (doc, renditions, attempts),
            )
            keys = [
                ref["key"] for (artifacts,) in await cur.fetchall()
                for name, ref in (artifacts or {}).items() if name != "document" and isinstance(ref, dict)
            ]
            cur = await conn.execute(
                "DELETE FROM kh.recognitions c WHERE c.document_id = %s AND c.kind = 'enhanced'"
                " AND c.id::text = ANY(%s)"
                " AND NOT EXISTS (SELECT 1 FROM kh.renditions r WHERE r.recognition_id = c.id)"
                " RETURNING c.id, c.artifacts -> 'document' ->> 'key'",
                (doc, attempts),
            )
            for attempt_id, key in await cur.fetchall():
                keys.append(recognition_key(doc, str(attempt_id)))
                if key:
                    keys.append(key)
            for key in dict.fromkeys(keys):
                cur = await conn.execute(_KEY_KEPT, (key,))
                if not (await cur.fetchone())[0]:
                    await conn.execute(_QUEUE_KEY, (key, doc))
