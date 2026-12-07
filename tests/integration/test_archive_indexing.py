"""The worker no longer knows the ``git_push`` job kind."""

from __future__ import annotations

import psycopg

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.indexer.worker import Worker
from tests.support.blobs import MemoryBlobStore
from tests.support.principals import KH_CONFIG

DB = "kh_fresh"


async def test_git_push_job_is_an_unknown_kind(fresh_db, indexer_pool):
    with psycopg.connect(fresh_db.admin_dsn(DB), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.index_jobs (kind, repo, payload) VALUES ('git_push', 'kb-all', '{}')")
    worker = Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, MemoryBlobStore(), chunker_version=1)
    assert await worker.run_once() is True
    with psycopg.connect(fresh_db.admin_dsn(DB), autocommit=True) as conn:
        row = conn.execute("SELECT state, last_error FROM kh.index_jobs").fetchone()
    assert row[0] == "failed"
    assert "unknown job kind git_push" in row[1]
