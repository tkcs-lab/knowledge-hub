"""Read policies and authority ranks in the caller's transaction (plan 109, 3.3).

The hub never decides from the loaded config: it reads ``kh.policies`` and ``kh.authority`` at every write.
"""

from __future__ import annotations

from typing import Any

from knowledge_hub.policy.model import PolicyRow

_COLUMNS = (
    "name, audience, kind, sources, scope, content_types, authority, max_authority, labels, operations,"
    " publish, on_update, reduced_authority, on_source_delete, approver_group"
)


async def load_policy(conn: Any, name: str | None) -> PolicyRow | None:
    """The policy row called ``name``, or ``None`` when there is none (or ``name`` is empty)."""
    if not name:
        return None
    cur = await conn.execute(f"SELECT {_COLUMNS} FROM kh.policies WHERE name = %s", (name,))  # noqa: S608
    row = await cur.fetchone()
    if row is None:
        return None
    return PolicyRow(
        name=row[0], audience=row[1], kind=row[2], sources=tuple(row[3]), scope=tuple(row[4]),
        content_types=tuple(row[5]), authority=row[6], max_authority=row[7], labels=tuple(row[8]),
        operations=tuple(row[9]), publish=row[10], on_update=row[11], reduced_authority=row[12],
        on_source_delete=row[13], approver_group=row[14],
    )


async def load_ranks(conn: Any) -> dict[str, int]:
    """``{category: rank}`` from ``kh.authority``."""
    cur = await conn.execute("SELECT name, rank FROM kh.authority")
    return {n: r for n, r in await cur.fetchall()}
