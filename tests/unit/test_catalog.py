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
        "tech_org": "kh-tech",
        "groups": {
            "zeta": {
                "repo": "kb-zeta",
                "members": ["alice"],
                "approvers": ["alice"],
                "slack_channel": "#zeta",
                "directory": {
                    "keycloak": {"approvers": ["z-leads"]},
                    "google": {"approvers": ["b@x.com", "a@x.com"]},
                },
            },
            "all": {"members": ["alice", "Bob"], "approvers": ["alice"]},
            "gone": {"members": ["carol"], "approvers": ["carol"], "archived": True},
        },
        "tech_repos": {
            "zzz": {"labels": ["ember", "old"], "dirs": ["docs", "adr"]},
            "aaa": {"audience": "zeta"},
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
