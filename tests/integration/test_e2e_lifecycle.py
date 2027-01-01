"""The whole life of one converted document, with a restart after every step (plan 163, p38, 3.7 to 3.9).

The converter is ``StageApp``: the real derive stage and the real evidence stage behind the routes of contract
v2, with the recognized documents of ``native_docs`` (anchored on the real words of the original), the hub's
own worker and lane, the fake embedding service and a fake model endpoint that keeps what it receives.

One document of the layout corpus goes through: upload, native text, the provisional answer, an enhancement
that is cancelled (the text stays provisional), a new enhancement and its candidate, the evaluation by a
granted person, the promotion, the rollback to the native text, the daily cleanup with a moved clock (twice)
and the purge. After every step the hub is built again: new worker, new lane, new stage clients, new route
context and a new MCP application; only the database and the object store go on. The recognitions are frozen
(3.3): the SHA-256 of every stored recognition and chunk object is recorded when the object first appears and
compared after every later step, and the native recognition never changes.

``test_profile_save_through_the_queued_job_in_the_panel_environment`` is the second proof: the panel
container has no converter URL and no converter token (``distribution/bundle/compose.yaml``), so
``kh profile set`` cannot call the converter; it queues a ``validate_profiles`` job, the worker of
``kh serve``
runs it against the converter, and the saved profile then converts a document.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import yaml

from knowledge_hub import cli
from knowledge_hub.admin import profile_cmd
from knowledge_hub.admin.document_cmd import do_withdraw
from knowledge_hub.app import build_app
from knowledge_hub.candidates import service as candidates
from knowledge_hub.config import parse_config
from knowledge_hub.db.pool import make_review_pool
from knowledge_hub.directory.model import Membership
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.enhancement import route as r
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.jobs import daily
from knowledge_hub.mcp.server import Deps
from knowledge_hub.processing.profiles import ProfilesConfig
from knowledge_hub.review import service as review
from knowledge_hub.review.auth import ReviewContext
from knowledge_hub.revisions import lifecycle
from tests.integration.test_enhancement_route_jobs import (
    NATIVE,
    automatic,
    client,
    enhancement_rows,
    lane,
    put_probe,
)
from tests.integration.test_enhancement_worker import KH, PLAIN, PROFILES, control
from tests.integration.test_enhancement_worker import migrator as _migrator
from tests.integration.test_process_revision import PDF, drain
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_processing_stages import WriteOnceBlobs
from tests.integration.test_rendition_definers import policies as _policies
from tests.support import layout_truth, native_docs
from tests.support.bearer import TestBearerResolver
from tests.support.mcp_client import BASE_URL, McpClient
from tests.support.principals import KH_CONFIG, alice_all
from tests.support.stage_app import (
    ModelEndpoint,
    StageApp,
    anchor,
    install_pdf_ocr,
    submit_original,
)

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies
migrator = _migrator

# the approver group of the policy `auto` is mgmt; `multi` reads group all and approves mgmt here
REVIEW_CONFIG = KH_CONFIG.model_copy(
    update={"groups": {**KH_CONFIG.groups, "mgmt": KH_CONFIG.groups["mgmt"].model_copy(
        update={"approvers": ["bob", "multi"]})}}
)  # fmt: skip
APPROVER = KH_CONFIG.people["multi"]
GRANTEE = KH_CONFIG.people["alice"]
BY = "root@example.test"
PAGE = 7
DAY = timedelta(days=1)


@pytest.fixture
def blobs() -> WriteOnceBlobs:
    return WriteOnceBlobs()


@pytest.fixture
def deps(app_settings, kh_config, app_pool, indexer_pool, blobs) -> Deps:
    return Deps(
        settings=app_settings, config=kh_config, app_pool=app_pool, indexer_pool=indexer_pool,
        bearer=TestBearerResolver(kh_config), blobs=blobs, embedder=FakeEmbedder(1024),
    )  # fmt: skip


@pytest.fixture
async def review_ctx(web_settings, blobs, tmp_path):
    """The review service over the hub's object store, for the people of ``KH_CONFIG``."""
    pw = tmp_path / "review.pw"
    pw.write_text("unused-with-trust-auth")
    pool = make_review_pool(web_settings.model_copy(update={"db_review_password_file": pw}))
    await pool.open(wait=True)
    try:
        yield ReviewContext(
            settings=SimpleNamespace(review_session_minutes=5, trust_zone="local"), config=REVIEW_CONFIG,
            signer=None, key=b"", upstream=None, pool=pool, membership=None, blobs=blobs,
        )  # fmt: skip
    finally:
        await pool.close()


@pytest.fixture
def db(admin):
    """The fixtures of the promotion tests name their connection ``db``; here it is the admin one, plus the
    approver of the policy (``kh.person_may_decide`` reads the table) and the index identity."""
    from tests.support.processed import ensure_index_identity

    admin.execute("INSERT INTO kh.approvers (audience, email) VALUES ('mgmt', %s)", (APPROVER,))
    ensure_index_identity(admin)
    return admin


# ---------------------------------------------------------------------------------- the hub, built again


@contextlib.asynccontextmanager
async def mcp(app_settings: Any, deps: Deps) -> AsyncIterator[McpClient]:
    """A new MCP application over the same database (the fixture ``mcp_client``, once per call)."""
    app = build_app(app_settings, deps)
    started, stop = asyncio.Event(), asyncio.Event()

    async def lifespan() -> None:
        async with app.router.lifespan_context(app):
            started.set()
            await stop.wait()

    task = asyncio.create_task(lifespan())
    await asyncio.wait_for(started.wait(), 10)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as http:
            yield McpClient(http, deps.bearer)
    finally:
        stop.set()
        await task


class Stack:
    """Everything of the hub that lives in memory: the converters, the lanes, the route. ``restart`` makes a
    new one over the same readings, database and object store."""

    def __init__(
        self, admin: Any, pool: Any, blobs: Any, tmp_path: Path, readings: dict, endpoint: Any, n: int
    ):
        self.admin, self.pool, self.blobs, self.endpoint = admin, pool, blobs, endpoint
        folder = tmp_path / f"stack-{n}"
        folder.mkdir()
        self.native, self.enhance = StageApp.pair(folder, endpoint)
        self.native.readings = self.enhance.readings = readings
        self.context = r.RouteContext(client=client(self.enhance, folder, "enhance"), route=PLAIN)
        self.worker: Worker = lane(
            pool, blobs, client(self.native, folder, "native"), self.context, kh_config=KH, default=NATIVE
        )

    async def ready(self) -> Stack:
        await self.worker.write_profile_state()
        return self

    def lane(self) -> Any:
        from knowledge_hub.enhancement.worker import EnhancementLane

        return EnhancementLane(
            self.pool, self.blobs, FakeEmbedder(1024), KH, self.context,
            profiles=PROFILES, heartbeat_seconds=0.05,
        )  # fmt: skip


# ---------------------------------------------------------------------------------- what is frozen


def object_keys(admin: Any, doc: str) -> dict[str, str]:
    """Every stored recognition document and chunk file of the document, by object key, with its role."""
    keys: dict[str, str] = {}
    for rid, kind, artifacts in admin.execute(
        "SELECT id, kind, artifacts FROM kh.recognitions WHERE document_id = %s", (doc,)
    ).fetchall():
        for name, part in (artifacts or {}).items():
            if isinstance(part, dict) and part.get("key"):
                keys[part["key"]] = f"recognition:{kind}:{rid}:{name}"
    for rid, origin, artifacts in admin.execute(
        "SELECT id, origin, artifacts FROM kh.renditions WHERE document_id = %s", (doc,)
    ).fetchall():
        for name, part in (artifacts or {}).items():
            if isinstance(part, dict) and part.get("key"):
                keys.setdefault(
                    part["key"], f"rendition:{origin}:{rid}:{name}"
                )  # a shared file is the recognition's
    return keys


class Frozen:
    """The SHA-256 of each object, recorded when it first exists. ``check`` compares the objects that are
    still there; ``native_document`` is the one that must never change while the document lives."""

    def __init__(self, admin: Any, blobs: Any, doc: str) -> None:
        self.admin, self.blobs, self.doc = admin, blobs, doc
        self.seen: dict[str, str] = {}
        self.roles: dict[str, str] = {}

    def check(self, *, removed_ok: bool = False) -> None:
        for key, role in object_keys(self.admin, self.doc).items():
            data = self.blobs.objects.get(key)
            data = data[0] if data is not None else None
            if data is None:
                assert removed_ok, f"the object of {role} is gone"
                continue
            digest = hashlib.sha256(data).hexdigest()
            self.roles[key] = role
            assert self.seen.setdefault(key, digest) == digest, f"{role} changed"
        # an object that was seen and is there must be what it was
        for key, digest in self.seen.items():
            if key in self.blobs.objects:
                assert hashlib.sha256(self.blobs.objects[key][0]).hexdigest() == digest, self.roles[key]

    def native_document(self) -> tuple[str, str]:
        ((key, digest),) = [
            (k, d) for k, d in self.seen.items() if self.roles[k].startswith("recognition:native")
            and self.roles[k].endswith(":document")
        ]  # fmt: skip
        return key, digest


def recognition_rows(admin: Any, doc: str) -> list[tuple]:
    return admin.execute(
        "SELECT kind, state, result_id, native_sha256, fingerprint, artifacts FROM kh.recognitions"
        " WHERE document_id = %s ORDER BY created_at, id", (doc,),
    ).fetchall()  # fmt: skip


# ---------------------------------------------------------------------------------- what a reader sees


async def readers_see(app_settings: Any, deps: Deps, doc: str) -> dict[str, Any]:
    """The raw MCP answers of ``search`` and ``get_doc`` for the document, as a member of group all."""
    async with mcp(app_settings, deps) as http:
        found = await http.call(alice_all, "search", {"query": "Quantity Price Chair", "limit": 10})
        assert not found.is_error, found.text
        hits = [h for h in found.data["hits"] if h["id"] == f"doc:{doc}"]
        got = await http.call(alice_all, "get_doc", {"id": f"doc:{doc}"})
    if got.is_error:
        assert "not found" in got.text.lower(), got.text
        return {"hits": hits, "doc": None}
    keys = ("assessment", "assessment_reasons", "recognition", "provisional", "rendition", "content_type")
    return {"hits": hits, "doc": {k: got.data[k] for k in keys}, "body": got.data["body"]}


def same_answer(seen: dict[str, Any]) -> tuple:
    """The fields a hit and a read must agree on."""
    doc = seen["doc"]
    hit = seen["hits"][0]
    for k in ("assessment", "recognition", "provisional"):
        assert hit[k] == doc[k], (k, hit[k], doc[k])
    assert hit["rendition"] == doc["rendition"]["id"]
    return doc["recognition"], doc["provisional"], doc["assessment"]


def active(admin: Any, doc: str) -> tuple[str, str]:
    return admin.execute(
        "SELECT d.active_rendition::text, r.origin FROM kh.documents d JOIN kh.renditions r"
        " ON r.id = d.active_rendition WHERE d.id = %s", (doc,),
    ).fetchone()  # fmt: skip


def builds(admin: Any, doc: str) -> list[tuple[str, str]]:
    return admin.execute(
        "SELECT r.origin, b.state FROM kh.index_builds b JOIN kh.renditions r ON r.id = b.rendition_id"
        " WHERE b.document_id = %s ORDER BY b.created_at, b.id", (doc,),
    ).fetchall()  # fmt: skip


# ---------------------------------------------------------------------------------- the test


async def test_the_life_of_a_converted_document_with_a_restart_after_every_step(
    admin, db, fresh_db, policies, blobs, indexer_pool, app_pool, db_settings, app_settings, deps, review_ctx,
    migrator, tmp_path, monkeypatch, capsys,
):  # fmt: skip
    install_pdf_ocr(monkeypatch)
    data = layout_truth.PDF.read_bytes()
    readings: dict = {}
    endpoint = ModelEndpoint()
    seed = StageApp(tmp_path, readings=readings)
    seed.read(data, anchor(native_docs.right(PAGE), data), anchor(native_docs.right(PAGE), data))
    automatic(admin)  # enhancement automatic, provisional allow, promotion review
    put_probe(admin, PLAIN)
    number = 0
    restarts: list[int] = []
    frozen: Frozen | None = None
    doc = ""

    async def restart() -> Stack:
        """Nothing of the hub is kept: a new worker, lane, converters and route (and below, a new MCP app)."""
        nonlocal number
        number += 1
        restarts.append(number)
        stack = await Stack(admin, indexer_pool, blobs, tmp_path, readings, endpoint, number).ready()
        if frozen is not None:
            frozen.check()
        return stack

    stack = await restart()

    # -- 1 upload: a pending revision, nothing converted, nothing readable -------------------------------
    got = submit_original(admin, fresh_db, data, PDF)
    doc = got["document_id"]
    frozen = Frozen(admin, blobs, doc)
    assert got["processing"] is True and got["state"] == "pending"
    assert recognition_rows(admin, doc) == [] and enhancement_rows(admin) == []
    stack = await restart()
    assert (await readers_see(app_settings, deps, doc))["doc"] is None

    # -- 2 native text: the worker converts, assesses, builds and publishes; an enhancement is queued -----
    assert await drain(stack.worker) >= 1
    frozen.check()
    (native_row,) = recognition_rows(admin, doc)
    assert native_row[:2] == ("native", "succeeded")
    native_key, native_digest = frozen.native_document()
    assert active(admin, doc)[1] == "native" and builds(admin, doc) == [("native", "active")]
    ((_, enhancement_state, _, _),) = enhancement_rows(admin)
    assert enhancement_state == "queued" and endpoint.received == []
    stack = await restart()

    # -- 3 the provisional answer: native, provisional, assessed; a hit and a read say the same ------------
    seen = await readers_see(app_settings, deps, doc)
    assert same_answer(seen) == ("native", True, "clear")
    assert seen["doc"]["assessment_reasons"] == [] and "Quantity" in seen["body"]
    assert seen["hits"][0]["page_from"] == PAGE
    stack = await restart()

    # -- 4 a cancelled enhancement: the text stays provisional and the model sees no page ------------------
    enhancement_id = str(
        admin.execute("SELECT id FROM kh.enhancements WHERE document_id = %s", (doc,)).fetchone()[0]
    )
    assert control(migrator, "cancel", enhancement_id)["ok"] is True
    assert await stack.lane().run_once() is False
    assert admin.execute("SELECT state FROM kh.enhancements WHERE id = %s", (enhancement_id,)).fetchone() == (
        "cancelled",
    )
    assert endpoint.received == [] and len(recognition_rows(admin, doc)) == 1
    stack = await restart()
    assert same_answer(await readers_see(app_settings, deps, doc)) == ("native", True, "clear")

    # -- 5 a new enhancement: the second recognition and its candidate; the readers see no change ----------
    assert control(migrator, "retry", enhancement_id)["ok"] is True
    assert await stack.lane().run_once() is True
    frozen.check()
    assert [k for k, *_ in recognition_rows(admin, doc)] == ["native", "enhanced"]
    assert endpoint.pages() == 1 and endpoint.received[0][0] == hashlib.sha256(data).hexdigest()
    ((candidate, cand_state),) = admin.execute(
        "SELECT id::text, state FROM kh.renditions WHERE document_id = %s AND origin = 'enhanced'", (doc,)
    ).fetchall()
    assert cand_state == "passed" and active(admin, doc)[1] == "native"
    assert ("enhanced", "ready") in builds(admin, doc)
    assert frozen.native_document() == (native_key, native_digest)
    stack = await restart()
    assert same_answer(await readers_see(app_settings, deps, doc)) == ("native", True, "clear")

    # -- 6 the evaluation: a person with a grant finds the candidate, a person without finds nothing --------
    build = admin.execute("SELECT id FROM kh.index_builds WHERE rendition_id = %s", (candidate,)).fetchone()[
        0
    ]
    assert (await candidates.grant(db_settings, build, GRANTEE, 24, BY))["code"] == "granted"
    membership = Membership.from_config(KH_CONFIG)
    rows = await candidates.search_as(
        app_pool, db_settings, KH_CONFIG, FakeEmbedder(), GRANTEE, "Quantity Chair", [build], membership
    )
    assert [x["id"] for x in rows if x["candidate"]] == [f"doc:{doc}"]
    none = await candidates.search_as(
        app_pool, db_settings, KH_CONFIG, FakeEmbedder(), KH_CONFIG.people["carol"], "Quantity Chair",
        [build],
        Membership.from_config(KH_CONFIG),
    )  # fmt: skip
    assert [x for x in none if x["candidate"]] == []
    assert (await candidates.revoke(db_settings, build, GRANTEE, BY))["code"] == "revoked"
    stack = await restart()
    assert same_answer(await readers_see(app_settings, deps, doc)) == ("native", True, "clear")

    # -- 7 the promotion: the enhanced text is the text, the native recognition is untouched -----------------
    revision = str(
        admin.execute("SELECT published_revision FROM kh.documents WHERE id = %s", (doc,)).fetchone()[0]
    )
    proposal = await review.proposal(review_ctx, APPROVER, revision)
    cand = proposal.candidate
    assert cand is not None and cand.rendition == candidate and "promote_candidate" in cand.decisions
    decision = review.CandidateDecision(
        "promote_candidate",
        proposal.digest,
        cand.rendition,
        build=cand.build or "",
        assessment=cand.assessment or "",
    )
    outcome = await review.decide_candidate(review_ctx, APPROVER, revision, decision)
    assert outcome.state == "promoted" and active(admin, doc) == (candidate, "enhanced")
    assert frozen.native_document() == (native_key, native_digest)
    frozen.check()
    stack = await restart()
    seen = await readers_see(app_settings, deps, doc)
    assert same_answer(seen)[:2] == ("enhanced", False)  # a promoted text is no longer provisional

    # -- 8 the rollback to the native text: it is the text again, and provisional again ---------------------
    proposal = await review.proposal(review_ctx, APPROVER, revision)
    (target,) = [t for t in proposal.rollback_targets if t["origin"] == "native"]
    back = review.CandidateDecision(
        "rollback", proposal.digest, str(target["rendition"]), build=str(target["build"]),
        assessment=str(target["assessment"] or ""), note="back to the native text",
    )  # fmt: skip
    outcome = await review.decide_candidate(review_ctx, APPROVER, revision, back)
    assert outcome.state == "rolled_back" and active(admin, doc)[1] == "native"
    assert frozen.native_document() == (native_key, native_digest)
    frozen.check()
    stack = await restart()
    assert same_answer(await readers_see(app_settings, deps, doc))[:2] == ("native", True)
    assert [k for k, *_ in recognition_rows(admin, doc)] == ["native", "enhanced"]  # both kept, frozen

    # -- 9 the daily cleanup with a moved clock, twice: the kept text works, the native one is still there --
    for days in (31, 62):
        now = datetime.now(UTC) + days * DAY
        monkeypatch.setattr(daily, "clock", lambda now=now: now)
        capsys.readouterr()
        assert await cli._daily(deps) == 0
        out = capsys.readouterr().out
        assert "processing cleanup" in out and "failed" not in out
        frozen.check(removed_ok=True)  # an expired object may go; one that stays is what it was
        assert frozen.native_document() == (native_key, native_digest)
        assert native_key in blobs.objects  # the active text's recognition is never removed
        assert active(admin, doc)[1] == "native"
        stack = await restart()
        assert same_answer(await readers_see(app_settings, deps, doc))[:2] == ("native", True)
    retired = [b for b in builds(admin, doc) if b[1] == "retired"]
    assert len(retired) <= deps.settings.processing_keep_builds and ("native", "active") in builds(admin, doc)

    # -- 10 the purge: withdraw the document, let the retention pass, purge; nothing of it is left ---------
    digest = (await do_withdraw(db_settings, BY, lifecycle.parse_ids([f"doc:{doc}"]), confirm=None))["digest"]
    await do_withdraw(db_settings, BY, lifecycle.parse_ids([f"doc:{doc}"]), confirm=digest)
    later = datetime.now(UTC) + (db_settings.document_purge_days + 64) * DAY
    monkeypatch.setattr(daily, "clock", lambda: later)
    admin.execute(
        "UPDATE kh.documents SET withdrawn_at = now() - make_interval(days => %s) WHERE id = %s",
        (db_settings.document_purge_days + 1, doc),
    )
    assert (await readers_see(app_settings, deps, doc))["doc"] is None  # withdrawn: no reader sees it
    stack = await restart()
    kept = set(frozen.seen)
    assert await cli._daily(deps) == 0
    assert admin.execute("SELECT count(*) FROM kh.documents WHERE id = %s", (doc,)).fetchone() == (0,)
    assert admin.execute(
        "SELECT count(*) FROM kh.recognitions WHERE document_id = %s", (doc,)
    ).fetchone() == (0,)
    assert not [k for k in kept if k in blobs.objects], "an object of the purged document is left"
    assert (await readers_see(app_settings, deps, doc))["doc"] is None
    stack = await restart()
    assert len(restarts) >= 13 and stack is not None  # a restart after each of the steps above


# ---------------------------------------------------------------------------------- profile.save


GOOD = json.dumps({"extends": "native-standard", "recognition": {PDF: {"pipeline": "standard"}}})


@pytest.fixture
def panel_env(monkeypatch, db_settings, tmp_path):
    """What the panel's container has: the database, the config file, and no converter of any kind."""
    for key in [k for k in os.environ if k.startswith("KH_")]:
        monkeypatch.delenv(key)
    assert db_settings.converter_url is None and db_settings.converter_token_file is None
    monkeypatch.setattr(profile_cmd, "load_settings", lambda: db_settings)
    monkeypatch.setattr(profile_cmd, "POLL_SECONDS", 0.05)
    data = {
        "admins": ["ann@x.org"],
        "people": {"ann": "ann@x.org"},
        "groups": {"eng": {"members": ["ann"], "approvers": ["ann"]}},
    }
    path = tmp_path / "kh.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def kh_profile(path: Path, *extra: str) -> int:
    return cli.main(["profile", "set", f"--config={path}", "--by=ann@x.org", *extra, "--", "quality", GOOD])


async def test_profile_save_through_the_queued_job_in_the_panel_environment(
    panel_env, admin, fresh_db, policies, blobs, indexer_pool, tmp_path, capsys, monkeypatch
):
    """The panel process has no converter setting: the save is a queued job that the worker of ``kh serve``
    runs against the converter (here ``StageApp``); only after its answer is the file written; the saved
    profile then converts a document and is named by the recognition."""
    install_pdf_ocr(monkeypatch)
    app = StageApp(tmp_path)
    worker = Worker(
        indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
        kinds=("process_revision", "validate_profiles"), stage_client=app.client(tmp_path),
        profiles=ProfilesConfig(), config_file=panel_env, poll_seconds=0.05,
    )  # fmt: skip

    async def run_worker() -> None:
        while True:
            if not await worker.run_once():
                await asyncio.sleep(0.05)

    task = asyncio.create_task(run_worker())
    try:
        # the panel side: the preview asks for a job and waits; nothing is executed in the panel
        assert await asyncio.to_thread(kh_profile, panel_env, "--dry-run") == 0
        out = capsys.readouterr().out
        digest = json.loads(next(x for x in out.splitlines() if x.startswith('{"digest"')))["digest"]
        assert "quality" not in panel_env.read_text()  # a preview writes nothing
        assert await asyncio.to_thread(kh_profile, panel_env, f"--confirm={digest}") == 0
    finally:
        task.cancel()
    jobs = admin.execute(
        "SELECT kind, state, payload FROM kh.index_jobs WHERE kind = 'validate_profiles' ORDER BY id"
    ).fetchall()
    assert [j[:2] for j in jobs] == [("validate_profiles", "done")] * 2
    assert all(j[2]["result"]["ok"] is True for j in jobs)
    assert app.counts["resolve"] >= 2  # the converter was asked, by the worker and not by the panel
    saved = yaml.safe_load(panel_env.read_text())
    assert saved["processing"]["profiles"]["quality"]["extends"] == "native-standard"

    # the saved profile is usable: the hub reads the file, the worker converts a document with it
    config = parse_config({**saved, "processing": {**saved["processing"], "defaults": {PDF: "quality"}}})
    data = layout_truth.PDF.read_bytes()
    app.read(data, anchor(native_docs.right(PAGE), data))
    converter = Worker(
        indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
        kinds=("process_revision",), stage_client=app.client(tmp_path / ".."), profiles=config.processing,
    )  # fmt: skip
    got = submit_original(admin, fresh_db, data, PDF)
    await drain(converter)
    (profile, state) = admin.execute(
        "SELECT profile, state FROM kh.recognitions WHERE document_id = %s", (got["document_id"],)
    ).fetchone()
    assert (profile, state) == ("quality", "succeeded")
    assert admin.execute(
        "SELECT state FROM kh.renditions WHERE document_id = %s", (got["document_id"],)
    ).fetchone() == ("passed",)
