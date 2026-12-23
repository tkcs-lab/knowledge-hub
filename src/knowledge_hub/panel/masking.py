"""Masking of local-only content in the panel's answers (plan 128, 3.3).

The panel is public and for administrators. Titles, descriptions, column labels, converter diagnostics
and job errors that belong to a local-only group are shown as ``(local only)``; counts, ids and settings
stay visible.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from knowledge_hub.config import KhConfig
from knowledge_hub.panel import stats

MASKED = "(local only)"


async def applied_local_groups(pool: Any) -> frozenset[str]:
    """The groups whose ``kh.groups.local_only`` is set in the database."""
    async with stats._read(pool) as conn:
        cur = await conn.execute("SELECT name FROM kh.groups WHERE local_only")
        return frozenset(r[0] for r in await cur.fetchall())


async def local_groups(pool: Any, config: KhConfig) -> frozenset[str]:
    """Local-only in ``kh.yaml`` or in the database: either one is enough to mask."""
    marked = {name for name, group in config.groups.items() if group.local_only}
    return frozenset(marked | await applied_local_groups(pool))


def mask(value: Any, audiences: str | Iterable[str] | None, local: frozenset[str]) -> Any:
    """``value``, or ``(local only)`` when any of ``audiences`` is local-only. ``None`` and ``""`` stay."""
    if not local or value is None or value == "" or audiences is None:
        return value
    names = (audiences,) if isinstance(audiences, str) else tuple(audiences)
    return MASKED if local.intersection(names) else value
