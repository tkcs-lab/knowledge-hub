"""Index jobs survive an embedding outage (scenarios "Outage then recovery", "Wrong dimension")."""

from __future__ import annotations

import psycopg
import pytest

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.embed.ollama import EmbeddingUnavailable
from knowledge_hub.indexer.worker import MAX_ATTEMPTS, Worker
from tests.support.datasets import make_dataset, migrator_dsn
from tests.support.principals import KH_CONFIG

pytestmark = pytest.mark.integration


class DownEmbedder(FakeEmbedder):
    def __init__(self) -> None:
        super().__init__(1024)
        self.up = False

    async def embed(self, texts):
        if not self.up:
            raise EmbeddingUnavailable("ollama unreachable: ConnectError")
        return await super().embed(texts)


class WrongSizeEmbedder(FakeEmbedder):
    async def embed(self, texts):
        from knowledge_hub.embed.ollama import check_vectors

        return check_vectors([[0.1] * 3 for _ in texts], len(texts), 1024)


def mig(world):
    return psycopg.connect(migrator_dsn(world), autocommit=True)


@pytest.fixture
def job(seeded_db, fresh_db):
    """One queued embed_record job for a dataset row; every other job is removed."""
    make_dataset(fresh_db)
    with mig(fresh_db) as conn:
        conn.execute("DELETE FROM kh.index_jobs")
        conn.execute(
            "INSERT INTO kh_data.deals"
            " (_key, _audience, _source_updated_at, name, stage, amount, secret_note)"
            " VALUES ('k1', 'all', now(), 'Acme deal', 'open', 10, 'x')"
        )
        conn.execute("DELETE FROM kh.index_jobs WHERE kind <> 'embed_record'")
        row = conn.execute("SELECT id FROM kh.index_jobs WHERE kind = 'embed_record'").fetchone()
    return fresh_db, row[0]


def state(world, job_id):
    with mig(world) as conn:
        return conn.execute(
            "SELECT state, attempts, last_error FROM kh.index_jobs WHERE id = %s", (job_id,)
        ).fetchone()


def due_now(world, job_id):
    with mig(world) as conn:
        conn.execute("UPDATE kh.index_jobs SET run_after = now() WHERE id = %s", (job_id,))


def worker(pool, embedder):
    return Worker(pool, None, embedder, KH_CONFIG, None, chunker_version=1, poll_seconds=0.05)


async def test_outage_keeps_the_job_queued_and_recovery_finishes_it(job, indexer_pool):
    world, job_id = job
    embedder = DownEmbedder()
    w = worker(indexer_pool, embedder)
    for _ in range(MAX_ATTEMPTS + 2):
        due_now(world, job_id)
        assert await w.run_once() is True
        status, attempts, error = state(world, job_id)
        assert (status, attempts) == ("queued", 0)
        assert error and "unreachable" in error
    # The backoff keeps the job out of the claim until it has passed.
    with mig(world) as conn:
        assert conn.execute(
            "SELECT run_after > now() FROM kh.index_jobs WHERE id = %s", (job_id,)
        ).fetchone()[0]
    embedder.up = True
    due_now(world, job_id)
    assert await w.run_once() is True
    assert state(world, job_id)[:2] == ("done", 1)


async def test_wrong_dimension_fails_after_five_attempts(job, indexer_pool):
    world, job_id = job
    w = worker(indexer_pool, WrongSizeEmbedder(1024))
    for _ in range(MAX_ATTEMPTS):
        due_now(world, job_id)
        assert await w.run_once() is True
    status, attempts, error = state(world, job_id)
    assert (status, attempts) == ("failed", MAX_ATTEMPTS)
    assert "dimension" in error
    due_now(world, job_id)
    assert await w.run_once() is False
