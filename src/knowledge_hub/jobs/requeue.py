"""``kh requeue-embeddings``: queue an ``embed_record`` job for every record that has no chunks."""

from __future__ import annotations

from typing import Any

# A job for the build of a rendition that waits, runs or still retries (kh.queue_build, plan 163, 3.7).
_OPEN_BUILD_JOB = (
    "NOT EXISTS (SELECT 1 FROM kh.index_jobs j WHERE j.kind = 'build_index'"
    " AND j.payload ->> 'rendition_id' = d.active_rendition::text"
    " AND (j.state IN ('queued', 'running') OR (j.state = 'failed' AND j.attempts < 5)))"
)

_BUILD_JOBS = (
    "INSERT INTO kh.index_jobs (kind, payload)"
    " SELECT 'build_index', jsonb_build_object('document_id', d.id, 'rendition_id', d.active_rendition)"
    " FROM kh.documents d JOIN kh.document_revisions r ON r.id = d.published_revision"
    " WHERE d.state = 'published' AND kh.is_processed_type(r.content_type)"
    " AND d.active_rendition IS NOT NULL AND {condition} AND " + _OPEN_BUILD_JOB + " ORDER BY d.id"
)

_TEXT_JOBS = (
    "INSERT INTO kh.index_jobs (kind, payload)"
    " SELECT 'index_document', jsonb_build_object('revision_id', d.published_revision)"
    " FROM kh.documents d JOIN kh.document_revisions r ON r.id = d.published_revision"
    " WHERE d.state = 'published' AND NOT kh.is_processed_type(r.content_type) AND {condition}"
    " AND NOT EXISTS (SELECT 1 FROM kh.index_jobs j WHERE j.kind = 'index_document' AND j.state = 'queued'"
    " AND j.payload ->> 'revision_id' = d.published_revision::text) ORDER BY d.id"
)


async def queue_documents(conn: Any, condition: str, params: dict[str, Any]) -> int:
    """Queue the indexing of the published documents that match ``condition`` (SQL over ``d``).

    A converted document gets ``build_index`` for its active rendition, which refreshes the index from the
    stored chunk file and calls no converter (plan 163, 3.7); a document without an active rendition has
    nothing to build. An authored text gets ``index_document``. A document with a job waiting is skipped.
    Returns the number of jobs inserted.
    """
    cur = await conn.execute(_BUILD_JOBS.format(condition=condition), params)
    built = cur.rowcount
    cur = await conn.execute(_TEXT_JOBS.format(condition=condition), params)
    return built + cur.rowcount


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

    One ``embed_record`` job per such record and one job per such published document (``build_index`` for a
    converted one, ``index_document`` for an authored text), skipping
    what already has a queued job of the same kind and payload. Returns ``(records, documents)``.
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
        documents = await queue_documents(
            conn,
            "EXISTS (SELECT 1 FROM kh.chunks c WHERE c.document_id = d.id AND c.embedding IS NOT NULL"
            " AND c.embedding_model IS DISTINCT FROM %(model)s)",
            {"model": model},
        )
        return records, documents
