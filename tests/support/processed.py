"""Helpers for processed (uploaded) originals (plan 111)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta

from tests.support.blobs import SEEDED_BODIES


def make_upload(
    conn,
    *,
    key_sub: str,
    policy: str,
    audience: str,
    content_type: str,
    data: bytes,
    expires_in: timedelta = timedelta(hours=24),
    consumed: bool = False,
) -> uuid.UUID:
    """Store ``data`` as the test blob of a new upload and insert its ``kh.uploads`` row.

    ``conn`` must bypass row-level security (kh_migrator or a superuser): kh_app has no write path
    but the INSERT policy of the endpoint. The blob is served by every ``MemoryBlobStore`` of the tests
    under the upload's blob key. A negative ``expires_in`` makes an expired upload.
    """
    upload_id = uuid.uuid4()
    digest = hashlib.sha256(data).hexdigest()
    blob_key = f"docs/_in/{upload_id}/{digest}"
    SEEDED_BODIES[blob_key] = data
    conn.execute(
        "INSERT INTO kh.uploads (id, key_sub, policy, audience, blob_key, sha256, size, content_type,"
        " expires_at, consumed_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now() + %s,"
        " CASE WHEN %s THEN now() END)",
        (
            upload_id,
            key_sub,
            policy,
            audience,
            blob_key,
            digest,
            len(data),
            content_type,
            expires_in,
            consumed,
        ),
    )
    return upload_id


def add_processed_doc(
    conn,
    *,
    audience: str = "all",
    title: str = "Scan",
    markdown: str = "# Heading\n\nExtracted text",
    state: str = "passed",
    content_type: str = "application/pdf",
    chunk_text: str = "extracted zebra",
    heading_path: str = "Heading",
    page_from: int | None = 3,
    page_to: int | None = 4,
    accepted_by: str | None = None,
) -> tuple[str, str]:
    """A published document whose original is ``content_type`` with an active rendition and one chunk.

    Inserted as the sandbox superuser. The rendition's Markdown is served by every ``MemoryBlobStore``.
    Returns ``(document id, rendition id)``.
    """
    from knowledge_hub.embed.base import FakeEmbedder
    from tests.support.seed import _insert, add_chunk, add_doc, vector_literal

    doc = add_doc(conn, audience=audience, title=title, revision=False)
    original = b"%PDF-1.7 original bytes " + doc.encode()
    sha = hashlib.sha256(original).hexdigest()
    rev = _insert(
        conn,
        "document_revisions",
        dict(
            document_id=doc, number=1, blob_key=f"docs/{doc}/rev1/{sha}", sha256=sha, size=len(original),
            content_type=content_type, title=title, labels=[], supersedes=[], derived_from=[],
            authority="authoritative", policy=f"wf-{audience}", digest=sha, state="published",
            published_authority="authoritative",
        ),
    )
    md = markdown.encode()
    md_sha = hashlib.sha256(md).hexdigest()
    md_key = f"derived/{doc}/{sha}/cfg/document.md"
    SEEDED_BODIES[md_key] = md
    rendition = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, quality,"
        " versions, accepted_by, artifacts)"
        " VALUES (%s, %s, %s, 'cfg', 'docling', %s, %s::jsonb, %s::jsonb, %s, %s::jsonb)",
        (
            rendition, doc, sha, state, '{"reasons": ["little_text"]}', '{"docling": "2.0"}', accepted_by,
            json.dumps({"markdown": {"key": md_key, "sha256": md_sha, "size": len(md)}}),
        ),
    )
    conn.execute(
        "UPDATE kh.documents SET published_revision = %s, active_rendition = %s WHERE id = %s",
        (rev, rendition, doc),
    )
    add_chunk(
        conn, document_id=doc, ordinal=0, text=chunk_text, audience=audience, heading_path=heading_path,
        rendition_id=rendition, page_from=page_from, page_to=page_to, embedding=vector_literal(chunk_text),
        embedding_model=FakeEmbedder.model,
    )
    return doc, rendition


def ensure_index_identity(conn, provider: str = "ollama", model: str = "fake", dimension: int = 1024) -> str:
    """The row of ``kh.index_identity`` (written by the worker in production); returns its fingerprint.

    An existing row is kept. ``conn`` must bypass row-level security.
    """
    from knowledge_hub.processing.builds import index_fingerprint

    conn.execute(
        "INSERT INTO kh.index_identity (id, provider, model, dimension, schema_version)"
        " VALUES (true, %s, %s, %s, 1) ON CONFLICT (id) DO NOTHING",
        (provider, model, dimension),
    )
    row = conn.execute("SELECT provider, model, dimension FROM kh.index_identity").fetchone()
    return index_fingerprint(row[0], row[1], row[2])


def add_ready_build(
    conn,
    document: str,
    rendition: str,
    *,
    texts: tuple[str, ...] = ("built text",),
    audience: str | None = None,
    state: str = "ready",
) -> str:
    """A finished index build of ``rendition`` with one staged row per text (plan 163, 3.3).

    It fits the document's present group and the index identity (created when missing), so a publication
    or activation of the rendition can switch to it. ``conn`` must bypass row-level security.
    """
    fingerprint = ensure_index_identity(conn)
    if audience is None:
        audience = conn.execute("SELECT audience FROM kh.documents WHERE id = %s", (document,)).fetchone()[0]
    build = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO kh.index_builds (id, document_id, rendition_id, fingerprint, audience, embedded)"
        " VALUES (%s, %s, %s, %s, %s, false)",
        (build, document, rendition, fingerprint, audience),
    )
    for n, text in enumerate(texts):
        conn.execute(
            "INSERT INTO kh.staged_chunks (build_id, document_id, ordinal, heading_path, text, content_sha,"
            " embed_sha256, page_from, page_to, locator) VALUES (%s, %s, %s, '', %s, %s, %s, 1, 1,"
            " '{\"table\": false}')",
            (build, document, n, text, hashlib.sha256(f"{build}|{n}".encode()).hexdigest(),
             hashlib.sha256(text.encode()).hexdigest()),
        )
    conn.execute(
        "UPDATE kh.index_builds SET chunks = %s, chunks_sha256 = %s WHERE id = %s",
        (len(texts), hashlib.sha256(json.dumps(list(texts)).encode()).hexdigest(), build),
    )
    if state != "building":
        conn.execute("UPDATE kh.index_builds SET state = %s WHERE id = %s", (state, build))
    return build


def add_api_key(
    conn,
    key_id: str,
    *,
    audience: str = "all",
    policy: str | None = None,
    expires_in: timedelta | None = None,
    revoked: bool = False,
) -> str:
    """Insert a ``kh.api_keys`` row with a throwaway secret hash and return its subject ``key:<id>``.

    ``conn`` must bypass row-level security. ``key_id`` is ten characters of ``[a-z2-7]``. A negative
    ``expires_in`` makes an expired key; ``revoked`` sets ``revoked_at``.
    """
    conn.execute(
        "INSERT INTO kh.api_keys (id, secret_sha256, name, audience, tools, created_by, policy, expires_at,"
        " revoked_at) VALUES (%s, %s, 'n8n', %s, ARRAY['upload', 'sync_document'], 'test', %s,"
        " now() + %s, CASE WHEN %s THEN now() END)",
        (key_id, hashlib.sha256(key_id.encode()).digest(), audience, policy, expires_in, revoked),
    )
    return f"key:{key_id}"
