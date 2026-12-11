"""The panel's in-process pipeline operations (plan 63, 3.7): no subprocess, the pool of the context."""

from __future__ import annotations

from typing import Any

from knowledge_hub.jobs.requeue import requeue_embeddings
from knowledge_hub.jobs.retry import reclaim_stuck, retry_jobs
from knowledge_hub.panel import audit
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.ops import OpError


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
    raise OpError("unknown operation")
