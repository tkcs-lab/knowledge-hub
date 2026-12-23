"""build_groups: the pure answer of list_groups."""

from __future__ import annotations

import pytest

from knowledge_hub.config import parse_config
from knowledge_hub.directory.model import Membership
from knowledge_hub.tools.catalog import build_groups

pytestmark = pytest.mark.unit

CONFIG = parse_config(
    {
        "people": {"alice": "alice@example.com", "Bob": "bob@example.com", "carol": "carol@example.com"},
        "labels": {"ember": "Ember", "old": "Retired"},
        "archived_labels": ["old"],
        "groups": {
            "zeta": {
                "members": ["alice"],
                "approvers": ["alice"],
                "directory": {
                    "keycloak": {"approvers": ["z-leads"]},
                    "google": {"approvers": ["b@x.com", "a@x.com"]},
                },
            },
            "all": {"members": ["alice", "Bob"], "approvers": ["alice"]},
            "gone": {"members": ["carol"], "approvers": ["carol"], "archived": True},
        },
    }
)

MEMBERSHIP = Membership(
    people={"alice": "alice@example.com", "Bob": "bob@example.com"},
    members={"all": frozenset({"alice", "bob"}), "zeta": frozenset({"alice"})},
    approvers={
        "all": frozenset({"zed", "bob", "alice"}),  # zed is not in people; bob differs in case
        "zeta": frozenset({"alice"}),
        "gone": frozenset({"carol"}),
    },
)


def test_groups_sorted_without_archived():
    out = build_groups(CONFIG, MEMBERSHIP)
    assert [g["name"] for g in out["groups"]] == ["all", "zeta"]


def test_group_entry_shape_and_approvers():
    all_, zeta = build_groups(CONFIG, MEMBERSHIP)["groups"]
    assert all_ == {
        "name": "all",
        "approvers": [
            {"login": "alice", "email": "alice@example.com"},
            {"login": "bob", "email": "bob@example.com"},
            {"login": "zed", "email": None},
        ],
        "approver_directory_groups": [],
    }
    assert "repo" not in zeta and "slack_channel" not in zeta
    assert zeta["approver_directory_groups"] == [
        {"provider": "google", "group": "b@x.com"},
        {"provider": "google", "group": "a@x.com"},
        {"provider": "keycloak", "group": "z-leads"},
    ]


LOCAL = parse_config(
    {
        "people": {"alice": "alice@example.com", "bob": "bob@example.com"},
        "groups": {
            "all": {"members": ["alice", "bob"], "approvers": ["alice"]},
            "hr": {"members": ["alice"], "approvers": ["alice"], "local_only": True},
        },
    }
)
LOCAL_MEMBERSHIP = Membership.from_config(LOCAL)


def _caller(*audiences):
    from knowledge_hub.auth.claims import Caller

    return Caller(sub="u:x", principal_type="user", email=None, audiences=frozenset(audiences), token_id=None)


def _names(**kw):
    return [g["name"] for g in build_groups(LOCAL, LOCAL_MEMBERSHIP, **kw)["groups"]]


def test_local_only_group_is_never_listed_in_the_public_zone():
    assert _names() == ["all"]
    assert _names(caller=_caller("all", "hr"), zone="public") == ["all"]
    assert _names(caller=_caller("all", "hr"), zone="nonsense") == ["all"]


def test_local_only_group_is_listed_in_the_local_zone_only_to_its_holders():
    assert _names(caller=_caller("all", "hr"), zone="local") == ["all", "hr"]
    assert _names(caller=_caller("all"), zone="local") == ["all"]
    assert _names(caller=None, zone="local") == ["all"]
