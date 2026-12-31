"""``requeue_stale_model``: only chunks of another model queue work, once."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from knowledge_hub.jobs.requeue import requeue_stale_model
from tests.support.seed import add_chunk, add_doc, add_record, vector_literal

DB = "kh_fresh"
MODEL = "bge-m3:567m"


@pytest.fixture
def world(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(DB), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.groups (name) VALUES ('all')")
    return fresh_db


def conn_for(world):
    return psycopg.connect(world.admin_dsn(DB), autocommit=True)


def embedded(conn, model, **owner):
    add_chunk(conn, embedding=vector_literal("x"), embedding_model=model, **owner)


async def test_stale_records_and_documents_are_queued_once(world, indexer_pool):
    with conn_for(world) as conn:
        old = add_record(conn)
        embedded(conn, "old", record_id=old)
        current = add_record(conn)
        embedded(conn, MODEL, record_id=current)
        doc = add_doc(conn)
        embedded(conn, "old", document_id=doc)
        rev = conn.execute("SELECT published_revision FROM kh.documents WHERE id = %s", (doc,)).fetchone()[0]
        conn.execute("DELETE FROM kh.index_jobs")
    assert await requeue_stale_model(indexer_pool, MODEL) == (1, 1)
    with conn_for(world) as conn:
        rows = conn.execute(
            "SELECT kind, state, payload FROM kh.index_jobs ORDER BY kind"
        ).fetchall()
    assert rows == [
        ("embed_record", "queued", {"id": old}),
        ("index_document", "queued", {"revision_id": str(rev)}),
    ]
    assert await requeue_stale_model(indexer_pool, MODEL) == (0, 0)
    # models are never mixed: against "old", the record of the configured model is the stale one
    assert await requeue_stale_model(indexer_pool, "old") == (1, 0)


def pdf_doc(conn) -> str:
    """A published document whose revision is a PDF (a revision cannot change its type afterwards)."""
    doc = add_doc(conn, revision=False)
    rev = conn.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest, state,"
        " content_type, sha256) VALUES (%s, 1, 'k', 'wf-all', 'd', 'published', 'application/pdf', %s)"
        " RETURNING id", (doc, f"sha-{doc}")).fetchone()[0]
    conn.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (rev, doc))
    return doc


def converted(conn, doc: str, state: str, *, active: bool = True) -> str:
    """Give the published PDF revision of ``doc`` a rendition of ``state``.

    ``active=False`` is a document from before the upgrade: it has chunks but no active rendition.
    """
    rid = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, accepted_by,"
        " finished_at) VALUES (%s, %s, %s, 'cfg', 'docling', %s, %s, now())",
        (rid, doc, f"sha-{doc}", state, "approver@example.test" if state == "degraded" else None),
    )
    if active:
        conn.execute("UPDATE kh.documents SET active_rendition = %s WHERE id = %s", (rid, doc))
    return rid




async def test_a_model_change_queues_builds_for_converted_documents(world, indexer_pool):
    """A passed, an accepted degraded and an old converted document get build_index, once; authored text
    gets index_document; a document already on the model gets nothing."""
    with conn_for(world) as conn:
        docs = {}
        for name, state, active in (("passed", "passed", True), ("degraded", "degraded", True),
                                    ("old", "passed", True), ("bare", "passed", False)):
            doc = pdf_doc(conn)
            embedded(conn, "old", document_id=doc)
            docs[name] = (doc, converted(conn, doc, state, active=active))
        text = add_doc(conn)
        embedded(conn, "old", document_id=text)
        current = pdf_doc(conn)
        embedded(conn, MODEL, document_id=current)
        converted(conn, current, "passed")
        conn.execute("DELETE FROM kh.index_jobs")
    assert await requeue_stale_model(indexer_pool, MODEL) == (0, 4)
    with conn_for(world) as conn:
        built = conn.execute(
            "SELECT payload ->> 'document_id', payload ->> 'rendition_id' FROM kh.index_jobs"
            " WHERE kind = 'build_index'").fetchall()
        authored = conn.execute("SELECT count(*) FROM kh.index_jobs WHERE kind = 'index_document'").fetchone()
    expected = [docs[n] for n in ("passed", "degraded", "old")]
    assert sorted(built) == sorted(expected) and authored == (1,)
    assert await requeue_stale_model(indexer_pool, MODEL) == (0, 0)
