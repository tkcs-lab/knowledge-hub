"""``requeue_stale_model``: only chunks of another model queue work, once."""

from __future__ import annotations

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
