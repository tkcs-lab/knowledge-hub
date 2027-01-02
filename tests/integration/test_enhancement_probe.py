"""``kh enhancement check`` against a fake converter and the database (plan 163, 3.10).

Scenario "Endpoint check": the result of the conformance probe is stored with ``kh.enhancement_probe_put``
and read back by ``route_allowed``. Anything unknown, failed, expired or changed since the pass refuses the
route, and the refusal sends nothing. The converter is a fake of contract v2 with a ``/v2/probe`` route; the
probe itself is tested in ``tests/unit/test_kh_convert_probe.py``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from starlette.responses import JSONResponse
from starlette.routing import Route

from knowledge_hub.admin import enhancement_cmd
from knowledge_hub.enhancement import route as r
from knowledge_hub.processing.config import RouteConditions
from knowledge_hub.processing.stage_client import StageClient
from tests.integration.test_enhancement_route_jobs import ROUTE, automatic, config, mark_local
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_process_revision import submit_pdf
from tests.integration.test_rendition_definers import policies as _policies
from tests.support.fake_stages import CONFIGURATION_HASH, TOKEN, FakeStages
from tests.support.principals import KH_CONFIG

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies

BY = "boss@example.org"
WHEN = "2026-12-31T10:00:00+00:00"
UPSTREAM = "https://model.internal:9443/v1/chat/completions"
ROUTED = ROUTE.model_copy(update={"router": "bifrost", "router_local_only": True, "upstream": UPSTREAM})


class ProbeStages(FakeStages):
    """The enhancement converter: ``/v2/probe`` answers what a test sets, and remembers the request."""

    def __init__(self) -> None:
        super().__init__()
        self.ready_now = True
        self.probes: list[dict[str, Any]] = []
        self.answer: dict[str, Any] | None = None
        self.app.router.routes.append(Route("/v2/probe", self._probe, methods=["POST"]))

    async def _probe(self, request) -> JSONResponse:  # noqa: ANN001
        self.probes.append(json.loads(await request.body()))
        if self.answer is not None:
            return JSONResponse(self.answer)
        return JSONResponse(self.result())

    def result(self, passed: bool = True, code: str = "ok", **changes: Any) -> dict[str, Any]:
        return {"passed": passed, "code": code, "configuration_hash": self.configuration_hash,
                "checked_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), **changes}

    def _ready(self, outcome: str):  # noqa: ANN202
        return JSONResponse({"ready": self.ready_now, "reason": "ok" if self.ready_now else "unreachable",
                             "configuration_hash": self.configuration_hash})


@pytest.fixture
def stages() -> ProbeStages:
    return ProbeStages()


def settings_for(db_settings, tmp_path: Path, route: RouteConditions | None = ROUTE):
    path = tmp_path / "route.json"
    if route is not None:
        path.write_text(route.model_dump_json())
    token = tmp_path / "token"
    token.write_text(TOKEN)
    return db_settings.model_copy(update={
        "enhancement_route_file": path, "converter_enhance_url": "http://stages.test",
        "converter_enhance_token_file": token,
    })


def client(stages: FakeStages, tmp_path: Path) -> StageClient:
    folder = tmp_path / "client"
    folder.mkdir(exist_ok=True)
    return stages.client(folder)


def stored(admin) -> dict[str, Any] | None:
    return admin.execute("SELECT probe FROM kh.enhancement_control").fetchone()[0]


async def decide(indexer_pool, stages, tmp_path, doc: str, route: RouteConditions = ROUTE, **kw: Any) -> str:
    context = r.RouteContext(client=client(stages, tmp_path), route=route)
    got = await r.decide(indexer_pool, context, doc, local_groups=frozenset({"all"}),
                         policies=config().policies, **kw)
    return got.code


@pytest.fixture
def document(admin, fresh_db, policies) -> str:
    automatic(admin)
    mark_local(admin)
    return submit_pdf(admin, fresh_db, b"%PDF-1.7 the endpoint check")["document_id"]


async def check(settings, stages, tmp_path, **kw: Any) -> dict[str, Any]:
    return await enhancement_cmd.do_check(settings, BY, client=client(stages, tmp_path), **kw)


# --- a pass ---------------------------------------------------------------------------------------------


async def test_a_passed_probe_is_stored_with_the_hash_of_the_route_file_and_opens_the_route(
    admin, document, indexer_pool, db_settings, stages, tmp_path
):
    settings = settings_for(db_settings, tmp_path)
    assert await decide(indexer_pool, stages, tmp_path, document) == "probe_invalid"  # nothing stored yet
    out = await check(settings, stages, tmp_path)
    assert out["passed"] is True and out["code"] == "ok"
    probe = stored(admin)
    assert set(probe) == {"passed", "code", "configuration_hash", "route_hash", "checked_at"}
    assert probe["configuration_hash"] == CONFIGURATION_HASH and probe["route_hash"] == ROUTE.route_hash
    assert stages.probes == [{"model": ROUTE.model}]  # the hub names the model of its route file
    assert await decide(indexer_pool, stages, tmp_path, document) == "ok"
    assert await enhancement_cmd.do_state(settings, client=client(stages, tmp_path)) == "ready"
    (event,) = admin.execute(
        "SELECT actor_sub, detail FROM kh.audit_events WHERE action = 'enhancement_probe'").fetchall()
    assert event == (f"admin:{BY}", {"passed": True, "code": "ok"})  # the verdict only: no hash, no text


# --- a failure ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("code", ["special_tokens_missing", "cut", "model_mismatch", "open_tag_missing",
                                  "close_tag_missing", "configuration_changed", "gate_not_ready"])
async def test_a_failed_probe_is_stored_and_keeps_the_route_closed(
    admin, document, indexer_pool, db_settings, stages, tmp_path, code
):
    settings = settings_for(db_settings, tmp_path)
    digest = None if code.startswith("gate") else "e" * 64
    stages.answer = stages.result(False, code, configuration_hash=digest)
    out = await check(settings, stages, tmp_path)
    assert (out["passed"], out["code"]) == (False, code)
    assert stored(admin)["passed"] is False and stored(admin)["code"] == code
    assert await decide(indexer_pool, stages, tmp_path, document) == "probe_invalid"
    assert await enhancement_cmd.do_state(settings, client=client(stages, tmp_path)) == "probe needed"


async def test_a_failed_probe_closes_a_route_that_was_open(
    admin, document, indexer_pool, db_settings, stages, tmp_path
):
    settings = settings_for(db_settings, tmp_path)
    await check(settings, stages, tmp_path)
    assert await decide(indexer_pool, stages, tmp_path, document) == "ok"
    stages.answer = stages.result(False, "special_tokens_missing")
    await check(settings, stages, tmp_path)
    assert await decide(indexer_pool, stages, tmp_path, document) == "probe_invalid"


async def test_a_pass_without_a_configuration_hash_is_refused_and_stores_nothing(
    admin, document, db_settings, stages, tmp_path
):
    settings = settings_for(db_settings, tmp_path)
    stages.answer = stages.result(True, "ok", configuration_hash=None)
    with pytest.raises(enhancement_cmd.EnhancementError, match="bad_answer"):
        await check(settings, stages, tmp_path)
    assert stored(admin) == {}  # the empty probe of a fresh database


@pytest.mark.parametrize("answer", [
    {"passed": True, "code": "ok", "configuration_hash": "c" * 64},  # no time
    {"passed": True, "code": "ok", "configuration_hash": "c" * 64, "checked_at": "2026-12-31T10:00:00"},
    {"passed": True, "code": "OK", "configuration_hash": "c" * 64, "checked_at": WHEN},
    {"passed": True, "code": "fine", "configuration_hash": "c" * 64, "checked_at": WHEN},
    {"passed": True, "code": "ok", "configuration_hash": "xyz", "checked_at": WHEN},
    {"passed": True, "code": "ok", "configuration_hash": "c" * 64, "checked_at": WHEN,
     "text": "page text"},
    {"passed": "yes", "code": "ok", "configuration_hash": "c" * 64, "checked_at": WHEN},
], ids=["no time", "a time without a zone", "code in capitals", "a pass with another code", "bad hash",
        "an extra key", "passed is no boolean"])
async def test_an_answer_of_another_shape_is_refused_and_stores_nothing(
    admin, document, db_settings, stages, tmp_path, answer
):
    settings = settings_for(db_settings, tmp_path)
    stages.answer = answer
    with pytest.raises(enhancement_cmd.EnhancementError, match="bad_answer"):
        await check(settings, stages, tmp_path)
    assert stored(admin) == {}  # the empty probe of a fresh database


async def test_a_converter_that_does_not_answer_leaves_the_stored_probe_alone(
    admin, document, indexer_pool, db_settings, stages, tmp_path
):
    settings = settings_for(db_settings, tmp_path)
    await check(settings, stages, tmp_path)
    before = stored(admin)
    down = StageClient("http://stages.test", settings.converter_enhance_token_file,
                       transport=httpx.MockTransport(lambda req: (_ for _ in ()).throw(
                           httpx.ConnectError("down", request=req))))
    with pytest.raises(enhancement_cmd.EnhancementError, match="did not answer"):
        await enhancement_cmd.do_check(settings, BY, client=down)
    assert stored(admin) == before


# --- the second hop -------------------------------------------------------------------------------------


@pytest.mark.parametrize(("code", "decision"), [
    ("ok", "ok"), ("tls_unverified", "upstream_unprotected"), ("plaintext_served", "upstream_unprotected"),
    ("key_not_required", "upstream_unprotected"), (None, "upstream_unprotected"),
])
async def test_with_a_router_the_check_of_the_second_hop_is_part_of_the_stored_result(
    admin, document, indexer_pool, db_settings, stages, tmp_path, code, decision
):
    settings = settings_for(db_settings, tmp_path, ROUTED)
    out = await check(settings, stages, tmp_path, upstream_code=code)
    assert out["passed"] is (code == "ok") and out["upstream"] == (code or "not_checked")
    probe = stored(admin)
    assert probe["passed"] is True  # the probe of the gate passed; the second hop is a result of its own
    assert probe["upstream"] == {"passed": code == "ok", "code": code or "not_checked", "endpoint": UPSTREAM}
    assert await decide(indexer_pool, stages, tmp_path, document, ROUTED) == decision
    state = await enhancement_cmd.do_state(settings, client=client(stages, tmp_path))
    assert state == ("ready" if code == "ok" else "probe needed")


async def test_without_a_router_no_second_hop_is_stored(admin, document, db_settings, stages, tmp_path):
    await check(settings_for(db_settings, tmp_path), stages, tmp_path, upstream_code="ok")
    assert "upstream" not in stored(admin)


async def test_a_second_hop_code_of_another_shape_is_refused(document, db_settings, stages, tmp_path):
    with pytest.raises(enhancement_cmd.EnhancementError, match="upstream-code"):
        await check(settings_for(db_settings, tmp_path, ROUTED), stages, tmp_path, upstream_code="ok; x")


# --- what changes after a pass --------------------------------------------------------------------------


async def test_a_changed_key_or_endpoint_of_the_gate_refuses_the_route_without_a_new_probe(
    admin, document, indexer_pool, db_settings, stages, tmp_path
):
    settings = settings_for(db_settings, tmp_path)
    await check(settings, stages, tmp_path)
    assert await decide(indexer_pool, stages, tmp_path, document) == "ok"
    stages.configuration_hash = "d" * 64  # the gate reports another hash: new key, address or model
    assert await decide(indexer_pool, stages, tmp_path, document) == "probe_invalid"
    assert await enhancement_cmd.do_state(settings, client=client(stages, tmp_path)) == "probe needed"
    assert stored(admin)["configuration_hash"] == CONFIGURATION_HASH  # nothing was re-probed on the way


async def test_a_changed_route_file_under_an_unchanged_gate_refuses_the_route(
    document, indexer_pool, db_settings, stages, tmp_path
):
    await check(settings_for(db_settings, tmp_path), stages, tmp_path)
    other = "https://other.internal:8443/v1/chat/completions"
    changed = ROUTE.model_copy(update={"endpoint": other, "confidential_endpoints": [other]})
    assert await decide(indexer_pool, stages, tmp_path, document, changed) == "probe_invalid"
    model = ROUTE.model_copy(update={"model": "another-model"})
    assert await decide(indexer_pool, stages, tmp_path, document, model) == "probe_invalid"
    assert await decide(indexer_pool, stages, tmp_path, document, ROUTE) == "ok"


async def test_the_probe_expires_after_thirty_days(
    admin, document, indexer_pool, db_settings, stages, tmp_path
):
    settings = settings_for(db_settings, tmp_path)
    await check(settings, stages, tmp_path)
    now = dt.datetime.now(dt.UTC)
    assert await decide(indexer_pool, stages, tmp_path, document, now=now + dt.timedelta(days=29)) == "ok"
    assert await decide(indexer_pool, stages, tmp_path, document,
                        now=now + dt.timedelta(days=31)) == "probe_invalid"
    old = (now - dt.timedelta(days=31)).isoformat()
    admin.execute("UPDATE kh.enhancement_control"
                  " SET probe = jsonb_set(probe, '{checked_at}', to_jsonb(%s::text))", (old,))
    assert await enhancement_cmd.do_state(settings, client=client(stages, tmp_path)) == "probe needed"


# --- the state that status prints -----------------------------------------------------------------------


async def test_the_state_is_probe_needed_before_any_probe(db_settings, stages, tmp_path):
    settings = settings_for(db_settings, tmp_path)
    assert await enhancement_cmd.do_state(settings, client=client(stages, tmp_path)) == "probe needed"


async def test_the_state_is_waiting_while_the_converter_or_the_model_server_does_not_answer(
    document, db_settings, stages, tmp_path
):
    settings = settings_for(db_settings, tmp_path)
    await check(settings, stages, tmp_path)
    stages.ready_now = False
    assert await enhancement_cmd.do_state(settings, client=client(stages, tmp_path)) == "waiting"
    down = StageClient("http://stages.test", settings.converter_enhance_token_file,
                       transport=httpx.MockTransport(lambda req: (_ for _ in ()).throw(
                           httpx.ConnectError("down", request=req))))
    assert await enhancement_cmd.do_state(settings, client=down) == "waiting"


async def test_the_state_is_probe_needed_when_the_converter_is_down_and_no_probe_holds(
    db_settings, stages, tmp_path
):
    settings = settings_for(db_settings, tmp_path)
    down = StageClient("http://stages.test", settings.converter_enhance_token_file,
                       transport=httpx.MockTransport(lambda req: (_ for _ in ()).throw(
                           httpx.ConnectError("down", request=req))))
    assert await enhancement_cmd.do_state(settings, client=down) == "probe needed"


async def test_the_state_is_off_without_a_route_file_or_a_converter(db_settings, stages, tmp_path):
    settings = settings_for(db_settings, tmp_path, None)  # no route file is written
    assert await enhancement_cmd.do_state(settings, client=client(stages, tmp_path)) == "off"
    settings = settings_for(db_settings, tmp_path).model_copy(
        update={"converter_enhance_url": None, "converter_enhance_token_file": None})
    assert await enhancement_cmd.do_state(settings, client=client(stages, tmp_path)) == "off"
    broken = settings_for(db_settings, tmp_path)
    Path(broken.enhancement_route_file).write_text('{"endpoint": "x"}')
    assert await enhancement_cmd.do_state(broken, client=client(stages, tmp_path)) == "off"


async def test_the_state_is_off_on_the_local_instance(db_settings, stages, tmp_path):
    settings = settings_for(db_settings, tmp_path).model_copy(update={"trust_zone": "local"})
    assert await enhancement_cmd.do_state(settings, client=client(stages, tmp_path)) == "off"


# --- the command ----------------------------------------------------------------------------------------


def _args(**kw: Any) -> argparse.Namespace:
    values = {"by": BY, "config": None, "json": False, "state": False, "upstream_code": None}
    return argparse.Namespace(**{**values, **kw})


@pytest.fixture
def cli(monkeypatch, db_settings, stages, tmp_path):
    settings = settings_for(db_settings, tmp_path)
    kh = KH_CONFIG.model_copy(update={"admins": [BY]})
    monkeypatch.setattr(enhancement_cmd, "_load", lambda args: (kh, settings))
    monkeypatch.setattr(enhancement_cmd, "_client", lambda s: client(stages, tmp_path))
    return settings


async def test_the_command_prints_the_verdict_and_exits_by_it(cli, stages, capsys):
    assert await enhancement_cmd._check(_args()) == 0
    assert capsys.readouterr().out.strip() == "enhancement: probe passed (ok)"
    stages.answer = stages.result(False, "cut")
    assert await enhancement_cmd._check(_args()) == 1
    assert capsys.readouterr().out.strip() == "enhancement: probe failed (cut)"


async def test_the_command_prints_the_state_and_runs_nothing_with_state(cli, stages, capsys):
    assert await enhancement_cmd._check(_args(state=True, by=None)) == 0
    assert capsys.readouterr().out.strip() == "enhancement: probe needed"
    assert stages.probes == []


async def test_the_command_needs_an_administrator(cli, stages):
    with pytest.raises(enhancement_cmd.EnhancementError, match="is not an administrator"):
        await enhancement_cmd._check(_args(by="someone@example.org"))
    with pytest.raises(enhancement_cmd.EnhancementError, match="--by is required"):
        await enhancement_cmd._check(_args(by=None))
    assert stages.probes == []


def test_the_command_is_registered_under_kh_enhancement():
    parser = argparse.ArgumentParser()
    enhancement_cmd.register(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["enhancement", "check", "--state"])
    assert args.enhancement_action == "check" and args.state is True and args.by is None
    args = parser.parse_args(["enhancement", "check", "--by", BY, "--upstream-code", "ok"])
    assert (args.by, args.upstream_code, args.state) == (BY, "ok", False)
