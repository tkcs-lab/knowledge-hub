import pytest

from knowledge_hub.directory.model import Membership
from knowledge_hub.review.auth import approver_groups as review_approver_groups
from knowledge_hub.web.people import approver_groups, is_admin, user_for
from tests.unit._web_fakes import make_config, make_web

pytestmark = pytest.mark.unit


def test_approver_groups():
    config = make_config()
    m = Membership.from_config(config)
    assert approver_groups(m, config, "ann@example.test") == {"eng"}
    assert approver_groups(m, config, "ANN@example.test") == {"eng"}
    assert approver_groups(m, config, "bob@example.test") == {"ops"}
    assert approver_groups(m, config, "nobody@example.test") == frozenset()


def test_archived_group_has_no_approvers():
    config = make_config(
        groups={"eng": {"members": ["ann"], "approvers": ["ann"], "archived": True}},
    )
    assert approver_groups(Membership.from_config(config), config, "ann@example.test") == frozenset()


def test_review_wrapper_agrees():
    web = make_web()

    class Ctx:
        config = web.config
        membership = web.membership
        zone = "public"

    assert review_approver_groups(Ctx(), "ann@example.test") == {"eng"}


def test_user_for():
    web = make_web()
    u = user_for(web, "bob@example.test", 5)
    assert u.groups == {"eng", "ops"} and u.approver_groups == {"ops"} and not u.admin and u.iat == 5
    admin = user_for(web, "cy@example.test", 5)
    assert admin.admin and admin.groups == frozenset()
    assert user_for(web, "x@example.test", 5) is None


def test_admin_from_fresh_file(tmp_path):
    f = tmp_path / "kh.yaml"
    f.write_text("admins: [bob@example.test]\n")
    web = make_web(config_file=f)
    assert is_admin(web, "bob@example.test") and not is_admin(web, "cy@example.test")
    f.write_text("admins: [\n")  # unreadable: the running config answers
    assert is_admin(web, "cy@example.test")


def _zoned(zone):
    web = make_web(
        config=make_config(
            groups={
                "eng": {"members": ["ann", "bob"], "approvers": ["ann"]},
                "ops": {"members": ["bob"], "approvers": ["bob"], "local_only": True},
            }
        )
    )
    web.settings.trust_zone = zone
    return web


def test_public_zone_withholds_a_local_only_group():
    u = user_for(_zoned("public"), "bob@example.test", 5)
    assert u.groups == {"eng"} and u.approver_groups == frozenset()
    assert u.zone == "public" and u.withheld == {"ops"}


def test_local_zone_serves_a_local_only_group():
    u = user_for(_zoned("local"), "bob@example.test", 5)
    assert u.groups == {"eng", "ops"} and u.approver_groups == {"ops"}
    assert u.zone == "local" and u.withheld == frozenset()


def test_person_of_local_only_groups_only_is_not_a_user_publicly():
    web = _zoned("public")
    web.config.groups["eng"].members.remove("bob")
    web.membership.m = Membership.from_config(web.config)
    assert user_for(web, "bob@example.test", 5) is None
