"""The ``process_revision`` job: convert the original of a processed revision into a rendition (plan 3.7).

Plan 163, 3.7: the index of a passed or degraded rendition is built before ``kh.rendition_ready`` decides, so
a publication or activation switches text and index in one transaction. A pending revision of the published
original (a metadata-only revision) reuses the active rendition without a conversion.
"""

from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import json
import logging
import time
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from knowledge_hub.enhancement import queue as enhancement_queue
from knowledge_hub.enhancement import route as enhancement_route
from knowledge_hub.metrics import METRICS
from knowledge_hub.processing import builds
from knowledge_hub.processing import stages as staged
from knowledge_hub.processing.artifacts import artifact_key, hashed_name, write_artifact
from knowledge_hub.processing.client import ConverterBadEncoding, ConverterRejected, ConverterTimeout
from knowledge_hub.processing.config import config_hash, effective_info
from knowledge_hub.processing.integrity import GATE, measure
from knowledge_hub.processing.normalize import normalize_response
from knowledge_hub.processing.profiles import DEFAULT_PROFILE, ProfilesConfig, known_profile, profile_for
from knowledge_hub.processing.quality import assess, enrichment_incomplete
from knowledge_hub.revisions.store import read_verified

log = logging.getLogger(__name__)


class JobRefused(Exception):
    """The job ends for good with ``code``: it sent nothing and changed nothing published, and running it
    again would refuse again (the worker does not retry it)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ``payload["start"]``: the stage a job starts at (plan 163, 3.7, re-running one stage). Without it the job
# runs from the first stage and finds each finished stage itself.
START_STAGES = ("derive", "assess", "index")

_REVISION = """
SELECT r.document_id, r.blob_key, r.sha256, r.content_type, r.state, d.state,
       kh.is_processed_type(r.content_type), d.audience,
       coalesce((SELECT g.local_only FROM kh.groups g WHERE g.name = d.audience), false), d.policy
  FROM kh.document_revisions r JOIN kh.documents d ON d.id = r.document_id
 WHERE r.id = %s
"""

# A pending revision of the published original: the document's active rendition of that original, when it
# is usable. Such a revision changes only metadata and never converts (3.7).
_METADATA_ONLY = """
SELECT a.id
  FROM kh.document_revisions r
  JOIN kh.documents d ON d.id = r.document_id
  JOIN kh.document_revisions p ON p.id = d.published_revision
  JOIN kh.renditions a ON a.id = d.active_rendition
 WHERE r.id = %s AND r.state = 'pending' AND p.sha256 = r.sha256 AND a.sha256 = r.sha256
   AND a.state IN ('passed', 'degraded')
"""

_CLAIM_RENDITION = """
INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, job_id, versions, config)
VALUES (gen_random_uuid(), %s, %s, %s, 'docling', 'queued', %s, %s::jsonb, %s::jsonb)
ON CONFLICT (document_id, sha256, config_hash) DO NOTHING
"""

_LOCK_RENDITION = """
SELECT id, state, job_id FROM kh.renditions
 WHERE document_id = %s AND sha256 = %s AND config_hash = %s FOR UPDATE
"""

_OWNER_ALIVE = """
SELECT EXISTS (SELECT 1 FROM kh.index_jobs WHERE id = %s AND state = 'running' AND lease_until > now())
"""

_ACTIVE_IMAGES = """
SELECT r.quality #> '{metrics,described_images}'
  FROM kh.documents d JOIN kh.renditions r ON r.id = d.active_rendition
 WHERE d.id = %s AND r.sha256 = %s
"""

_PICK = """
SELECT r.config_hash, coalesce((r.config ->> 'attempt')::int, 0)
  FROM kh.renditions r
 WHERE r.document_id = %s AND r.sha256 = %s AND coalesce(r.config ->> 'base_hash', r.config_hash) = %s
   AND r.state IN ('passed', 'degraded')
 ORDER BY (r.id = (SELECT active_rendition FROM kh.documents WHERE id = r.document_id)) DESC,
          (r.state = 'passed') DESC, coalesce((r.config ->> 'attempt')::int, 0) DESC
 LIMIT 1
"""

# A superseded rendition comes back in the state its quality says (older rows: passed without reasons).
_RESTORE = """
UPDATE kh.renditions
   SET state = coalesce(
         nullif(quality ->> 'state', ''),
         CASE WHEN jsonb_array_length(coalesce(quality -> 'reasons', '[]'::jsonb)) = 0
              THEN 'passed' ELSE 'degraded' END)
 WHERE id = %s AND state = 'superseded'
"""

# A failed retry (attempt above 0) is deleted when a usable rendition of the same base hash exists, so it
# hides nothing and the retry can be queued again.
_DROP_FAILED_RETRY = """
DELETE FROM kh.renditions r
 WHERE r.id = %s AND r.state = 'failed' AND coalesce((r.config ->> 'attempt')::int, 0) > 0
   AND EXISTS (SELECT 1 FROM kh.renditions o
                WHERE o.document_id = r.document_id AND o.sha256 = r.sha256 AND o.id <> r.id
                  AND coalesce(o.config ->> 'base_hash', o.config_hash) = %s
                  AND o.state IN ('passed', 'degraded', 'superseded'))
"""

_FINISH = """
UPDATE kh.renditions
   SET state = %s, quality = %s::jsonb, diagnostics = %s::jsonb, artifacts = %s::jsonb, finished_at = now()
 WHERE id = %s
RETURNING id
"""

# The document row is locked so a purge (which deletes it) waits for the claim, or the claim sees it gone.
_LOCK_DOCUMENT = """
SELECT d.state FROM kh.documents d JOIN kh.document_revisions r ON r.document_id = d.id
 WHERE r.id = %s AND d.id = %s FOR UPDATE OF d
"""

_QUEUE_KEY = """
INSERT INTO kh.object_deletions (kind, value, document_id) VALUES ('key', %s, %s) ON CONFLICT DO NOTHING
"""

# The fingerprint of an enhancement profile: only a row the enhancement converter resolved without a problem
# (plan 163, 3.3); without it no enhancement is requested (``profile_not_resolved``).
_ENHANCEMENT_FINGERPRINT = """
SELECT recognition_fingerprint FROM kh.profile_state
 WHERE kind = 'profile' AND profile = %s AND content_type = %s AND converter = 'enhancement'
   AND problems = '[]'::jsonb AND recognition_fingerprint IS NOT NULL
"""


# The stored text of a converter error, by category: a converter's own message can quote the document,
# and diagnostics are never content (plan 3.3), so only the category and a fixed text are kept.
ERROR_TEXT: dict[str, str] = {
    "timeout": "the conversion timed out",
    "password_protected": "the file is password protected",
    "corrupt": "the file could not be read",
    "unsupported": "the format or a feature of the file is not supported",
    "too_many_pages": "the document has more pages than allowed",
    "page": "a page could not be converted",
    "table": "a table could not be recognised",
    "other": "the converter reported an error",
}


def attempt_hash(base_hash: str, attempt: int) -> str:
    """The configuration hash of a retry: the base hash for attempt 0, else a derived one."""
    if attempt <= 0:
        return base_hash
    return hashlib.sha256(f"{base_hash}:retry:{attempt}".encode()).hexdigest()


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


async def _ready(pool: Any, rendition_id: Any) -> None:
    await builds.rendition_ready(pool, str(rendition_id))


async def _index_and_ready(pool: Any, blobs: Any, embedder: Any, doc_id: Any, rendition_id: Any) -> None:
    """Build the index of a passed or degraded rendition, then let ``kh.rendition_ready`` decide.

    During an embedding outage the build is left to a ``build_index`` job, which retries without limit;
    ``kh.rendition_ready`` then publishes nothing and keeps the published text and its index.
    """
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT state FROM kh.renditions WHERE id = %s", (rendition_id,))
        row = await cur.fetchone()
    if row is not None:
        deps = staged.StageDeps(pool, blobs, None, embedder)
        await staged.ensure_build(deps, str(doc_id), str(rendition_id), row[0])
    await _ready(pool, rendition_id)


async def _drop_failed_retry(pool: Any, rendition_id: Any, base_hash: str) -> None:
    async with pool.connection() as conn, conn.transaction():
        await conn.execute(_DROP_FAILED_RETRY, (rendition_id, base_hash))


async def _requeue(pool: Any, rendition_id: Any) -> None:
    async with pool.connection() as conn, conn.transaction():
        await conn.execute(
            "UPDATE kh.renditions SET state = 'queued' WHERE id = %s AND state = 'running'", (rendition_id,)
        )


async def _last_attempt(pool: Any, job_id: int | None) -> bool:
    """True when the job has used its last attempt, so the worker will not run it again on its own."""
    from knowledge_hub.indexer.worker import MAX_ATTEMPTS  # the worker imports this module

    if job_id is None:
        return False
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT attempts FROM kh.index_jobs WHERE id = %s", (job_id,))
        row = await cur.fetchone()
    return row is not None and row[0] >= MAX_ATTEMPTS


async def _finish(
    pool: Any, doc_id: Any, rendition_id: Any, state: str, quality: Any, diagnostics: Any, artifacts: dict
) -> bool:
    """Store the outcome; False when the rendition is gone (deleted while converting).

    The artifacts already written then have no row to name them, so their keys go into the deletion queue in
    the same transaction.
    """
    async with pool.connection() as conn, conn.transaction():
        cur = await conn.execute(
            _FINISH, (state, _dump(quality), _dump(diagnostics), _dump(artifacts), rendition_id)
        )
        if await cur.fetchone() is not None:
            return True
        for ref in artifacts.values():
            await conn.execute(_QUEUE_KEY, (ref["key"], doc_id))
    return False


async def _fail(pool: Any, doc_id: Any, rendition_id: Any, reason: str, detail: str) -> bool:
    quality = {"reasons": [reason], "metrics": {}}
    if not await _finish(pool, doc_id, rendition_id, "failed", quality, {"error": detail}, {}):
        return False
    METRICS.rendition_final("failed")
    return True


def _artifact_name(name: str, data: bytes) -> str:
    """Every new file keeps the hash of its bytes in the name (plan 163, 3.4): a retried job whose converter
    answered differently must not collide with the write-once artifact of an earlier try."""
    return hashed_name(name, data)


def _record_enrichment(enrichment: Any) -> None:
    METRICS.enrichment_final(enrichment.status)
    for item in enrichment.items:
        METRICS.enrichment_picture(item.outcome, item.prompt_tokens, item.completion_tokens)
        if item.outcome != "too_small" and item.seconds > 0:
            METRICS.enrichment_seconds(item.seconds)


async def _request_enhancement(
    pool: Any,
    enhancement: enhancement_route.RouteContext | None,
    policy_config: Any,
    *,
    document_id: str,
    sha256: str,
    content_type: str,
    job_id: int | None,
    local_groups: frozenset[str],
    policies: Mapping[str, Any] | None,
) -> None:
    """Ask for the enhancement of this original after its native result, for ``mode: automatic`` (3.8).

    Only when the route allows it now (3.10) and the enhancement converter resolved the policy's profile
    (3.3). A refusal of any kind, and any error here, changes neither the job nor what ``kh.rendition_ready``
    decided: it is logged, and nothing is sent.
    """
    settings = getattr(policy_config, "enhancement", None)
    if enhancement is None or getattr(settings, "mode", None) != "automatic":
        return
    try:
        decision = await enhancement_route.decide(
            pool, enhancement, document_id, local_groups=local_groups, policies=policies
        )
        # a runtime that is away (offline for days, or busy) is no refusal: the request waits in the durable
        # queue, and every page still needs the whole decision, with the identity confirmed, at its run
        if not decision.ok and decision.code != enhancement_route.RUNTIME_UNAVAILABLE:
            log.info("document %s: no enhancement requested: %s", document_id, decision.code)
            return
        async with pool.connection() as conn:
            cur = await conn.execute(_ENHANCEMENT_FINGERPRINT, (settings.profile, content_type))
            row = await cur.fetchone()
            if row is None:
                log.info("document %s: no enhancement requested: profile_not_resolved", document_id)
                return
            answer = await enhancement_queue.request(
                conn, document_id, sha256, row[0], origin="automatic", requested_by=f"job:{job_id}",
                max_queued=enhancement.max_queued,
            )
        log.info("document %s: enhancement request: %s", document_id, answer.get("result"))
    except Exception:
        log.exception("document %s: the enhancement request failed; the job goes on", document_id)


_INGESTION_MARK = "SELECT ingest_revision_id FROM kh.index_jobs WHERE id = %s AND kind = 'process_revision'"


async def _may_request(pool: Any, job_id: int | None, revision_id: str, payload: dict[str, Any]) -> bool:
    """Only the ingestion of a new revision, and the retries of that job, may ask for an enhancement (plan
    163, 3.8; review finding F26).

    The decision is positive and durable: the job row must carry ``ingest_revision_id`` equal to the revision
    it processes. Only migrator definers write that column (migration 0046): ``kh.submit_revision`` when it
    queues a processed revision, and ``kh.queue_ingestion_retry`` for a pending revision whose first run ended
    without a text. A retry or a reclaimed lease keeps the row, so a job that crashed after publishing and
    before asking still asks. A job without the mark never asks: one queued before 0046 (0.13.1 and earlier),
    one the worker role queued (``kh reprocess``, the stage commands, a test), a job without an id, and any
    unknown producer. A payload that repeats a stage or names a profile never asks either, mark or not."""
    if job_id is None:
        return False
    if payload.get("start") is not None or payload.get("profile") is not None:
        return False
    if payload.get("reprocess") is True:
        return False
    async with pool.connection() as conn:
        cur = await conn.execute(_INGESTION_MARK, (job_id,))
        row = await cur.fetchone()
    return row is not None and row[0] is not None and str(row[0]) == revision_id


async def _process_staged(
    pool: Any,
    blobs: Any,
    stages: Any,
    profiles: ProfilesConfig | None,
    profile: str,
    payload: dict[str, Any],
    *,
    document_id: str,
    blob_key: str,
    sha256: str,
    content_type: str,
    job_id: int | None,
    embedder: Any,
    request: Any = None,
) -> None:
    """Every profile but ``legacy-v1``: each stage finds its finished row first, so a crash after any stage
    repeats only the open one. A converter without v2 fails the job (``converter_too_old``) and nothing
    published changes. A profile that sends pages ends the job with ``sends_pages_needs_enhancement`` before
    anything is sent. ``request`` asks for the enhancement after the native result."""
    if stages is None:
        raise RuntimeError("no stage client configured")
    await staged.check_v2(stages)
    try:
        resolution = await staged.resolve(stages, profile, content_type, profiles)
    except staged.ProfileProblem as exc:
        if any(p.get("code") == staged.SENDS_PAGES for p in exc.problems):
            log.warning("document %s: profile %s sends pages; only an enhancement may use it", document_id,
                        profile)
            raise JobRefused(staged.SENDS_PAGES) from exc
        raise
    if resolution.sends_pages:  # resolve refuses it already; never send pages from the native lane
        raise JobRefused(staged.SENDS_PAGES)
    start = payload.get("start")
    named = payload.get("recognition_id")
    ctx = staged.StageCtx(
        document_id=document_id,
        sha256=sha256,
        blob_key=blob_key,
        content_type=content_type,
        resolution=resolution,
        job_id=job_id,
        recognition_id=named if isinstance(named, str) and named else None,
        new_attempt=payload.get("new_attempt") is True,
    )
    deps = staged.StageDeps(pool, blobs, stages, embedder)
    if start == "assess":
        # from the stored text: no recognition, no derivation
        stored = await staged.existing_rendition(deps, ctx)
        if stored is None:
            log.warning("document %s has no stored text to assess again", document_id)
            return
        final = await _last_attempt(pool, job_id)
        staged.require_assessment(await staged.ensure_assessment(deps, ctx, stored.id, final=final))
        # the open candidates too, by the rules of a full run (eligibility, grants, local-only, held ones)
        await staged.assess_open_candidates(deps, ctx)
        await _index_and_ready(pool, blobs, embedder, document_id, stored.id)
        return
    if start == "derive":
        # from the stored recognition: the recognizer is never called
        recognition = await staged.existing_recognition(deps, ctx)
        if recognition is None and not ctx.new_attempt:
            # an earlier release's stored native document (kh processing backfill): read, never recognized
            recognition = await staged.legacy_recognition(deps, ctx)
        if recognition is None:
            log.warning("document %s has no stored recognition to derive from", document_id)
            return
    else:
        recognition = await staged.ensure_recognition(deps, ctx)
    if recognition is None:
        return  # another live worker owns the attempt, or the document is gone
    rendition = await staged.ensure_rendition(deps, ctx, recognition)
    if rendition is None:
        return
    # step 3 of 3.7: assess the stored text; evidence that is not available gives ``uncertain``
    # (incomplete_checks) and the publication follows the policy as before
    # a text without an assessment is never built (F11): a busy evidence stage re-queues the job
    final = await _last_attempt(pool, job_id)
    staged.require_assessment(await staged.ensure_assessment(deps, ctx, rendition.id, final=final))
    await staged.assess_open_candidates(deps, ctx)
    await _index_and_ready(pool, blobs, embedder, document_id, rendition.id)
    if request is not None:
        await request()


async def process_revision(
    pool: Any,
    blobs: Any,
    client: Any,
    cfg: Any,
    payload: Any,
    *,
    job_id: int | None = None,
    embedder: Any = None,
    describe_groups: frozenset[str] = frozenset(),
    local_groups: frozenset[str] = frozenset(),
    stages: Any = None,
    profiles: ProfilesConfig | None = None,
    policies: Mapping[str, Any] | None = None,
    enhancement: enhancement_route.RouteContext | None = None,
) -> None:
    """Convert one revision. ``local_groups`` are the groups ``kh.yaml`` marks local-only.

    With an ``embedder`` the index of a passed or degraded result is built before it may publish; without
    one ``kh.rendition_ready`` queues a ``build_index`` job.

    The profile of the document (3.6) decides the path. ``legacy-v1`` is the v1 call with today's rules;
    any other profile runs the resumable stages of ``processing/stages.py`` through ``stages`` (the v2
    client): resolve, recognize, derive, the text gate, build, ``kh.rendition_ready``. After the native result
    of a policy with ``enhancement.mode: automatic`` it asks for an enhancement through ``enhancement`` (the
    enhancement converter's client and the route conditions), only when the route allows it.
    """
    rev_id = payload.get("revision_id") if isinstance(payload, dict) else None
    if not isinstance(rev_id, str):
        raise ValueError("process_revision job without a revision_id")
    async with pool.connection() as conn:
        cur = await conn.execute(_REVISION, (rev_id,))
        row = await cur.fetchone()
    if row is None:
        return
    (doc_id, blob_key, sha256, content_type, rev_state, doc_state, processed, audience, applied_local,
     policy) = row
    if rev_state not in ("pending", "published") or doc_state == "withdrawn" or not processed:
        return
    if blobs is None:
        raise RuntimeError("no blob store configured")
    if rev_state == "pending":
        async with pool.connection() as conn:
            cur = await conn.execute(_METADATA_ONLY, (rev_id,))
            reused = await cur.fetchone()
        if reused is not None:
            # a metadata-only revision: the active rendition, even when the converter changed since
            await _index_and_ready(pool, blobs, embedder, doc_id, reused[0])
            return

    start = payload.get("start")
    if start is not None and start not in START_STAGES:
        raise ValueError(f"process_revision job with an unknown start stage {start!r}")
    if start == "index":
        # the embedding only: the stored chunk file of the active text is embedded again; nothing is
        # recognized, derived or assessed, and no converter is asked
        if embedder is None:
            raise RuntimeError("no embedder configured")
        await builds.build_index(pool, blobs, embedder, document_id=str(doc_id), job_id=job_id)
        return
    policy_config = (policies or {}).get(policy)
    profile = profile_for(content_type, policy_config, profiles)
    chosen = payload.get("profile")
    if chosen is not None:
        # kh reprocess --profile: one run with this profile (native result only, never an enhancement)
        if not isinstance(chosen, str) or not known_profile(chosen, profiles.profiles if profiles else {}):
            raise ValueError("process_revision job with an unknown profile")
        profile = chosen
    if start is not None and profile == DEFAULT_PROFILE:
        log.warning("document %s uses legacy-v1, which has no stages to start at: %s", doc_id, start)
        return
    if profile != DEFAULT_PROFILE:

        async def request() -> None:
            await _request_enhancement(
                pool, enhancement, policy_config, document_id=str(doc_id), sha256=sha256,
                content_type=content_type, job_id=job_id, local_groups=local_groups, policies=policies,
            )

        await _process_staged(
            pool, blobs, stages, profiles, profile, payload, document_id=str(doc_id), blob_key=blob_key,
            sha256=sha256, content_type=content_type, job_id=job_id, embedder=embedder,
            request=request if await _may_request(pool, job_id, rev_id, payload) else None,
        )
        return

    converter_info = (await client.info()).model_dump()
    info, describe = effective_info(
        converter_info,
        audience=audience,
        content_type=content_type,
        groups=describe_groups,
        local_only=applied_local or audience in local_groups,
    )
    base = config_hash(cfg, info)
    attempt = payload.get("attempt")
    if isinstance(attempt, int) and not isinstance(attempt, bool) and attempt >= 0:
        h = attempt_hash(base, attempt)
    else:
        # no attempt asked for: the document's active rendition of this base hash, else the best usable one
        async with pool.connection() as conn:
            cur = await conn.execute(_PICK, (doc_id, sha256, base))
            picked = await cur.fetchone()
        h, attempt = picked if picked is not None else (base, 0)
    config = {**asdict(cfg), "contract": 1, "quality_gate": GATE, "base_hash": base, "attempt": attempt}

    async with pool.connection() as conn, conn.transaction():
        cur = await conn.execute(_LOCK_DOCUMENT, (rev_id, doc_id))
        locked = await cur.fetchone()
        if locked is None or locked[0] == "withdrawn":
            return  # the revision is gone or the document withdrawn: claim nothing
        await conn.execute(_CLAIM_RENDITION, (doc_id, sha256, h, job_id, _dump(info), _dump(config)))
        cur = await conn.execute(_LOCK_RENDITION, (doc_id, sha256, h))
        rendition_id, state, owner = await cur.fetchone()
        if state in ("passed", "degraded", "failed", "superseded"):
            final = True
        else:
            final = False
            if owner is not None and owner != job_id:
                cur = await conn.execute(_OWNER_ALIVE, (owner,))
                if (await cur.fetchone())[0]:
                    return  # another live job owns this rendition
            await conn.execute(
                "UPDATE kh.renditions SET state = 'running', job_id = %s WHERE id = %s",
                (job_id, rendition_id),
            )
    if final:
        if state == "superseded":
            async with pool.connection() as conn, conn.transaction():
                await conn.execute(_RESTORE, (rendition_id,))
        # idempotent: publishes or activates what an earlier run left
        await _index_and_ready(pool, blobs, embedder, doc_id, rendition_id)
        return

    started = time.monotonic()
    try:
        data = await read_verified(blobs, blob_key, sha256)
        started = time.monotonic()
        resp = await (
            client.convert(data, content_type, cfg, describe=True)
            if describe
            else client.convert(data, content_type, cfg)
        )
    except ConverterTimeout as exc:
        METRICS.conversion_seconds(time.monotonic() - started)
        if not await _fail(pool, doc_id, rendition_id, "timeout_total", str(exc)[:200]):
            return
        await _ready(pool, rendition_id)
        await _drop_failed_retry(pool, rendition_id, base)
        return
    except ConverterBadEncoding as exc:
        METRICS.conversion_seconds(time.monotonic() - started)
        if not await _fail(pool, doc_id, rendition_id, "invalid_encoding", str(exc)[:200]):
            return
        await _ready(pool, rendition_id)
        await _drop_failed_retry(pool, rendition_id, base)
        return
    except ConverterRejected as exc:
        METRICS.conversion_seconds(time.monotonic() - started)
        if not await _fail(pool, doc_id, rendition_id, "converter_error", str(exc)[:200]):
            return
        await _ready(pool, rendition_id)
        await _drop_failed_retry(pool, rendition_id, base)
        return
    except Exception as exc:  # ConverterUnavailable and anything unexpected: the job retries and runs again
        if await _last_attempt(pool, job_id):
            # no retry follows: a failed rendition is what kh reprocess --retry-failed queues again
            detail = f"{type(exc).__name__}: {exc}"[:200]
            if await _fail(pool, doc_id, rendition_id, "converter_error", detail):
                await _ready(pool, rendition_id)
                await _drop_failed_retry(pool, rendition_id, base)
        else:
            await _requeue(pool, rendition_id)
        raise

    METRICS.conversion_seconds(time.monotonic() - started)
    markdown, chunks = normalize_response(resp)
    enrichment = resp.enrichment
    q = assess(resp, content_type, integrity=measure(markdown, chunks))
    if enrichment is not None:
        _record_enrichment(enrichment)
        async with pool.connection() as conn:
            cur = await conn.execute(_ACTIVE_IMAGES, (doc_id, sha256))
            earlier = await cur.fetchone()
        q = enrichment_incomplete(q, enrichment, list(earlier[0] or []) if earlier else [])
    recovery = q.metrics.get("text_recovery")
    if recovery is not None:
        METRICS.text_recovery(recovery["outcome"])
    quality: dict[str, Any] = {"reasons": q.reasons, "metrics": {**q.metrics, "chunks": len(chunks)}}
    diagnostics = {
        "errors": [
            {"category": e.category, "message": ERROR_TEXT.get(e.category, ERROR_TEXT["other"])}
            for e in resp.errors
        ],
        "seconds": resp.stats.seconds,
        "peak_rss_bytes": resp.stats.peak_rss_bytes,
    }
    if enrichment is not None:
        # identity and per-picture outcomes only: never the text of a description
        diagnostics["enrichment"] = {
            "model": enrichment.model,
            "model_revision": enrichment.model_revision,
            "prompt_sha256": enrichment.prompt_sha256,
            "items": [i.model_dump() for i in enrichment.items],
        }
    artifacts: dict[str, Any] = {}
    state_out = q.state
    if state_out in ("passed", "degraded"):
        try:
            document = base64.b64decode(resp.document_gz_b64, validate=True)
        except binascii.Error:
            state_out = "failed"
            quality["reasons"] = ["converter_error"]
            diagnostics["error"] = "invalid document encoding"
        else:
            chunks_gz = gzip.compress(_dump(chunks).encode("utf-8"), mtime=0)
            md_bytes = markdown.encode("utf-8")

            def key(name: str, data: bytes) -> str:
                return artifact_key(str(doc_id), sha256, h, _artifact_name(name, data))

            artifacts["markdown"] = await write_artifact(
                blobs, key("content.md", md_bytes), md_bytes, "text/markdown"
            )
            artifacts["document"] = await write_artifact(
                blobs, key("document.json.gz", document), document, "application/gzip"
            )
            artifacts["chunks"] = await write_artifact(
                blobs, key("chunks.json.gz", chunks_gz), chunks_gz, "application/gzip"
            )
    quality["state"] = state_out  # a later restore of this rendition (3.6) needs it
    if not await _finish(pool, doc_id, rendition_id, state_out, quality, diagnostics, artifacts):
        return
    await _index_and_ready(pool, blobs, embedder, doc_id, rendition_id)
    if state_out == "failed":
        await _drop_failed_retry(pool, rendition_id, base)
    METRICS.rendition_final(state_out)
