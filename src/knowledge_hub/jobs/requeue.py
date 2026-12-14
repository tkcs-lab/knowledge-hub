"""``kh requeue-embeddings``: queue an ``embed_record`` job for every record that has no chunks."""

from __future__ import annotations

from typing import Any


async def requeue_embeddings(indexer_pool: Any) -> int:
    """Insert one job per record without chunks, skipping records with a queued job.

    Returns the number of jobs inserted.
    """
    async with indexer_pool.connection() as conn, conn.transaction():
        cur = await conn.execute(
            """
            INSERT INTO kh.index_jobs (kind, payload)
            SELECT 'embed_record', jsonb_build_object('id', r.id::text)
              FROM kh.records r
             WHERE NOT EXISTS (SELECT 1 FROM kh.chunks c WHERE c.record_id = r.id)
               AND NOT EXISTS (SELECT 1 FROM kh.index_jobs j
                                WHERE j.kind = 'embed_record' AND j.state = 'queued'
                                  AND j.payload ->> 'id' = r.id::text)
             ORDER BY r.id
            """
        )
        return cur.rowcount


async def requeue_stale_model(indexer_pool: Any, model: str) -> tuple[int, int]:
    """Queue re-embedding for what has chunks embedded by a model other than ``model``.

    One ``embed_record`` job per such record and one ``index_document`` job per such published document,
    skipping what already has a queued job of the same kind and payload. Returns ``(records, documents)``.
    """
    async with indexer_pool.connection() as conn, conn.transaction():
        cur = await conn.execute(
            """
            INSERT INTO kh.index_jobs (kind, payload)
            SELECT 'embed_record', jsonb_build_object('id', r.id::text)
              FROM kh.records r
             WHERE EXISTS (SELECT 1 FROM kh.chunks c
                            WHERE c.record_id = r.id AND c.embedding IS NOT NULL
                              AND c.embedding_model IS DISTINCT FROM %s)
               AND NOT EXISTS (SELECT 1 FROM kh.index_jobs j
                                WHERE j.kind = 'embed_record' AND j.state = 'queued'
                                  AND j.payload ->> 'id' = r.id::text)
             ORDER BY r.id
            """,
            (model,),
        )
        records = cur.rowcount
        cur = await conn.execute(
            """
            INSERT INTO kh.index_jobs (kind, payload)
            SELECT 'index_document', jsonb_build_object('revision_id', d.published_revision)
              FROM kh.documents d
             WHERE d.state = 'published' AND d.published_revision IS NOT NULL
               AND EXISTS (SELECT 1 FROM kh.chunks c
                            WHERE c.document_id = d.id AND c.embedding IS NOT NULL
                              AND c.embedding_model IS DISTINCT FROM %s)
               AND NOT EXISTS (SELECT 1 FROM kh.index_jobs j
                                WHERE j.kind = 'index_document' AND j.state = 'queued'
                                  AND j.payload ->> 'revision_id' = d.published_revision::text)
             ORDER BY d.id
            """,
            (model,),
        )
        return records, cur.rowcount
