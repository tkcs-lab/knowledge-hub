"""PanelMembership: the digest-keyed membership cache of the panel (plan 3.2, p5)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from knowledge_hub.config import DirectoryConfig, GroupConfig, KhConfig
from knowledge_hub.directory import store
from knowledge_hub.directory.model import DirectoryUser, GroupFetch, Membership
from knowledge_hub.panel.membership import PanelMembership, approver_groups, groups_of, logins_of

pytestmark = pytest.mark.unit


class Pool:
    def connection(self):
        class Ctx:
            async def __aenter__(self):
                return object()

            async def __aexit__(self, *exc):
                return False

        return Ctx()


def cfg(members=("ann", "Bob"), approvers=("Bob",), provider="none"):
    return KhConfig(
        people={"ann": "ann@x.org", "Bob": "Bob@X.org"},
        groups={"g": GroupConfig(members=list(members), approvers=list(approvers))},
        directory=DirectoryConfig(
            provider=provider, domains=["x.org"], refresh_seconds=60, max_stale_seconds=600
        ),
    )


def settings(view=30):
    return SimpleNamespace(directory_view_seconds=view)


def test_static_membership_groups_of():
    c = cfg()
    m = Membership.from_config(c)
    assert groups_of(m, c, "ANN@x.org") == {"g"}
    assert groups_of(m, c, "nobody@x.org") == frozenset()


def test_logins_of_sorted_case_folded():
    m = Membership({"bob2": "bob@x.org", "Bob": "bob@x.org", "alice": "a@x.org", "aBob": "bob@x.org"}, {}, {})
    assert logins_of(m, "BOB@x.org") == ["aBob", "Bob", "bob2"]
    assert logins_of(m, "none@x.org") == []


def test_approver_groups():
    c = cfg()
    m = Membership.from_config(c)
    assert approver_groups(m, c, "bob@x.org") == {"g"}
    assert approver_groups(m, c, "ann@x.org") == frozenset()


async def test_cache_rebuilt_when_config_digest_changes():
    a, b = cfg(), cfg(members=("ann",), approvers=("ann",))
    pm = PanelMembership(Pool(), settings())
    m = await pm.view(a)
    assert groups_of(m, a, "bob@x.org") == {"g"}
    m = await pm.view(b)
    assert groups_of(m, b, "bob@x.org") == frozenset()


def _snap(monkeypatch, calls, fail=False):
    data = store.fetched_to_snapshot(
        "keycloak", {"g": GroupFetch(members=(DirectoryUser("zed@x.org", True, True, "zed"),), approvers=())}
    )

    async def load(conn):
        calls.append(1)
        if fail:
            raise RuntimeError("down")
        return data, datetime.now(UTC)

    monkeypatch.setattr(store, "load_snapshot", load)


async def test_refresh_interval_respected(monkeypatch):
    calls: list[int] = []
    _snap(monkeypatch, calls)
    clock = [1000.0]
    c = cfg(provider="keycloak")
    pm = PanelMembership(Pool(), settings(30), now=lambda: clock[0])
    await pm.view(c)
    clock[0] += 10
    await pm.view(c)
    assert len(calls) == 1
    clock[0] += 30
    await pm.view(c)
    assert len(calls) == 2


async def test_failed_refresh_keeps_previous(monkeypatch):
    calls: list[int] = []
    _snap(monkeypatch, calls)
    clock = [datetime.now(UTC).timestamp()]
    c = cfg(provider="keycloak")
    pm = PanelMembership(Pool(), settings(30), now=lambda: clock[0])
    first = await pm.view(c)
    _snap(monkeypatch, calls, fail=True)
    clock[0] += 31
    second = await pm.view(c)  # does not raise
    assert second == first
    assert len(calls) == 2


async def test_removed_approver_stays_until_the_view_refreshes(monkeypatch):
    """The accepted delay: a person removed from the directory is an approver until the next refresh."""
    zed = DirectoryUser("zed@x.org", True, True, "zed")
    snapshots = {
        "now": store.fetched_to_snapshot("keycloak", {"g": GroupFetch(members=(zed,), approvers=(zed,))}),
    }

    async def load(conn):
        return snapshots["now"], datetime.now(UTC)

    monkeypatch.setattr(store, "load_snapshot", load)
    clock = [datetime.now(UTC).timestamp()]
    c = cfg(provider="keycloak")
    pm = PanelMembership(Pool(), settings(30), now=lambda: clock[0])
    assert approver_groups(await pm.view(c), c, "zed@x.org") == {"g"}
    snapshots["now"] = store.fetched_to_snapshot("keycloak", {"g": GroupFetch(members=(), approvers=())})
    clock[0] += 10
    assert approver_groups(await pm.view(c), c, "zed@x.org") == {"g"}  # still inside the interval
    clock[0] += 30
    assert approver_groups(await pm.view(c), c, "zed@x.org") == frozenset()
