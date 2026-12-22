
import pytest

from knowledge_hub.config import (
    AUDIENCE_RE,
    GROUP_RE,
    LABEL_RE,
    LOGIN_RE,
    ConfigError,
    KhConfig,
    load_config,
    parse_config,
)

pytestmark = pytest.mark.unit

PEOPLE = {"alice": "alice@example.com", "bob": "Bob@Example.com"}
GROUPS = {
    "all": {"members": ["alice", "bob"], "approvers": ["alice"]},
    "mgmt": {"members": ["alice"], "approvers": ["alice"]},
}


def cfg(**over):
    data = {"people": PEOPLE, "groups": GROUPS}
    data.update(over)
    return parse_config(data)


def refused(data, text):
    with pytest.raises(ConfigError) as exc:
        parse_config(data)
    assert str(exc.value).startswith("config:")
    assert text in str(exc.value)


def test_default_config_is_valid():
    c = KhConfig()
    assert (c.org, c.bot_login, c.indexer_login) == ("kh", "kh-bot", "kh-indexer")
    assert c.hub_url is None
    assert c.people == {} and c.groups == {} and c.labels == {}
    assert load_config() == c and load_config(None) == c
    assert parse_config(None) == c
    assert c.bots == frozenset({"kh-bot", "kh-indexer"})
    assert GROUP_RE.pattern == AUDIENCE_RE.pattern


def test_regexes():
    assert LABEL_RE.fullmatch("product:ember") and not LABEL_RE.fullmatch("Product")
    assert LOGIN_RE.fullmatch("a.b-c_d") and not LOGIN_RE.fullmatch("-a") and not LOGIN_RE.fullmatch("a" * 40)


def test_removed_key_refused():
    for key in ("forgejo_web_url", "bot_login", "indexer_login", "tech_org", "tech_repos"):
        refused({key: None}, key)
    refused({"groups": {"all": {"repo": "kb-all", "members": [], "approvers": ["a"]}}}, "repo")
    refused({"groups": {"all": {"slack_channel": "#x", "members": [], "approvers": ["a"]}}}, "slack_channel")


def test_unknown_key_refused():
    refused({"nope": 1}, "nope")
    refused({"groups": {"all": {"approvers": [], "members": [], "x": 1}}}, "x")


@pytest.mark.parametrize("name", ["Bad", "-a", "a b", "x" * 64, "Owners", "owners"])
def test_group_name_rules(name):
    refused({"groups": {name: {"members": [], "approvers": ["a"]}}}, "group")


def test_approve_collision():
    groups = {
        "all": {"members": ["alice"], "approvers": ["alice"]},
        "all-approve": {"members": ["alice"], "approvers": ["alice"]},
    }
    refused({"people": PEOPLE, "groups": groups}, "all-approve")


def test_logins_valid_and_unique_casefolded():
    refused({"people": {"-bad": "a@b.c"}}, "login")
    refused({"people": {"Alice": "a@x.io", "alice": "b@x.io"}}, "twice")
    refused(
        {"people": PEOPLE, "groups": {"g": {"members": ["alice", "ALICE"], "approvers": ["alice"]}}},
        "twice",
    )
    group = {"members": ["alice"], "approvers": ["ALICE"]}
    c = parse_config({"people": {"Alice": "a@x.io"}, "groups": {"g": group}})
    assert c.audiences_for_email("a@x.io") == {"g"}


def test_approvers_non_empty_and_subset():
    refused({"people": PEOPLE, "groups": {"g": {"members": ["alice"], "approvers": []}}}, "approver")
    refused(
        {"people": PEOPLE, "groups": {"g": {"members": ["alice"], "approvers": ["bob"]}}},
        "config: group g approver bob is not a member",
    )


def test_bots():
    refused({"people": {"kh-bot": "b@x.io"}}, "bot")
    refused({"people": {"KH-Indexer": "b@x.io"}}, "bot")
    group = {"members": ["kh-bot"], "approvers": ["kh-bot"]}
    refused({"people": PEOPLE, "groups": {"g": group}}, "bot")


def test_labels():
    assert cfg(labels={"a": "x" * 200}).labels["a"] == "x" * 200
    refused({"labels": {"Bad": "x"}}, "label")
    refused({"labels": {"a": "x" * 201}}, "description")
    refused({"labels": {f"l{i}": "" for i in range(501)}}, "500")
    assert len(parse_config({"labels": {f"l{i}": "" for i in range(500)}}).labels) == 500


def test_hub_url():
    assert parse_config({"hub_url": "http://knowledge-hub:8080"}).hub_url
    assert parse_config({"hub_url": "https://hub.example.com/"}).hub_url
    refused({"hub_url": "ftp://hub"}, "hub_url")
    refused({"hub_url": "http://hub/path"}, "hub_url")
    refused({"hub_url": "hub:8080"}, "hub_url")


def test_people_emails():
    refused({"people": {"a": "no-at"}}, "email")
    refused({"people": {"a": "x@y@z"}}, "email")
    refused({"people": {"a": "x" * 250 + "@y.io"}}, "email")
    refused({"people": {"a": "X@Y.io", "b": "x@y.IO"}}, "config: email x@y.io belongs to two people")
    assert len(parse_config({"people": {"a": "x" * 249 + "@y.io"}}).people["a"]) == 254


def test_group_member_must_be_in_people():
    refused(
        {"people": PEOPLE, "groups": {"g": {"members": ["zed"], "approvers": ["zed"]}}},
        "config: group g member zed is not in people",
    )


def test_audiences_for_email():
    c = cfg()
    assert c.audiences_for_email("alice@example.com") == {"all", "mgmt"}
    assert c.audiences_for_email("bob@example.com") == {"all"}
    assert c.audiences_for_email("BOB@EXAMPLE.COM") == {"all"}
    assert c.audiences_for_email("stranger@example.com") == frozenset()
    assert c.audiences_for_email(None) == frozenset()
    assert c.audiences_for_email("") == frozenset()
    solo = parse_config({"people": {"dave": "dave@example.com"}})
    assert solo.audiences_for_email("dave@example.com") == frozenset()


def test_load_config_errors(tmp_path):
    p = tmp_path / "kh.yaml"
    p.write_text("- a\n- b\n")
    with pytest.raises(ConfigError, match="^config: top level"):
        load_config(p)
    p.write_text("a: [\n")
    with pytest.raises(ConfigError, match="^config: invalid YAML"):
        load_config(p)
    with pytest.raises(ConfigError, match="^config: cannot read"):
        load_config(tmp_path / "missing.yaml")
    p.write_text("")
    assert load_config(p) == KhConfig()
    p.write_text("org: x\npeople: {a: a@x.io}\n")
    assert load_config(p).org == "x"


def test_archived_group_flag_defaults_false_and_is_read():
    c = cfg(groups={**GROUPS, "old": {"members": ["bob"], "approvers": ["bob"], "archived": True}})
    assert c.groups["all"].archived is False
    assert c.groups["old"].archived is True
    refused({"groups": {"g": {"approvers": [], "archived": "maybe"}}}, "archived")


def test_archived_labels_must_be_defined_and_unique():
    assert cfg().archived_labels == []
    assert cfg(labels={"a": "A"}, archived_labels=["a"]).archived_labels == ["a"]
    refused(
        {"labels": {"a": "A"}, "archived_labels": ["b"]},
        "config: archived_labels entry 'b' is not in labels",
    )
    refused(
        {"labels": {"a": "A"}, "archived_labels": ["a", "a"]},
        "config: archived_labels lists 'a' twice",
    )


def test_active_groups_and_visible_labels():
    c = cfg(
        groups={**GROUPS, "old": {"members": ["bob"], "approvers": ["bob"], "archived": True}},
        labels={"a": "A", "b": "B", "c": "C"},
        archived_labels=["b"],
    )
    assert c.active_groups == ["all", "mgmt"]
    assert c.is_active("all") is True
    assert c.is_active("old") is False
    assert c.is_active("missing") is False
    assert c.archived_label_set == frozenset({"b"})
    assert c.visible_labels(["c", "b", "a", "zzz"]) == ["c", "a", "zzz"]
    assert cfg().visible_labels(["x", "y"]) == ["x", "y"]


def test_audiences_for_email_skips_archived_groups():
    c = cfg(groups={**GROUPS, "old": {"members": ["alice", "bob"], "approvers": ["alice"], "archived": True}})
    assert c.audiences_for_email("alice@example.com") == {"all", "mgmt"}
    assert c.audiences_for_email("bob@example.com") == {"all"}


def _grp(**over):
    g = {"members": ["alice"], "approvers": ["alice"]}
    g.update(over)
    return {"people": PEOPLE, "groups": {"g": g}}


def test_group_directory_shape():
    c = parse_config(_grp(directory={"google": {"members": ["a@x.io"], "approvers": ["b@x.io"]}}))
    assert c.groups["g"].directory["google"].members == ["a@x.io"]
    refused(_grp(directory={"Bad": {}}), "directory provider name Bad is not valid")
    refused(_grp(directory={"google": {"members": ["a", "a"]}}), "directory reference a is listed twice")
    refused(_grp(directory={"google": {"approvers": [""]}}), "directory reference")
    refused(_grp(directory={"google": {"members": ["a" * 255]}}), "directory reference")
    refused(_grp(directory={"google": {"extra": 1}}), "config:")


def test_approvers_may_come_from_the_directory():
    c = parse_config(_grp(approvers=[], directory={"google": {"approvers": ["b@x.io"]}}))
    assert c.groups["g"].approvers == []
    only_members = _grp(approvers=[], directory={"google": {"members": ["a@x.io"]}})
    refused(only_members, "group g needs at least one approver")
    refused(_grp(approvers=[]), "group g needs at least one approver")


def test_static_approver_need_not_be_static_member_with_directory_members():
    data = _grp(members=[], approvers=["alice"], directory={"google": {"members": ["a@x.io"]}})
    assert parse_config(data).groups["g"].approvers == ["alice"]
    refused(_grp(members=[], approvers=["alice"]), "approver alice is not a member")


def test_directory_section():
    c = parse_config({"directory": {"provider": "google", "domains": ["Tkcs.Name"]}})
    assert c.directory.domains == ["tkcs.name"] and c.directory.refresh_seconds == 300
    assert KhConfig().directory.provider == "none"
    refused({"directory": {"provider": "google"}}, "directory.domains is required when")
    refused({"directory": {"provider": "Bad"}}, "config:")
    refused({"directory": {"domains": ["a", "a"]}}, "config:")
    refused({"directory": {"domains": ["-a"]}}, "config:")
    refused({"directory": {"unknown": 1}}, "config:")
    for key, bad in (("refresh_seconds", 59), ("refresh_seconds", 3601), ("shrink_guard_percent", 0),
                     ("shrink_guard_percent", 100), ("max_stale_seconds", 604801)):
        refused({"directory": {key: bad}}, "config:")
    refused({"directory": {"refresh_seconds": 600, "max_stale_seconds": 1000}},
            "directory.max_stale_seconds must be at least twice refresh_seconds")


def test_example_config_still_loads():
    from pathlib import Path

    load_config(Path(__file__).resolve().parents[2] / "deploy" / "kh.example.yaml")


def test_admins_lowercased_and_optional():
    assert cfg(admins=["Ann@Example.com", "b@x.io"]).admins == ["ann@example.com", "b@x.io"]
    assert cfg().admins == []


def test_admins_refused():
    refused({"admins": ["a@x.io", "A@X.io"]}, "admins lists a@x.io twice")
    refused({"admins": ["nope"]}, "admins entry 'nope' is not a valid email")
    refused({"admins": ["a@"]}, "is not a valid email")
    refused({"admins": [f"a{i}@x.io" for i in range(51)]}, "admins has more than 50 entries")


def test_group_clients_accept_a_host():
    c = cfg(groups={**GROUPS, "mgmt": {**GROUPS["mgmt"], "clients": ["owui.example.com"]}})
    assert c.groups["mgmt"].clients == ["owui.example.com"]


@pytest.mark.parametrize(
    "host", ["localhost", "127.0.0.1", "https://x.example", "UPPER.example", "a b", "app.localhost"]
)
def test_group_clients_refuse_bad_hosts(host):
    groups = {**GROUPS, "mgmt": {**GROUPS["mgmt"], "clients": [host]}}
    refused({"people": PEOPLE, "groups": groups}, "group mgmt: client host")


def test_audiences_for_client():
    c = cfg(groups={**GROUPS, "mgmt": {**GROUPS["mgmt"], "clients": ["owui.example.com"]}})
    both = ["mgmt", "gone", *[g for g in GROUPS if g != "mgmt"]]
    open_groups = frozenset(both) - {"mgmt"}
    assert c.audiences_for_client(both, "owui.example.com") == frozenset(both)
    assert c.audiences_for_client(both, "other.example.com") == open_groups
    assert c.audiences_for_client(both, None) == open_groups
    assert "gone" in open_groups


LOCAL_GROUPS = {
    **GROUPS,
    "secret": {"members": ["alice"], "approvers": ["alice"], "local_only": True},
    "oldsecret": {"members": ["alice"], "approvers": ["alice"], "local_only": True, "archived": True},
}


def test_local_only_defaults_false_and_unknown_group_keys_still_refused():
    c = cfg()
    assert all(g.local_only is False for g in c.groups.values())
    assert cfg(groups=LOCAL_GROUPS).groups["secret"].local_only is True
    refused({"groups": {"g": {"approvers": ["a"], "local_onlyy": True}}}, "local_onlyy")
    refused({"groups": {"g": {"approvers": ["a"], "local_only": "maybe"}}}, "local_only")


def test_is_served_for_both_zones():
    c = cfg(groups=LOCAL_GROUPS)
    assert c.is_served("all", "public") and c.is_served("all", "local")
    assert not c.is_served("secret", "public") and c.is_served("secret", "local")
    assert not c.is_served("oldsecret", "local") and not c.is_served("oldsecret", "public")
    assert not c.is_served("nope", "local")
    assert c.is_active("secret") and not c.is_active("oldsecret")
    assert c.active_groups == ["all", "mgmt", "secret"]


def test_split_served_for_both_zones():
    c = cfg(groups=LOCAL_GROUPS)
    names = ["all", "secret", "oldsecret", "nope"]
    assert c.split_served(names, "public") == (frozenset({"all"}), frozenset({"secret"}))
    assert c.split_served(names, "local") == (frozenset({"all", "secret"}), frozenset())
    assert c.split_served([], "public") == (frozenset(), frozenset())


def test_audiences_for_email_zone():
    c = cfg(groups=LOCAL_GROUPS)
    assert c.audiences_for_email("alice@example.com") == {"all", "mgmt"}
    assert c.audiences_for_email("alice@example.com", zone="public") == {"all", "mgmt"}
    assert c.audiences_for_email("alice@example.com", zone="local") == {"all", "mgmt", "secret"}


def _approver_cfg(audience, approvers):
    groups = {
        **GROUPS,
        "secret": {"members": ["alice"], "approvers": ["alice"], "local_only": True},
        "secret2": {"members": ["alice"], "approvers": ["alice"], "local_only": True},
    }
    policy = {"group": audience, "kind": "document", "sources": ["n8n:wiki"], "approvers": approvers}
    return {"people": PEOPLE, "groups": groups, "policies": {"wiki": policy}}


def test_local_only_approver_cannot_approve_for_public_group():
    refused(
        _approver_cfg("all", "secret"),
        "policy wiki: a local-only group cannot approve for a public group",
    )


def test_approver_rule_allows_the_other_combinations():
    assert parse_config(_approver_cfg("secret", "secret2")).policies["wiki"].approvers == "secret2"
    assert parse_config(_approver_cfg("secret", "all")).policies["wiki"].approvers == "all"
    assert parse_config(_approver_cfg("all", "mgmt")).policies["wiki"].approvers == "mgmt"
    assert parse_config(_approver_cfg("secret", None)).policies["wiki"].approvers == "secret"
