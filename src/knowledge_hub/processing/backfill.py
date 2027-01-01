"""Register the stored native documents of earlier renditions as ``legacy`` recognitions (plan 163, 3.12).

Release 0.13.1 kept the native Docling document of every converted text under its rendition
(``artifacts.document``) but had no recognition rows. ``apply`` gives each such rendition a ``legacy``
recognition that names the same object, so a later derivation can read the stored document instead of
recognizing the original again. It converts nothing, activates nothing, marks nothing as assessed and does
not touch a published text, a chunk or an approval: a rendition only gains ``recognition_id``.

* ``plan`` counts, ``apply`` works in batches (one transaction each) and is safe to repeat or to continue
  after an interruption: a rendition that has a recognition is not looked at again.
* Every row it writes carries the marker ``diagnostics.backfill`` (:data:`MARKER`); ``revert`` removes only
  those rows, and only while nothing depends on them (a rendition derived from the recognition after the
  registration, or an assessment). The object is shared, so a revert deletes no file.
* The fingerprint of the registered recognition is the one the converter's resolver gives ``legacy-v1`` for
  the content type, so a derivation under that profile finds it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from knowledge_hub.blobs.s3 import BlobNotFound
from knowledge_hub.processing import fingerprints
from knowledge_hub.processing.artifacts import NATIVE_CAP, read_gz
from knowledge_hub.revisions.store import BlobIntegrityError

MARKER = "0.13.1"  # diagnostics.backfill of every row this module writes
BATCH = 100
LEGACY_PROFILE = "legacy-v1"
CONTRACT_MAJOR = 2  # the major version of the stage contract, as stages.py sends it

_ADVISORY = "SELECT pg_advisory_xact_lock(hashtext(%s))"
_LOCK_DOCUMENT = (
    "SELECT state = 'withdrawn' OR purged_at IS NOT NULL FROM kh.documents WHERE id = %s FOR UPDATE"
)

# Renditions made before the stages: no recognition, no derivation. A keyset walk by id.
_OLD = """
SELECT r.id, r.document_id, r.sha256, r.config_hash, r.state, r.versions, r.created_at, r.finished_at,
       r.artifacts -> 'document', d.state = 'withdrawn' OR d.purged_at IS NOT NULL,
       (SELECT v.content_type FROM kh.document_revisions v
         WHERE v.document_id = r.document_id AND v.sha256 = r.sha256
         ORDER BY v.number DESC LIMIT 1)
  FROM kh.renditions r JOIN kh.documents d ON d.id = r.document_id
 WHERE r.recognition_id IS NULL AND r.derivation_id IS NULL AND r.derived_fingerprint IS NULL
   AND r.id > %s
 ORDER BY r.id
 LIMIT %s
"""

_REGISTERED = "SELECT count(*) FROM kh.recognitions WHERE kind = 'legacy' AND diagnostics ->> 'backfill' = %s"

_RENDITION = "SELECT recognition_id FROM kh.renditions WHERE id = %s FOR UPDATE"

_INSERT = """
INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, job_id, kind, profile, effective,
                             versions, state, pages, diagnostics, artifacts, native_sha256, result_id,
                             created_at, finished_at)
VALUES (%s, %s, %s, %s,
        (SELECT coalesce(max(attempt) + 1, 0) FROM kh.recognitions
          WHERE document_id = %s AND sha256 = %s AND fingerprint = %s),
        NULL, 'legacy', %s, %s::jsonb, %s::jsonb, 'succeeded', '[]'::jsonb, %s::jsonb, %s::jsonb, %s, %s,
        coalesce(%s, now()), coalesce(%s, %s, now()))
"""

_MINE = """
SELECT id, document_id FROM kh.recognitions
 WHERE kind = 'legacy' AND diagnostics ->> 'backfill' = %s AND id > %s
 ORDER BY id LIMIT %s
"""

# A registered recognition is in use when a rendition was derived from it after the registration (a
# rechunk) or an assessment names it. The old rendition that the registration bound is not a dependant.
_DEPENDANTS = """
SELECT EXISTS (SELECT 1 FROM kh.renditions
                WHERE recognition_id = %(id)s
                  AND (derived_fingerprint IS NOT NULL OR derivation_id IS NOT NULL))
    OR EXISTS (SELECT 1 FROM kh.assessments WHERE recognition_id = %(id)s)
"""


def legacy_fingerprint(content_type: str) -> str:
    """The recognition fingerprint of ``legacy-v1`` for one content type: what ``stages.resolve`` computes
    from the resolver's ``recognition_input`` (``{"contract", "content_type", "pipeline": "legacy"}``)."""
    value = {"contract": CONTRACT_MAJOR, "content_type": content_type, "pipeline": "legacy"}
    return hashlib.sha256(fingerprints.canonical({"kind": "recognition", "input": value})).hexdigest()


@dataclass
class Plan:
    """What a registration would do. Numbers only: no title, path or text."""

    old_results: int = 0
    to_register: int = 0
    registered: int = 0  # rows of an earlier run that still carry the marker
    skipped: dict[str, int] = field(default_factory=dict)

    def numbers(self) -> dict[str, Any]:
        return {
            "old_results": self.old_results,
            "to_register": self.to_register,
            "registered": self.registered,
            "skipped": dict(sorted(self.skipped.items())),
        }


@dataclass
class Result:
    registered: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    batches: int = 0

    def numbers(self) -> dict[str, Any]:
        return {
            "registered": self.registered,
            "skipped": dict(sorted(self.skipped.items())),
            "batches": self.batches,
        }


@dataclass
class Reverted:
    removed: int = 0
    kept: int = 0  # something depends on the row

    def numbers(self) -> dict[str, Any]:
        return {"removed": self.removed, "kept": self.kept}


@dataclass(frozen=True)
class _Old:
    rendition: str
    document: str
    sha256: str
    config_hash: str
    state: str
    versions: dict[str, Any]
    created_at: Any
    finished_at: Any
    ref: Any
    gone: bool
    content_type: str | None


def _classify(row: _Old) -> str | None:
    """Why an old rendition is not registered, or None when it is a candidate."""
    if row.state in ("queued", "running"):
        return "unfinished"
    if row.state == "failed" or not isinstance(row.ref, dict):
        return "no_native"
    if row.gone:
        return "withdrawn"
    if row.content_type is None:
        return "no_revision"
    return None


def _old(row: tuple[Any, ...]) -> _Old:
    return _Old(
        str(row[0]),
        str(row[1]),
        row[2],
        row[3],
        row[4],
        row[5] or {},
        row[6],
        row[7],
        row[8],
        row[9],
        row[10],
    )


async def _page(pool: Any, after: str, size: int) -> list[_Old]:
    async with pool.connection() as conn:
        cur = await conn.execute(_OLD, (after, size))
        return [_old(r) for r in await cur.fetchall()]


_NIL = "00000000-0000-0000-0000-000000000000"


async def plan(pool: Any) -> Plan:
    """Count the old results and what the registration would do with each. Reads the database only."""
    out = Plan()
    after = _NIL
    while True:
        page = await _page(pool, after, 1000)
        if not page:
            break
        after = page[-1].rendition
        for row in page:
            out.old_results += 1
            reason = _classify(row)
            if reason is None:
                out.to_register += 1
            else:
                out.skipped[reason] = out.skipped.get(reason, 0) + 1
    async with pool.connection() as conn:
        cur = await conn.execute(_REGISTERED, (MARKER,))
        out.registered = int((await cur.fetchone())[0])
    return out


async def _read_native(blobs: Any, ref: dict[str, Any]) -> str | None:
    """The hash of the stored native document, or None when it cannot be read: the object is missing, its
    bytes differ from the reference, or it is not a gzipped JSON object. The bytes are hashed as stored:
    ``read_native`` compares the hash of the same bytes, and the converter is the one that parses them."""
    try:
        raw = await read_gz(blobs, ref, NATIVE_CAP)
        if not isinstance(json.loads(raw), dict):
            return None
    except (BlobNotFound, BlobIntegrityError, ValueError, KeyError, TypeError):
        return None
    return fingerprints.sha256_hex(raw)


async def _register(conn: Any, row: _Old, native_sha256: str) -> str:
    """Register one rendition under the document's lock. ``registered``, ``withdrawn`` or ``taken``."""
    await conn.execute(_ADVISORY, (f"doc:{row.document}",))
    cur = await conn.execute(_LOCK_DOCUMENT, (row.document,))
    locked = await cur.fetchone()
    if locked is None or locked[0]:
        return "withdrawn"
    cur = await conn.execute(_RENDITION, (row.rendition,))
    current = await cur.fetchone()
    if current is None or current[0] is not None:
        return "taken"  # another run registered it, or it is gone
    assert row.content_type is not None
    fingerprint = legacy_fingerprint(row.content_type)
    recognition = str(uuid.uuid4())
    effective = {
        "profile": LEGACY_PROFILE,
        "content_type": row.content_type,
        "pipeline": "legacy",
        "legacy": True,
    }
    diagnostics = {"backfill": MARKER, "rendition": row.rendition}
    result_id = fingerprints.result_id(
        original_sha256=row.sha256,
        recognition_fingerprint=fingerprint,
        state="succeeded",
        pages=[],
        native_sha256=native_sha256,
    )
    await conn.execute(
        _INSERT,
        (
            recognition,
            row.document,
            row.sha256,
            fingerprint,
            row.document,
            row.sha256,
            fingerprint,
            LEGACY_PROFILE,
            json.dumps(effective),
            json.dumps(row.versions),
            json.dumps(diagnostics),
            json.dumps({"document": row.ref}),
            native_sha256,
            result_id,
            row.created_at,
            row.finished_at,
            row.created_at,
        ),
    )
    await conn.execute(
        "UPDATE kh.renditions SET recognition_id = %s WHERE id = %s AND recognition_id IS NULL",
        (recognition, row.rendition),
    )
    return "registered"


async def apply(pool: Any, blobs: Any, *, batch: int | None = None, limit: int | None = None) -> Result:
    """Register the old results in batches of ``batch`` renditions, one transaction per batch.

    Stops after ``limit`` registrations when given (a batch is never cut, so a little more may be
    registered). Objects are read before a batch's transaction opens, so no lock is held during a read. An
    object that cannot be read is skipped (``unreadable``) and nothing is stored for it. A second run
    registers only what the first left."""
    batch = BATCH if batch is None else batch
    if batch < 1:
        raise ValueError("batch must be at least 1")
    if blobs is None:
        raise RuntimeError("no blob store configured")
    out = Result()
    after = _NIL

    def skip(reason: str) -> None:
        out.skipped[reason] = out.skipped.get(reason, 0) + 1

    while limit is None or out.registered < limit:
        page = await _page(pool, after, batch)
        if not page:
            break
        after = page[-1].rendition
        ready: list[tuple[_Old, str]] = []
        for row in page:
            reason = _classify(row)
            if reason is not None:
                skip(reason)
                continue
            digest = await _read_native(blobs, row.ref)
            if digest is None:
                skip("unreadable")
            else:
                ready.append((row, digest))
        if not ready:
            continue
        async with pool.connection() as conn, conn.transaction():
            for row, digest in ready:
                outcome = await _register(conn, row, digest)
                if outcome == "registered":
                    out.registered += 1
                elif outcome == "withdrawn":
                    skip("withdrawn")
        out.batches += 1
    return out


async def revert(pool: Any, *, batch: int | None = None) -> Reverted:
    """Remove the rows :func:`apply` wrote, and only those, and only while nothing depends on them.

    The old rendition gets its null ``recognition_id`` back. A row that something depends on stays and is
    counted in ``kept``; a later run removes it once its dependants are gone. No object is deleted."""
    out = Reverted()
    after = _NIL
    batch = BATCH if batch is None else batch
    while True:
        async with pool.connection() as conn:
            cur = await conn.execute(_MINE, (MARKER, after, batch))
            mine = await cur.fetchall()
        if not mine:
            return out
        after = str(mine[-1][0])
        async with pool.connection() as conn, conn.transaction():
            for recognition, document in mine:
                recognition, document = str(recognition), str(document)
                await conn.execute(_ADVISORY, (f"doc:{document}",))
                await conn.execute("SELECT 1 FROM kh.documents WHERE id = %s FOR UPDATE", (document,))
                cur = await conn.execute(_DEPENDANTS, {"id": recognition})
                if (await cur.fetchone())[0]:
                    out.kept += 1
                    continue
                await conn.execute(
                    "UPDATE kh.renditions SET recognition_id = NULL WHERE recognition_id = %s", (recognition,)
                )
                cur = await conn.execute("DELETE FROM kh.recognitions WHERE id = %s", (recognition,))
                out.removed += cur.rowcount
