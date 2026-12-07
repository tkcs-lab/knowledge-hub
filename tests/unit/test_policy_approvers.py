"""``effective_approvers``: static approvers plus the directory's, as emails (plan 109, 3.4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from knowledge_hub.config import DirectoryConfig, GroupConfig, GroupDirectoryConfig, KhConfig
from knowledge_hub.directory import store
from knowledge_hub.directory.model import DirectoryUser, GroupFetch
from knowledge_hub.policy.approvers import effective_approvers, usable_snapshot

pytestmark = pytest.mark.unit


def cfg() -> KhConfig:
    return KhConfig(
        people={"Ann": "Ann@x.org", "bob": "bob@x.org"},
        groups={
            "eng": GroupConfig(
                members=["Ann", "bob"],
                approvers=["Ann"],
                directory={"fake": GroupDirectoryConfig(members=["m"], approvers=["leads"])},
            ),
            "ops": GroupConfig(members=["bob"], approvers=["bob"]),
        },
        directory=DirectoryConfig(provider="fake", domains=["x.org"], refresh_seconds=60),
    )


def user(email: str, **kw) -> DirectoryUser:
    return DirectoryUser(email, kw.get("enabled", True), kw.get("verified", True), "")


def fetched() -> dict[str, GroupFetch]:
    return {
        "eng": GroupFetch(members=(user("carol@x.org"),), approvers=(user("carol@x.org"),)),
        "ops": GroupFetch(members=(), approvers=()),
    }


def test_static_only_maps_logins_to_lower_case_emails():
    assert effective_approvers(cfg(), None) == {"eng": {"ann@x.org"}, "ops": {"bob@x.org"}}


def test_directory_approvers_join_the_static_ones():
    want = {"eng": {"ann@x.org", "carol@x.org"}, "ops": {"bob@x.org"}}
    assert effective_approvers(cfg(), fetched()) == want


def test_skipped_directory_user_is_not_an_approver():
    data = {"eng": GroupFetch(members=(), approvers=(user("dave@x.org", enabled=False),))}
    assert effective_approvers(cfg(), data) == {"eng": {"ann@x.org"}, "ops": {"bob@x.org"}}


def test_foreign_domain_is_not_an_approver():
    data = {"eng": GroupFetch(members=(user("eve@evil.org"),), approvers=(user("eve@evil.org"),))}
    assert effective_approvers(cfg(), data) == {"eng": {"ann@x.org"}, "ops": {"bob@x.org"}}


def snapshot(age: timedelta, provider: str = "fake"):
    data = store.fetched_to_snapshot(provider, fetched())
    return data, datetime.now(UTC) - age


def test_stale_or_foreign_snapshot_gives_none():
    c = cfg()
    now = datetime.now(UTC).timestamp()
    assert usable_snapshot(c, snapshot(timedelta(seconds=5)), now) is not None
    assert usable_snapshot(c, snapshot(timedelta(seconds=c.directory.max_stale_seconds + 60)), now) is None
    assert usable_snapshot(c, snapshot(timedelta(seconds=5), provider="other"), now) is None
    assert usable_snapshot(c, None, now) is None
