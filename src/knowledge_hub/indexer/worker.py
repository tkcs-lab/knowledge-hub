"""The index job worker: claims one queued job at a time and runs it (plan section 3.6)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from knowledge_hub.config import KhConfig
from knowledge_hub.embed.ollama import EmbeddingUnavailable
from knowledge_hub.enhancement.route import RouteContext
from knowledge_hub.indexer.chunker import chunk_markdown
from knowledge_hub.indexer.index_document import index_document
from knowledge_hub.indexer.process_revision import JobRefused, process_revision
from knowledge_hub.processing import builds, fingerprints, stages
from knowledge_hub.processing.profiles import PRESET_NAMES, ProfilesConfig
from knowledge_hub.processing.stage_client import StageBusy

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
BACKOFF_SECONDS = 30
UNAVAILABLE_BACKOFF_SECONDS = 60
PROFILE_STATE_RETRY_SECONDS = 30.0

_CLAIM = """
UPDATE kh.index_jobs
SET state = 'running', attempts = attempts + 1,
    claimed_at = now(), lease_until = now() + make_interval(secs => %s)
WHERE id = (
    SELECT id FROM kh.index_jobs
    WHERE ((state IN ('queued', 'failed') AND run_after <= now())
           OR (state = 'running' AND lease_until < now()))
      AND attempts < %s
      AND (%s::text[] IS NULL OR kind = ANY(%s::text[]))
      AND NOT (kind = ANY(%s::text[]))
    ORDER BY run_after, id
    FOR UPDATE SKIP LOCKED
    LIMIT 1
)
RETURNING id, kind, payload, attempts
"""

# Pending revisions of a converted original that have a usable rendition and no build that fits (plan 163,
# 3.7), without a staged text that has no assessment yet. A rendition of origin enhanced counts only as the
# document's active one, as in kh.request_index_build.
_PENDING_WITHOUT_BUILD = """
SELECT DISTINCT d.id, rn.id
  FROM kh.document_revisions r
  JOIN kh.documents d ON d.id = r.document_id
  JOIN kh.renditions rn ON rn.document_id = d.id AND rn.sha256 = r.sha256
 WHERE r.state = 'pending' AND d.state <> 'withdrawn' AND kh.is_processed_type(r.content_type)
   AND rn.state IN ('passed', 'degraded') AND (rn.origin <> 'enhanced' OR rn.id = d.active_rendition)
   -- a staged text builds only once assessed (fix-9 L): its build would fail the assessment check for ever
   AND (rn.derivation_id IS NULL OR EXISTS (SELECT 1 FROM kh.assessments a WHERE a.rendition_id = rn.id))
   AND NOT EXISTS (SELECT 1 FROM kh.index_builds b
                    WHERE b.rendition_id = rn.id AND b.state IN ('ready', 'active', 'retired')
                      AND b.audience = d.audience AND b.fingerprint = %s)
   AND NOT EXISTS (SELECT 1 FROM kh.index_jobs j
                    WHERE j.kind = 'build_index' AND j.payload ->> 'rendition_id' = rn.id::text
                      AND (j.state IN ('queued', 'running') OR (j.state = 'failed' AND j.attempts < %s)))
 ORDER BY d.id, rn.id
"""


# Built-in presets whose recognition uses the ``vlm`` pipeline (the converter's presets.py).
VLM_PRESETS = frozenset({"granite-full", "reference-kh16-granite"})

_UPSERT_ENHANCEMENT_PROFILE = """
INSERT INTO kh.profile_state (kind, profile, content_type, converter, problems, effective,
                              recognition_fingerprint, derived_fingerprint)
VALUES ('profile', %s, %s, 'enhancement', %s::jsonb, %s::jsonb, %s, %s)
ON CONFLICT (kind, profile, content_type) DO UPDATE
   SET converter = EXCLUDED.converter, problems = EXCLUDED.problems, effective = EXCLUDED.effective,
       recognition_fingerprint = EXCLUDED.recognition_fingerprint,
       derived_fingerprint = EXCLUDED.derived_fingerprint, updated_at = now()
"""

DISABLED_PROBLEM = {
    "path": "",
    "code": "enhancement_disabled",
    "message": "no enhancement converter is configured",
}


def _uses_vlm(name: str, named: Mapping[str, Any], seen: frozenset[str] = frozenset()) -> bool:
    """Whether a profile's recognition uses the ``vlm`` pipeline, itself or by its top-level ``extends``."""
    if name in VLM_PRESETS:
        return True
    body = named.get(name)
    if not isinstance(body, Mapping) or name in seen:
        return False
    recognition = body.get("recognition")
    if isinstance(recognition, Mapping) and any(
        isinstance(entry, Mapping) and entry.get("pipeline") == "vlm" for entry in recognition.values()
    ):
        return True
    parent = body.get("extends")
    return isinstance(parent, str) and _uses_vlm(parent, named, seen | {name})


def enhancement_profiles(
    names: list[str], profiles: ProfilesConfig | None, policies: Mapping[str, Any]
) -> set[str]:
    """The profiles the enhancement converter resolves (plan 163, 3.3): every profile a policy names as its
    enhancement profile, and every profile that uses the ``vlm`` pipeline."""
    named = profiles.profiles if profiles is not None else {}
    chosen = {
        p.enhancement.profile for p in policies.values()
        if getattr(getattr(p, "enhancement", None), "profile", None)
    }
    return {n for n in names if n in chosen or _uses_vlm(n, named)}


class Worker:
    def __init__(
        self,
        indexer_pool: Any,
        reader: Any,
        embedder: Any,
        config: KhConfig,
        blobs: Any = None,
        *,
        chunker_version: int = 1,
        poll_seconds: float = 2.0,
        kinds: tuple[str, ...] | None = None,
        exclude: tuple[str, ...] = (),
        lease_seconds: int = 600,
        converter: Any = None,
        processing_config: Any = None,
        describe_groups: frozenset[str] = frozenset(),
        embed_provider: str = "ollama",
        stage_client: Any = None,
        profiles: ProfilesConfig | None = None,
        enhancement: RouteContext | None = None,
        config_file: Path | None = None,
    ) -> None:
        self.config_file = config_file
        self.pool = indexer_pool
        self.reader = reader
        self.embedder = embedder
        self.config = config
        self.blobs = blobs
        self.chunker_version = chunker_version
        self.poll_seconds = poll_seconds
        self.kinds = list(kinds) if kinds is not None else None
        self.exclude = list(exclude)
        self.lease_seconds = lease_seconds
        self.converter = converter
        self.processing_config = processing_config
        self.describe_groups = describe_groups
        self.embed_provider = embed_provider
        self.stage_client = stage_client
        # the enhancement converter's client and the route conditions (plan 163, 3.10); without it every
        # enhancement profile is ``enhancement_disabled`` and no enhancement is requested
        self.enhancement = enhancement if enhancement is not None else RouteContext()
        self.profiles = profiles if profiles is not None else (
            getattr(config, "processing", None) if config is not None else None
        )
        self._identity_written = False
        self._job_id: int | None = None
        self._stop = asyncio.Event()

    async def queue_pending_builds(self) -> int:
        """Queue ``build_index`` for pending revisions that have a usable rendition and no fitting build.

        Runs at the start of the worker, after an upgrade or an embedding model change. It calls no converter,
        may run any number of times and queues nothing for a rendition that has a build or a job waiting.
        Returns the number of jobs queued.
        """
        if not await builds.write_identity(self.pool, self.embedder, self.embed_provider):
            return 0
        self._identity_written = True
        async with self.pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                "SELECT provider, model, dimension, schema_version FROM kh.index_identity"
            )
            identity = await cur.fetchone()
            if identity is None:
                return 0
            provider, model, dimension, schema = identity
            fingerprint = fingerprints.index(
                provider=provider, model=model, dimension=dimension, schema_version=schema
            )
            cur = await conn.execute(_PENDING_WITHOUT_BUILD, (fingerprint, MAX_ATTEMPTS))
            queued = 0
            for doc_id, rendition_id in await cur.fetchall():
                cur = await conn.execute(
                    "INSERT INTO kh.index_jobs (kind, payload) VALUES ('build_index', %s::jsonb)",
                    (json.dumps({"document_id": str(doc_id), "rendition_id": str(rendition_id)}),),
                )
                queued += cur.rowcount
            return queued

    def profile_names(self) -> list[str]:
        named = self.profiles.profiles if self.profiles is not None else {}
        return [*PRESET_NAMES, *sorted(named)]

    async def write_profile_state(self) -> int:
        """Resolve every profile for every content type and store problems, effective configuration and both
        fingerprints in ``kh.profile_state`` (plan 163, 3.3). Needs the stage client; returns the rows.

        A profile that a policy names as its enhancement profile, or that uses the ``vlm`` pipeline, is
        resolved by the enhancement converter; without one its rows hold the problem ``enhancement_disabled``
        and no fingerprint. Every other profile is resolved by the native converter."""
        if self.stage_client is None:
            raise RuntimeError("no stage client configured")
        names = self.profile_names()
        policies = self.config.policies if self.config is not None else {}
        enhanced = enhancement_profiles(names, self.profiles, policies)
        written = await stages.write_profile_state(
            self.pool, self.stage_client, self.profiles, [n for n in names if n not in enhanced]
        )
        return written + await self._write_enhancement_profiles(sorted(enhanced))

    async def check_candidate_profile(self, payload: dict[str, Any]) -> None:
        """Validate the profile of ``kh profile set``; the answer goes into the payload of this job (p33b)."""
        from knowledge_hub.processing.profile_check import check_candidate

        answer = await check_candidate(
            payload, config_file=self.config_file, stages=self.stage_client,
            describe_groups=self.describe_groups,
        )
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE kh.index_jobs SET payload = payload || jsonb_build_object('result', %s::jsonb)"
                " WHERE id = %s",
                (json.dumps(answer), self._job_id),
            )

    async def _write_enhancement_profiles(self, names: list[str]) -> int:
        if not names:
            return 0
        client = self.enhancement.client
        formats = sorted((await (client or self.stage_client).info()).formats)
        written = 0
        for name in names:
            for content_type in formats:
                problems: list[dict[str, Any]] = [DISABLED_PROBLEM]
                effective: dict[str, Any] = {}
                recognition = derived = None
                if client is not None:
                    try:
                        resolved = await stages.resolve(
                            client, name, content_type, self.profiles, for_enhancement=True
                        )
                    except stages.ProfileProblem as exc:
                        problems = exc.problems
                    else:
                        problems, effective = [], resolved.effective
                        recognition = resolved.recognition_fingerprint
                        derived = resolved.derived_fingerprint
                async with self.pool.connection() as conn:
                    await conn.execute(
                        _UPSERT_ENHANCEMENT_PROFILE,
                        (name, content_type, json.dumps(problems), json.dumps(effective), recognition,
                         derived),
                    )
                written += 1
        return written

    async def _claim(self) -> tuple[Any, ...] | None:
        async with self.pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                _CLAIM,
                (self.lease_seconds, MAX_ATTEMPTS, self.kinds, self.kinds, self.exclude),
            )
            return await cur.fetchone()

    async def _embed_record(self, payload: Any) -> None:
        """Chunk and embed one record; the chunk trigger copies audience and labels from the record.

        Existing chunks are deleted before the new ones are inserted, in one transaction, so a retry is safe.
        """
        record_id = payload.get("id") if isinstance(payload, dict) else None
        if not isinstance(record_id, str):
            raise ValueError("embed_record job without an id")
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT audience, blob_key, excerpt FROM kh.records WHERE id = %s", (record_id,)
            )
            row = await cur.fetchone()
        if row is None:
            return  # the record is gone; nothing to index
        audience, blob_key, excerpt = row
        if blob_key == "":
            body = excerpt  # a dataset row mirror has no blob; its text is the excerpt
        else:
            if self.blobs is None:
                raise RuntimeError("no blob store configured")
            body = (await self.blobs.get(blob_key)).decode("utf-8", errors="replace")
        nul = body.count("\x00")
        if nul:
            body = body.replace("\x00", "")
            log.warning("record %s: removed %d NUL characters before indexing", record_id, nul)
        chunks = chunk_markdown(body, str(self.chunker_version))
        embeddable = bool(self.embedder.may_embed(audience))
        vectors: list[list[float] | None] = [None] * len(chunks)
        if embeddable and chunks:
            texts = [f"{c.heading_path}\n\n{c.text}" if c.heading_path else c.text for c in chunks]
            vectors = list(await self.embedder.embed(texts))
        model = self.embedder.model if embeddable else None
        async with self.pool.connection() as conn, conn.transaction():
            # The move takes the same lock: after it, the audience read here is the final one.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"rec:{record_id}",))
            cur = await conn.execute("SELECT audience FROM kh.records WHERE id = %s", (record_id,))
            again = await cur.fetchone()
            if again is None:
                return
            if again[0] != audience:
                raise RuntimeError("record audience changed; the job is retried")
            await conn.execute("DELETE FROM kh.chunks WHERE record_id = %s", (record_id,))
            for c, vec in zip(chunks, vectors, strict=True):
                literal = None if vec is None else "[" + ",".join(repr(float(x)) for x in vec) + "]"
                await conn.execute(
                    "INSERT INTO kh.chunks (record_id, ordinal, heading_path, text, content_sha,"
                    " embedding, embedding_model, owner_key, owner_created_at, audience)"
                    " VALUES (%s, %s, %s, %s, %s, %s::vector, %s, '', now(), '')",
                    (record_id, c.ordinal, c.heading_path, c.text, c.content_sha, literal, model),
                )

    async def _dataset_refresh(self, payload: Any) -> None:
        """Re-mirror every row of one dataset, 1000 rows per transaction."""
        ds = payload.get("dataset") if isinstance(payload, dict) else None
        if not isinstance(ds, str):
            raise ValueError("dataset_refresh job without a dataset")
        after: str | None = None
        while True:
            async with self.pool.connection() as conn, conn.transaction():
                cur = await conn.execute("SELECT kh.dataset_refresh(%s, %s::uuid, 1000)", (ds, after))
                got = await cur.fetchone()
            after = None if got is None or got[0] is None else str(got[0])
            if after is None:
                return

    async def _build_index(self, payload: Any) -> None:
        """Build the index of one rendition (the document's active one when the payload names none) and
        end it as plan 163, 3.7 says: refresh, publication or activation."""
        doc_id = payload.get("document_id") if isinstance(payload, dict) else None
        if not isinstance(doc_id, str):
            raise ValueError("build_index job without a document_id")
        rendition_id = payload.get("rendition_id")
        await builds.build_index(
            self.pool, self.blobs, self.embedder, document_id=doc_id,
            rendition_id=rendition_id if isinstance(rendition_id, str) and rendition_id else None,
            job_id=self._job_id,
        )

    async def _run(self, kind: str, payload: Any = None) -> None:
        if kind == "embed_record":
            await self._embed_record(payload)
        elif kind == "index_document":
            await index_document(
                self.pool, self.blobs, self.embedder, self.chunker_version, payload, job_id=self._job_id
            )
        elif kind == "dataset_refresh":
            await self._dataset_refresh(payload)
        elif kind == "build_index":
            await self._build_index(payload)
        elif kind == "validate_profiles":
            if isinstance(payload, dict) and "profile" in payload:
                await self.check_candidate_profile(payload)  # one unsaved profile: nothing of it is stored
            else:
                await self.write_profile_state()
        elif kind == "process_revision":
            if self.stage_client is None and (self.converter is None or self.processing_config is None):
                raise RuntimeError("no converter configured")
            await process_revision(
                self.pool,
                self.blobs,
                self.converter,
                self.processing_config,
                payload,
                job_id=self._job_id,
                embedder=self.embedder,
                describe_groups=self.describe_groups,
                local_groups=frozenset(n for n, g in self.config.groups.items() if g.local_only),
                stages=self.stage_client,
                profiles=self.profiles,
                policies=self.config.policies,
                enhancement=self.enhancement,
            )
        else:
            raise ValueError(f"unknown job kind {kind}")

    async def run_once(self) -> bool:
        """Run one queued job; False when there was none."""
        if not self._identity_written:
            # before the first job, so that a build can tell whether it fits (plan 3.3)
            self._identity_written = await builds.write_identity(
                self.pool, self.embedder, self.embed_provider
            )
        job = await self._claim()
        if job is None:
            return False
        job_id, kind, payload, attempts = job
        heartbeat = asyncio.create_task(self._heartbeat(job_id))
        try:
            self._job_id = job_id  # a worker runs one job at a time
            await self._run(kind, payload)
        except (EmbeddingUnavailable, StageBusy) as exc:
            # An outage or a busy stage is not the job's fault: the claim counted an attempt, give it back.
            log.warning("index job %s: %s: %s", job_id, type(exc).__name__, exc)
            await self._stop_heartbeat(heartbeat)
            async with self.pool.connection() as conn:
                await conn.execute(
                    "UPDATE kh.index_jobs SET state = 'queued', attempts = GREATEST(attempts - 1, 0),"
                    " last_error = %s, run_after = now() + make_interval(secs => %s) WHERE id = %s",
                    (f"{type(exc).__name__}: {exc}", UNAVAILABLE_BACKOFF_SECONDS, job_id),
                )
            return True
        except JobRefused as exc:
            # refused for good (it sent nothing and changed nothing published): no retry
            log.warning("index job %s refused: %s", job_id, exc.code)
            await self._stop_heartbeat(heartbeat)
            async with self.pool.connection() as conn:
                await conn.execute(
                    "UPDATE kh.index_jobs SET state = 'failed', last_error = %s,"
                    " attempts = GREATEST(attempts, %s) WHERE id = %s",
                    (exc.code, MAX_ATTEMPTS, job_id),
                )
        except Exception as exc:
            log.exception("index job %s failed", job_id)
            await self._stop_heartbeat(heartbeat)
            await self._finish(job_id, attempts, f"{type(exc).__name__}: {exc}")
        else:
            await self._stop_heartbeat(heartbeat)
            await self._finish(job_id, attempts, None)
        finally:
            await self._stop_heartbeat(heartbeat)
        return True

    @staticmethod
    async def _stop_heartbeat(task: asyncio.Task[None]) -> None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def _heartbeat(self, job_id: int) -> None:
        """Extend the lease every third of its length while the job runs."""
        while True:
            await asyncio.sleep(self.lease_seconds / 3)
            try:
                async with self.pool.connection() as conn:
                    await conn.execute(
                        "UPDATE kh.index_jobs SET lease_until = now() + make_interval(secs => %s)"
                        " WHERE id = %s AND state = 'running'",
                        (self.lease_seconds, job_id),
                    )
            except Exception:
                log.exception("lease heartbeat for job %s failed", job_id)

    async def _finish(self, job_id: int, attempts: int, error: str | None) -> None:
        async with self.pool.connection() as conn:
            if error is None:
                await conn.execute(
                    "UPDATE kh.index_jobs SET state = 'done', last_error = NULL WHERE id = %s", (job_id,)
                )
            else:
                # 'failed' with attempts left is retried once run_after has passed (see _CLAIM);
                # after MAX_ATTEMPTS it stays failed for good.
                await conn.execute(
                    "UPDATE kh.index_jobs SET state = 'failed', last_error = %s,"
                    " run_after = now() + make_interval(secs => %s) WHERE id = %s",
                    (error, BACKOFF_SECONDS * attempts, job_id),
                )

    async def _profile_state_at_start(self, due: float | None) -> float | None:
        """Write ``kh.profile_state`` when ``due`` (a monotonic time) has come; None once written, else the
        next try. A converter that is not yet listening at the hub's start (both are recreated together after
        a changed route model) is asked again every ``PROFILE_STATE_RETRY_SECONDS`` (fix-9 B): until then a
        request would carry the fingerprint of the old identity."""
        if due is None or time.monotonic() < due:
            return due
        try:
            await self.write_profile_state()
        except Exception:
            log.exception("writing kh.profile_state at start failed; tried again later")
            return time.monotonic() + PROFILE_STATE_RETRY_SECONDS
        return None

    async def run_forever(self) -> None:
        state_due: float | None = None
        if self.stage_client is not None and (self.kinds is None or "process_revision" in self.kinds):
            state_due = await self._profile_state_at_start(0.0)
        if (self.kinds is None or "build_index" in self.kinds) and "build_index" not in self.exclude:
            try:
                queued = await self.queue_pending_builds()
                if queued:
                    log.info("queued %d build_index jobs for pending revisions", queued)
            except Exception:
                log.exception("queueing builds for pending revisions failed")
        while not self._stop.is_set():
            state_due = await self._profile_state_at_start(state_due)
            try:
                worked = await self.run_once()
            except Exception:
                log.exception("worker loop error")
                worked = False
            if not worked:
                try:
                    await asyncio.wait_for(self._stop.wait(), self.poll_seconds)
                except TimeoutError:
                    pass

    def stop(self) -> None:
        self._stop.set()
