"""A database and an object store as release 0.13.1 left them (plan 163, 3.12).

``blank_0131`` makes the database ``kh_fresh`` with the migrations up to 0031 only (no recognitions, no
builds, the old rendition rule of kh_app). ``seed`` then writes, with the statements of that release,
converted documents of every kind the upgrade has to keep intact:

=========== ==============================================================================================
accepted    published; the active rendition is degraded and was accepted by an approver
held        published; a newer original waits with a degraded rendition that is not active (held native)
failed      a first revision whose conversion failed: no files
withdrawn   a withdrawn document whose last rendition is superseded
pending     a first revision with a passed rendition and no index yet (approval waits)
repaired    published; the text check repaired characters (``text_recovery`` in the figures)
pictures    published; picture descriptions, with the marker text and the enrichment record
local       published in a local-only group
authored    a text/markdown document: no rendition at all
indexjob    published; the chunks are the old text, the chunk file of the active rendition is the new one,
            and an ``index_document`` job that 0.13.1 queued is still waiting
=========== ==============================================================================================

Everything is synthetic. The native documents are real Docling documents built with docling-core.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import psycopg

from knowledge_hub.db.migrate import migrate
from knowledge_hub.embed.base import FakeEmbedder
from tests.support.blobs import MemoryBlobStore
from tests.support.pg import FRESH_DB
from tests.support.seed import _insert, add_chunk, add_doc, vector_literal

PDF = "application/pdf"
BOSS = "boss@example.test"
LAST_RELEASE_MIGRATION = "0031_admin_purge.sql"
OLD_TEXT = "archived lantern inventory"  # what kh.chunks holds for ``indexjob`` before the job runs
NEW_TEXT = "refreshed lantern inventory"  # what its chunk file holds


@dataclass
class Seeded:
    """Ids of the seeded rows by name, and the bytes of every stored object."""

    documents: dict[str, str] = field(default_factory=dict)
    revisions: dict[str, str] = field(default_factory=dict)  # the revision each name is about
    renditions: dict[str, str] = field(default_factory=dict)
    jobs: dict[str, int] = field(default_factory=dict)
    originals: dict[str, bytes] = field(default_factory=dict)
    objects: dict[str, bytes] = field(default_factory=dict)  # key -> bytes, for the hash comparison

    def keys_of(self, name: str) -> list[str]:
        doc = self.documents[name]
        return [k for k in self.objects if f"/{doc}/" in k]


def blank_0131(cluster) -> str:
    """Recreate ``kh_fresh`` empty, migrate it to 0031 and return the kh_migrator DSN."""
    with psycopg.connect(cluster.admin_dsn(), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {FRESH_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {FRESH_DB} OWNER kh_migrator")
    with psycopg.connect(cluster.admin_dsn(FRESH_DB), autocommit=True) as conn:
        conn.execute("CREATE EXTENSION vector")
    dsn = cluster.dsn("kh_migrator", FRESH_DB)
    migrate(dsn, stop_after=LAST_RELEASE_MIGRATION)
    return dsn


def native_document(name: str, *sentences: str) -> bytes:
    """A small Docling document (one heading and one text item per sentence) in the form 0.13.1 stored:
    ``export_to_dict`` as compact JSON, gzipped. Not canonical, as the converter of that release wrote it."""
    from docling_core.types.doc import DocItemLabel, DoclingDocument

    document = DoclingDocument(name=name)
    document.add_heading(text=name, level=1)
    for sentence in sentences:
        document.add_text(label=DocItemLabel.TEXT, text=sentence)
    raw = json.dumps(document.export_to_dict(), ensure_ascii=False, separators=(",", ":")).encode()
    return gzip.compress(raw, mtime=0)


def _chunk_file(texts: tuple[str, ...]) -> bytes:
    chunks = [
        {
            "text": t,
            "embed_text": f"Report\n\n{t}",
            "headings": ["Report"],
            "page_from": 1 + i,
            "page_to": 1 + i,
            "boxes": [[1 + i, 72.0, 700.0, 520.0, 680.0]],
            "table": None,
        }
        for i, t in enumerate(texts)
    ]
    return gzip.compress(json.dumps(chunks, separators=(",", ":")).encode(), mtime=0)


def _put(blobs: MemoryBlobStore, seeded: Seeded, key: str, data: bytes, content_type: str) -> dict[str, Any]:
    blobs.objects[key] = (data, content_type)
    seeded.objects[key] = data
    return {"key": key, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def _policies(conn: psycopg.Connection) -> None:
    for name, audience in (("docs-all", "all"), ("docs-hr", "hr")):
        conn.execute(
            "INSERT INTO kh.policies (name, audience, kind, sources, scope, content_types, authority,"
            " max_authority, labels, operations, publish, on_update, on_source_delete, approver_group)"
            " VALUES (%s, %s, 'document', ARRAY['drive'], '{}', ARRAY[%s], 'unverified', 'reference', '{}',"
            " ARRAY['create','update','withdraw'], 'approval', 'approval', 'withdraw', %s)",
            (name, audience, PDF, audience),
        )
    conn.execute("INSERT INTO kh.approvers (audience, email) VALUES ('all', %s), ('hr', %s)", (BOSS, BOSS))


def _revision(
    conn,
    seeded: Seeded,
    blobs: MemoryBlobStore,
    doc: str,
    number: int,
    data: bytes,
    *,
    state: str,
    policy: str,
    title: str,
) -> str:
    sha = hashlib.sha256(data).hexdigest()
    key = f"docs/{doc}/rev{number}/{sha}"
    blobs.objects[key] = (data, PDF)
    seeded.objects[key] = data
    return _insert(
        conn,
        "document_revisions",
        dict(
            document_id=doc,
            number=number,
            blob_key=key,
            sha256=sha,
            size=len(data),
            content_type=PDF,
            title=title,
            labels=[],
            supersedes=[],
            derived_from=[],
            authority="unverified",
            policy=policy,
            digest=f"digest-{sha}",
            state=state,
            published_authority="unverified" if state in ("published", "retired") else None,
        ),
    )


def _rendition(
    conn,
    seeded: Seeded,
    blobs: MemoryBlobStore,
    doc: str,
    data: bytes,
    *,
    state: str,
    texts: tuple[str, ...] = ("first paragraph", "second paragraph"),
    quality: dict | None = None,
    diagnostics: dict | None = None,
    accepted_by: str | None = None,
    files: bool = True,
) -> str:
    """One rendition row with the three files of 0.13.1 (markdown, native document, chunks)."""
    sha = hashlib.sha256(data).hexdigest()
    rid, config_hash = str(uuid.uuid4()), hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    artifacts: dict[str, Any] = {}
    if files:
        base = f"derived/{doc}/{sha}/{config_hash}/"
        markdown = ("# Report\n\n" + "\n\n".join(texts) + "\n").encode()
        artifacts = {
            "markdown": _put(blobs, seeded, base + "content.md", markdown, "text/markdown"),
            "document": _put(
                blobs, seeded, base + "document.json.gz", native_document(doc[:8], *texts), "application/gzip"
            ),
            "chunks": _put(blobs, seeded, base + "chunks.json.gz", _chunk_file(texts), "application/gzip"),
        }
    quality = (
        quality
        if quality is not None
        else {
            "reasons": [],
            "state": state,
            "metrics": {"chunks": len(texts), "text_integrity": {"gate": 1}},
        }
    )
    conn.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, quality,"
        " versions,"
        " diagnostics, accepted_by, artifacts, finished_at) VALUES (%s, %s, %s, %s, 'docling', %s, %s::jsonb,"
        " %s::jsonb, %s::jsonb, %s, %s::jsonb, now())",
        (
            rid,
            doc,
            sha,
            config_hash,
            state,
            json.dumps(quality),
            json.dumps({"docling": "2.56.0"}),
            json.dumps(diagnostics or {}),
            accepted_by,
            json.dumps(artifacts),
        ),
    )
    return rid


def _chunks(conn, doc: str, rendition: str | None, texts: tuple[str, ...], audience: str) -> None:
    for n, text in enumerate(texts):
        add_chunk(
            conn,
            document_id=doc,
            ordinal=n,
            text=text,
            audience=audience,
            heading_path="Report",
            rendition_id=rendition,
            page_from=1 + n,
            page_to=1 + n,
            embedding=vector_literal(text),
            embedding_model=FakeEmbedder.model,
        )


def _published(
    conn,
    seeded,
    blobs,
    name: str,
    *,
    audience: str = "all",
    state: str = "passed",
    texts: tuple[str, ...],
    title: str | None = None,
    **rendition,
) -> tuple[str, str, str]:
    """A document with its published revision, its active rendition and the chunks of that rendition."""
    title = title or f"{name.capitalize()} report"
    policy = f"docs-{audience}"
    doc = add_doc(
        conn, audience=audience, title=title, policy=policy, revision=False, review_by=date(2027, 6, 1)
    )
    data = f"%PDF-1.7 synthetic {name} original".encode()
    rev = _revision(conn, seeded, blobs, doc, 1, data, state="published", policy=policy, title=title)
    rid = _rendition(conn, seeded, blobs, doc, data, state=state, texts=texts, **rendition)
    conn.execute(
        "UPDATE kh.documents SET published_revision = %s, active_rendition = %s WHERE id = %s",
        (rev, rid, doc),
    )
    _chunks(conn, doc, rid, texts, audience)
    seeded.documents[name], seeded.revisions[name], seeded.renditions[name] = doc, rev, rid
    seeded.originals[name] = data
    return doc, rev, rid


def seed(conn: psycopg.Connection, blobs: MemoryBlobStore) -> Seeded:
    """Write every document of the table above. ``conn`` bypasses row-level security; the caller commits."""
    s = Seeded()
    conn.execute(
        "INSERT INTO kh.groups (name, local_only) VALUES ('all', false), ('hr', true)"
        " ON CONFLICT (name) DO UPDATE SET local_only = EXCLUDED.local_only"
    )
    _policies(conn)

    _published(
        conn,
        s,
        blobs,
        "accepted",
        state="degraded",
        accepted_by=BOSS,
        texts=("accepted zebra crossing", "accepted tally sheet"),
        quality={
            "reasons": ["some_unreadable_text"],
            "state": "degraded",
            "metrics": {"chunks": 2, "text_integrity": {"gate": 1}},
        },
    )

    doc, _, _ = _published(conn, s, blobs, "held", texts=("held ledger published", "held ledger appendix"))
    newer = b"%PDF-1.7 synthetic held original, newer"
    s.revisions["held_update"] = _revision(
        conn, s, blobs, doc, 2, newer, state="pending", policy="docs-all", title="Held report, update"
    )
    s.renditions["held_update"] = _rendition(
        conn,
        s,
        blobs,
        doc,
        newer,
        state="degraded",
        texts=("held ledger replaced", "held ledger damaged"),
        quality={
            "reasons": ["some_unreadable_text"],
            "state": "degraded",
            "metrics": {"chunks": 2, "text_integrity": {"gate": 1}},
        },
    )

    doc = add_doc(
        conn, audience="all", title="Failed report", policy="docs-all", revision=False, state="draft"
    )
    data = b"%PDF-1.7 synthetic failed original"
    s.documents["failed"], s.originals["failed"] = doc, data
    s.revisions["failed"] = _revision(
        conn, s, blobs, doc, 1, data, state="pending", policy="docs-all", title="Failed report"
    )
    s.renditions["failed"] = _rendition(
        conn,
        s,
        blobs,
        doc,
        data,
        state="failed",
        files=False,
        quality={"reasons": ["unreadable_text"], "state": "failed", "metrics": {}},
    )

    doc = add_doc(
        conn, audience="all", title="Withdrawn report", policy="docs-all", revision=False, state="withdrawn"
    )
    data = b"%PDF-1.7 synthetic withdrawn original"
    s.documents["withdrawn"], s.originals["withdrawn"] = doc, data
    s.revisions["withdrawn"] = _revision(
        conn, s, blobs, doc, 1, data, state="retired", policy="docs-all", title="Withdrawn report"
    )
    s.renditions["withdrawn"] = _rendition(
        conn, s, blobs, doc, data, state="superseded", texts=("withdrawn minutes",)
    )

    doc = add_doc(
        conn, audience="all", title="Pending report", policy="docs-all", revision=False, state="draft"
    )
    data = b"%PDF-1.7 synthetic pending original"
    s.documents["pending"], s.originals["pending"] = doc, data
    s.revisions["pending"] = _revision(
        conn, s, blobs, doc, 1, data, state="pending", policy="docs-all", title="Pending report"
    )
    s.renditions["pending"] = _rendition(
        conn, s, blobs, doc, data, state="passed", texts=("pending budget line", "pending budget total")
    )

    _published(
        conn,
        s,
        blobs,
        "repaired",
        texts=("repaired ligature text", "repaired hyphenated word"),
        quality={
            "reasons": [],
            "state": "passed",
            "metrics": {
                "chunks": 2,
                "text_integrity": {"gate": 1},
                "text_recovery": {"outcome": "repaired", "repaired_chars": 12},
            },
        },
    )

    _published(
        conn,
        s,
        blobs,
        "pictures",
        texts=("pictures harbour chart", "AI-generated, unverified: a bar chart of harbour visits"),
        diagnostics={
            "enrichment": {
                "model": "synthetic-vision",
                "model_revision": "r1",
                "prompt_sha256": "p" * 64,
                "items": [{"outcome": "described"}, {"outcome": "failed"}],
            }
        },
    )

    _published(conn, s, blobs, "local", audience="hr", texts=("local payroll summary", "local payroll note"))

    doc = add_doc(
        conn, audience="all", title="Authored note", policy="docs-all", body="authored sundial note"
    )
    s.documents["authored"] = doc
    s.revisions["authored"] = str(
        conn.execute("SELECT published_revision FROM kh.documents WHERE id = %s", (doc,)).fetchone()[0]
    )
    _chunks(conn, doc, None, ("authored sundial note",), "all")

    doc, rev, rid = _published(conn, s, blobs, "indexjob", texts=(NEW_TEXT,), title="Index job report")
    conn.execute("DELETE FROM kh.chunks WHERE document_id = %s", (doc,))
    _chunks(conn, doc, rid, (OLD_TEXT,), "all")
    s.jobs["indexjob"] = conn.execute(
        "INSERT INTO kh.index_jobs (kind, payload) VALUES ('index_document', %s::jsonb) RETURNING id",
        (json.dumps({"revision_id": rev}),),
    ).fetchone()[0]
    return s
