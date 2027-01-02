"""The route of full pages through ``process_revision`` and the worker (plan 163, 3.10, 3.8 and 3.3).

Two fake converters of contract v2: the native one forbids profiles that send pages, the enhancement one
allows them. Scenario "Pages of a local-only group without an approved route": with one condition removed the
job asks for no enhancement, the enhancement converter receives no page, and the job and the publication stay
as they are.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from starlette.responses import JSONResponse

from knowledge_hub.admin import enhancement_cmd
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.enhancement import route as r
from knowledge_hub.indexer.worker import MAX_ATTEMPTS, Worker
from knowledge_hub.policy.model import PolicyConfig
from knowledge_hub.processing.config import RouteConditions
from knowledge_hub.processing.profiles import EnhancementPolicy, ProfilesConfig
from knowledge_hub.processing.stage_client import StageClient
from tests.integration.test_process_revision import PDF, drain, submit_pdf
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_processing_stages import WriteOnceBlobs, job_row, queue_job
from tests.integration.test_rendition_definers import policies as _policies
from tests.support.fake_stages import CONFIGURATION_HASH, FakeStages
from tests.support.principals import KH_CONFIG

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies

NATIVE = "native-quality"
ENHANCED = "granite-full"
ENDPOINT = "https://model.internal:8443/v1/chat/completions"
ROUTE = RouteConditions(
    confidential=True, endpoint=ENDPOINT, model="granite", confidential_endpoints=[ENDPOINT], router="none",
    router_local_only=False, upstream=None, tls_pinned_ca=True, same_host=False, key=True, groups=["all"],
)


class NativeStages(FakeStages):
    """The native converter: its security policy forbids a profile that sends pages."""

    async def _resolve(self, request, outcome):  # noqa: ANN001
        answer = await super()._resolve(request, outcome)
        body = json.loads(answer.body)
        if body.get("effective", {}).get("profile") == ENHANCED:
            problem = {"path": "", "code": "sends_pages_forbidden", "message": "this converter sends no page"}
            return JSONResponse({"ok": False, "errors": [problem]})
        return answer


class EnhanceStages(FakeStages):
    """The enhancement converter: it allows ``granite-full``, which sends pages."""

    async def _resolve(self, request, outcome):  # noqa: ANN001
        answer = await super()._resolve(request, outcome)
        body = json.loads(answer.body)
        body["sends_pages"] = body["effective"].get("profile") == ENHANCED
        return JSONResponse(body)


class PagesNative(FakeStages):
    """A wrong native converter that resolves a profile that sends pages as if it were native."""

    async def _resolve(self, request, outcome):  # noqa: ANN001
        answer = await super()._resolve(request, outcome)
        body = json.loads(answer.body)
        body["sends_pages"] = body["effective"].get("profile") == ENHANCED
        return JSONResponse(body)


@pytest.fixture
def blobs() -> WriteOnceBlobs:
    return WriteOnceBlobs()


@pytest.fixture
def native() -> NativeStages:
    return NativeStages()


@pytest.fixture
def enhance() -> EnhanceStages:
    return EnhanceStages()


def client(stages: FakeStages, tmp_path: Path, name: str) -> StageClient:
    folder = tmp_path / name
    folder.mkdir(exist_ok=True)
    return stages.client(folder)


def config(local_only: bool = True, mode: str = "automatic"):
    marked = KH_CONFIG.groups["all"].model_copy(update={"local_only": local_only})
    groups = {**KH_CONFIG.groups, "all": marked}
    policy = PolicyConfig(group="all", kind="document", sources=["drive"], content_types=[PDF],
                          enhancement=EnhancementPolicy(mode=mode, profile=ENHANCED))
    return KH_CONFIG.model_copy(update={"groups": groups, "policies": {"auto": policy}})


def lane(indexer_pool, blobs, native_client: StageClient, context: r.RouteContext | None, *,
         kh_config: Any = None, default: str = NATIVE) -> Worker:
    return Worker(indexer_pool, None, FakeEmbedder(1024), kh_config or config(), blobs, chunker_version=1,
                  kinds=("process_revision", "validate_profiles"), stage_client=native_client,
                  profiles=ProfilesConfig(defaults={PDF: default}), enhancement=context)


def put_probe(admin, route: RouteConditions = ROUTE, **changes: Any) -> None:
    probe = {"passed": True, "code": "ok", "configuration_hash": CONFIGURATION_HASH,
             "route_hash": route.route_hash, "checked_at": dt.datetime.now(dt.UTC).isoformat(), **changes}
    admin.execute("UPDATE kh.enhancement_control SET probe = %s::jsonb", (json.dumps(probe),))


def mark_local(admin) -> None:
    admin.execute("UPDATE kh.groups SET local_only = true WHERE name = 'all'")


def automatic(admin) -> None:
    """``provisional: allow``, so the native text is published while an enhancement may follow."""
    admin.execute("UPDATE kh.policies SET enhancement = 'automatic', enhancement_profile = %s,"
                  " provisional = 'allow' WHERE name = 'auto'", (ENHANCED,))


def enhancement_rows(admin) -> list[tuple]:
    return admin.execute(
        "SELECT document_id, state, fingerprint, requested_by FROM kh.enhancements").fetchall()


def profile_row(admin, profile: str = ENHANCED) -> tuple:
    return admin.execute(
        "SELECT converter, problems, recognition_fingerprint, derived_fingerprint FROM kh.profile_state"
        " WHERE kind = 'profile' AND profile = %s AND content_type = %s", (profile, PDF)).fetchone()


def outcome(admin, doc: str) -> tuple:
    """What the native job left: its state and the rendition's state (the decision of kh.rendition_ready)."""
    job = job_row(admin)[0]
    (state,) = admin.execute("SELECT state FROM kh.renditions WHERE document_id = %s", (doc,)).fetchone()
    published = admin.execute("SELECT published_revision IS NOT NULL FROM kh.documents WHERE id = %s",
                              (doc,)).fetchone()[0]
    return job, state, published


async def ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path, context=None, **kw) -> Worker:
    """A lane whose kh.profile_state is written; the counters of both fakes start at zero afterwards."""
    if context is None:
        context = r.RouteContext(client=client(enhance, tmp_path, "enhance"), route=ROUTE)
    worker = lane(indexer_pool, blobs, client(native, tmp_path, "native"), context, **kw)
    await worker.write_profile_state()
    native.counts.clear()
    enhance.counts.clear()
    return worker


# --- the route allows it: one request is queued, no page is sent by the native job --------------------------


async def test_an_approved_route_queues_one_enhancement_after_the_native_result(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path
):
    automatic(admin)
    mark_local(admin)
    put_probe(admin)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path)
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 route ok")
    await drain(worker)
    fingerprint = profile_row(admin)[2]
    ((doc, state, fp, by),) = enhancement_rows(admin)
    assert (str(doc), state, fp) == (got["document_id"], "queued", fingerprint) and by.startswith("job:")
    assert native.counts["recognize"] == 1 and native.counts["derive"] == 1
    # the native job asked the enhancement converter for its hash only, and sent it no page
    assert dict(enhance.counts) == {"ready": 1}
    assert outcome(admin, got["document_id"]) == ("done", "passed", True)


# --- each condition removed one at a time -------------------------------------------------------------------

STATIC = {
    "local_instance": {"trust_zone": "local"},
    "enhancement_disabled": {"client": None},
    "route_not_confidential": {"route": ROUTE.model_copy(update={"confidential": False})},
    "group_not_enabled": {"route": ROUTE.model_copy(update={"groups": ["mgmt"]})},
    "upstream_unprotected": {"route": ROUTE.model_copy(update={"key": False})},
}


@pytest.mark.parametrize("expected", list(STATIC))
async def test_pages_of_a_local_only_group_without_an_approved_route_are_not_requested(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, expected
):
    automatic(admin)
    mark_local(admin)
    put_probe(admin)
    fields = {"client": client(enhance, tmp_path, "enhance"), "route": ROUTE, **STATIC[expected]}
    # kh.profile_state is written with the enhancement converter, so only the route can refuse
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path)
    worker.enhancement = r.RouteContext(**fields)
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 route " + expected.encode())
    decision = await r.decide(indexer_pool, worker.enhancement, got["document_id"],
                              local_groups=frozenset({"all"}), policies=worker.config.policies)
    assert decision.code == expected
    await drain(worker)
    assert enhancement_rows(admin) == []
    assert sum(enhance.counts.values()) == 0  # not even its readiness was asked
    assert outcome(admin, got["document_id"]) == ("done", "passed", True)


async def test_a_missing_route_file_refuses_every_enhancement(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path
):
    automatic(admin)
    put_probe(admin)
    missing = r.load_route(tmp_path / "none")
    context = r.RouteContext(client=client(enhance, tmp_path, "enhance"), route=missing)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path, context,
                              kh_config=config(local_only=False))
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 route missing file")
    code = await r.decide(indexer_pool, context, got["document_id"], policies=worker.config.policies)
    await drain(worker)
    assert code.code == "enhancement_disabled" and enhancement_rows(admin) == []
    assert sum(enhance.counts.values()) == 0


async def test_an_ordinary_group_needs_no_confidential_route(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path
):
    automatic(admin)
    plain = ROUTE.model_copy(update={"confidential": False, "confidential_endpoints": [], "groups": []})
    put_probe(admin, plain)
    context = r.RouteContext(client=client(enhance, tmp_path, "enhance"), route=plain)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path, context,
                              kh_config=config(local_only=False))
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 route ordinary")
    await drain(worker)
    assert [str(d) for d, *_ in enhancement_rows(admin)] == [got["document_id"]]
    # the same group marked local-only in the database alone: the stricter mark wins
    mark_local(admin)
    decision = await r.decide(indexer_pool, context, got["document_id"], policies=worker.config.policies)
    assert decision.code == "route_not_confidential"


PROBES = {
    "an expired probe": lambda admin, enhance: put_probe(
        admin, checked_at=(dt.datetime.now(dt.UTC) - dt.timedelta(days=31)).isoformat()),
    "a changed probe": lambda admin, enhance: (
        put_probe(admin), setattr(enhance, "configuration_hash", "d" * 64)),
    "a probe that failed": lambda admin, enhance: put_probe(admin, passed=False, code="tokens_missing"),
    "a changed route file with an unchanged gate": lambda admin, enhance: put_probe(
        admin, ROUTE.model_copy(update={"model": "the-model-of-the-old-file"})),
}


@pytest.mark.parametrize("case", list(PROBES))
async def test_an_invalid_probe_refuses_the_route_and_sends_no_page(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, case
):
    automatic(admin)
    mark_local(admin)
    PROBES[case](admin, enhance)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path)
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 probe " + case.encode())
    decision = await r.decide(indexer_pool, worker.enhancement, got["document_id"],
                              local_groups=frozenset({"all"}), policies=worker.config.policies)
    assert decision.code == "probe_invalid"
    await drain(worker)
    assert enhancement_rows(admin) == []
    assert enhance.counts["recognize"] == 0 and set(enhance.counts) <= {"ready"}
    assert outcome(admin, got["document_id"]) == ("done", "passed", True)


async def test_a_router_needs_the_passed_check_of_its_second_hop(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path
):
    automatic(admin)
    mark_local(admin)
    upstream = "https://model.internal:9443/v1/chat/completions"
    routed = ROUTE.model_copy(update={"router": "bifrost", "router_local_only": True, "upstream": upstream})
    put_probe(admin, routed)
    context = r.RouteContext(client=client(enhance, tmp_path, "enhance"), route=routed)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path, context)
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 route router")
    await drain(worker)
    assert enhancement_rows(admin) == [] and enhance.counts["recognize"] == 0
    decide = r.decide(indexer_pool, context, got["document_id"], local_groups=frozenset({"all"}),
                      policies=worker.config.policies)
    assert (await decide).code == "upstream_unprotected"
    put_probe(admin, routed, upstream={"passed": True, "code": "ok", "endpoint": upstream})
    assert (await r.decide(indexer_pool, context, got["document_id"], local_groups=frozenset({"all"}),
                           policies=worker.config.policies)).code == "ok"


async def test_a_policy_on_request_asks_for_nothing_after_the_native_result(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path
):
    admin.execute("UPDATE kh.policies SET enhancement = 'on_request', enhancement_profile = %s"
                  " WHERE name = 'auto'", (ENHANCED,))
    put_probe(admin)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path,
                              kh_config=config(mode="on_request"))
    submit_pdf(admin, fresh_db, b"%PDF-1.7 route on request")
    await drain(worker)
    assert enhancement_rows(admin) == [] and sum(enhance.counts.values()) == 0


async def test_a_refused_request_changes_neither_the_job_nor_the_publication(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path
):
    """The enhancement converter answers readiness with a refusal (it has no v2): the answer is not
    understood, so the route counts as failed and is refused; the native job is done."""
    automatic(admin)
    put_probe(admin)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path,
                              kh_config=config(local_only=False))
    enhance.v2 = False  # from now on every v2 route answers 404
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 route unreachable")
    await drain(worker)
    assert enhancement_rows(admin) == [] and enhance.counts["recognize"] == 0
    assert outcome(admin, got["document_id"]) == ("done", "passed", True)


async def test_a_runtime_that_is_away_at_ingestion_still_queues_the_request(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path
):
    """fix-6 IR03: the runtime may be offline for days. A readiness answer that does not come is no refusal
    of the route: the request waits in the durable queue and nothing is sent until a run confirms the
    identity."""
    automatic(admin)
    put_probe(admin)
    worker = await ready_lane(admin, indexer_pool, blobs, native, enhance, tmp_path,
                              kh_config=config(local_only=False))
    enhance.ready_down = True
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 runtime away")
    await drain(worker)
    assert [(str(d), state) for d, state, *_ in enhancement_rows(admin)] == [(got["document_id"], "queued")]
    assert enhance.counts["recognize"] == 0
    assert outcome(admin, got["document_id"]) == ("done", "passed", True)


# --- kh.profile_state: the enhancement converter resolves the enhancement profile (3.3) ---------------------


async def test_the_enhancement_converter_resolves_granite_full_and_kh_enhancement_request_queues_one_row(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, db_settings
):
    automatic(admin)
    context = r.RouteContext(client=client(enhance, tmp_path, "enhance"), route=ROUTE)
    worker = lane(indexer_pool, blobs, client(native, tmp_path, "native"), context)
    await worker.write_profile_state()
    converter, problems, recognition, derived = profile_row(admin)
    assert (converter, problems) == ("enhancement", []) and len(recognition) == 64 and len(derived) == 64
    assert profile_row(admin, NATIVE)[:2] == ("native", [])
    # the native converter was never asked for the enhancement profile
    assert all(q["profile"]["profile"] != ENHANCED for q in native.requests if q["route"] == "resolve")
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 route by hand")
    worker.enhancement = r.RouteContext()  # the job asks for nothing itself
    await drain(worker)
    assert enhancement_rows(admin) == []
    answer = await enhancement_cmd.do_request(db_settings, "boss@example.org",
                                              uuid.UUID(got["document_id"]))
    assert answer["result"] == "queued"
    assert [(str(d), fp) for d, _s, fp, _b in enhancement_rows(admin)] == [(got["document_id"], recognition)]


async def test_without_an_enhancement_converter_the_profile_is_disabled_and_a_request_is_not_resolved(
    admin, fresh_db, policies, blobs, native, enhance, indexer_pool, tmp_path, db_settings
):
    automatic(admin)
    worker = lane(indexer_pool, blobs, client(native, tmp_path, "native"), None)
    written = await worker.write_profile_state()
    assert written == len(worker.profile_names())  # one format, one row per profile
    converter, problems, recognition, derived = profile_row(admin)
    assert converter == "enhancement" and [p["code"] for p in problems] == ["enhancement_disabled"]
    assert recognition is None and derived is None
    assert sum(enhance.counts.values()) == 0
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 route disabled")
    await drain(worker)
    assert enhancement_rows(admin) == []
    with pytest.raises(enhancement_cmd.EnhancementError) as err:
        await enhancement_cmd.do_request(db_settings, "boss@example.org", uuid.UUID(got["document_id"]))
    assert err.value.code == "profile_not_resolved" and enhancement_rows(admin) == []


# --- a base profile that sends pages is refused by the job --------------------------------------------------


async def test_a_base_profile_that_sends_pages_ends_the_job_sends_nothing_and_keeps_the_published_text(
    admin, fresh_db, policies, blobs, indexer_pool, tmp_path
):
    wrong = PagesNative()
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 route base profile")
    await drain(lane(indexer_pool, blobs, client(wrong, tmp_path, "native"), None, kh_config=KH_CONFIG))
    doc = got["document_id"]
    before = admin.execute("SELECT active_rendition, published_revision FROM kh.documents WHERE id = %s",
                           (doc,)).fetchone()
    assert before[0] is not None and before[1] is not None
    wrong.counts.clear()
    queue_job(admin, got["revision_id"], start="derive")  # the stored recognition under another default
    await drain(lane(indexer_pool, blobs, client(wrong, tmp_path, "native"), None, kh_config=KH_CONFIG,
                     default=ENHANCED))
    state, attempts, error = job_row(admin)
    assert (state, attempts, error) == ("failed", MAX_ATTEMPTS, "sends_pages_needs_enhancement")
    assert wrong.counts["recognize"] == 0 and wrong.counts["derive"] == 0 and wrong.counts["evidence"] == 0
    after = admin.execute("SELECT active_rendition, published_revision FROM kh.documents WHERE id = %s",
                          (doc,)).fetchone()
    assert after == before
    assert admin.execute("SELECT count(*) FROM kh.recognitions WHERE document_id = %s AND profile = %s",
                         (doc, ENHANCED)).fetchone() == (0,)
