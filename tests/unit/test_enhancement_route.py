"""``route_allowed``: may full pages of a document leave the enhancement converter (plan 163, 3.10)?

Scenario "Pages of a local-only group without an approved route": each condition removed one at a time gives
its own code, and the enhancement converter receives no request before the probe is checked.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import replace
from typing import Any

import pytest

from knowledge_hub.enhancement import route as r
from knowledge_hub.processing.config import RouteConditions

pytestmark = pytest.mark.unit

NOW = dt.datetime(2027, 1, 1, 12, 0, tzinfo=dt.UTC)
ENDPOINT = "https://model.internal:8443/v1/chat/completions"
UPSTREAM = "https://model.internal:9443/v1/chat/completions"
GATE_HASH = "c" * 64

ROUTE = RouteConditions(
    confidential=True, endpoint=ENDPOINT, model="granite", confidential_endpoints=[ENDPOINT], router="none",
    router_local_only=False, upstream=None, tls_pinned_ca=True, same_host=False, key=True, groups=["secret"],
)
ROUTER = ROUTE.model_copy(update={"router": "bifrost", "router_local_only": True, "upstream": UPSTREAM})


def probe(route: RouteConditions = ROUTE, **changes: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "passed": True, "code": "ok", "configuration_hash": GATE_HASH, "route_hash": route.route_hash,
        "checked_at": (NOW - dt.timedelta(days=1)).isoformat(),
    }
    if route.router != "none":
        out["upstream"] = {"passed": True, "code": "ok", "endpoint": route.upstream}
    out.update(changes)
    return out


LOCAL = r.RouteDocument(audience="secret", local_only_config=True, local_only_database=True,
                        mode_config="automatic", mode_database="automatic")
ORDINARY = replace(LOCAL, audience="all", local_only_config=False, local_only_database=False)
GOOD = r.RouteSettings(trust_zone="public", enhancement_configured=True, route=ROUTE, probe=probe(),
                       current_hash=GATE_HASH, now=NOW)
ROUTED = replace(GOOD, route=ROUTER, probe=probe(ROUTER))


def code(document: r.RouteDocument = LOCAL, settings: r.RouteSettings = GOOD) -> str:
    return r.route_allowed(document, settings).code


def route(**changes: Any) -> r.RouteSettings:
    return replace(GOOD, route=ROUTE.model_copy(update=changes))


def routed(**changes: Any) -> r.RouteSettings:
    return replace(ROUTED, route=ROUTER.model_copy(update=changes))


def probed(base: r.RouteSettings = GOOD, **changes: Any) -> r.RouteSettings:
    assert base.route is not None
    return replace(base, probe=probe(base.route, **changes))


def hop(passed: bool = True, code: str = "ok", endpoint: str = UPSTREAM) -> dict[str, Any]:
    return {"passed": passed, "code": code, "endpoint": endpoint}


EXPIRED = (NOW - dt.timedelta(days=31)).isoformat()
WITHOUT_HOP = replace(ROUTED, probe={k: v for k, v in probe(ROUTER).items() if k != "upstream"})


def test_every_condition_met_allows_the_route():
    assert code() == "ok" and r.route_allowed(LOCAL, GOOD).ok
    assert code(settings=ROUTED) == "ok"


# --- each condition removed one at a time ---------------------------------------------------------------

REMOVED = {
    "the local instance": (LOCAL, replace(GOOD, trust_zone="local"), "local_instance"),
    "no enhancement converter": (LOCAL, replace(GOOD, enhancement_configured=False), "enhancement_disabled"),
    "a missing route file": (LOCAL, replace(GOOD, route=None), "enhancement_disabled"),
    "the policy of kh.yaml is off": (replace(LOCAL, mode_config="off"), GOOD, "enhancement_disabled"),
    "the policy in the database is off": (replace(LOCAL, mode_database="off"), GOOD, "enhancement_disabled"),
    "no such policy": (replace(LOCAL, mode_config=None, mode_database=None), GOOD, "enhancement_disabled"),
    "no key": (LOCAL, route(key=False), "upstream_unprotected"),
    "https without a pinned authority": (LOCAL, route(tls_pinned_ca=False), "upstream_unprotected"),
    "a route that is not confidential": (LOCAL, route(confidential=False), "route_not_confidential"),
    "the endpoint not listed": (LOCAL, route(confidential_endpoints=[UPSTREAM]), "route_not_confidential"),
    "the group not enabled": (LOCAL, route(groups=["other"]), "group_not_enabled"),
    "no probe": (LOCAL, replace(GOOD, probe=None), "probe_invalid"),
    "a probe that failed": (LOCAL, probed(passed=False, code="tokens_missing"), "probe_invalid"),
    "a probe without its code": (LOCAL, probed(code=None), "probe_invalid"),
    "an expired probe": (LOCAL, probed(checked_at=EXPIRED), "probe_invalid"),
    "a changed probe": (LOCAL, replace(GOOD, current_hash="d" * 64), "probe_invalid"),
    "no hash from /v2/ready": (LOCAL, replace(GOOD, current_hash=None), "probe_invalid"),
    "a changed route file with an unchanged gate": (LOCAL, route(model="another-model"), "probe_invalid"),
    "a router without an attestation": (LOCAL, routed(router_local_only=False), "route_not_confidential"),
    "a router without a second hop": (LOCAL, routed(upstream=None), "upstream_unprotected"),
    "a router whose second hop is plain text": (
        LOCAL, routed(upstream="http://10.0.0.5:8000/v1/chat/completions"), "upstream_unprotected"),
    "a router without a check of the second hop": (LOCAL, WITHOUT_HOP, "upstream_unprotected"),
    "a router whose check of the second hop failed": (
        LOCAL, probed(ROUTED, upstream=hop(False, "plaintext_served")), "upstream_unprotected"),
    "a router checked at another second hop": (
        LOCAL, probed(ROUTED, upstream=hop(endpoint=ENDPOINT)), "upstream_unprotected"),
}


@pytest.mark.parametrize("case", list(REMOVED))
def test_pages_of_a_local_only_group_without_an_approved_route_are_refused_with_a_code(case):
    document, settings, expected = REMOVED[case]
    assert code(document, settings) == expected
    assert not r.route_allowed(document, settings).ok


def test_every_code_is_one_of_the_seven():
    assert {expected for _d, _s, expected in REMOVED.values()} | {"ok"} == set(r.CODES)


# --- zones and groups -------------------------------------------------------------------------------------


def test_either_zone_mark_alone_makes_the_document_local_only():
    plain = route(confidential=False)
    assert code(ORDINARY, plain) == "ok"
    assert code(replace(ORDINARY, local_only_config=True), plain) == "route_not_confidential"
    assert code(replace(ORDINARY, local_only_database=True), plain) == "route_not_confidential"


def test_an_ordinary_group_needs_no_confidential_route_but_a_protected_one_and_a_valid_probe():
    plain = route(confidential=False, confidential_endpoints=[], groups=[])
    assert code(ORDINARY, plain) == "ok"
    assert code(ORDINARY, replace(plain, probe=None)) == "probe_invalid"
    assert code(ORDINARY, route(key=False)) == "upstream_unprotected"
    assert code(ORDINARY, replace(GOOD, trust_zone="local")) == "local_instance"


def test_plain_text_is_accepted_only_to_the_same_host_names_with_same_host():
    def http(host: str, same_host: bool = True) -> r.RouteSettings:
        url = f"http://{host}:8000/v1/chat/completions"
        changed = ROUTE.model_copy(update={"endpoint": url, "confidential_endpoints": [url],
                                           "tls_pinned_ca": False, "same_host": same_host})
        return replace(GOOD, route=changed, probe=probe(changed))

    for host in ("host.docker.internal", "127.0.0.1"):
        assert code(settings=http(host)) == "ok"
    assert code(settings=http("[::1]")) == "ok"
    assert code(settings=http("model.internal")) == "upstream_unprotected"  # another machine
    assert code(settings=http("10.0.0.5")) == "upstream_unprotected"
    assert code(settings=http("127.0.0.1", same_host=False)) == "upstream_unprotected"


def test_a_probe_is_valid_for_30_days_and_never_from_the_future():
    def aged(delta: dt.timedelta) -> str:
        return code(settings=replace(GOOD, probe=probe(checked_at=(NOW - delta).isoformat())))

    assert aged(dt.timedelta(days=29, hours=23)) == "ok"
    assert aged(dt.timedelta(days=30, seconds=1)) == "probe_invalid"
    assert aged(-dt.timedelta(hours=1)) == "probe_invalid"
    naive = replace(GOOD, probe=probe(checked_at=NOW.replace(tzinfo=None).isoformat()))
    assert code(settings=naive) == "probe_invalid"
    assert code(settings=replace(GOOD, probe=probe(checked_at="yesterday"))) == "probe_invalid"


def test_the_route_is_checked_before_the_probe():
    assert r.route_allowed(LOCAL, replace(GOOD, probe=None), check_probe=False).ok
    assert r.route_allowed(LOCAL, route(key=False), check_probe=False).code == "upstream_unprotected"


def test_a_missing_or_wrong_route_file_loads_as_none(tmp_path):
    assert r.load_route(None) is None
    assert r.load_route(tmp_path / "missing.json") is None
    bad = tmp_path / "route.json"
    bad.write_text('{"confidential": true}')
    assert r.load_route(bad) is None
    good = tmp_path / "good.json"
    good.write_text(ROUTE.model_dump_json())
    assert r.load_route(good) == ROUTE


# --- decide: the database side with fakes -----------------------------------------------------------------


class _Cursor:
    def __init__(self, row: Any) -> None:
        self.row = row

    async def fetchone(self) -> Any:
        return self.row


class _Conn:
    def __init__(self, document: Any, probe_row: Any) -> None:
        self.document, self.probe_row = document, probe_row

    async def execute(self, sql: str, params: Any = None) -> _Cursor:
        return _Cursor(self.probe_row if "enhancement_control" in sql else self.document)

    async def __aenter__(self) -> _Conn:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None


class _Pool:
    def __init__(self, document: Any, probe_row: Any) -> None:
        self.conn = _Conn(document, probe_row)

    def connection(self) -> _Conn:
        return self.conn


class _Ready:
    def __init__(self, configuration_hash: str | None) -> None:
        self.configuration_hash = configuration_hash


class CountingConverter:
    """The enhancement converter: counts every request; ``ready`` is the only one decide may make."""

    def __init__(self, configuration_hash: str | None = GATE_HASH, fail: bool = False) -> None:
        self.hash, self.fail, self.requests = configuration_hash, fail, 0

    async def ready(self) -> _Ready:
        self.requests += 1
        if self.fail:
            raise ConnectionError("unreachable")
        return _Ready(self.hash)


class _Enhancement:
    def __init__(self, mode: str) -> None:
        self.mode = mode


class _Policy:
    def __init__(self, mode: str = "automatic") -> None:
        self.enhancement = _Enhancement(mode)


POLICIES = {"p": _Policy()}


async def decide(converter: CountingConverter, *, route_conditions: RouteConditions | None = ROUTE,
                 document: Any = ("secret", "p", True, "automatic"), probe_row: Any = None,
                 zone: str = "public", local_groups: frozenset[str] = frozenset({"secret"}),
                 policies: dict[str, Any] = POLICIES) -> str:
    pool = _Pool(document, (probe(),) if probe_row is None else probe_row)
    context = r.RouteContext(client=converter, route=route_conditions, trust_zone=zone)
    got = await r.decide(pool, context, "doc-1", local_groups=local_groups, policies=policies, now=NOW)
    return got.code


async def test_decide_allows_and_asks_the_converter_once():
    converter = CountingConverter()
    assert await decide(converter) == "ok" and converter.requests == 1


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"zone": "local"}, "local_instance"),
        ({"route_conditions": None}, "enhancement_disabled"),
        ({"policies": {"p": _Policy("off")}}, "enhancement_disabled"),
        ({"document": ("secret", "p", True, "off")}, "enhancement_disabled"),
        ({"document": None}, "enhancement_disabled"),
        ({"route_conditions": ROUTE.model_copy(update={"confidential": False})}, "route_not_confidential"),
        ({"route_conditions": ROUTE.model_copy(update={"groups": []})}, "group_not_enabled"),
        ({"route_conditions": ROUTE.model_copy(update={"key": False})}, "upstream_unprotected"),
    ],
)
async def test_decide_refuses_a_missing_condition_with_zero_requests_at_the_converter(changes, expected):
    converter = CountingConverter()
    assert await decide(converter, **changes) == expected
    assert converter.requests == 0


async def test_decide_takes_the_database_mark_when_kh_yaml_does_not_mark_the_group():
    converter = CountingConverter()
    plain = ROUTE.model_copy(update={"confidential": False})
    unmarked = frozenset[str]()
    assert await decide(converter, route_conditions=plain, local_groups=unmarked) == "route_not_confidential"
    ordinary = ("secret", "p", False, "automatic")
    assert await decide(converter, route_conditions=plain, local_groups=unmarked, document=ordinary) == "ok"


async def test_decide_refuses_a_changed_an_unreported_or_an_unknown_gate_hash():
    assert await decide(CountingConverter("d" * 64)) == "probe_invalid"
    assert await decide(CountingConverter(None)) == "probe_invalid"
    assert await decide(CountingConverter(fail=True)) == "probe_invalid"
    assert await decide(CountingConverter(), probe_row=(None,)) == "probe_invalid"


async def test_decide_without_an_enhancement_converter_is_disabled():
    pool = _Pool(("secret", "p", True, "automatic"), (probe(),))
    got = await r.decide(pool, r.RouteContext(route=ROUTE), "doc-1", local_groups=frozenset({"secret"}),
                         policies=POLICIES, now=NOW)
    assert got.code == "enhancement_disabled"


# --- deps: the client and the route file the worker passes on ---------------------------------------------


def _settings(tmp_path, **changes: Any):
    from knowledge_hub.settings import Settings

    token = tmp_path / "token"
    token.write_text("t" * 40)
    route_file = tmp_path / "route.json"
    route_file.write_text(ROUTE.model_dump_json())
    fields: dict[str, Any] = dict(
        env="test", converter_url="http://kh-convert:8090", converter_token_file=token,
        converter_enhance_url="http://kh-convert-enhance:8090", converter_enhance_token_file=token,
        enhancement_route_file=route_file, enhancement_max_queued=7,
    )
    fields.update(changes)
    return Settings(**fields)


def test_deps_give_the_public_worker_the_enhancement_client_and_the_route(tmp_path):
    from knowledge_hub.deps import make_enhancement_context

    context = make_enhancement_context(_settings(tmp_path))
    assert context.client is not None and context.route == ROUTE
    assert (context.trust_zone, context.max_queued) == ("public", 7)


@pytest.mark.parametrize(
    "changes",
    [
        {"converter_enhance_url": None, "converter_enhance_token_file": None},
        {"workers": False},
        {"converter_url": None, "converter_token_file": None},
    ],
)
def test_deps_give_no_enhancement_client_without_an_address_workers_or_processing(tmp_path, changes):
    from knowledge_hub.deps import make_enhancement_context

    context = make_enhancement_context(_settings(tmp_path, **changes))
    assert context.client is None and context.route is None


def test_deps_read_a_missing_route_file_as_no_route(tmp_path):
    from knowledge_hub.deps import make_enhancement_context

    context = make_enhancement_context(_settings(tmp_path, enhancement_route_file=tmp_path / "gone.json"))
    assert context.client is not None and context.route is None
