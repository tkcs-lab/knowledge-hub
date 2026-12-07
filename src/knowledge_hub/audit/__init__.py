"""Audit events: read access for ``kh audit list`` (plan 109, 3.4); rows come from ``kh.audit_put`` only."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

import psycopg
from psycopg.rows import dict_row

MAX_LIMIT = 100000


async def list_events(
    conn: psycopg.AsyncConnection,
    *,
    since: date | None = None,
    action: str | None = None,
    target: str | None = None,
    limit: int = 1000,
) -> Sequence[dict[str, Any]]:
    """Newest first, at most ``limit`` rows, filtered by day, action and target."""
    where: list[str] = []
    params: list[Any] = []
    if since is not None:
        where.append("at >= %s")
        params.append(since)
    if action is not None:
        where.append("action = %s")
        params.append(action)
    if target is not None:
        where.append("target = %s")
        params.append(target)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    params.append(limit)
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            "SELECT id, at, actor_sub, actor_type, action, target, policy, detail"  # noqa: S608
            f" FROM kh.audit_events {clause} ORDER BY id DESC LIMIT %s",
            params,
        )
        return await cur.fetchall()
