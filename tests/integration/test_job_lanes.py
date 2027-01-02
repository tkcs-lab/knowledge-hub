"""Job lanes (``kinds`` / ``exclude``) and job leases of the index worker."""

from __future__ import annotations

import asyncio

import psycopg

from knowledge_hub.indexer.worker import Worker
from tests.support.principals import KH_CONFIG

DB = "kh_fresh"


class _Embedder:
    model = "fake"
    dim = 1024

    def may_embed(self, audience):
        return False


def conn_for(world):
    return psycopg.connect(world.admin_dsn(DB), autocommit=True)


def add_job(world, kind="dataset_refresh", state="queued", lease="NULL"):
    with conn_for(world) as conn:
        return conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload, state, lease_until)"
            f" VALUES (%s, '{{}}'::jsonb, %s, {lease}) RETURNING id",
            (kind, state),
        ).fetchone()[0]


def row(world, job_id):
    with conn_for(world) as conn:
        return conn.execute(
            "SELECT state, attempts, claimed_at, lease_until FROM kh.index_jobs WHERE id = %s", (job_id,)
        ).fetchone()


def make_worker(pool, **kw):
    return Worker(pool, None, _Embedder(), None, None, **kw)


async def test_main_lane_skips_process_revision(fresh_db, indexer_pool):
    job = add_job(fresh_db, "process_revision")
    worker = make_worker(indexer_pool, exclude=("process_revision",))
    assert await worker.run_once() is False
    assert row(fresh_db, job)[:2] == ("queued", 0)


async def test_kind_lane_claims_only_its_kind(fresh_db, indexer_pool):
    other = add_job(fresh_db, "dataset_refresh")
    mine = add_job(fresh_db, "process_revision")
    worker = make_worker(indexer_pool, kinds=("process_revision",))
    claimed = await worker._claim()
    assert claimed is not None and claimed[0] == mine
    assert await worker._claim() is None
    assert row(fresh_db, other)[0] == "queued"


async def test_claim_sets_lease(fresh_db, indexer_pool):
    job = add_job(fresh_db)
    worker = make_worker(indexer_pool, lease_seconds=120)
    assert (await worker._claim())[0] == job
    state, attempts, claimed_at, lease_until = row(fresh_db, job)
    assert (state, attempts) == ("running", 1)
    assert claimed_at is not None
    assert 110 <= (lease_until - claimed_at).total_seconds() <= 130


async def test_heartbeat_extends_lease(fresh_db, indexer_pool):
    job = add_job(fresh_db)
    worker = make_worker(indexer_pool, lease_seconds=3)

    async def slow(kind, payload=None):
        await asyncio.sleep(2.5)

    worker._run = slow
    task = asyncio.create_task(worker.run_once())
    await asyncio.sleep(0.5)
    first = row(fresh_db, job)[3]
    await asyncio.sleep(1.0)  # the heartbeat fires at 1 s
    second = row(fresh_db, job)[3]
    assert await task is True
    assert second > first
    assert row(fresh_db, job)[0] == "done"


async def test_claim_takes_running_job_with_expired_lease(fresh_db, indexer_pool):
    job = add_job(fresh_db, state="running", lease="now() - interval '1 minute'")
    worker = make_worker(indexer_pool)
    claimed = await worker._claim()
    assert claimed is not None and claimed[0] == job
    assert row(fresh_db, job)[1] == 1


async def test_claim_skips_running_job_with_live_lease(fresh_db, indexer_pool):
    job = add_job(fresh_db, state="running", lease="now() + interval '1 hour'")
    worker = make_worker(indexer_pool)
    assert await worker._claim() is None
    assert row(fresh_db, job)[:2] == ("running", 0)


async def test_worker_writes_the_index_identity_before_its_first_job(fresh_db, indexer_pool):
    with conn_for(fresh_db) as conn:
        conn.execute("DELETE FROM kh.index_identity")
    worker = make_worker(indexer_pool, embed_provider="fake")
    assert await worker.run_once() is False  # no job; the identity is written first
    with conn_for(fresh_db) as conn:
        got = conn.execute("SELECT provider, model, dimension FROM kh.index_identity").fetchone()
    assert got == ("fake", "fake", 1024)


async def test_build_index_is_claimed_by_the_main_lane_and_not_by_the_processing_lane(fresh_db, indexer_pool):
    job = add_job(fresh_db, "build_index")
    processing = make_worker(indexer_pool, kinds=("process_revision",))
    assert await processing.run_once() is False
    assert row(fresh_db, job)[:2] == ("queued", 0)
    main = make_worker(indexer_pool, exclude=("process_revision",))
    claimed = await main._claim()
    assert claimed is not None and claimed[0] == job


async def test_validate_profiles_is_a_job_of_the_processing_lane_and_needs_the_stage_client(
    fresh_db, indexer_pool
):
    job = add_job(fresh_db, "validate_profiles")
    main = make_worker(indexer_pool, exclude=("process_revision", "validate_profiles"))
    assert await main.run_once() is False and row(fresh_db, job)[:2] == ("queued", 0)
    processing = make_worker(indexer_pool, kinds=("process_revision", "validate_profiles"))
    assert await processing.run_once() is True  # no stage client: the job fails and is retried later
    assert row(fresh_db, job)[0] == "failed"


async def test_a_busy_stage_gives_the_attempt_back(fresh_db, indexer_pool, monkeypatch):
    from knowledge_hub.indexer import worker as worker_module
    from knowledge_hub.processing.stage_client import StageBusy

    async def busy(*args, **kwargs):
        raise StageBusy("busy")

    monkeypatch.setattr(worker_module, "process_revision", busy)
    job = add_job(fresh_db, "process_revision")
    worker = Worker(indexer_pool, None, _Embedder(), KH_CONFIG, None, kinds=("process_revision",),
                    converter=object(), processing_config=object())
    assert await worker.run_once() is True
    state, attempts, *_ = row(fresh_db, job)
    assert (state, attempts) == ("queued", 0)
