"""Effective approvers per audience: static ``kh.yaml`` approvers plus the directory's (plan 109, 3.4).

Pure, no I/O. The same source as the review page: ``Membership.approvers`` (logins) mapped through ``people``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from knowledge_hub.config import KhConfig
from knowledge_hub.directory import store
from knowledge_hub.directory.model import GroupFetch, Membership
from knowledge_hub.directory.rules import effective


def effective_approvers(cfg: KhConfig, fetched: Mapping[str, GroupFetch] | None) -> dict[str, set[str]]:
    """``{audience: {lower-case email}}`` for every active group that has an approver.

    ``fetched`` is the directory snapshot (``None`` for static approvers only).
    """
    membership: Membership = (
        effective(cfg, fetched, cfg.directory.domains) if fetched is not None else Membership.from_config(cfg)
    )
    by_fold = {login.casefold(): email for login, email in membership.people.items()}
    out: dict[str, set[str]] = {}
    for group in cfg.active_groups:
        emails = set()
        for login in membership.approvers.get(group, frozenset()):
            email = membership.people.get(login) or by_fold.get(login.casefold())
            if email:
                emails.add(email.lower())
        if emails:
            out[group] = emails
    return out


def usable_snapshot(
    cfg: KhConfig, snapshot: tuple[dict[str, Any], datetime] | None, now: float
) -> dict[str, GroupFetch] | None:
    """The stored snapshot as fetched data, or ``None`` when it is missing, foreign or stale."""
    if cfg.directory.provider == "none" or snapshot is None:
        return None
    data, fetched_at = snapshot
    if not isinstance(data, Mapping) or data.get("version") != store.SNAPSHOT_VERSION:
        return None
    if data.get("provider") != cfg.directory.provider:
        return None
    if now - fetched_at.timestamp() > cfg.directory.max_stale_seconds:
        return None
    return store.snapshot_to_fetched(data)
