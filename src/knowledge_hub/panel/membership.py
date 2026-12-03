"""The panel's view of group membership: the hub's ``MembershipCache`` behind a config digest (plan 3.2)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from knowledge_hub.config import KhConfig
from knowledge_hub.config_watch import config_digest
from knowledge_hub.directory.model import Membership
from knowledge_hub.directory.store import MembershipCache


class PanelMembership:
    def __init__(self, app_pool: Any, hub_settings: Any, now: Callable[[], float] = time.time) -> None:
        self._pool = app_pool
        self._settings = hub_settings
        self._now = now
        self._cache: MembershipCache | None = None
        self._digest: str | None = None
        self._refreshed_at: float | None = None
        self._lock = asyncio.Lock()

    async def view(self, config: KhConfig) -> Membership:
        digest = config_digest(config)
        async with self._lock:
            if self._cache is None or digest != self._digest:
                self._cache = MembershipCache(self._pool, config, self._settings, self._now)
                self._digest = digest
                self._refreshed_at = None
            now = self._now()
            interval = self._settings.directory_view_seconds
            if self._refreshed_at is None or now - self._refreshed_at >= interval:
                await self._cache.refresh()  # logs and keeps the old view on a failure
                self._refreshed_at = now
            return self._cache.current()


def groups_of(membership: Membership, config: KhConfig, email: str) -> frozenset[str]:
    return membership.audiences_for_email(email, config.is_active)


def logins_of(membership: Membership, email: str) -> list[str]:
    low = email.lower()
    return sorted((login for login, e in membership.people.items() if e.lower() == low), key=str.casefold)


def approver_groups(membership: Membership, config: KhConfig, email: str) -> frozenset[str]:
    mine = {login.casefold() for login in logins_of(membership, email)}
    if not mine:
        return frozenset()
    return frozenset(
        group
        for group, approvers in membership.approvers.items()
        if config.is_active(group) and mine & {a.casefold() for a in approvers}
    )
