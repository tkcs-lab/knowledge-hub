"""The resumable stages of ``process_revision`` with a fake converter of contract v2 (plan 163, 3.7).

Counters of the fake prove which stage ran. ``legacy-v1`` keeps the v1 call and the rows of today.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest

from knowledge_hub.admin import reprocess_cmd
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.indexer import process_revision as pr
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.processing import stages as staged
from knowledge_hub.processing.profiles import ProfilesConfig
from knowledge_hub.processing.stage_client import StageClient
from knowledge_hub.settings import load_settings
from tests.integration.test_process_revision import (
    CFG,
    PDF,
    chunk_rows,
    drain,
    main_lane,
    submit_pdf,
)
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_process_revision import fake as _fake
from tests.integration.test_rendition_definers import policies as _policies
from tests.support.blobs import MemoryBlobStore
from tests.support.fake_converter import FakeConverter
from tests.support.fake_stages import TOKEN as STAGE_TOKEN
from tests.support.fake_stages import FakeStages
from tests.support.pg import FRESH_DB
from tests.support.principals import KH_CONFIG

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies
fake = _fake

PROFILE = "native-quality"


class WriteOnceBlobs(MemoryBlobStore):
    """The memory store with the semantics of the real one: an object is written once and never replaced."""

    def __init__(self) -> None:
        super().__init__()
        self.puts: list[str] = []

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        raise AssertionError(f"an object was replaced: {key}")

    async def put_new(self, key: str, data: bytes, content_type: str) -> None:
        await super().put_new(key, data, content_type)
        self.puts.append(key)


@pytest.fixture
def blobs() -> WriteOnceBlobs:
    return WriteOnceBlobs()


@pytest.fixture
def stages() -> FakeStages:
    return FakeStages()


def profiles(name: str = PROFILE) -> ProfilesConfig:
    return ProfilesConfig(defaults={PDF: name})


def stage_lane(indexer_pool, blobs, stages: FakeStages, tmp_path: Path, name: str = PROFILE,
               client: StageClient | None = None) -> Worker:
    return Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                  kinds=("process_revision", "validate_profiles"),
                  stage_client=client or stages.client(tmp_path), profiles=profiles(name))


def queue_job(admin, revision_id: str, **payload: Any) -> None:
    admin.execute("INSERT INTO kh.index_jobs (kind, payload) VALUES ('process_revision', %s::jsonb)",
                  (json.dumps({"revision_id": revision_id, **payload}),))


def retry_now(admin) -> None:
    admin.execute("UPDATE kh.index_jobs SET run_after = now() WHERE state = 'failed'")


def recognitions(admin, doc: str) -> list[tuple]:
    return admin.execute(
        "SELECT state, attempt, result_id, native_sha256, artifacts, fingerprint, id FROM kh.recognitions"
        " WHERE document_id = %s ORDER BY attempt", (doc,)).fetchall()


def rendition_rows(admin, doc: str) -> list[tuple]:
    return admin.execute(
        "SELECT state, quality, recognition_id, derived_fingerprint, artifacts, derivation_id, id"
        " FROM kh.renditions WHERE document_id = %s ORDER BY created_at", (doc,)).fetchall()


def revision_state(admin, revision: str) -> str:
    return admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s", (revision,)).fetchone()[0]


def job_row(admin) -> tuple:
    return admin.execute(
        "SELECT state, attempts, last_error FROM kh.index_jobs WHERE kind = 'process_revision' ORDER BY id"
    ).fetchall()[-1]


async def run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path, data=b"%PDF-1.7 stages", **kw) -> dict:
    got = submit_pdf(admin, fresh_db, data, **kw)
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    return got


# --- the stages in order --------------------------------------------------------------------------


async def test_the_stages_run_in_order_and_publish(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    assert stages.counts["recognize"] == 1 and stages.counts["derive"] == 1
    ((state, attempt, result_id, native, artifacts, _fp, rec_id),) = recognitions(admin, doc)
    assert (state, attempt) == ("succeeded", 0) and result_id and native
    # the native document lies under its attempt (3.12)
    assert artifacts["document"]["key"] == f"derived/{doc}/recognitions/{rec_id}/native.json.gz"
    ((r_state, quality, r_rec, derived_fp, r_artifacts, derivation, r_id),) = rendition_rows(admin, doc)
    assert (r_state, quality["reasons"], str(r_rec)) == ("passed", [], str(rec_id)) and derived_fp
    assert derivation and quality["metrics"]["text_integrity"]["gate"] == 1
    for name in ("markdown", "chunks"):
        folder, leaf = r_artifacts[name]["key"].rsplit("/", 1)
        assert folder == f"derived/{doc}/renditions/{r_id}" and leaf[16] == "-"
    assert r_artifacts["document"] == artifacts["document"]  # shared, not copied
    assert revision_state(admin, got["revision_id"]) == "published"
    assert len(chunk_rows(admin, doc)) == 2
    assert await drain(main_lane(indexer_pool, blobs)) == 0


async def test_the_native_document_is_checked_on_each_read(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    ((_s, _a, _r, _n, artifacts, _f, _i),) = recognitions(admin, got["document_id"])
    blobs.tamper(artifacts["document"]["key"], b"forged")
    stages.derived_input["serializer"] = "triplets"  # a new derivation must read the stored document
    queue_job(admin, got["revision_id"])
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    state, _attempts, error = job_row(admin)
    assert state == "failed" and "BlobIntegrityError" in error
    assert stages.counts["derive"] == 1  # nothing forged was handed to the converter


# --- a crash after each stage continues with the next ---------------------------------------------


async def test_a_crash_after_recognition_continues_with_the_derivation(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, monkeypatch
):
    real = staged.ensure_rendition
    calls = {"n": 0}

    async def crash(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("crash after recognition")
        return await real(*a, **kw)

    monkeypatch.setattr(staged, "ensure_rendition", crash)
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    assert job_row(admin)[0] == "failed" and revision_state(admin, got["revision_id"]) == "pending"
    assert (stages.counts["recognize"], stages.counts["derive"]) == (1, 0)
    retry_now(admin)
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert (stages.counts["recognize"], stages.counts["derive"]) == (1, 1)  # only the open stage ran
    assert len(recognitions(admin, got["document_id"])) == 1
    assert revision_state(admin, got["revision_id"]) == "published"


async def test_a_crash_after_derivation_continues_with_the_build(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, monkeypatch
):
    real = staged.ensure_build
    calls = {"n": 0}

    async def crash(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("crash after derivation")
        return await real(*a, **kw)

    monkeypatch.setattr(staged, "ensure_build", crash)
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    assert job_row(admin)[0] == "failed" and revision_state(admin, got["revision_id"]) == "pending"
    assert admin.execute("SELECT count(*) FROM kh.index_builds").fetchone() == (0,)
    retry_now(admin)
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert (stages.counts["recognize"], stages.counts["derive"]) == (1, 1)
    assert admin.execute("SELECT state FROM kh.index_builds").fetchall() == [("active",)]
    assert revision_state(admin, got["revision_id"]) == "published"


async def test_a_crash_after_the_build_continues_with_the_decision(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, monkeypatch
):
    from knowledge_hub.processing import builds

    real = builds.rendition_ready
    calls = {"n": 0}

    async def crash(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("crash after the build")
        return await real(*a, **kw)

    monkeypatch.setattr(builds, "rendition_ready", crash)
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    assert admin.execute("SELECT state FROM kh.index_builds").fetchall() == [("ready",)]
    assert revision_state(admin, got["revision_id"]) == "pending"
    retry_now(admin)
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert (stages.counts["recognize"], stages.counts["derive"]) == (1, 1)
    assert admin.execute("SELECT count(*) FROM kh.index_builds").fetchone() == (1,)
    assert revision_state(admin, got["revision_id"]) == "published"


# --- a new serializer needs no recognition --------------------------------------------------------


async def test_a_changed_serializer_calls_recognize_zero_times(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    ((_s, _a, result_id, native, *_rest),) = recognitions(admin, doc)
    stages.derived_input["serializer"] = "triplets"
    queue_job(admin, got["revision_id"])
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert stages.counts["recognize"] == 1 and stages.counts["derive"] == 2
    again = recognitions(admin, doc)
    assert len(again) == 1 and again[0][2] == result_id and again[0][3] == native  # the hash is kept
    first, second = rendition_rows(admin, doc)
    assert first[2] == second[2] and first[3] != second[3]  # one recognition, two derived fingerprints
    assert first[5] != second[5]
    assert admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s",
                         (got["revision_id"],)).fetchone() == ("published",)


async def test_the_same_original_twice_converts_once(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    queue_job(admin, got["revision_id"])
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert (stages.counts["recognize"], stages.counts["derive"]) == (1, 1)
    assert len(recognitions(admin, got["document_id"])) == 1
    assert len(rendition_rows(admin, got["document_id"])) == 1


async def test_a_newer_original_during_a_run_is_converted_on_its_own(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    token = tmp_path / "hook.token"
    token.write_text(STAGE_TOKEN + "\n")
    inner = httpx.ASGITransport(app=stages.app)
    newer: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/recognize" and not newer:
            newer.update(submit_pdf(admin, fresh_db, b"%PDF-1.7 newer original"))
        return await inner.handle_async_request(request)

    client = StageClient("http://stages.test", token, transport=httpx.MockTransport(handler))
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 older original")
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path, client=client))
    assert newer["document_id"] == got["document_id"]
    rec = recognitions(admin, got["document_id"])
    # nothing of the older original is reused
    assert len({r[3] for r in rec}) == 2 and stages.counts["recognize"] == 2
    shas = {r[0] for r in admin.execute(
        "SELECT sha256 FROM kh.renditions WHERE document_id = %s", (got["document_id"],)).fetchall()}
    assert len(shas) == 2
    texts = [r[0] for r in chunk_rows(admin, got["document_id"])]
    newest = admin.execute("SELECT sha256 FROM kh.document_revisions WHERE id = %s",
                           (newer["revision_id"],)).fetchone()[0]
    assert texts and all(newest[:16] in t for t in texts)  # the text is the newer original's


# --- refusals of the converter --------------------------------------------------------------------


async def test_a_wrong_hash_fails_the_conversion_with_a_fixed_code(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    stages.script("recognize", "wrong_hash")
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    ((state, _a, result_id, native, artifacts, *_r),) = recognitions(admin, got["document_id"])
    assert (state, native, artifacts) == ("failed", None, {}) and result_id
    ((r_state, quality, _rec, _fp, r_artifacts, *_),) = rendition_rows(admin, got["document_id"])
    assert (r_state, quality["reasons"], r_artifacts) == ("failed", ["hash_mismatch"], {})
    assert blobs.puts == [] and revision_state(admin, got["revision_id"]) == "pending"


async def test_a_wrong_hash_of_the_derivation_fails_the_rendition(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    stages.script("derive", "wrong_hash")
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    assert [r[0] for r in recognitions(admin, got["document_id"])] == ["succeeded"]
    ((state, quality, *_),) = rendition_rows(admin, got["document_id"])
    assert (state, quality["reasons"]) == ("failed", ["hash_mismatch"])


async def test_a_chunk_above_the_token_budget_fails_with_token_budget(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    stages.derived_input["token_budget"] = 1
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    ((state, quality, *_),) = rendition_rows(admin, got["document_id"])
    assert (state, quality["reasons"]) == ("failed", ["token_budget"])


async def test_a_partial_recognition_gives_a_held_rendition(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    stages.script("recognize", "partial")
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    ((state, *_),) = recognitions(admin, got["document_id"])
    assert state == "partial"
    ((r_state, quality, *_),) = rendition_rows(admin, got["document_id"])
    assert (r_state, quality["reasons"]) == ("degraded", ["partial_recognition"])
    assert revision_state(admin, got["revision_id"]) == "pending"  # held for an approver
    assert chunk_rows(admin, got["document_id"]) == []


async def test_a_converter_without_v2_fails_the_job_and_changes_nothing(
    admin, fresh_db, policies, blobs, indexer_pool, tmp_path
):
    old = FakeStages(v2=False)
    got = await run(admin, fresh_db, blobs, indexer_pool, old, tmp_path)
    state, _attempts, error = job_row(admin)
    assert state == "failed" and "converter_too_old" in error
    assert recognitions(admin, got["document_id"]) == [] and rendition_rows(admin, got["document_id"]) == []
    assert revision_state(admin, got["revision_id"]) == "pending" and blobs.puts == []
    assert old.counts["recognize"] == old.counts["derive"] == 0


async def test_a_busy_stage_puts_the_job_back_without_an_attempt(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    stages.script("recognize", "busy")
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    assert job_row(admin)[:2] == ("queued", 0)
    assert recognitions(admin, got["document_id"]) == []  # the claim was dropped
    admin.execute("UPDATE kh.index_jobs SET run_after = now()")
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert revision_state(admin, got["revision_id"]) == "published"
    assert [r[1] for r in recognitions(admin, got["document_id"])] == [0]


# --- legacy-v1 ------------------------------------------------------------------------------------


async def test_legacy_v1_keeps_the_v1_call_and_its_rows(
    admin, fresh_db, policies, blobs, indexer_pool, stages, tmp_path
):
    converter = FakeConverter()
    worker = Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                    kinds=("process_revision",), converter=converter.client(), processing_config=CFG,
                    stage_client=stages.client(tmp_path), profiles=profiles("legacy-v1"))
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 legacy")
    await drain(worker)
    assert len(converter.calls) == 1 and sum(stages.counts.values()) == 0
    ((state, quality, *_),) = admin.execute(
        "SELECT state, quality FROM kh.renditions WHERE document_id = %s", (got["document_id"],)).fetchall()
    assert (state, quality["reasons"]) == ("passed", [])
    assert recognitions(admin, got["document_id"]) == []
    assert revision_state(admin, got["revision_id"]) == "published"
    rendition = admin.execute("SELECT recognition_id, derived_fingerprint FROM kh.renditions").fetchone()
    assert rendition == (None, None)


async def test_a_legacy_crash_after_the_first_object_then_other_bytes_succeeds(
    admin, fresh_db, policies, blobs, fake, indexer_pool, monkeypatch
):
    real_write = pr.write_artifact
    real_normalize = pr.normalize_response
    state = {"writes": 0, "converted": 0}

    async def crash_after_first(blobs_, key, data, content_type):
        state["writes"] += 1
        if state["writes"] == 2:
            raise RuntimeError("crash after the first object")
        return await real_write(blobs_, key, data, content_type)

    def other_bytes(resp):
        markdown, chunks = real_normalize(resp)
        state["converted"] += 1
        return (markdown + "\nsecond reading\n" if state["converted"] > 1 else markdown), chunks

    monkeypatch.setattr(pr, "write_artifact", crash_after_first)
    monkeypatch.setattr(pr, "normalize_response", other_bytes)
    worker = Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                    kinds=("process_revision",), converter=fake.client(), processing_config=CFG)
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 legacy crash")
    await drain(worker)
    assert job_row(admin)[0] == "failed" and len(blobs.puts) == 1
    retry_now(admin)
    await drain(worker)
    assert job_row(admin)[0] == "done" and revision_state(admin, got["revision_id"]) == "published"
    (artifacts,) = admin.execute("SELECT artifacts FROM kh.renditions WHERE document_id = %s",
                                 (got["document_id"],)).fetchone()
    markdown = blobs.objects[artifacts["markdown"]["key"]][0]
    assert b"second reading" in markdown  # the second reading won; the first object lies beside it, unused
    assert len(blobs.puts) == 4


# --- kh.profile_state and the job validate_profiles -----------------------------------------------


async def test_profile_state_holds_both_fingerprints_and_the_job_rewrites_it(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    worker = stage_lane(indexer_pool, blobs, stages, tmp_path)
    written = await worker.write_profile_state()
    assert written == len(worker.profile_names()) * 1  # the fake takes one format
    row = admin.execute(
        "SELECT problems, recognition_fingerprint, derived_fingerprint FROM kh.profile_state"
        " WHERE kind = 'profile' AND profile = %s AND content_type = %s", (PROFILE, PDF)).fetchone()
    assert row[0] == [] and len(row[1]) == 64 and len(row[2]) == 64
    assert admin.execute("SELECT count(*) FROM kh.profile_state WHERE kind = 'catalog'").fetchone() == (1,)
    stages.derived_input["serializer"] = "triplets"
    admin.execute("INSERT INTO kh.index_jobs (kind, payload) VALUES ('validate_profiles', '{}'::jsonb)")
    assert await drain(worker) == 1
    after = admin.execute(
        "SELECT recognition_fingerprint, derived_fingerprint FROM kh.profile_state"
        " WHERE kind = 'profile' AND profile = %s", (PROFILE,)).fetchone()
    assert after[0] == row[1] and after[1] != row[2]  # the serializer moves the derived fingerprint only


# --- kh reprocess --new-attempt -------------------------------------------------------------------


@pytest.fixture
def env(fresh_db, monkeypatch, tmp_path):
    config = tmp_path / "kh.yaml"
    config.write_text("admins: []\n")
    monkeypatch.setenv("KH_CONFIG_FILE", str(config))
    monkeypatch.setenv("KH_DB_HOST", str(fresh_db.sock))
    monkeypatch.setenv("KH_DB_PORT", "5432")
    monkeypatch.setenv("KH_DB_NAME", FRESH_DB)


async def test_reprocess_new_attempt_queues_for_the_named_document_only(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, env
):
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    other = submit_pdf(admin, fresh_db, b"%PDF-1.7 other doc", ref="drive:specs/other")
    admin.execute("DELETE FROM kh.index_jobs WHERE payload ->> 'revision_id' = %s", (other["revision_id"],))
    settings = load_settings()
    doc = uuid.UUID(got["document_id"])
    with pytest.raises(ValueError):
        await reprocess_cmd.reprocess(settings, None, new_attempt=True)  # no document named
    assert await reprocess_cmd.reprocess(settings, None, doc=doc, new_attempt=True, dry_run=True) == 1
    assert await reprocess_cmd.reprocess(settings, None, doc=doc, new_attempt=True) == 1
    payloads = [p for (p,) in admin.execute(
        "SELECT payload FROM kh.index_jobs WHERE kind = 'process_revision' AND state = 'queued'").fetchall()]
    assert payloads == [{"revision_id": got["revision_id"], "new_attempt": True, "reprocess": True}]
    stages.script("recognize", "other")
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    rec = recognitions(admin, got["document_id"])
    assert [r[0] for r in rec] == ["succeeded", "succeeded"] and rec[0][2] != rec[1][2]
    # the same job run again does not make a third attempt
    admin.execute("UPDATE kh.index_jobs SET state = 'queued', attempts = 0 WHERE state = 'done'"
                  " AND payload ? 'new_attempt'")
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert len(recognitions(admin, got["document_id"])) == 2
