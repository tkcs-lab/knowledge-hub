"""The panel's in-process pipeline operations (plan 63, 3.7): no subprocess, the pool of the context."""

from __future__ import annotations

import asyncio
from typing import Any

from knowledge_hub.jobs.requeue import requeue_embeddings
from knowledge_hub.jobs.retry import reclaim_stuck, retry_jobs
from knowledge_hub.panel import audit
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.ops import OpError

VALIDATE_WAIT_SECONDS = 30.0
VALIDATE_POLL_SECONDS = 0.5


async def run_inproc(name: str, args: dict[str, Any], ctx: PanelContext) -> str:
    """Run one ``inproc`` op and return its output line; ``OpError`` for a refusal.

    One ``admin_op`` event is stored when the runner named the administrator (``audit.ACTOR``).
    """
    exit_code = 1
    try:
        text = await _run(name, args, ctx)
        exit_code = 0
        return text
    finally:
        email = audit.ACTOR.get()
        if email is not None:
            await audit.record_op(ctx.pool, email, name, args, False, exit_code)


async def _run(name: str, args: dict[str, Any], ctx: PanelContext) -> str:
    if ctx.pool is None:
        raise OpError("no database connection")
    if name == "jobs.retry":
        return f"retried {await retry_jobs(ctx.pool, args.get('ids'))} jobs"
    if name == "jobs.reclaim":
        return f"reclaimed {await reclaim_stuck(ctx.pool)} jobs"
    if name == "embeddings.requeue":
        return f"queued {await requeue_embeddings(ctx.pool)} embed_record jobs"
    if name == "profiles.validate":
        return await validate_profiles(ctx.pool)
    raise OpError("unknown operation")


async def validate_profiles(
    pool: Any, *, wait: float = VALIDATE_WAIT_SECONDS, poll: float = VALIDATE_POLL_SECONDS
) -> str:
    """Queue ``validate_profiles`` and wait at most ``wait`` seconds for the job to finish (plan 163, 3.3).

    The job resolves the profiles of the file the hub has loaded and stores the problems in
    ``kh.profile_state``; the panel holds no converter token and reads the table. The answer counts the
    rows and the rows with a problem. A job that did not finish in time stays queued."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload) VALUES ('validate_profiles', '{}'::jsonb) RETURNING id"
        )
        row = await cur.fetchone()
    job_id = row[0]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait
    while True:
        async with pool.connection() as conn:
            cur = await conn.execute("SELECT state, last_error FROM kh.index_jobs WHERE id = %s", (job_id,))
            state, error = await cur.fetchone()
        if state == "done":
            break
        if state == "failed" and error:
            raise OpError(f"validation failed: {str(error)[:200]}")
        if loop.time() >= deadline:
            raise OpError(f"validation did not finish in {wait:g} seconds; job {job_id} is still queued")
        await asyncio.sleep(poll)
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE jsonb_array_length(problems) > 0)"
            " FROM kh.profile_state WHERE kind = 'profile'"
        )
        total, with_problems = await cur.fetchone()
    return f"validated {total} profile rows; {with_problems} with problems"
