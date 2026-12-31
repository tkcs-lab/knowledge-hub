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


# --- plan 163, 3.8: processing, verification and enhancement -------------------------------------------

from knowledge_hub.processing.profiles import PRESET_NAMES, profile_for  # noqa: E402

REFERENCES = ("reference-kh16-native", "reference-kh16-granite")


def test_policy_without_the_new_keys_gets_todays_defaults():
    p = cfg(policies={"a": pol()}).policies["a"]
    assert p.processing is None and p.verification == "none" and p.override_approvers is None
    assert p.enhancement.mode == "off" and p.enhancement.profile is None
    assert p.enhancement.provisional == "hold" and p.enhancement.promotion == "review"
    assert p.enhancement.auto_requires == []


def test_upgrade_changes_nothing_digest_of_old_config_is_unchanged():
    """A kh.yaml without the new keys keeps the digest it had before; writing one changes it."""
    old = cfg(policies={"a": pol()})
    explicit = cfg(policies={"a": pol(verification="none", enhancement={"mode": "off"})})
    assert governance_digest(old) == governance_digest(explicit)
    assert governance_digest(cfg(policies={"a": pol(verification="required")})) != governance_digest(old)
    assert governance_digest(cfg(policies={"a": pol(processing="native-quality")})) != governance_digest(old)


def test_enhancement_block_without_provisional_gives_hold():
    """Permission for provisional text is not written: only an explicit `allow` gives it."""
    p = cfg(policies={"a": pol(enhancement={"mode": "automatic", "profile": "granite-full"})}).policies["a"]
    assert p.enhancement.provisional == "hold"
    block = {"mode": "on_request", "profile": "granite-full", "provisional": "allow"}
    p = cfg(policies={"a": pol(enhancement=block)}).policies["a"]
    assert p.enhancement.provisional == "allow"


@pytest.mark.parametrize(
    ("block", "verification", "provisional"),
    [
        (None, "none", "hold"),  # no enhancement block: today's rules
        ({"mode": "off"}, "none", "hold"),
        ({"mode": "automatic", "profile": "granite-full"}, "none", "hold"),
        ({"mode": "automatic", "profile": "granite-full", "provisional": "hold"}, "none", "hold"),
        ({"mode": "automatic", "profile": "granite-full", "provisional": "allow"}, "none", "allow"),
        ({"mode": "on_request", "profile": "granite-full"}, "none", "hold"),
        (None, "required", "hold"),
        ({"mode": "automatic", "profile": "granite-full", "provisional": "allow"}, "required", "allow"),
    ],
)
def test_table_of_policies(block, verification, provisional):
    extra = {"enhancement": block} if block is not None else {}
    p = cfg(policies={"a": pol(verification=verification, **extra)}).policies["a"]
    assert (p.enhancement.mode if block else "off") == p.enhancement.mode
    assert p.verification == verification and p.enhancement.provisional == provisional


def test_round_trip():
    data = pol(
        processing="native-quality",
        verification="required",
        override_approvers="ops",
        enhancement={
            "mode": "automatic", "profile": "granite-full", "provisional": "allow", "promotion": "review",
            "auto_requires": ["source_text_layer", "no_form_controls", "recognitions_agree"],
        },
    )
    p = cfg(policies={"a": data}).policies["a"]
    assert type(p)(**p.model_dump(mode="json")) == p
    assert cfg(policies={"a": p.model_dump(mode="json")}).policies["a"] == p


def test_auto_requires_may_be_empty_and_takes_only_the_three_names():
    assert cfg(
        policies={"a": pol(enhancement={"mode": "automatic", "profile": "granite-full", "auto_requires": []})}
    ).policies["a"].enhancement.auto_requires == []
    bad = {"mode": "automatic", "profile": "granite-full", "auto_requires": ["x"]}
    refused("auto_requires", policies={"a": pol(enhancement=bad)})


def test_refusals():
    auto = {"mode": "automatic", "profile": "granite-full", "promotion": "auto"}
    refused("verification required cannot go with promotion auto",
            policies={"a": pol(verification="required", enhancement=auto)})
    refused("needs a profile", policies={"a": pol(enhancement={"mode": "automatic"})})
    refused("needs a profile", policies={"a": pol(enhancement={"mode": "on_request"})})
    refused("policies.a.override_approvers: 'nope' is not an active group",
            policies={"a": pol(override_approvers="nope")})
    refused("policies.a.processing: unknown profile 'nope'", policies={"a": pol(processing="nope")})
    refused("policies.a.enhancement.profile: unknown profile 'nope'",
            policies={"a": pol(enhancement={"mode": "automatic", "profile": "nope"})})
    refused("Extra inputs", policies={"a": pol(enhancement={"mode": "off", "other": 1})})
    refused("provisional", policies={"a": pol(enhancement={"provisional": "maybe"})})


def test_a_profile_of_the_processing_block_is_known_to_policies():
    c = cfg(
        policies={"a": pol(processing="mine", enhancement={"mode": "automatic", "profile": "mine"})},
        processing={"profiles": {"mine": {"extends": "native-standard"}}},
    )
    assert c.policies["a"].processing == "mine"


def test_profile_names_and_defaults():
    refused("1-40 of a-z", processing={"profiles": {"Bad_Name": {}}})
    refused("1-40 of a-z", processing={"profiles": {"x" * 41: {}}})
    refused("unknown profile 'nope'", processing={"defaults": {"application/pdf": "nope"}})
    refused("not a content type", processing={"defaults": {"pdf": "native-standard"}})
    refused("Extra inputs", processing={"unknown": 1})
    c = {"mine": {"anything": {"x": 1}}}
    kw = {"defaults": {"application/pdf": "mine"}, "profiles": c}
    assert cfg(processing=kw).processing.profiles == c


@pytest.mark.parametrize("name", REFERENCES)
def test_reference_profiles_are_accepted_but_never_a_users_profile_or_a_default(name):
    assert name in PRESET_NAMES
    c = cfg(policies={"a": pol(processing=name)})
    assert c.policies["a"].processing == name
    refused("belongs to a built-in profile", processing={"profiles": {name: {}}})
    assert not c.processing.defaults
    assert profile_for("application/pdf", c.policies["b" if "b" in c.policies else "a"].model_copy(
        update={"processing": None}), c.processing) == "legacy-v1"
    for preset in PRESET_NAMES:
        refused("belongs to a built-in profile", processing={"profiles": {preset: {}}})


def test_profile_for_order():
    c = cfg(
        policies={"a": pol(processing="native-quality"), "b": pol(group="ops", sources=["x"])},
        processing={"defaults": {"application/pdf": "native-standard"}},
    )
    a, b = c.policies["a"], c.policies["b"]
    assert profile_for("application/pdf", a, c.processing) == "native-quality"
    assert profile_for("application/pdf", b, c.processing) == "native-standard"
    assert profile_for("image/png", b, c.processing) == "legacy-v1"
    assert profile_for("application/pdf", b) == "legacy-v1"
