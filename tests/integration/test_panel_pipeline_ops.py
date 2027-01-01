"""In-process pipeline ops against a real database."""

from __future__ import annotations

import psycopg
import pytest

from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.indexer.worker import MAX_ATTEMPTS
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.pipeline_ops import run_inproc
from knowledge_hub.panel.settings import PanelSettings
from tests.support.pg import FRESH_DB

pytestmark = pytest.mark.integration


def _config() -> KhConfig:
    return KhConfig(
        people={"alice": "alice@example.test"},
        groups={"all": GroupConfig(members=["alice"], approvers=["alice"])},
    )


@pytest.fixture
def ctx(fresh_db, indexer_pool, tmp_path):
    cfg_file = tmp_path / "kh.yaml"
    cfg_file.write_text("")
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        conn.execute("DELETE FROM kh.index_jobs")
    return PanelContext(
        settings=PanelSettings(env="dev", config_file=cfg_file, dev_admin="admin@example.test"),
        signer=None,
        upstream=None,
        load_config=_config,
        pool=indexer_pool,
    )


def _q(world, sql, params=()):
    with psycopg.connect(world.admin_dsn(FRESH_DB), autocommit=True) as conn:
        return conn.execute(sql, params).fetchall()


def _job(world, state, attempts=0, age="0 minutes"):
    with psycopg.connect(world.admin_dsn(FRESH_DB), autocommit=True) as conn:
        return conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload, state, attempts, created_at)"
            " VALUES ('dataset_refresh', '{}'::jsonb, %s, %s, now() - %s::interval) RETURNING id",
            (state, attempts, age),
        ).fetchone()[0]


async def test_jobs_retry(ctx, fresh_db):
    dead = _job(fresh_db, "failed", attempts=MAX_ATTEMPTS)
    other = _job(fresh_db, "failed", attempts=MAX_ATTEMPTS)
    assert await run_inproc("jobs.retry", {"ids": [dead]}, ctx) == "retried 1 jobs"
    assert _q(fresh_db, "SELECT state FROM kh.index_jobs WHERE id = %s", (dead,)) == [("queued",)]
    assert _q(fresh_db, "SELECT state FROM kh.index_jobs WHERE id = %s", (other,)) == [("failed",)]
    assert await run_inproc("jobs.retry", {}, ctx) == "retried 1 jobs"


async def test_jobs_reclaim(ctx, fresh_db):
    old = _job(fresh_db, "running", age="2 hours")
    young = _job(fresh_db, "running", age="1 minute")
    assert await run_inproc("jobs.reclaim", {}, ctx) == "reclaimed 1 jobs"
    assert _q(fresh_db, "SELECT state FROM kh.index_jobs WHERE id = %s", (old,)) == [("queued",)]
    assert _q(fresh_db, "SELECT state FROM kh.index_jobs WHERE id = %s", (young,)) == [("running",)]


# ---- p33b: profiles.validate queues the job and waits at most 30 seconds for it ----

import asyncio  # noqa: E402

from knowledge_hub.panel import pipeline_ops  # noqa: E402
from knowledge_hub.panel.ops import OpError  # noqa: E402


def _finish_later(world, state, delay, error=None):
    """Stands in for the worker: the first validate_profiles job becomes ``state`` after ``delay`` seconds."""

    async def finish():
        await asyncio.sleep(delay)
        with psycopg.connect(world.admin_dsn(FRESH_DB), autocommit=True) as conn:
            conn.execute(
                "UPDATE kh.index_jobs SET state = %s, last_error = %s WHERE kind = 'validate_profiles'",
                (state, error),
            )
            if state == "done":
                conn.execute("DELETE FROM kh.profile_state")
                conn.execute(
                    "INSERT INTO kh.profile_state"
                    " (kind, profile, content_type, converter, problems, effective)"
                    " VALUES ('profile', 'quality', 'application/pdf', 'native',"
                    " '[{\"path\": \"p\", \"code\": \"unknown_option\", \"message\": \"m\"}]'::jsonb,"
                    " '{}'::jsonb),"
                    " ('profile', 'fine', 'application/pdf', 'native', '[]'::jsonb, '{}'::jsonb)"
                )

    return asyncio.create_task(finish())


async def test_profiles_validate_waits_for_the_job_and_counts(ctx, fresh_db):
    task = _finish_later(fresh_db, "done", 0.3)
    text = await run_inproc("profiles.validate", {}, ctx)
    await task
    assert text == "validated 2 profile rows; 1 with problems"
    assert _q(fresh_db, "SELECT kind FROM kh.index_jobs") == [("validate_profiles",)]


async def test_profiles_validate_gives_up_after_the_wait_and_leaves_the_job_queued(ctx, fresh_db):
    with pytest.raises(OpError, match="did not finish in 0.3 seconds"):
        await pipeline_ops.validate_profiles(ctx.pool, wait=0.3, poll=0.05)
    assert _q(fresh_db, "SELECT state FROM kh.index_jobs") == [("queued",)]


async def test_profiles_validate_reports_a_failed_job(ctx, fresh_db):
    task = _finish_later(fresh_db, "failed", 0.2, "RuntimeError: no stage client configured")
    with pytest.raises(OpError, match="no stage client configured"):
        await pipeline_ops.validate_profiles(ctx.pool, wait=5, poll=0.05)
    await task


def test_the_wait_is_at_most_thirty_seconds():
    assert pipeline_ops.VALIDATE_WAIT_SECONDS <= 30
