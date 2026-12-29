"""The ``index_document`` job: chunk and embed the published revision of one document (plan 3.5, 3.6)."""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
from typing import Any

from knowledge_hub.indexer.chunker import chunk_markdown
from knowledge_hub.processing.artifacts import read_artifact
from knowledge_hub.revisions.store import read_verified

log = logging.getLogger(__name__)

_REVISION = """
SELECT r.document_id, r.blob_key, r.sha256, r.state, d.published_revision, d.audience, d.state,
       kh.is_processed_type(r.content_type), d.active_rendition
  FROM kh.document_revisions r JOIN kh.documents d ON d.id = r.document_id
 WHERE r.id = %s
"""


async def index_document(pool: Any, blobs: Any, embedder: Any, chunker_version: int, payload: Any) -> None:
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
    if state != "published" or str(published) != rev_id or doc_state != "published":
        return
    if blobs is None:
        raise RuntimeError("no blob store configured")
    if processed:
        await _index_rendition(pool, blobs, embedder, payload, rev_id, doc_id, audience, active)
        return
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


_RENDITION = "SELECT config_hash, state, artifacts FROM kh.renditions WHERE id = %s AND document_id = %s"


async def _index_rendition(
    pool: Any, blobs: Any, embedder: Any, payload: Any, rev_id: str, doc_id: Any, audience: str, active: Any
) -> None:
    """Replace the chunks of a processed document by those of its rendition (plan 3.7).

    The payload's ``rendition_id`` wins; a payload without one (``kh reindex``, ``kh.move_document``)
    uses the document's active rendition. Nothing happens when that rendition is missing or is not the
    active one.
    """
    named = payload.get("rendition_id") if isinstance(payload, dict) else None
    rendition_id = str(named) if named else (str(active) if active is not None else None)
    if rendition_id is None or active is None or rendition_id != str(active):
        return
    async with pool.connection() as conn:
        cur = await conn.execute(_RENDITION, (rendition_id, doc_id))
        rendition = await cur.fetchone()
    if rendition is None:
        return
    config_hash, _state, artifacts = rendition
    ref = (artifacts or {}).get("chunks")
    if ref is None:
        raise RuntimeError(f"rendition {rendition_id} has no chunks artifact")
    chunks = json.loads(gzip.decompress(await read_artifact(blobs, ref)))
    embeddable = bool(embedder.may_embed(audience))
    vectors: list[list[float] | None] = [None] * len(chunks)
    if embeddable and chunks:
        vectors = list(await embedder.embed([c["embed_text"] for c in chunks]))
    model = embedder.model if embeddable else None
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"doc:{doc_id}",))
        cur = await conn.execute(
            "SELECT published_revision, audience, state, active_rendition FROM kh.documents"
            " WHERE id = %s FOR UPDATE",
            (doc_id,),
        )
        again = await cur.fetchone()
        if (
            again is None
            or str(again[0]) != rev_id
            or again[2] != "published"
            or str(again[3]) != rendition_id
        ):
            return  # superseded while embedding; the later publication's job writes its chunks
        if again[1] != audience:
            raise RuntimeError("document audience changed; the job is retried")
        await conn.execute("DELETE FROM kh.chunks WHERE document_id = %s", (doc_id,))
        for ordinal, (c, vec) in enumerate(zip(chunks, vectors, strict=True)):
            literal = None if vec is None else "[" + ",".join(repr(float(x)) for x in vec) + "]"
            heading_path = " > ".join(c["headings"])
            content_sha = hashlib.sha256(
                f"docling|{config_hash}|{heading_path}|{c['text']}".encode()
            ).hexdigest()
            locator: dict[str, Any] = {"table": c["table"], "boxes": c["boxes"][:20]}
            if c.get("ai"):
                locator["ai"] = True  # old artifacts lack the key
            if "table_uncertain" in c:
                locator["table_uncertain"] = bool(c["table_uncertain"])
            await conn.execute(
                "INSERT INTO kh.chunks (document_id, revision_id, rendition_id, ordinal, heading_path, text,"
                " content_sha, embedding, embedding_model, page_from, page_to, locator,"
                " owner_key, owner_created_at, audience)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s, %s::jsonb, '', now(), '')",
                (doc_id, rev_id, rendition_id, ordinal, heading_path, c["text"], content_sha, literal, model,
                 c["page_from"], c["page_to"], json.dumps(locator, ensure_ascii=False)),
            )
