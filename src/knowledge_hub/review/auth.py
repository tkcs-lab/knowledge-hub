"""Approver checks and the review database session (plan 109, 3.9; plan 115, 3.13).

The sign-in of the old review page is gone: the web application's session (``web/session.py``) identifies
the person. What stays is the per-request approver check (effective membership: config plus directory
snapshot; a stale snapshot falls back to the config alone) and ``review_tx``, the ``kh_review``
transaction as the person; the database re-checks with ``kh.approvers``.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from knowledge_hub.config import KhConfig
from knowledge_hub.web.people import approver_groups as _approver_groups
from knowledge_hub.websession import Signer


@dataclass
class ReviewContext:
    """What the review service needs; built by ``web/reviews.py`` from the web context."""

    settings: Any
    config: KhConfig
    signer: Signer
    key: bytes
    upstream: Any
    pool: Any
    membership: Any
    blobs: Any = None
    now: Callable[[], float] = field(default=time.time)

    @property
    def session_ttl(self) -> int:
        return int(self.settings.review_session_minutes) * 60

    @property
    def zone(self) -> str:
        """The process's trust zone; a settings object that names none is public."""
        return str(getattr(self.settings, "trust_zone", "public"))


@dataclass(frozen=True)
class Reviewer:
    email: str
    iat: int
    groups: frozenset[str]  # approver groups, re-resolved on this request
    audiences: frozenset[str]
    zone: str = "public"

    @property
    def sub(self) -> str:
        return f"u:{self.email}"


def _membership(ctx: ReviewContext) -> Any:
    if ctx.membership is not None:
        return ctx.membership.current()
    from knowledge_hub.directory.model import Membership

    return Membership.from_config(ctx.config)


def approver_groups(ctx: ReviewContext, email: str) -> frozenset[str]:
    """The groups served in this zone whose effective approvers include a login of ``email``."""
    return _approver_groups(_membership(ctx), ctx.config, email, getattr(ctx, "zone", "public"))


def resolve(ctx: ReviewContext, email: str, iat: int) -> Reviewer:
    current = _membership(ctx)
    zone = ctx.zone
    audiences = current.audiences_for_email(email, lambda group: ctx.config.is_served(group, zone))
    return Reviewer(email, iat, approver_groups(ctx, email), audiences, zone)


@asynccontextmanager
async def review_tx(ctx: ReviewContext, who: Reviewer) -> AsyncIterator[Any]:
    """A ``kh_review`` transaction as the person: ``kh.sub = u:<email>``, type reviewer, their audiences."""
    async with ctx.pool.connection(timeout=5) as conn, conn.transaction():
        await conn.execute(
            "SELECT set_config('kh.audiences', kh.zone_audiences(%s, %s), true),"
            " set_config('kh.zone', %s, true), set_config('kh.principal_type', 'reviewer', true),"
            " set_config('kh.sub', %s, true), set_config('kh.policy', '', true)",
            (",".join(sorted(who.audiences)), who.zone, who.zone, who.sub),
        )
        await conn.execute("SET LOCAL statement_timeout = '5s'")
        yield conn
