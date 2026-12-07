import pytest

from knowledge_hub.policy.engine import AUTHORITY_ABOVE_MAX, DENIED, Decision, WriteRequest, evaluate
from knowledge_hub.policy.model import PolicyRow

pytestmark = pytest.mark.unit

RANKS = {"authoritative": 3, "reference": 2, "unverified": 1}


def policy(**kw):
    base = dict(
        name="wiki", audience="eng", kind="document", sources=("n8n:wiki",), scope=(),
        content_types=("text/markdown",), authority="unverified", max_authority="reference",
        labels=("hr",), operations=("create", "update", "withdraw"), publish="approval",
        on_update="approval", reduced_authority=None, on_source_delete="withdraw", approver_group="eng",
    )
    base.update(kw)
    return PolicyRow(**base)


def req(**kw):
    base = dict(operation="create", source="n8n:wiki", source_ref="docs/a.md", content_type="text/markdown")
    base.update(kw)
    return WriteRequest(**base)


def test_constants():
    assert DENIED == "no ingestion policy permits this write"
    assert AUTHORITY_ABOVE_MAX == "authority above the policy maximum"


def test_no_policy_denied():
    d = evaluate(None, req(), RANKS)
    assert (d.allowed, d.reason) == (False, "no_policy")


def test_operation_refused():
    d = evaluate(policy(operations=("create",)), req(operation="update"), RANKS)
    assert (d.allowed, d.reason) == (False, "operation")


def test_source_refused():
    assert evaluate(policy(), req(source="other"), RANKS).reason == "source"


def test_source_outside_scope_refused():
    p = policy(scope=("docs/", "wiki/"))
    assert evaluate(p, req(source_ref="docs/a.md"), RANKS).allowed
    assert evaluate(p, req(source_ref="wiki/x"), RANKS).allowed
    d = evaluate(p, req(source_ref="private/a.md"), RANKS)
    assert (d.allowed, d.reason) == (False, "scope")


def test_content_type_refused():
    assert evaluate(policy(), req(content_type="text/html"), RANKS).reason == "content_type"


def test_authority_above_max_refused():
    d = evaluate(policy(), req(authority="authoritative"), RANKS)
    assert (d.allowed, d.reason) == (False, "authority_above_max")
    assert evaluate(policy(), req(authority="reference"), RANKS).allowed
    assert evaluate(policy(), req(authority="ghost"), RANKS).reason == "authority_above_max"


def test_default_authority_and_label_union():
    d = evaluate(policy(), req(labels=["x", "hr"]), RANKS)
    assert d == Decision(True, "ok", "unverified", ["hr", "x"], "pending")


def test_publish_on_create():
    assert evaluate(policy(publish="auto"), req(), RANKS).publish == "now"
    assert evaluate(policy(publish="approval"), req(), RANKS).publish == "pending"


def test_publish_on_update():
    u = req(operation="update")
    assert evaluate(policy(on_update="publish"), u, RANKS).publish == "now"
    reduced = policy(on_update="publish_reduced", reduced_authority="unverified")
    assert evaluate(reduced, u, RANKS).publish == "reduced"
    assert evaluate(policy(on_update="approval"), u, RANKS).publish == "pending"


def test_withdraw_allowed():
    d = evaluate(policy(), req(operation="withdraw"), RANKS)
    assert d.allowed and d.publish == "now"
