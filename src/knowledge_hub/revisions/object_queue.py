"""The object deletion queue (plan 157, 3.1): stored files of deleted revisions and documents.

Database triggers fill ``kh.object_deletions``; ``drain`` deletes the files and keeps what failed for the
next call, so a failed store call never leaves an orphan behind.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

PREFIX_RE = re.compile(r"derived/[^/]+/")
BATCH = 200

_NEXT = """
SELECT id, kind, value, document_id FROM kh.object_deletions
 WHERE id > %s AND (%s::uuid[] IS NULL OR document_id = ANY(%s::uuid[])) ORDER BY id LIMIT %s
"""

# Keys of the batch that something still names: a revision, an unconsumed upload, a record, or an artifact of
# a rendition or a recognition of a document that is not purged (only the entries' documents are read). A
# purge deletes those rows; a row that a late writer left behind for a purged document keeps nothing alive.
_KEYS_IN_USE = """
SELECT k FROM unnest(%(keys)s::text[]) AS k
 WHERE EXISTS (SELECT 1 FROM kh.document_revisions WHERE blob_key = k)
    OR EXISTS (SELECT 1 FROM kh.uploads WHERE blob_key = k AND consumed_at IS NULL)
    OR EXISTS (SELECT 1 FROM kh.records WHERE blob_key = k)
    OR k IN (SELECT jsonb_path_query(r.artifacts, 'strict $.**.key') #>> '{}'
               FROM kh.renditions r JOIN kh.documents d ON d.id = r.document_id AND d.purged_at IS NULL
              WHERE r.document_id = ANY(%(docs)s::uuid[]))
    OR k IN (SELECT jsonb_path_query(g.artifacts, 'strict $.**.key') #>> '{}'
               FROM kh.recognitions g JOIN kh.documents d ON d.id = g.document_id AND d.purged_at IS NULL
              WHERE g.document_id = ANY(%(docs)s::uuid[]))
"""

# Documents whose derived/<id>/ prefix is still in use: not purged, with a rendition or a recognition.
_DOCS_IN_USE = """
SELECT d.id FROM kh.documents d
 WHERE d.id = ANY(%s::uuid[]) AND d.purged_at IS NULL
   AND (EXISTS (SELECT 1 FROM kh.renditions r WHERE r.document_id = d.id)
        OR EXISTS (SELECT 1 FROM kh.recognitions g WHERE g.document_id = d.id))
"""

_DROP = "DELETE FROM kh.object_deletions WHERE id = ANY(%s::bigint[])"

_FAIL = "UPDATE kh.object_deletions SET attempts = attempts + 1, last_error = %s WHERE id = %s"


@dataclass(frozen=True)
class DrainResult:
    deleted: int
    failed: int


async def drain(pool: Any, blobs: Any, documents: list[str] | None = None) -> DrainResult:
    """Work through the queue once; an entry that fails stays queued with ``attempts`` and ``last_error``.

    ``documents`` (ids as text) limits the work to the entries of those documents; the rest stays for the
    next full drain."""
    deleted = failed = 0
    last_id = 0
    while True:
        async with pool.connection() as conn:
            cur = await conn.execute(_NEXT, (last_id, documents, documents, BATCH))
            batch = await cur.fetchall()
            if not batch:
                return DrainResult(deleted, failed)
            last_id = batch[-1][0]
            keys = [v for _, kind, v, _ in batch if kind == "key"]
            docs = sorted({str(d) for _, kind, _, d in batch if d is not None})
            cur = await conn.execute(_KEYS_IN_USE, {"keys": keys, "docs": docs})
            in_use = {row[0] for row in await cur.fetchall()}
            cur = await conn.execute(_DOCS_IN_USE, (docs,))
            prefix_in_use = {str(row[0]) for row in await cur.fetchall()}
        done: list[int] = []
        for entry_id, kind, value, doc_id in batch:
            if (kind == "key" and value in in_use) or (kind == "prefix" and str(doc_id) in prefix_in_use):
                done.append(entry_id)  # still referenced: leave the file, drop the entry
                continue
            if kind == "prefix" and not PREFIX_RE.fullmatch(value):
                done.append(entry_id)  # never list a wider prefix (the whole bucket): drop the entry
                continue
            try:
                if kind == "key":
                    await blobs.delete(value)
                else:
                    for key in await blobs.list_keys(value):
                        await blobs.delete(key)
            except Exception as exc:
                failed += 1
                async with pool.connection() as conn, conn.transaction():
                    await conn.execute(_FAIL, (type(exc).__name__, entry_id))
            else:
                deleted += 1
                done.append(entry_id)
        if done:
            async with pool.connection() as conn, conn.transaction():
                await conn.execute(_DROP, (done,))


async def pending(pool: Any) -> int:
    """The number of entries still queued."""
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT count(*) FROM kh.object_deletions")
        return int((await cur.fetchone())[0])
