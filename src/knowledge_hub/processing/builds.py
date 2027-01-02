"""Index builds: embed the chunk file of a rendition into ``kh.staged_chunks`` beside the active index
(plan 163, 3.3 and 3.7).

``kh.chunks`` is never touched here; a later activation copies the rows of a ready build. A build is
``ready`` only when the rows read back from the database equal the chunk file that was assessed: the
same count, the same text and heading of each row, and the hash of the exact string that was embedded.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, replace
from typing import Any

from knowledge_hub.embed.ollama import EmbeddingUnavailable
from knowledge_hub.processing import fingerprints
from knowledge_hub.processing.artifacts import read_artifact
from knowledge_hub.processing.frames import gunzip

log = logging.getLogger(__name__)

INDEX_SCHEMA_VERSION = 1
CHUNKS_CAP = 128 * 1024 * 1024  # the output cap of a chunk file (3.5)
MISMATCH = "index_mismatch"


class IndexMismatch(Exception):
    """The stored rows or the embedded strings differ from the chunk file; the build is ``failed``."""

    code = MISMATCH


@dataclass(frozen=True)
class Build:
    id: str
    document_id: str
    rendition_id: str
    fingerprint: str
    audience: str
    embedded: bool
    state: str
    chunks: int | None


async def read_chunk_file(blobs: Any, ref: dict) -> list[dict[str, Any]]:
    """The chunk file of a rendition: verified bytes, bounded gunzip, JSON list."""
    chunks = json.loads(gunzip(await read_artifact(blobs, ref), CHUNKS_CAP))
    if not isinstance(chunks, list):
        raise ValueError("the chunk file is not a list")
    return chunks


def index_fingerprint(provider: str, model: str, dimension: int) -> str:
    return fingerprints.index(
        provider=provider, model=model, dimension=dimension, schema_version=INDEX_SCHEMA_VERSION
    )


async def write_identity(pool: Any, embedder: Any, provider: str) -> bool:
    """Store the embedding identity of this deployment; False when the embedder does not name one."""
    model, dim = getattr(embedder, "model", None), getattr(embedder, "dim", None)
    if not isinstance(model, str) or not isinstance(dim, int) or dim <= 0:
        log.warning("embedder without model or dimension: kh.index_identity not written")
        return False
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO kh.index_identity (id, provider, model, dimension, schema_version)"
            " VALUES (true, %s, %s, %s, %s)"
            " ON CONFLICT (id) DO UPDATE SET provider = EXCLUDED.provider, model = EXCLUDED.model,"
            " dimension = EXCLUDED.dimension, schema_version = EXCLUDED.schema_version, updated_at = now()"
            " WHERE (kh.index_identity.provider, kh.index_identity.model, kh.index_identity.dimension,"
            " kh.index_identity.schema_version)"
            " IS DISTINCT FROM (EXCLUDED.provider, EXCLUDED.model, EXCLUDED.dimension,"
            " EXCLUDED.schema_version)",
            (provider, model, dim, INDEX_SCHEMA_VERSION),
        )
    return True


def _literal(vec: list[float] | None) -> str | None:
    return None if vec is None else "[" + ",".join(repr(float(x)) for x in vec) + "]"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _heading(chunk: dict[str, Any]) -> str:
    return " > ".join(chunk["headings"])


def _digest(rows: list[tuple[int, str, str, str]]) -> str:
    """Hash of (ordinal, heading, text, hash of the embedded string) of every row."""
    return fingerprints.sha256_hex(fingerprints.canonical([list(r) for r in rows]))


_LOCK = "SELECT pg_advisory_xact_lock(hashtext(%s))"
_DOCUMENT = "SELECT audience, state FROM kh.documents WHERE id = %s FOR UPDATE"
_RENDITION = "SELECT config_hash, artifacts FROM kh.renditions WHERE id = %s AND document_id = %s"
_IDENTITY = "SELECT provider, model, dimension, schema_version FROM kh.index_identity"
_BUILD_COLS = "id, document_id, rendition_id, fingerprint, audience, embedded, state, chunks"


def _build(row: tuple[Any, ...]) -> Build:
    return Build(str(row[0]), str(row[1]), str(row[2]), row[3], row[4], row[5], row[6], row[7])


async def _begin(
    pool: Any, embedder: Any, document_id: str, rendition_id: str, job_id: int | None
) -> tuple[Build, dict, str, int] | Build | None:
    """Find or create the build and say whether it needs work.

    Returns None when the document is gone or withdrawn, the finished ``Build`` when there is nothing to
    do, or ``(build, artifact ref, config hash, dimension)``.
    """
    async with pool.connection() as conn, conn.transaction():
        await conn.execute(_LOCK, (f"doc:{document_id}",))
        cur = await conn.execute(_DOCUMENT, (document_id,))
        doc = await cur.fetchone()
        if doc is None or doc[1] == "withdrawn":
            return None
        audience = doc[0]
        cur = await conn.execute(_RENDITION, (rendition_id, document_id))
        rendition = await cur.fetchone()
        if rendition is None:
            return None
        config_hash, artifacts = rendition
        ref = (artifacts or {}).get("chunks")
        if ref is None:
            raise RuntimeError(f"rendition {rendition_id} has no chunks artifact")
        cur = await conn.execute(_IDENTITY)
        identity = await cur.fetchone()
        if identity is None:
            raise RuntimeError("no index identity: the worker writes it before its first job")
        provider, model, dimension, schema = identity
        embedded = bool(embedder.may_embed(audience))
        if embedded and getattr(embedder, "model", model) != model:
            raise RuntimeError("the embedder differs from kh.index_identity; restart the worker")
        # the fingerprint of the stored identity, as kh.index_fingerprint() computes it, so a build fits
        fingerprint = fingerprints.index(
            provider=provider, model=model, dimension=dimension, schema_version=schema
        )
        await conn.execute(
            "INSERT INTO kh.index_builds (document_id, rendition_id, fingerprint, audience, embedded,"
            " embedding_model, dimension, job_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (rendition_id, fingerprint, audience, embedded) DO NOTHING",
            (document_id, rendition_id, fingerprint, audience, embedded,
             model if embedded else None, dimension if embedded else None, job_id),
        )
        cur = await conn.execute(
            f"SELECT {_BUILD_COLS} FROM kh.index_builds WHERE rendition_id = %s AND fingerprint = %s"
            " AND audience = %s AND embedded = %s FOR UPDATE",
            (rendition_id, fingerprint, audience, embedded),
        )
        build = _build(await cur.fetchone())
        if build.state in ("ready", "active", "retired"):
            return build
        # building, or failed: a retry starts it again with no rows
        await conn.execute("DELETE FROM kh.staged_chunks WHERE build_id = %s", (build.id,))
        await conn.execute(
            "UPDATE kh.index_builds SET state = 'building', job_id = coalesce(%s, job_id) WHERE id = %s",
            (job_id, build.id),
        )
        return replace(build, state="building"), ref, config_hash, dimension


_ASSESSED = """
SELECT rn.derivation_id, a.id, a.chunks_sha256, a.derivation_id
  FROM kh.renditions rn
  LEFT JOIN LATERAL (SELECT x.id, x.chunks_sha256, x.derivation_id FROM kh.assessments x
                      WHERE x.rendition_id = rn.id
                      ORDER BY x.quality_version DESC, x.created_at DESC LIMIT 1) a ON true
 WHERE rn.id = %s
"""


async def _check_artifact(pool: Any, rendition_id: str, file_hash: str) -> None:
    """The chunk file must be the one that was assessed, by the newest assessment of the rendition, and that
    assessment must name the rendition's derivation (review finding F11).

    Only one case may build without an assessment, the supported legacy behaviour: a rendition that no
    derivation stage made (``derivation_id`` null), which is a ``legacy-v1`` result or one written by 0.13.1
    and earlier. Every staged text, native or enhanced, is assessed before its build, so a staged rendition
    without an assessment, or with one of another derivation, never becomes ready."""
    async with pool.connection() as conn:
        cur = await conn.execute(_ASSESSED, (rendition_id,))
        row = await cur.fetchone()
    if row is None:
        raise IndexMismatch("the rendition is gone")
    derivation, assessment, assessed_file, assessed_derivation = row
    if assessment is None:
        if derivation is not None:
            raise IndexMismatch("a staged text without an assessment")
        return
    if assessed_file != file_hash:
        raise IndexMismatch("the chunk file is not the one that was assessed")
    # an assessment without a derivation never passes a staged text (fix-9 I): only the exact derivation does
    if assessed_derivation != derivation:
        raise IndexMismatch("the assessment names another derivation")


async def _store(
    pool: Any, build: Build, chunks: list[dict], vectors: list[list[float] | None], config_hash: str,
    file_hash: str, model: str | None, dimension: int | None,
) -> Build | None:
    """Write the rows, read them back, compare, and mark the build ready, in one transaction."""
    async with pool.connection() as conn, conn.transaction():
        await conn.execute(_LOCK, (f"doc:{build.document_id}",))
        cur = await conn.execute(_DOCUMENT, (build.document_id,))
        doc = await cur.fetchone()
        if doc is None or doc[1] == "withdrawn" or doc[0] != build.audience:
            # withdrawn, purged or moved while embedding: nothing is stored
            await conn.execute(
                "UPDATE kh.index_builds SET state = 'failed' WHERE id = %s AND state = 'building'",
                (build.id,),
            )
            return None
        cur = await conn.execute(
            f"SELECT {_BUILD_COLS} FROM kh.index_builds WHERE id = %s FOR UPDATE", (build.id,)
        )
        row = await cur.fetchone()
        if row is None:
            return None
        current = _build(row)
        if current.state != "building":
            return current  # another call finished it first
        embedded = build.embedded
        for ordinal, (c, vec) in enumerate(zip(chunks, vectors, strict=True)):
            heading = _heading(c)
            content_sha = hashlib.sha256(f"docling|{config_hash}|{heading}|{c['text']}".encode()).hexdigest()
            locator: dict[str, Any] = {"table": c["table"], "boxes": c["boxes"][:20]}
            if c.get("ai"):
                locator["ai"] = True
            if "table_uncertain" in c:
                locator["table_uncertain"] = bool(c["table_uncertain"])
            await conn.execute(
                "INSERT INTO kh.staged_chunks (build_id, document_id, ordinal, heading_path, text,"
                " content_sha, embedding, embedding_model, embed_sha256, page_from, page_to, locator)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s, %s, %s::jsonb)",
                (build.id, build.document_id, ordinal, heading, c["text"], content_sha, _literal(vec),
                 model if embedded else None, _sha(c["embed_text"]), c["page_from"], c["page_to"],
                 json.dumps(locator, ensure_ascii=False)),
            )
        cur = await conn.execute(
            "SELECT ordinal, heading_path, text, embed_sha256, embedding IS NOT NULL"
            " FROM kh.staged_chunks WHERE build_id = %s ORDER BY ordinal",
            (build.id,),
        )
        stored = await cur.fetchall()
        wanted = [(i, _heading(c), c["text"], _sha(c["embed_text"])) for i, c in enumerate(chunks)]
        got = [(r[0], r[1], r[2], r[3]) for r in stored]
        if (
            len(stored) != len(chunks)
            or _digest(got) != _digest(wanted)
            or any(r[4] != embedded for r in stored)
        ):
            raise IndexMismatch("the stored rows differ from the chunk file")
        await conn.execute(
            "UPDATE kh.index_builds SET state = 'ready', chunks = %s, chunks_sha256 = %s,"
            " embedding_model = %s, dimension = %s WHERE id = %s",
            (len(chunks), file_hash, model if embedded else None, dimension if embedded else None, build.id),
        )
        return replace(build, state="ready", chunks=len(chunks))


async def _fail(pool: Any, build_id: str) -> None:
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("DELETE FROM kh.staged_chunks WHERE build_id = %s", (build_id,))
        await conn.execute(
            "UPDATE kh.index_builds SET state = 'failed' WHERE id = %s AND state = 'building'", (build_id,)
        )


async def build(
    pool: Any, blobs: Any, embedder: Any, *, document_id: str, rendition_id: str, job_id: int | None = None
) -> Build | None:
    """Build the index of one rendition for the document's present group.

    Returns the build (``ready`` or later), or None when the document or rendition is gone, withdrawn or
    moved to another group, in which case nothing is stored. A second call with the same key returns the
    same build. An embedding outage leaves the build ``building`` and raises ``EmbeddingUnavailable``;
    any other failure leaves it ``failed`` with no rows and raises, and a retry starts it again.
    """
    document_id, rendition_id = str(document_id), str(rendition_id)
    if blobs is None:
        raise RuntimeError("no blob store configured")
    begun = await _begin(pool, embedder, document_id, rendition_id, job_id)
    if begun is None or isinstance(begun, Build):
        return begun
    current, ref, config_hash, dimension = begun
    try:
        chunks = await read_chunk_file(blobs, ref)
        file_hash = fingerprints.chunks_sha256(chunks)
        # an assessment names the stored chunk file by the hash of its bytes (kh.assessments_guard)
        await _check_artifact(pool, rendition_id, ref["sha256"])
        vectors: list[list[float] | None] = [None] * len(chunks)
        model = None
        if current.embedded:
            model = embedder.model
            if chunks:
                got = list(await embedder.embed([c["embed_text"] for c in chunks]))
                if len(got) != len(chunks) or any(len(v) != dimension for v in got):
                    raise RuntimeError("the embedder answered with the wrong number or size of vectors")
                vectors = got
        dim = dimension if current.embedded else None
        return await _store(pool, current, chunks, vectors, config_hash, file_hash, model, dim)
    except EmbeddingUnavailable:
        raise  # an outage leaves the build 'building'
    except Exception:
        await _fail(pool, current.id)
        raise


async def rebuild_from_artifact(
    pool: Any, blobs: Any, embedder: Any, document_id: str, *, job_id: int | None = None
) -> Build | None:
    """A build for the document's active rendition, from its stored chunk file."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT active_rendition FROM kh.documents WHERE id = %s", (str(document_id),)
        )
        row = await cur.fetchone()
    if row is None or row[0] is None:
        return None
    return await build(
        pool, blobs, embedder, document_id=document_id, rendition_id=str(row[0]), job_id=job_id
    )


# --- the end of a build (plan 163, 3.7) ------------------------------------------------------------------

# Activation copies every row of a build in one statement; the largest allowed document (5,000 chunks) must
# fit in this limit (3.7).
ACTIVATION_TIMEOUT = "30s"

_SETTLE = """
SELECT d.active_rendition, d.state, r.origin, r.sha256,
       EXISTS (SELECT 1 FROM kh.document_revisions n
                WHERE n.document_id = d.id AND n.state = 'pending' AND n.sha256 = r.sha256
                  AND n.base_revision IS NOT DISTINCT FROM d.published_revision
                  AND n.publish_rule IN ('now', 'reduced'))
  FROM kh.renditions r JOIN kh.documents d ON d.id = r.document_id
 WHERE r.id = %s
"""


async def _definer(pool: Any, sql: str, arg: str) -> dict[str, Any]:
    async with pool.connection() as conn, conn.transaction():
        await conn.execute(f"SET LOCAL statement_timeout = '{ACTIVATION_TIMEOUT}'")
        cur = await conn.execute(sql, (arg,))
        row = await cur.fetchone()
    return row[0] if row and isinstance(row[0], dict) else {}


async def queue_build(pool: Any, document_id: str, rendition_id: str) -> None:
    """Queue ``build_index`` for a rendition unless a job for it waits or runs already."""
    async with pool.connection() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload) SELECT 'build_index', %s::jsonb"
            " WHERE NOT EXISTS (SELECT 1 FROM kh.index_jobs WHERE kind = 'build_index'"
            " AND payload ->> 'rendition_id' = %s AND state IN ('queued', 'running'))",
            (json.dumps({"document_id": document_id, "rendition_id": rendition_id}), rendition_id),
        )


async def rendition_ready(pool: Any, rendition_id: str) -> dict[str, Any]:
    """``kh.rendition_ready``: publish or activate the rendition when its index is ready."""
    return await _definer(pool, "SELECT kh.rendition_ready(%s)", str(rendition_id))


async def settle(pool: Any, b: Build) -> dict[str, Any]:
    """End a finished build as 3.7 says.

    The build of the active rendition refreshes the index (``kh.refresh_active_build``) and then lets a
    pending revision of the same original that may publish on its own go (a metadata-only revision). An
    enhanced rendition that is not active goes to ``auto.try_promote`` (3.9), never to ``kh.rendition_ready``:
    the database decides whether it may become the text without a person. Any other rendition goes to
    ``kh.rendition_ready``, which decides whether it publishes or activates.
    """
    async with pool.connection() as conn:
        cur = await conn.execute(_SETTLE, (b.rendition_id,))
        row = await cur.fetchone()
    if row is None:
        return {"action": "none"}
    active, doc_state, origin, _sha, pending = row
    if doc_state == "withdrawn":
        return {"action": "none"}
    if active is not None and str(active) == b.rendition_id:
        done = await _definer(pool, "SELECT kh.refresh_active_build(%s)", b.id)
        if pending:
            done = await rendition_ready(pool, b.rendition_id)
        return done
    if origin == "enhanced":
        from knowledge_hub.enhancement import auto  # auto imports this module

        return await auto.try_promote(pool, b.rendition_id)
    return await rendition_ready(pool, b.rendition_id)


async def build_index(
    pool: Any, blobs: Any, embedder: Any, *, document_id: str, rendition_id: str | None = None,
    job_id: int | None = None,
) -> dict[str, Any]:
    """The job ``build_index``: build the index of a rendition (the active one when none is named), then
    end it with :func:`settle`. An embedding outage raises ``EmbeddingUnavailable`` and changes nothing
    that a reader sees."""
    if rendition_id:
        b = await build(
            pool, blobs, embedder, document_id=document_id, rendition_id=rendition_id, job_id=job_id
        )
    else:
        b = await rebuild_from_artifact(pool, blobs, embedder, document_id, job_id=job_id)
    if b is None:
        return {"action": "none"}
    return await settle(pool, b)
