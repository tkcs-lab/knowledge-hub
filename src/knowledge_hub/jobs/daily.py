"""``kh daily``: recompute ``stale`` on documents and purge what has expired."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from knowledge_hub.revisions import object_queue

log = logging.getLogger("knowledge_hub.jobs")

ORPHAN_AGE = timedelta(days=1)  # an object that no row names goes only when it is older (3.4, Crash)
DERIVED_RE = re.compile(r"derived/([0-9a-f-]{36})/(.+)")


def clock() -> datetime:
    """The time the processing cleanup works at; tests move it."""
    return datetime.now(UTC)


async def run_daily(indexer_pool: Any) -> int:
    """Set ``stale = coalesce(review_by < current_date, false)``.

    A document without a review date is never stale.

    Returns the number of documents whose stale flag changed. The chunk rows follow the
    document through the ``owner_propagate_to_chunks`` trigger.
    """
    async with indexer_pool.connection() as conn, conn.transaction():
        flipped = await conn.execute(
            "UPDATE kh.documents SET stale = coalesce(review_by < current_date, false)"
            " WHERE stale IS DISTINCT FROM coalesce(review_by < current_date, false)"
        )
        return flipped.rowcount


async def purge_identity(indexer_pool: Any) -> int:
    """Delete expired OAuth state through ``kh.oauth_purge()``; return the number of rows removed."""
    async with indexer_pool.connection() as conn, conn.transaction():
        cur = await conn.execute("SELECT kh.oauth_purge()")
        row = await cur.fetchone()
        return int(row[0])


async def purge_dataset_history(indexer_pool: Any, days: int) -> int:
    """Delete dataset history versions closed more than ``days`` days ago; return how many went."""
    async with indexer_pool.connection() as conn, conn.transaction():
        cur = await conn.execute("SELECT kh.dataset_history_purge(%s::int)", (days,))
        row = await cur.fetchone()
        return int(row[0])


async def purge_records(indexer_pool: Any, blobs: Any, days: int) -> tuple[int, int]:
    """Purge records hidden by a removal more than ``days`` days ago; return ``(purged, blob_failures)``.

    A claim moves rows to reason 'purge' in its own transaction; the blob goes next, and the row
    only in a later transaction, so a record restored in between never loses its body.
    """
    failed: set[Any] = set()
    purged = 0
    for _ in range(20):
        async with indexer_pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                "SELECT rec_id, rec_blob_key FROM kh.records_purge_claim(%s::int, 200, %s::uuid[])",
                (days, list(failed)),
            )
            claimed = await cur.fetchall()
        if not claimed:
            break
        done = []
        for rec_id, key in claimed:
            try:
                if key:
                    await blobs.delete(key)
            except Exception:
                log.warning("record blob delete failed for %s", rec_id)
                failed.add(rec_id)
            else:
                done.append(rec_id)
        if done:
            async with indexer_pool.connection() as conn, conn.transaction():
                cur = await conn.execute("SELECT kh.records_purge_delete(%s::uuid[])", (done,))
                row = await cur.fetchone()
                purged += int(row[0])
    return purged, len(failed)


async def purge_documents(indexer_pool: Any, blobs: Any, days: int) -> tuple[int, int]:
    """Purge documents withdrawn more than ``days`` days ago; return ``(purged, blob_failures)``.

    ``kh.documents_purge`` deletes the rows (revisions and chunks with them) in its own transaction; database
    triggers queue their files (plan 157, 3.1), and ``drain`` deletes the queue after the commit. A failed
    delete stays queued and is tried again by the next call, so no object is orphaned.
    """
    async with indexer_pool.connection() as conn, conn.transaction():
        cur = await conn.execute(
            "SELECT id FROM kh.documents"
            " WHERE state = 'withdrawn' AND withdrawn_at < now() - make_interval(days => %s::int)"
            " ORDER BY id",
            (days,),
        )
        doc_ids = [str(row[0]) for row in await cur.fetchall()]
        await conn.execute("SELECT * FROM kh.documents_purge(%s::int)", (days,))
    result = await object_queue.drain(indexer_pool, blobs)
    if result.failed:
        log.warning("object deletions failed: %s", result.failed)
    return len(doc_ids), result.failed


async def purge_uploads(indexer_pool: Any, blobs: Any, days: int = 7) -> tuple[int, int, int]:
    """Purge uploads (plan 111, 3.6); return ``(expired, consumed, blob_failures)``.

    Expired, unconsumed uploads go with their blobs: the rows in one transaction, the blobs after the
    commit. A consumption locks the row and needs ``expires_at > now()``, so a row deleted here was never
    used by a revision. Consumed rows older than ``days`` days go without their blobs, which are now
    revision blobs.
    """
    async with indexer_pool.connection() as conn, conn.transaction():
        cur = await conn.execute(
            "DELETE FROM kh.uploads WHERE consumed_at IS NULL AND expires_at < now() RETURNING blob_key"
        )
        keys = [row[0] for row in await cur.fetchall()]
        consumed = await conn.execute(
            "DELETE FROM kh.uploads WHERE consumed_at IS NOT NULL"
            " AND consumed_at < now() - make_interval(days => %s::int)",
            (days,),
        )
    failed = 0
    for key in keys:
        try:
            await blobs.delete(key)
        except Exception:
            log.warning("upload blob delete failed for %s", key)
            failed += 1
    return len(keys), consumed.rowcount, failed


# --------------------------------------------------------------------------------------------------------
# Processing results (plan 163, 3.12, 3.4): builds, renditions, recognitions, attempts and stored files.
#
# A wrong deletion cannot be undone, so every rule below names what is kept and anything not named there
# stays. One document at a time, under its advisory lock and row lock (the order of every definer), the
# state is read again, decided by ``plan_document`` (pure, so a test reads the rule) and deleted in the same
# transaction; the files of deleted rows go into the deletion queue in that transaction, and ``drain``
# deletes them afterwards, so a failed store call is tried again by the next run and stops no other step.
# ``kh.object_deletions`` protects a key that a remaining row still names.
# --------------------------------------------------------------------------------------------------------


@dataclass
class Cleanup:
    """What one cleanup removed (or, as a dry run, would remove)."""

    builds: int = 0
    renditions: int = 0
    recognitions: int = 0
    attempts: int = 0
    orphans: int = 0
    grants: int = 0
    grants_left: int = 0  # ended grants that this role may not delete (see ``purge_grants``)
    busy: int = 0  # documents left for the next run: a job or a lease of the document is running
    errors: int = 0  # documents or steps that failed; nothing of theirs was deleted
    failed: int = 0  # object deletions that failed and stay queued

    def line(self, dry_run: bool = False) -> str:
        head = "processing cleanup (dry run, nothing changed)" if dry_run else "processing cleanup"
        text = (
            f"{head}: builds {self.builds}; renditions {self.renditions}; recognitions {self.recognitions}"
            f"; attempts {self.attempts}; objects without a row {self.orphans}; expired grants {self.grants}"
        )
        if self.grants_left:
            text += f" (left in place: {self.grants_left})"
        if self.busy:
            text += f"; documents busy: {self.busy}"
        if self.errors:
            text += f"; errors: {self.errors}"
        if self.failed:
            text += f"; object deletions failed: {self.failed}"
        return text


def keys_of(artifacts: Any) -> set[str]:
    """Every stored key that an ``artifacts`` document names (the value of any ``key`` at any depth)."""
    found: set[str] = set()
    if isinstance(artifacts, dict):
        for name, value in artifacts.items():
            if name == "key" and isinstance(value, str) and value:
                found.add(value)
            else:
                found |= keys_of(value)
    elif isinstance(artifacts, list):
        for value in artifacts:
            found |= keys_of(value)
    return found


@dataclass(frozen=True)
class RenditionRow:
    id: str
    sha256: str
    state: str
    accepted: bool
    first_active_at: datetime | None
    created_at: datetime
    finished_at: datetime | None
    recognition_id: str | None
    keys: frozenset[str]


@dataclass(frozen=True)
class BuildRow:
    id: str
    rendition_id: str
    state: str
    created_at: datetime
    activated_at: datetime | None
    granted: bool  # an unexpired candidate grant names it


@dataclass(frozen=True)
class RecognitionRow:
    id: str
    sha256: str
    kind: str
    state: str
    result_id: str | None
    created_at: datetime
    finished_at: datetime | None
    keys: frozenset[str]


@dataclass(frozen=True)
class Snapshot:
    """Everything the decision reads about one document."""

    active: str | None
    live_originals: frozenset[str]  # originals of published, pending and change-requested revisions
    renditions: tuple[RenditionRow, ...]
    builds: tuple[BuildRow, ...]
    recognitions: tuple[RecognitionRow, ...]
    promotions: tuple[tuple[datetime, frozenset[str]], ...]  # (time, renditions and builds it names)
    promoted: frozenset[str]  # the text of every decision: promoted, rolled back to, accepted, rejected
    cited: frozenset[str]  # renditions named by a verification or by a chunk
    compared: tuple[tuple[str, str], ...]  # (rendition, result_id) of the native result it was compared to


@dataclass
class Plan:
    builds: list[str] = field(default_factory=list)  # explicit; the builds of a removed rendition go with it
    renditions: list[str] = field(default_factory=list)
    recognitions: list[str] = field(default_factory=list)  # with their last rendition
    attempts: list[str] = field(default_factory=list)  # partial, failed or abandoned, without a rendition
    keys: list[str] = field(default_factory=list)  # files of the deleted rows that no kept row names
    build_total: int = 0
    kept: dict[str, str] = field(default_factory=dict)  # rendition or build id -> why it stays


def plan_document(s: Snapshot, keep_builds: int, cutoff: datetime) -> Plan:
    """What ``kh daily`` removes of one document; everything not named here stays.

    Kept renditions: one in progress; the active one; one that a decision made its text (promoted, rolled
    back to, accepted, rejected), that a verification names or that a chunk cites; an accepted one; the
    newest retired one and the one of every retained retired build; every one of an original that a live
    revision has, except a superseded one (open candidates, held replacements, failed ones that review
    shows); and any that something touched after ``cutoff``. Kept builds: the active one, one with an
    unexpired grant, the ``keep_builds`` newest retired ones, a ready one of a text that is kept (a retired
    text is rebuilt from its chunk file when it is rolled back to), and any touched after ``cutoff``.
    A recognition goes only with its last rendition; a ``partial``, ``failed`` or ``abandoned`` attempt
    goes when it has no rendition and is older than ``cutoff``. A running one, the newest succeeded native
    one of a live original and one that a kept assessment compared stay always.
    """
    plan = Plan()
    named = s.promoted | s.cited
    # when something last happened to a rendition or a build: its own times, those of its builds and
    # renditions, and every promotion that names it or the other one of the pair
    touched: dict[str, datetime] = {}
    for r in s.renditions:
        touched[r.id] = max(t for t in (r.created_at, r.finished_at, r.first_active_at) if t is not None)
    for b in s.builds:
        touched[b.id] = max(t for t in (b.created_at, b.activated_at) if t is not None)
    for b in s.builds:
        touched[b.rendition_id] = max(touched[b.rendition_id], touched[b.id])
    for at, names in s.promotions:
        for b in s.builds:
            if b.id in names or b.rendition_id in names:
                touched[b.id] = max(touched[b.id], at)
                touched[b.rendition_id] = max(touched[b.rendition_id], at)
        for r in s.renditions:
            if r.id in names:
                touched[r.id] = max(touched[r.id], at)

    retired_builds = sorted(
        (b for b in s.builds if b.state == "retired"),
        key=lambda b: (b.activated_at or b.created_at, b.id),
        reverse=True,
    )
    kept_retired_builds = {b.id for b in retired_builds[: max(keep_builds, 0)]}
    ever_active = sorted(
        (r for r in s.renditions if r.first_active_at is not None and r.id != s.active),
        key=lambda r: (r.first_active_at, r.created_at, r.id),
        reverse=True,
    )
    newest_retired = {ever_active[0].id} if ever_active else set()
    of_kept_retired_build = {b.rendition_id for b in s.builds if b.id in kept_retired_builds}

    def why_rendition(r: RenditionRow) -> str | None:
        if r.state in ("queued", "running"):
            return "in_progress"
        if r.id == s.active:
            return "active"
        if r.id in named:
            return "named"
        if r.accepted:
            return "accepted"
        if r.id in newest_retired:
            return "newest_retired"
        if r.id in of_kept_retired_build:
            return "retired_build"
        if r.sha256 in s.live_originals and r.state != "superseded":
            return "live_original"
        if touched[r.id] >= cutoff:
            return "young"
        return None

    removed_renditions: list[RenditionRow] = []
    kept_renditions: list[RenditionRow] = []
    for r in s.renditions:
        reason = why_rendition(r)
        if reason is None:
            removed_renditions.append(r)
        else:
            kept_renditions.append(r)
            plan.kept[r.id] = reason
    removed_ids = {r.id for r in removed_renditions}
    plan.renditions = [r.id for r in removed_renditions]

    for b in s.builds:
        if b.rendition_id in removed_ids:
            plan.build_total += 1  # it goes with its rendition
            continue
        reason: str | None = None
        if b.state == "active":
            reason = "active"
        elif b.granted:
            reason = "granted"
        elif b.id in kept_retired_builds:
            reason = "retired_kept"
        elif b.state == "ready" and plan.kept.get(b.rendition_id) not in (
            None,
            "newest_retired",
            "retired_build",
        ):
            reason = "ready_of_kept_text"
        elif touched[b.id] >= cutoff:
            reason = "young"
        if reason is None:
            plan.builds.append(b.id)
            plan.build_total += 1
        else:
            plan.kept[b.id] = reason

    kept_recs = {r.recognition_id for r in kept_renditions if r.recognition_id}
    removed_recs = {r.recognition_id for r in removed_renditions if r.recognition_id}
    compared = {res for rid, res in s.compared if rid not in removed_ids}
    newest_native: set[str] = set()
    for sha in s.live_originals:
        pool = [
            g
            for g in s.recognitions
            if g.sha256 == sha and g.kind == "native" and g.state == "succeeded" and g.keys
        ]
        if pool:
            newest_native.add(max(pool, key=lambda g: (g.finished_at or g.created_at, g.created_at, g.id)).id)
    gone_recs: list[RecognitionRow] = []
    for g in s.recognitions:
        if g.state == "running" or g.id in kept_recs or g.id in newest_native:
            continue
        if g.result_id is not None and g.result_id in compared:
            continue
        if g.id in removed_recs:
            plan.recognitions.append(g.id)
            gone_recs.append(g)
        elif g.state in ("partial", "failed", "abandoned") and (g.finished_at or g.created_at) < cutoff:
            plan.attempts.append(g.id)
            gone_recs.append(g)

    kept_keys: set[str] = set()
    for r in kept_renditions:
        kept_keys |= r.keys
    for g in s.recognitions:
        if g not in gone_recs:
            kept_keys |= g.keys
    files: set[str] = set()
    for r in removed_renditions:
        files |= r.keys
    for g in gone_recs:
        files |= g.keys
    plan.keys = sorted(files - kept_keys)
    return plan


_DOCUMENTS_DUE = """
SELECT d.id::text FROM kh.documents d
 WHERE d.purged_at IS NULL AND d.state <> 'withdrawn'
   AND (EXISTS (SELECT 1 FROM kh.renditions r WHERE r.document_id = d.id AND r.created_at < %(cut)s)
        OR EXISTS (SELECT 1 FROM kh.recognitions g WHERE g.document_id = d.id AND g.created_at < %(cut)s)
        OR EXISTS (SELECT 1 FROM kh.index_builds b WHERE b.document_id = d.id AND b.created_at < %(cut)s))
 ORDER BY d.id
"""
# a job or a lease of the document is running: leave it for the next run
_BUSY = """
SELECT EXISTS (SELECT 1 FROM kh.index_jobs j
                WHERE j.state IN ('queued', 'running')
                  AND ((j.kind IN ('process_revision', 'index_document')
                        AND j.payload ->> 'revision_id' IN (SELECT id::text FROM kh.document_revisions
                                                             WHERE document_id = %(doc)s))
                       OR (j.kind = 'build_index' AND j.payload ->> 'document_id' = %(doc)s::text)))
    OR EXISTS (SELECT 1 FROM kh.enhancements e
                WHERE e.document_id = %(doc)s
                  AND (e.state IN ('queued', 'running', 'waiting_runtime') OR e.lease_until > %(now)s))
    OR EXISTS (SELECT 1 FROM kh.recognitions g WHERE g.document_id = %(doc)s AND g.state = 'running')
    OR EXISTS (SELECT 1 FROM kh.renditions r
                WHERE r.document_id = %(doc)s AND r.state IN ('queued', 'running'))
"""


async def _snapshot(conn: Any, doc: str, now: datetime) -> Snapshot:
    cur = await conn.execute("SELECT active_rendition::text FROM kh.documents WHERE id = %s", (doc,))
    active = (await cur.fetchone())[0]
    cur = await conn.execute(
        "SELECT DISTINCT sha256 FROM kh.document_revisions"
        " WHERE document_id = %s AND state IN ('published', 'pending', 'changes_requested')",
        (doc,),
    )
    live = frozenset(row[0] for row in await cur.fetchall())
    cur = await conn.execute(
        "SELECT id::text, sha256, state, accepted_by IS NOT NULL, first_active_at, created_at, finished_at,"
        " recognition_id::text, artifacts FROM kh.renditions WHERE document_id = %s ORDER BY id",
        (doc,),
    )
    renditions = tuple(
        RenditionRow(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], frozenset(keys_of(r[8])))
        for r in await cur.fetchall()
    )
    cur = await conn.execute(
        "SELECT b.id::text, b.rendition_id::text, b.state, b.created_at, b.activated_at,"
        " EXISTS (SELECT 1 FROM kh.candidate_grants g WHERE g.build_id = b.id AND g.expires_at > %s)"
        " FROM kh.index_builds b WHERE b.document_id = %s ORDER BY b.id",
        (now, doc),
    )
    builds = tuple(BuildRow(*row) for row in await cur.fetchall())
    cur = await conn.execute(
        "SELECT id::text, sha256, kind, state, result_id, created_at, finished_at, artifacts"
        " FROM kh.recognitions WHERE document_id = %s ORDER BY id",
        (doc,),
    )
    recognitions = tuple(
        RecognitionRow(r[0], r[1], r[2], r[3], r[4], r[5], r[6], frozenset(keys_of(r[7])))
        for r in await cur.fetchall()
    )
    cur = await conn.execute(
        "SELECT created_at, from_rendition::text, to_rendition::text, from_build::text, to_build::text"
        " FROM kh.promotions WHERE document_id = %s",
        (doc,),
    )
    rows = await cur.fetchall()
    promotions = tuple((row[0], frozenset(x for x in row[1:] if x is not None)) for row in rows)
    promoted = frozenset(row[2] for row in rows if row[2] is not None)
    cur = await conn.execute(
        "SELECT rendition_id::text FROM kh.verifications WHERE document_id = %s"
        " UNION SELECT rendition_id::text FROM kh.chunks WHERE document_id = %s AND rendition_id IS NOT NULL",
        (doc, doc),
    )
    cited = frozenset(row[0] for row in await cur.fetchall())
    cur = await conn.execute(
        "SELECT a.rendition_id::text, a.compared_result_id FROM kh.assessments a"
        " JOIN kh.renditions r ON r.id = a.rendition_id"
        " WHERE r.document_id = %s AND a.compared_result_id IS NOT NULL",
        (doc,),
    )
    compared = tuple((row[0], row[1]) for row in await cur.fetchall())
    return Snapshot(active, live, renditions, builds, recognitions, promotions, promoted, cited, compared)


async def _clean_document(
    pool: Any, doc: str, keep_builds: int, cutoff: datetime, now: datetime, dry_run: bool
) -> Plan | None:
    """Decide and delete for one document; ``None`` when it is busy, gone or locked."""
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SET LOCAL lock_timeout = '10s'")
        cur = await conn.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s))", (f"doc:{doc}",))
        if not (await cur.fetchone())[0]:
            return None
        cur = await conn.execute(
            "SELECT 1 FROM kh.documents WHERE id = %s AND purged_at IS NULL AND state <> 'withdrawn'"
            " FOR UPDATE SKIP LOCKED",
            (doc,),
        )
        if await cur.fetchone() is None:
            return None
        cur = await conn.execute(_BUSY, {"doc": doc, "now": now})
        if (await cur.fetchone())[0]:
            return None
        plan = plan_document(await _snapshot(conn, doc, now), keep_builds, cutoff)
        if dry_run or not (plan.builds or plan.renditions or plan.recognitions or plan.attempts):
            return plan
        if plan.builds:
            cur = await conn.execute(
                "DELETE FROM kh.index_builds WHERE document_id = %s AND id = ANY(%s::uuid[])"
                " AND state <> 'active'",
                (doc, plan.builds),
            )
            _expect(cur.rowcount, len(plan.builds), "builds")
        if plan.renditions:
            # the active one and one that a chunk names are kept by the plan; the statement checks again
            cur = await conn.execute(
                "DELETE FROM kh.renditions r WHERE r.document_id = %s AND r.id = ANY(%s::uuid[])"
                " AND NOT EXISTS (SELECT 1 FROM kh.documents d WHERE d.id = r.document_id"
                "                  AND d.active_rendition = r.id)"
                " AND NOT EXISTS (SELECT 1 FROM kh.chunks c WHERE c.rendition_id = r.id)",
                (doc, plan.renditions),
            )
            _expect(cur.rowcount, len(plan.renditions), "renditions")
        gone = plan.recognitions + plan.attempts
        if gone:
            cur = await conn.execute(
                "DELETE FROM kh.recognitions g WHERE g.document_id = %s AND g.id = ANY(%s::uuid[])"
                " AND g.state <> 'running'"
                " AND NOT EXISTS (SELECT 1 FROM kh.renditions r WHERE r.recognition_id = g.id)",
                (doc, gone),
            )
            _expect(cur.rowcount, len(gone), "recognitions")
        for key in plan.keys:
            await conn.execute(
                "INSERT INTO kh.object_deletions (kind, value, document_id) VALUES ('key', %s, %s)"
                " ON CONFLICT DO NOTHING",
                (key, doc),
            )
        return plan


def _expect(got: int, want: int, what: str) -> None:
    """A delete that removed another number of rows than the plan names is undone: keep when in doubt."""
    if got != want:
        raise RuntimeError(f"cleanup of {what} removed {got} rows, the plan named {want}")


async def purge_results(
    indexer_pool: Any, keep_builds: int, keep_days: int, *, now: datetime | None = None, dry_run: bool = False
) -> Cleanup:
    """Remove the builds, renditions, recognitions and attempts that 3.12 does not keep; queue their files.

    The files go afterwards (``purge_processing`` drains the queue). A dry run reads and counts only.
    """
    now = now or clock()
    cutoff = now - timedelta(days=keep_days)
    out = Cleanup()
    async with indexer_pool.connection() as conn:
        cur = await conn.execute(_DOCUMENTS_DUE, {"cut": cutoff})
        docs = [row[0] for row in await cur.fetchall()]
    for doc in docs:
        try:
            plan = await _clean_document(indexer_pool, doc, keep_builds, cutoff, now, dry_run)
        except Exception as exc:
            log.warning("processing cleanup of document %s failed: %s", doc, type(exc).__name__)
            out.errors += 1
            continue
        if plan is None:
            out.busy += 1
            continue
        out.builds += plan.build_total
        out.renditions += len(plan.renditions)
        out.recognitions += len(plan.recognitions)
        out.attempts += len(plan.attempts)
    return out


async def purge_grants(
    indexer_pool: Any, *, now: datetime | None = None, dry_run: bool = False
) -> tuple[int, int]:
    """Delete candidate grants that ended before ``now``; return ``(deleted, left)``.

    ``kh_indexer`` may only read the grants (0033: a definer of the migrator writes them), so until a
    migration gives it a way to delete, the statement is refused: the grants stay, they are counted as left,
    and nothing else is affected. An ended grant is inert (``kh.staged_visible`` reads ``expires_at``) and
    goes with its build.
    """
    now = now or clock()
    async with indexer_pool.connection() as conn:
        cur = await conn.execute("SELECT count(*) FROM kh.candidate_grants WHERE expires_at < %s", (now,))
        due = int((await cur.fetchone())[0])
        if due == 0:
            return 0, 0
        cur = await conn.execute("SELECT has_table_privilege('kh.candidate_grants', 'DELETE')")
        if not (await cur.fetchone())[0]:
            log.warning("expired grants stay: kh_indexer may not delete kh.candidate_grants")
            return 0, due
        if dry_run:
            return due, 0
        async with conn.transaction():
            cur = await conn.execute("DELETE FROM kh.candidate_grants WHERE expires_at < %s", (now,))
            return cur.rowcount, due - cur.rowcount


async def purge_orphans(
    indexer_pool: Any, blobs: Any, *, now: datetime | None = None, dry_run: bool = False
) -> int:
    """Queue the objects under ``derived/<document>/`` that no row names (3.4, Crash); return their number.

    Only an object older than a day, of a document that has a row and no running job, lease or unfinished
    attempt or rendition, and never one of a key that a recognition or rendition still names. The files go
    with the queue (``drain``), which also keeps a key that a row names, so a mistake here cannot lose one.
    """
    now = now or clock()
    by_document: dict[str, list[str]] = {}
    for key, changed in await blobs.list_objects("derived/"):
        match = DERIVED_RE.fullmatch(key)
        if match is None or now - changed <= ORPHAN_AGE:
            continue
        by_document.setdefault(match.group(1), []).append(key)
    found = 0
    for doc, keys in sorted(by_document.items()):
        async with indexer_pool.connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL lock_timeout = '10s'")
            cur = await conn.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s))", (f"doc:{doc}",))
            if not (await cur.fetchone())[0]:
                continue
            cur = await conn.execute(
                "SELECT 1 FROM kh.documents WHERE id = %s FOR UPDATE SKIP LOCKED", (doc,)
            )
            if await cur.fetchone() is None:
                continue  # no row: a restore or a purge owns it; keep when in doubt
            cur = await conn.execute(_BUSY, {"doc": doc, "now": now})
            if (await cur.fetchone())[0]:
                continue
            named: set[str] = set()
            for table in ("recognitions", "renditions"):
                cur = await conn.execute(f"SELECT artifacts FROM kh.{table} WHERE document_id = %s", (doc,))  # noqa: S608
                for (artifacts,) in await cur.fetchall():
                    named |= keys_of(artifacts)
            cur = await conn.execute(
                "SELECT value FROM kh.object_deletions WHERE kind = 'key' AND document_id = %s", (doc,)
            )
            queued = {row[0] for row in await cur.fetchall()}  # already on their way out
            orphans = [k for k in keys if k not in named and k not in queued]
            found += len(orphans)
            if dry_run:
                continue
            for key in orphans:
                await conn.execute(
                    "INSERT INTO kh.object_deletions (kind, value, document_id) VALUES ('key', %s, %s)"
                    " ON CONFLICT DO NOTHING",
                    (key, doc),
                )
    return found


async def purge_processing(
    indexer_pool: Any,
    blobs: Any,
    keep_builds: int,
    keep_days: int,
    *,
    now: datetime | None = None,
    dry_run: bool = False,
) -> Cleanup:
    """The whole processing cleanup: results, expired grants and objects without a row, then the files.

    Each step runs on its own; one that fails is counted and the others go on. A dry run deletes nothing.
    """
    now = now or clock()
    out = await purge_results(indexer_pool, keep_builds, keep_days, now=now, dry_run=dry_run)
    try:
        out.grants, out.grants_left = await purge_grants(indexer_pool, now=now, dry_run=dry_run)
    except Exception as exc:
        log.warning("expired grants not removed: %s", type(exc).__name__)
        out.errors += 1
    try:
        out.orphans = await purge_orphans(indexer_pool, blobs, now=now, dry_run=dry_run)
    except Exception as exc:
        log.warning("objects without a row not listed: %s", type(exc).__name__)
        out.errors += 1
    if not dry_run:
        try:
            out.failed = (await object_queue.drain(indexer_pool, blobs)).failed
        except Exception as exc:
            log.warning("object deletions not run: %s", type(exc).__name__)
            out.errors += 1
    return out
