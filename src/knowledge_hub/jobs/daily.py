"""``kh daily``: recompute ``stale`` on documents and purge what has expired."""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger("knowledge_hub.jobs")


async def run_daily(indexer_pool: Any) -> int:
    """Set ``stale = (review_by < current_date)``.

    Returns the number of documents whose stale flag changed. The chunk rows follow the
    document through the ``owner_propagate_to_chunks`` trigger.
    """
    async with indexer_pool.connection() as conn, conn.transaction():
        flipped = await conn.execute(
            "UPDATE kh.documents SET stale = (review_by < current_date)"
            " WHERE stale IS DISTINCT FROM (review_by < current_date)"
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

    ``kh.documents_purge`` deletes the rows (revisions and chunks with them) and returns the blob keys in
    its own transaction; the blobs go after the commit, one by one, and so does every derived artifact
    under ``derived/<document>/`` (plan 111, 3.15). A failed delete is logged with its key and counted: the
    row is gone by then, so the key is the only trace of the orphan.
    """
    async with indexer_pool.connection() as conn, conn.transaction():
        cur = await conn.execute(
            "SELECT id FROM kh.documents"
            " WHERE state = 'withdrawn' AND withdrawn_at < now() - make_interval(days => %s::int)"
            " ORDER BY id",
            (days,),
        )
        doc_ids = [str(row[0]) for row in await cur.fetchall()]
        cur = await conn.execute("SELECT * FROM kh.documents_purge(%s::int)", (days,))
        keys = [row[0] for row in await cur.fetchall()]
    failed = 0
    for key in keys:
        try:
            await blobs.delete(key)
        except Exception:
            log.warning("document blob delete failed for %s", key)
            failed += 1
    for doc_id in doc_ids:
        try:
            derived = await blobs.list_keys(f"derived/{doc_id}/")
        except Exception:
            log.warning("derived artifact listing failed for doc:%s", doc_id)
            failed += 1
            continue
        for key in derived:
            try:
                await blobs.delete(key)
            except Exception:
                log.warning("derived artifact delete failed for %s", key)
                failed += 1
    return len(doc_ids), failed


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
