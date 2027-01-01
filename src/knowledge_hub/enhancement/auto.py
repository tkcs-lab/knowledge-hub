"""The automatic promotion of an enhanced text (plan 163, 3.9).

``try_promote`` asks ``kh.promote_candidate_auto`` (granted to ``kh_indexer`` only) whether the rendition may
become the document's text without a person, and returns its answer. The database decides everything: the
policy's promotion mode, the fixed conditions of ``kh.auto_eligibility`` and, for a pending revision, the
publication rules of ``kh.publication_rule``. This module adds no condition and cannot skip one.

The answer is ``{"action": ..., "unmet": [...]}``: ``promoted`` (with ``revision``, ``build``,
``previous`` and ``promotion``), ``held`` with every unmet code, ``awaiting_index`` after a build was
queued, or ``none`` for the active text itself.
"""

from __future__ import annotations

from typing import Any

from knowledge_hub.processing.builds import ACTIVATION_TIMEOUT

PROMOTE = "SELECT kh.promote_candidate_auto(%s::uuid)"


async def try_promote(pool: Any, rendition_id: str) -> dict[str, Any]:
    """Call the automatic definer for ``rendition_id`` on a ``kh_indexer`` pool and return its answer."""
    async with pool.connection() as conn, conn.transaction():
        # a promotion activates the whole index of the text, bounded as every activation (3.7)
        await conn.execute(f"SET LOCAL statement_timeout = '{ACTIVATION_TIMEOUT}'")
        cur = await conn.execute(PROMOTE, (str(rendition_id),))
        row = await cur.fetchone()
    return row[0] if row and isinstance(row[0], dict) else {}


def promoted(answer: dict[str, Any]) -> bool:
    """True when the answer of ``try_promote`` says the text became the document's text."""
    return answer.get("action") == "promoted"
