import pytest

from knowledge_hub.config import ConfigError, governance_digest, parse_config

pytestmark = pytest.mark.unit

BASE = {
    "people": {"ann": "ann@x.org"},
    "groups": {
        "eng": {"members": ["ann"], "approvers": ["ann"]},
        "ops": {"members": ["ann"], "approvers": ["ann"]},
    },
    "labels": {"hr": "HR"},
}


def cfg(policies=None, authority=None, **extra):
    data = {**BASE, **extra}
    if policies is not None:
        data["policies"] = policies
    if authority is not None:
        data["authority"] = authority
    return parse_config(data)


def pol(**kw):
    return {"group": "eng", "kind": "document", "sources": ["n8n:wiki"], **kw}


def refused(text, **kw):
    with pytest.raises(ConfigError) as exc:
        cfg(**kw)
    assert text in str(exc.value)
    assert str(exc.value).startswith("config: ")


def test_default_categories():
    c = cfg()
    assert {k: (v.rank, v.weight) for k, v in c.authority.items()} == {
        "authoritative": (3, 1.0),
        "reference": (2, 0.7),
        "unverified": (1, 0.4),
    }
    assert c.top_authority == "authoritative" and c.lowest_authority == "unverified"
    assert c.policies == {}


def test_duplicate_authority_rank():
    refused(
        "authority rank 2 is used twice",
        authority={"a": {"rank": 2, "weight": 1}, "b": {"rank": 2, "weight": 0.5}},
    )


def test_authority_name_weight_and_count():
    refused("authority name", authority={"Bad": {"rank": 1, "weight": 1}})
    with pytest.raises(ConfigError):
        cfg(authority={"a": {"rank": 1, "weight": 0}})
    with pytest.raises(ConfigError):
        cfg(authority={"a": {"rank": 101, "weight": 1}})
    with pytest.raises(ConfigError):
        cfg(authority={"a": {"rank": 1, "weight": 11}})
    refused("more than 10", authority={f"c{i}": {"rank": i + 1, "weight": 1} for i in range(11)})
    refused("at least one category", authority={})


def test_policy_defaults_resolved():
    p = cfg(policies={"wiki": pol()}).policies["wiki"]
    assert (p.authority, p.max_authority, p.approvers, p.on_update) == (
        "unverified", "unverified", "eng", "approval",
    )
    assert p.content_types == ["text/plain", "text/markdown"]
    assert p.operations == ["create", "update", "withdraw"] and p.publish == "approval"


def test_auto_publication_cannot_reach_top():
    refused(
        "config: policy wiki publishes automatically at the top authority",
        policies={"wiki": pol(publish="auto", authority="reference", max_authority="authoritative")},
    )
    refused(
        "publishes automatically at the top authority",
        policies={"wiki": pol(on_update="publish", max_authority="authoritative")},
    )
    refused(
        "publishes automatically at the top authority",
        policies={
            "wiki": pol(
                on_update="publish_reduced", reduced_authority="reference", max_authority="authoritative"
            )
        },
    )
    cfg(policies={"wiki": pol(max_authority="authoritative")})  # approval may reach the top
    cfg(policies={"wiki": pol(publish="auto", max_authority="reference")})


def test_record_policy_rules():
    rec = {"kind": "record"}
    refused("record policies need publish auto", policies={"r": pol(**rec)})
    refused(
        "record policies cannot set on_update",
        policies={"r": pol(publish="auto", on_update="approval", **rec)},
    )
    refused(
        "config: policy r record policies cannot reach the top authority",
        policies={"r": pol(publish="auto", max_authority="authoritative", **rec)},
    )
    assert cfg(policies={"r": pol(publish="auto", **rec)}).policies["r"].on_update is None


def test_policy_needs_source():
    refused("config: policy wiki needs a source", policies={"wiki": pol(sources=[])})


def test_group_source_shared_refused():
    refused(
        "policy b shares group and source with a",
        policies={"a": pol(), "b": pol(sources=["x", "n8n:wiki"])},
    )
    cfg(policies={"a": pol(), "b": pol(group="ops")})


def test_policy_references():
    refused("not an active group", policies={"w": pol(group="nope")})
    refused("label 'zz' is not in labels", policies={"w": pol(labels=["zz"])})
    refused("is not a category", policies={"w": pol(authority="ghost")})
    refused("is not an active group", policies={"w": pol(approvers="nope")})
    refused(
        "authority is above max_authority",
        policies={"w": pol(authority="reference", max_authority="unverified")},
    )
    refused("needs reduced_authority", policies={"w": pol(on_update="publish_reduced")})
    refused("policy name", policies={"Bad": pol()})
    refused("source 'A' is not valid", policies={"w": pol(sources=["A"])})


def test_governance_digest_stable():
    a = cfg(policies={"w": pol()})
    b = cfg(policies={"w": pol(authority="unverified", approvers="eng")})
    assert governance_digest(a) == governance_digest(b)
    assert len(governance_digest(a)) == 64
    assert governance_digest(a) != governance_digest(cfg())
    assert governance_digest(cfg()) != governance_digest(cfg(authority={"x": {"rank": 1, "weight": 1}}))
