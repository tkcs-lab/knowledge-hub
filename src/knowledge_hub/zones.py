"""Which groups are confidential, that is local-only (plan 151, 3.5).

A group counts when ``kh.yaml`` marks it ``local_only`` or when ``kh.groups.local_only`` is set in the
database: either one is enough, so a mark that setup has not applied yet is already honoured.
"""

from __future__ import annotations

from typing import Any

from knowledge_hub.config import KhConfig


async def local_only_groups(conn: Any, config: KhConfig) -> frozenset[str]:
    """The union of the groups ``kh.yaml`` marks and those with ``kh.groups.local_only``."""
    marked = {name for name, group in config.groups.items() if group.local_only}
    async with conn.cursor() as cur:
        await cur.execute("SELECT name FROM kh.groups WHERE local_only")
        applied = {row[0] for row in await cur.fetchall()}
    return frozenset(marked | applied)
