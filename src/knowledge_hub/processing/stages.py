"""The resumable stages of document processing in the hub (plan 163, 3.4, 3.7).

``ensure_recognition``, ``ensure_rendition`` and ``ensure_build`` each look for their finished row by the
identity of their input first and do the work only when there is none. A crash after any stage therefore
repeats only the open one.

Identities (3.4). A *configuration fingerprint* says how a stage was asked to work. An *attempt* is one row of
``kh.recognitions``; its native document lies under its own id, so no object is ever written twice. A
*result* (``result_id``) is what that attempt produced; a rendition is the derivation of one result and its
``config_hash`` names exactly that result, so a derivation never moves from one result to another.

* Only a ``succeeded`` attempt is reused. After ``partial``, ``failed`` or ``abandoned`` the next request
  makes a new attempt; a job that crashed after its own attempt finished uses that attempt again.
* A running attempt is taken over only when its job is no longer ``running`` with a live lease, or when it is
  the worker's own job run again. The old row becomes ``abandoned`` and its object is queued for deletion.
  The late first worker can no longer finish its row: it queues what it wrote and stops.
* An attempt that gives a ``result_id`` the document already has points to the object of the first one; its
  own object is queued for deletion in the same transaction, and the present rendition is used again.
* The hash of the native document is checked on each read.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from knowledge_hub.embed.ollama import EmbeddingUnavailable
from knowledge_hub.metrics import METRICS
from knowledge_hub.processing import builds, fingerprints
from knowledge_hub.processing.artifacts import (
    read_native,
    recognition_key,
    rendition_key,
    write_artifact,
)
from knowledge_hub.processing.integrity import GATE, measure
from knowledge_hub.processing.normalize import normalize_extracted
from knowledge_hub.processing.profiles import ProfilesConfig
from knowledge_hub.processing.stage_client import StageClient, StageRejected
from knowledge_hub.revisions.lifecycle import store_if_alive
from knowledge_hub.revisions.store import read_verified

log = logging.getLogger(__name__)

CONTRACT_MAJOR = 2
DEFAULT_TOKEN_BUDGET = 512
TOO_OLD = "converter_too_old"
REQUIRED_STAGES = frozenset({"recognize", "derive"})


class ConverterTooOld(Exception):
    """The converter has no stage contract v2 (or lacks a stage). The job fails; nothing published changes."""

    code = TOO_OLD

    def __init__(self) -> None:
        super().__init__(TOO_OLD)


class ProfileProblem(Exception):
    """The profile does not resolve for the content type. A job never runs with an unresolved profile."""

    def __init__(self, profile: str, problems: list[dict[str, Any]]) -> None:
        codes = ", ".join(sorted({str(p.get("code", "?")) for p in problems})) or "unresolved"
        super().__init__(f"profile {profile}: {codes}")
        self.profile = profile
        self.problems = problems


@dataclass(frozen=True)
class StageDeps:
    pool: Any
    blobs: Any
    stages: Any  # a StageClient; None for a run that only builds
    embedder: Any = None


@dataclass(frozen=True)
class Resolution:
    profile: str
    content_type: str
    recognition_fingerprint: str
    derived_fingerprint: str
    token_budget: int
    effective: dict[str, Any]
    # the administrator's profiles of kh.yaml, only when ``profile`` is one of them: the converter resolves
    # a profile that is not a built-in preset from this map (the stages send it with every request)
    profiles: dict[str, Any] | None = None


@dataclass
class StageCtx:
    """What one run of the stages works on."""

    document_id: str
    sha256: str
    blob_key: str
    content_type: str
    resolution: Resolution
    job_id: int | None = None
    recognition_id: str | None = None  # a job that names the attempt it works on
    new_attempt: bool = False  # kh reprocess --new-attempt: this job's own attempt, not an earlier result
    kind: str = "native"

    @property
    def profile(self) -> str:
        return self.resolution.profile


@dataclass(frozen=True)
class Recognition:
    id: str
    attempt: int
    state: str  # succeeded, partial or failed
    fingerprint: str
    result_id: str
    native_sha256: str | None
    artifacts: dict[str, Any]
    pages: list[dict[str, Any]]
    failure_code: str | None
    versions: dict[str, Any]


@dataclass(frozen=True)
class Rendition:
    id: str
    state: str  # passed, degraded or failed
    config_hash: str
    quality: dict[str, Any] = field(default_factory=dict)


# --- fingerprints ---------------------------------------------------------------------------------


def _fingerprint(kind: str, value: Any) -> str:
    return hashlib.sha256(fingerprints.canonical({"kind": kind, "input": value})).hexdigest()


def rendition_config_hash(result_id: str, derived_fingerprint: str) -> str:
    """``sha256(result_id | derived fingerprint | text gate)`` (3.3): one exact reading, one derivation."""
    return hashlib.sha256(f"{result_id}|{derived_fingerprint}|{GATE}".encode()).hexdigest()


# --- the converter: capability and profile --------------------------------------------------------


async def check_v2(stages: StageClient) -> None:
    """Raise ``ConverterTooOld`` for a converter without v2 or without the stages the hub needs."""
    try:
        info = await stages.info()
    except StageRejected as exc:
        if exc.code in ("not_found", "bad_request", "rejected", "bad_answer"):
            raise ConverterTooOld from exc
        raise
    if not REQUIRED_STAGES <= set(info.stages):
        raise ConverterTooOld


def resolve_request(profile: str, content_type: str, profiles: ProfilesConfig | None) -> dict[str, Any]:
    return {
        "profile": profile,
        "content_type": content_type,
        "profiles": dict(profiles.profiles) if profiles is not None else {},
    }


async def resolve(
    stages: StageClient, profile: str, content_type: str, profiles: ProfilesConfig | None
) -> Resolution:
    """Resolve a profile for a content type and compute both fingerprints (3.4, 3.6)."""
    answer = await stages.resolve(resolve_request(profile, content_type, profiles))
    if not answer.ok:
        raise ProfileProblem(profile, [p.model_dump() for p in answer.errors])
    budget = answer.derived_input.get("token_budget", DEFAULT_TOKEN_BUDGET)
    if not isinstance(budget, int) or isinstance(budget, bool) or budget < 1:
        budget = DEFAULT_TOKEN_BUDGET
    return Resolution(
        profile=profile,
        content_type=content_type,
        recognition_fingerprint=_fingerprint("recognition", answer.recognition_input),
        derived_fingerprint=_fingerprint("derived", answer.derived_input),
        token_budget=budget,
        effective=answer.effective,
        profiles=dict(profiles.profiles) if profiles is not None and profile in profiles.profiles else None,
    )


# --- shared SQL -----------------------------------------------------------------------------------

_LOCK_DOCUMENT = (
    "SELECT state = 'withdrawn' OR purged_at IS NOT NULL FROM kh.documents WHERE id = %s FOR UPDATE"
)
_ADVISORY = "SELECT pg_advisory_xact_lock(hashtext(%s))"
_QUEUE_KEY = (
    "INSERT INTO kh.object_deletions (kind, value, document_id) VALUES ('key', %s, %s) ON CONFLICT DO NOTHING"
)
_OWNER_ALIVE = (
    "SELECT EXISTS (SELECT 1 FROM kh.index_jobs WHERE id = %s AND state = 'running' AND lease_until > now())"
)
_RECOGNITION_COLS = (
    "id, attempt, state, fingerprint, result_id, native_sha256, artifacts, pages, diagnostics, versions"
)


async def _lock(conn: Any, document_id: str) -> bool:
    """Lock the document in the order of the definers: the advisory lock, then the row. False when it is
    gone, withdrawn or purged."""
    await conn.execute(_ADVISORY, (f"doc:{document_id}",))
    cur = await conn.execute(_LOCK_DOCUMENT, (document_id,))
    row = await cur.fetchone()
    return row is not None and not row[0]


async def _queue(conn: Any, document_id: str, *keys: str) -> None:
    for key in keys:
        await conn.execute(_QUEUE_KEY, (key, document_id))


def _recognition(row: tuple[Any, ...]) -> Recognition:
    diagnostics = row[8] or {}
    return Recognition(
        id=str(row[0]),
        attempt=row[1],
        state=row[2],
        fingerprint=row[3],
        result_id=row[4],
        native_sha256=row[5],
        artifacts=row[6] or {},
        pages=row[7] or [],
        failure_code=diagnostics.get("failure_code"),
        versions=row[9] or {},
    )


# --- stage 1: recognition -------------------------------------------------------------------------

_BASE = (
    f"SELECT {_RECOGNITION_COLS} FROM kh.recognitions"
    " WHERE document_id = %s AND sha256 = %s AND fingerprint = %s"
)


async def _finished(pool: Any, ctx: StageCtx) -> Recognition | None:
    """The finished attempt this job works on, by the identity of its input.

    In order: the attempt a job names (when it succeeded); the attempt of this very job, in any finished
    state (a crash after the attempt must not start another one); the newest ``succeeded`` one unless a new
    attempt was asked for. A ``partial``, ``failed`` or ``abandoned`` attempt of an earlier job is never
    reused.
    """
    base = (ctx.document_id, ctx.sha256, ctx.resolution.recognition_fingerprint)
    async with pool.connection() as conn:
        if ctx.recognition_id:
            cur = await conn.execute(
                _BASE + " AND id = %s AND state = 'succeeded'", (*base, ctx.recognition_id)
            )
            row = await cur.fetchone()
            if row is not None:
                return _recognition(row)
            log.warning("recognition %s is not a succeeded attempt of this input", ctx.recognition_id)
        if ctx.job_id is not None:
            cur = await conn.execute(
                _BASE + " AND job_id = %s AND state IN ('succeeded', 'partial', 'failed')"
                " ORDER BY attempt DESC LIMIT 1",
                (*base, ctx.job_id),
            )
            row = await cur.fetchone()
            if row is not None:
                return _recognition(row)
        if ctx.new_attempt:
            return None
        cur = await conn.execute(
            _BASE + " AND state = 'succeeded' ORDER BY attempt DESC LIMIT 1", base
        )
        row = await cur.fetchone()
    return None if row is None else _recognition(row)


_NEW_ATTEMPT = """
INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, job_id, kind, profile, effective)
VALUES (%s, %s, %s, %s, (SELECT coalesce(max(attempt) + 1, 0) FROM kh.recognitions
                          WHERE document_id = %s AND sha256 = %s AND fingerprint = %s),
        %s, %s, %s, %s::jsonb)
RETURNING attempt
"""


async def _claim_attempt(pool: Any, ctx: StageCtx) -> tuple[str, int] | None:
    """Take over a running attempt that nobody works on, or start the first; None when the document is gone
    or a live job of another worker owns a running attempt."""
    attempt_id = str(uuid.uuid4())
    res = ctx.resolution
    async with pool.connection() as conn, conn.transaction():
        if not await _lock(conn, ctx.document_id):
            return None
        cur = await conn.execute(
            "SELECT id, job_id FROM kh.recognitions WHERE document_id = %s AND sha256 = %s"
            " AND fingerprint = %s AND state = 'running' FOR UPDATE",
            (ctx.document_id, ctx.sha256, res.recognition_fingerprint),
        )
        running = await cur.fetchone()
        if running is not None:
            old_id, owner = running
            own = ctx.job_id is not None and owner == ctx.job_id
            if not own and owner is not None:
                cur = await conn.execute(_OWNER_ALIVE, (owner,))
                if (await cur.fetchone())[0]:
                    return None  # a live worker has it
            await conn.execute(
                "UPDATE kh.recognitions SET state = 'abandoned', finished_at = now() WHERE id = %s", (old_id,)
            )
            await _queue(conn, ctx.document_id, recognition_key(ctx.document_id, str(old_id)))
        cur = await conn.execute(
            _NEW_ATTEMPT,
            (
                attempt_id, ctx.document_id, ctx.sha256, res.recognition_fingerprint,
                ctx.document_id, ctx.sha256, res.recognition_fingerprint,
                ctx.job_id, ctx.kind, res.profile, json.dumps(res.effective),
            ),
        )
        number = (await cur.fetchone())[0]
    return attempt_id, number


async def _abandon(pool: Any, attempt_id: str) -> None:
    """Drop a claim that did no work (a busy or unreachable stage): the row would only inflate the count."""
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("DELETE FROM kh.recognitions WHERE id = %s AND state = 'running'", (attempt_id,))


_FINISH_RECOGNITION = """
UPDATE kh.recognitions
   SET state = %s, pages = %s::jsonb, diagnostics = %s::jsonb, artifacts = %s::jsonb, native_sha256 = %s,
       result_id = %s, versions = %s::jsonb, finished_at = now()
 WHERE id = %s AND state = 'running'
RETURNING id
"""
_SHARED = """
SELECT artifacts FROM kh.recognitions
 WHERE document_id = %s AND sha256 = %s AND result_id = %s AND id <> %s
   AND state IN ('succeeded', 'partial') AND artifacts <> '{}'::jsonb
 ORDER BY created_at, id LIMIT 1
"""


async def _finish_recognition(
    pool: Any,
    ctx: StageCtx,
    attempt_id: str,
    *,
    state: str,
    pages: list[dict[str, Any]],
    diagnostics: dict[str, Any],
    ref: dict[str, Any] | None,
    native_sha256: str | None,
    result_id: str,
    versions: dict[str, Any],
) -> bool:
    """Record the outcome of the attempt; False when this worker may no longer finish it.

    The object, if any, was written before this call. When the document is gone, or the attempt was taken
    over meanwhile, the key goes into the deletion queue and nothing is recorded.
    """
    key = None if ref is None else ref["key"]
    async with pool.connection() as conn, conn.transaction():
        if key is not None and not await store_if_alive(conn, ctx.document_id, key):
            return False
        if key is None and not await _lock(conn, ctx.document_id):
            return False
        artifacts: dict[str, Any] = {} if ref is None else {"document": ref}
        shared = None
        if ref is not None:
            cur = await conn.execute(_SHARED, (ctx.document_id, ctx.sha256, result_id, attempt_id))
            shared = await cur.fetchone()
        cur = await conn.execute(
            _FINISH_RECOGNITION,
            (state, json.dumps(pages), json.dumps(diagnostics),
             json.dumps(shared[0] if shared is not None else artifacts), native_sha256, result_id,
             json.dumps(versions), attempt_id),
        )
        if await cur.fetchone() is None:
            if key is not None:
                await _queue(conn, ctx.document_id, key)  # taken over: the late worker queues what it wrote
            return False
        if shared is not None and key is not None:
            await _queue(conn, ctx.document_id, key)  # an equal result: its object is the first one's
    return True


def _page_rows(pages: list[Any]) -> list[dict[str, Any]]:
    return [p.model_dump(exclude_none=True) for p in pages]


async def ensure_recognition(deps: StageDeps, ctx: StageCtx) -> Recognition | None:
    """The attempt to derive from; None when another live worker owns it or the document is gone.

    Calls ``recognize`` only when no reusable attempt exists. Raises ``StageBusy`` or ``StageUnavailable``
    after dropping its claim; a refusal of the converter is recorded as a ``failed`` attempt with its code.
    """
    pool = deps.pool
    found = await _finished(pool, ctx)
    if found is not None:
        return found
    claimed = await _claim_attempt(pool, ctx)
    if claimed is None:
        return None
    attempt_id, number = claimed
    res = ctx.resolution
    original = await read_verified(deps.blobs, ctx.blob_key, ctx.sha256)
    try:
        got = await deps.stages.recognize(
            original, ctx.content_type, res.profile, job_id=uuid.UUID(attempt_id).hex, profiles=res.profiles
        )
    except StageRejected as exc:
        code = exc.code
        result = fingerprints.result_id(
            original_sha256=ctx.sha256,
            recognition_fingerprint=res.recognition_fingerprint,
            state="failed",
            pages=[(0, code)],
            native_sha256=None,
        )
        done = await _finish_recognition(
            pool, ctx, attempt_id, state="failed", pages=[], diagnostics={"failure_code": code},
            ref=None, native_sha256=None, result_id=result, versions={},
        )
        if not done:
            return None
        return Recognition(
            attempt_id, number, "failed", res.recognition_fingerprint, result, None, {}, [], code, {}
        )
    except BaseException:
        await _abandon(pool, attempt_id)  # StageBusy, StageUnavailable, cancellation: the job runs again
        raise
    answer = got.answer
    pages = [(p.page, p.outcome) for p in answer.pages]
    failure = answer.failure_code
    if answer.state == "failed":
        pages.append((0, failure or "failed"))
    result = fingerprints.result_id(
        original_sha256=ctx.sha256,
        recognition_fingerprint=res.recognition_fingerprint,
        state=answer.state,
        pages=pages,
        native_sha256=got.native_sha256,
    )
    ref = None
    if got.native is not None:
        # the object is written after its row and before the row is finished (3.4: a crash in between is
        # taken over, and the object of the dead attempt is queued)
        ref = await write_artifact(
            deps.blobs, recognition_key(ctx.document_id, attempt_id), gzip.compress(got.native, mtime=0),
            "application/gzip",
        )
    diagnostics: dict[str, Any] = {
        "codes": [d.model_dump(exclude_none=True) for d in answer.diagnostics],
        "model_requests_sent": answer.model_requests_sent,
        "model_requests_answered": answer.model_requests_answered,
    }
    if failure:
        diagnostics["failure_code"] = failure
    versions = dict(answer.versions)
    done = await _finish_recognition(
        pool, ctx, attempt_id, state=answer.state, pages=_page_rows(answer.pages), diagnostics=diagnostics,
        ref=ref, native_sha256=got.native_sha256, result_id=result, versions=versions,
    )
    if not done:
        return None
    # an equal result shares the object of the first one: read the row back for what it names
    async with pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT {_RECOGNITION_COLS} FROM kh.recognitions WHERE id = %s", (attempt_id,)
        )
        row = await cur.fetchone()
    return None if row is None else _recognition(row)


# --- stage 2: rendition (derivation and the text gate) --------------------------------------------

_FINAL = ("passed", "degraded", "failed", "superseded")

_CLAIM_RENDITION = """
INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, job_id, versions, config,
                           recognition_id, derived_fingerprint)
VALUES (gen_random_uuid(), %s, %s, %s, 'docling', 'queued', %s, %s::jsonb, %s::jsonb, %s, %s)
ON CONFLICT (document_id, sha256, config_hash) DO NOTHING
"""
_LOCK_RENDITION = (
    "SELECT id, state, job_id, quality FROM kh.renditions"
    " WHERE document_id = %s AND sha256 = %s AND config_hash = %s FOR UPDATE"
)
_RESTORE = """
UPDATE kh.renditions
   SET state = coalesce(
         nullif(quality ->> 'state', ''),
         CASE WHEN jsonb_array_length(coalesce(quality -> 'reasons', '[]'::jsonb)) = 0
              THEN 'passed' ELSE 'degraded' END)
 WHERE id = %s AND state = 'superseded'
RETURNING state
"""
_FINISH_RENDITION = """
UPDATE kh.renditions
   SET state = %s, quality = %s::jsonb, diagnostics = %s::jsonb, artifacts = %s::jsonb, derivation_id = %s,
       finished_at = now()
 WHERE id = %s AND state = 'running'
RETURNING id
"""


async def _claim_rendition(
    pool: Any, ctx: StageCtx, rec: Recognition, config_hash: str
) -> tuple[Rendition | None, str | None]:
    """``(finished rendition, None)``, ``(None, id)`` when this worker may work, ``(None, None)`` when a live
    worker owns it or the document is gone."""
    res = ctx.resolution
    config = {
        "contract": CONTRACT_MAJOR, "quality_gate": GATE, "profile": res.profile,
        "recognition_fingerprint": res.recognition_fingerprint,
        "derived_fingerprint": res.derived_fingerprint,
        "token_budget": res.token_budget, "result_id": rec.result_id,
    }
    async with pool.connection() as conn, conn.transaction():
        if not await _lock(conn, ctx.document_id):
            return None, None
        await conn.execute(
            _CLAIM_RENDITION,
            (ctx.document_id, ctx.sha256, config_hash, ctx.job_id, json.dumps(rec.versions),
             json.dumps(config), rec.id, res.derived_fingerprint),
        )
        cur = await conn.execute(_LOCK_RENDITION, (ctx.document_id, ctx.sha256, config_hash))
        rendition_id, state, owner, quality = await cur.fetchone()
        if state in _FINAL:
            if state == "superseded":
                cur = await conn.execute(_RESTORE, (rendition_id,))
                state = (await cur.fetchone())[0]
            return Rendition(str(rendition_id), state, config_hash, quality or {}), None
        if owner is not None and owner != ctx.job_id:
            cur = await conn.execute(_OWNER_ALIVE, (owner,))
            if (await cur.fetchone())[0]:
                return None, None
        await conn.execute(
            "UPDATE kh.renditions SET state = 'running', job_id = %s WHERE id = %s",
            (ctx.job_id, rendition_id),
        )
    return None, str(rendition_id)


async def _finish_rendition(
    pool: Any, ctx: StageCtx, rendition_id: str, state: str, quality: dict[str, Any],
    diagnostics: dict[str, Any], artifacts: dict[str, Any], derivation: str | None,
) -> bool:
    """Store the outcome; False when the rendition or the document is gone, in which case the files written
    go into the deletion queue in the same transaction."""
    keys = [ref["key"] for name, ref in artifacts.items() if name != "document"]
    async with pool.connection() as conn, conn.transaction():
        if keys:
            alive = await store_if_alive(conn, ctx.document_id, keys[0])
        else:
            alive = await _lock(conn, ctx.document_id)
        if alive:
            cur = await conn.execute(
                _FINISH_RENDITION,
                (state, json.dumps(quality), json.dumps(diagnostics), json.dumps(artifacts), derivation,
                 rendition_id),
            )
            if await cur.fetchone() is not None:
                return True
        await _queue(conn, ctx.document_id, *keys)
    return False


def _quality(state: str, reasons: list[str], metrics: dict[str, Any]) -> dict[str, Any]:
    return {"state": state, "reasons": reasons, "metrics": metrics}


async def _fail(
    pool: Any, ctx: StageCtx, rec: Recognition, rendition_id: str, code: str
) -> bool:
    """A ``failed`` rendition: the reason code and no files, so review, history and --retry-failed work."""
    quality = _quality("failed", [code], {})
    diagnostics = {"error": code, "recognition": rec.id, "result_id": rec.result_id}
    ok = await _finish_rendition(pool, ctx, rendition_id, "failed", quality, diagnostics, {}, None)
    if ok:
        METRICS.rendition_final("failed")
    return ok


async def ensure_rendition(deps: StageDeps, ctx: StageCtx, rec: Recognition) -> Rendition | None:
    """The rendition of this result, derived once. None when a live worker owns it or the document is gone.

    A finished rendition of the same result and derived fingerprint is returned without any converter call.
    The derivation reads the native document of its own attempt (never another one), checks its hash, runs
    the text gate of ``integrity.py`` and writes the files under the rendition, each with the hash of its
    bytes in the name.
    """
    pool = deps.pool
    h = rendition_config_hash(rec.result_id, ctx.resolution.derived_fingerprint)
    done, rendition_id = await _claim_rendition(pool, ctx, rec, h)
    if done is not None or rendition_id is None:
        return done
    if rec.state == "failed":
        code = rec.failure_code or "converter_error"
        if not await _fail(pool, ctx, rec, rendition_id, code):
            return None
        return Rendition(rendition_id, "failed", h, _quality("failed", [code], {}))
    ref = rec.artifacts.get("document")
    if ref is None or rec.native_sha256 is None:
        raise RuntimeError(f"recognition {rec.id} has no native document")
    native = await read_native(deps.blobs, ref, rec.native_sha256)
    try:
        derived = await deps.stages.derive(
            native,
            ctx.profile,
            ctx.resolution.token_budget,
            job_id=uuid.UUID(rendition_id).hex,
            profiles=ctx.resolution.profiles,
        )
    except StageRejected as exc:
        if not await _fail(pool, ctx, rec, rendition_id, exc.code):
            return None
        return Rendition(rendition_id, "failed", h, _quality("failed", [exc.code], {}))
    markdown = normalize_extracted(derived.markdown)
    chunks = [c.model_dump(exclude_unset=True) for c in derived.chunks]
    integrity = measure(markdown, chunks)
    reasons: list[str] = []
    if integrity.verdict == "failed":
        state, reasons = "failed", ["unreadable_text"]
    elif not chunks or not markdown.strip():
        state, reasons = "failed", ["empty_text"]
    else:
        if rec.state == "partial":
            reasons.append("partial_recognition")
        if integrity.verdict == "held":
            reasons.append("some_unreadable_text")
        state = "degraded" if reasons else "passed"
    metrics = {
        "text_integrity": integrity.metrics,
        "chunks": len(chunks),
        "pages": len(rec.pages),
        "recognition": {"state": rec.state, "attempt": rec.attempt},
    }
    quality = _quality(state, reasons, metrics)
    diagnostics = {"recognition": rec.id, "attempt": rec.attempt, "result_id": rec.result_id}
    artifacts: dict[str, Any] = {}
    derivation = None
    if state != "failed":
        md_bytes = markdown.encode("utf-8")
        chunks_gz = gzip.compress(fingerprints.canonical(chunks), mtime=0)
        doc = ctx.document_id
        artifacts["markdown"] = await write_artifact(
            deps.blobs, rendition_key(doc, rendition_id, "content.md", md_bytes), md_bytes, "text/markdown"
        )
        artifacts["chunks"] = await write_artifact(
            deps.blobs, rendition_key(doc, rendition_id, "chunks.json.gz", chunks_gz), chunks_gz,
            "application/gzip",
        )
        artifacts["document"] = ref  # the object of the native document is shared, never copied
        derivation = fingerprints.derivation_id(
            result=rec.result_id,
            derived_fingerprint=ctx.resolution.derived_fingerprint,
            markdown_hash=fingerprints.markdown_sha256(markdown),
            chunks_hash=fingerprints.chunks_sha256(chunks),
        )
    finished = await _finish_rendition(
        pool, ctx, rendition_id, state, quality, diagnostics, artifacts, derivation
    )
    if not finished:
        return None
    METRICS.rendition_final(state)
    return Rendition(rendition_id, state, h, quality)


# --- stage 4: build -------------------------------------------------------------------------------


async def ensure_build(
    deps: StageDeps, document_id: str, rendition_id: str, state: str
) -> builds.Build | None:
    """The index build of a passed or degraded rendition. An existing ready, active or retired build is
    returned as it is. During an embedding outage the build is left to a ``build_index`` job, which retries
    without limit, and None is returned."""
    if deps.embedder is None or state not in ("passed", "degraded"):
        return None
    try:
        return await builds.build(
            deps.pool, deps.blobs, deps.embedder, document_id=str(document_id), rendition_id=str(rendition_id)
        )
    except EmbeddingUnavailable as exc:
        log.warning("rendition %s: no embedding, the index is built later: %s", rendition_id, exc)
        await builds.queue_build(deps.pool, str(document_id), str(rendition_id))
        return None


# --- kh.profile_state -----------------------------------------------------------------------------

_UPSERT_PROFILE = """
INSERT INTO kh.profile_state (kind, profile, content_type, converter, problems, effective,
                              recognition_fingerprint, derived_fingerprint)
VALUES ('profile', %s, %s, 'native', %s::jsonb, %s::jsonb, %s, %s)
ON CONFLICT (kind, profile, content_type) DO UPDATE
   SET converter = EXCLUDED.converter, problems = EXCLUDED.problems, effective = EXCLUDED.effective,
       recognition_fingerprint = EXCLUDED.recognition_fingerprint,
       derived_fingerprint = EXCLUDED.derived_fingerprint, updated_at = now()
"""
_UPSERT_CATALOG = """
INSERT INTO kh.profile_state (kind, catalog) VALUES ('catalog', %s::jsonb)
ON CONFLICT (kind) WHERE kind = 'catalog' DO UPDATE SET catalog = EXCLUDED.catalog, updated_at = now()
"""


async def write_profile_state(
    pool: Any, stages: StageClient, profiles: ProfilesConfig | None, names: list[str]
) -> int:
    """Resolve every profile for every content type the converter takes and store the problems, the
    redacted effective configuration and both fingerprints (3.3); also the catalogue. Returns the number of
    profile rows written. The panel reads this table and queues the job, so it needs no converter token."""
    info = await stages.info()
    catalog = await stages.catalog()
    written = 0
    async with pool.connection() as conn:
        await conn.execute(_UPSERT_CATALOG, (json.dumps(catalog),))
    for name in names:
        for content_type in sorted(info.formats):
            answer = await stages.resolve(resolve_request(name, content_type, profiles))
            problems = [p.model_dump() for p in answer.errors]
            recognition = derived = None
            if answer.ok:
                recognition = _fingerprint("recognition", answer.recognition_input)
                derived = _fingerprint("derived", answer.derived_input)
            async with pool.connection() as conn:
                await conn.execute(
                    _UPSERT_PROFILE,
                    (name, content_type, json.dumps(problems), json.dumps(answer.effective),
                     recognition, derived),
                )
            written += 1
    return written
