"""The ``index_document`` job: chunk and embed the published revision of one document (plan 3.5, 3.6).

For a converted original the job runs as ``build_index`` (plan 163, 3.7): a job from an older release, a
move or ``kh reindex`` is never dropped; the build of the named rendition (else the active one) is made and
ended by ``builds.settle``, so the chunks change only together with the active rendition.
"""

from __future__ import annotations

import logging
from typing import Any

from knowledge_hub.indexer.chunker import chunk_markdown
from knowledge_hub.processing import builds
from knowledge_hub.revisions.store import read_verified

log = logging.getLogger(__name__)

_REVISION = """
SELECT r.document_id, r.blob_key, r.sha256, r.state, d.published_revision, d.audience, d.state,
       kh.is_processed_type(r.content_type), d.active_rendition
  FROM kh.document_revisions r JOIN kh.documents d ON d.id = r.document_id
 WHERE r.id = %s
"""


async def index_document(
    pool: Any, blobs: Any, embedder: Any, chunker_version: int, payload: Any, *, job_id: int | None = None
) -> None:
    """Replace the chunks of a document by those of the revision the payload names.

    Nothing happens when that revision is no longer the document's published one (a later publication
    queued its own job). The blob is read verified; a mismatch raises ``BlobIntegrityError`` and the job
    fails with its retries. Chunks of every other revision go in the transaction that inserts the new
    ones, so a search sees the old or the new text, never both or neither.
    """
    rev_id = payload.get("revision_id") if isinstance(payload, dict) else None
    if not isinstance(rev_id, str):
        raise ValueError("index_document job without a revision_id")
    async with pool.connection() as conn:
        cur = await conn.execute(_REVISION, (rev_id,))
        row = await cur.fetchone()
    if row is None:
        return  # the revision is gone (purged document); nothing to index
    doc_id, blob_key, sha256, state, published, audience, doc_state, processed, active = row
    if processed:
        if doc_state == "withdrawn":
            return
        named = payload.get("rendition_id")
        await builds.build_index(
            pool, blobs, embedder, document_id=str(doc_id),
            rendition_id=str(named) if isinstance(named, str) and named else None, job_id=job_id,
        )
        return
    if state != "published" or str(published) != rev_id or doc_state != "published":
        return
    if blobs is None:
        raise RuntimeError("no blob store configured")
    body = (await read_verified(blobs, blob_key, sha256)).decode("utf-8", errors="replace")
    body = body.replace("\x00", "")
    chunks = chunk_markdown(body, str(chunker_version))
    embeddable = bool(embedder.may_embed(audience))
    vectors: list[list[float] | None] = [None] * len(chunks)
    if embeddable and chunks:
        texts = [f"{c.heading_path}\n\n{c.text}" if c.heading_path else c.text for c in chunks]
        vectors = list(await embedder.embed(texts))
    model = embedder.model if embeddable else None
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"doc:{doc_id}",))
        cur = await conn.execute(
            "SELECT published_revision, audience, state FROM kh.documents WHERE id = %s FOR UPDATE", (doc_id,)
        )
        again = await cur.fetchone()
        if again is None or str(again[0]) != rev_id or again[2] != "published":
            return  # superseded while embedding; the later publication's job writes its chunks
        if again[1] != audience:
            raise RuntimeError("document audience changed; the job is retried")
        await conn.execute("DELETE FROM kh.chunks WHERE document_id = %s", (doc_id,))
        for c, vec in zip(chunks, vectors, strict=True):
            literal = None if vec is None else "[" + ",".join(repr(float(x)) for x in vec) + "]"
            await conn.execute(
                "INSERT INTO kh.chunks (document_id, revision_id, ordinal, heading_path, text, content_sha,"
                " embedding, embedding_model, owner_key, owner_created_at, audience)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s::vector, %s, '', now(), '')",
                (doc_id, rev_id, c.ordinal, c.heading_path, c.text, c.content_sha, literal, model),
            )
