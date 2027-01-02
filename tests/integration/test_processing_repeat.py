"""kh processing rederive|reassess|reindex and kh reprocess --profile (plan 163, 3.7, re-running one stage).

A fake converter of contract v2 counts every route: ``rederive`` calls ``recognize`` zero times, ``reassess``
and ``reindex`` call neither ``recognize`` nor ``derive``, and the commands run through
``knowledge_hub.cli.main``.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
from starlette.responses import JSONResponse

from knowledge_hub import cli
from knowledge_hub.admin import reprocess_cmd
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.indexer import process_revision as pr
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.processing import assessment as verdicts
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_process_revision import chunk_rows, drain, submit_pdf
from tests.integration.test_process_revision import fake as _fake
from tests.integration.test_processing_stages import (
    PDF,
    PROFILE,
    WriteOnceBlobs,
    job_row,
    queue_job,
    recognitions,
    rendition_rows,
    stage_lane,
)
from tests.integration.test_rendition_definers import policies as _policies
from tests.support.fake_stages import FakeStages
from tests.support.pg import FRESH_DB
from tests.support.principals import KH_CONFIG

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies
fake = _fake
HIDDEN_TITLE = "Titkos-szerzodes-2014"


class OtherEmbedder(FakeEmbedder):
    model = "fake-2"


class PagesStages(FakeStages):
    """A converter whose resolver says that ``granite-full`` sends pages."""

    async def _resolve(self, request, outcome):  # noqa: ANN001
        answer = await super()._resolve(request, outcome)
        body = json.loads(answer.body)
        body["sends_pages"] = body["effective"].get("profile") == "granite-full"
        return JSONResponse(body)


@pytest.fixture
def blobs() -> WriteOnceBlobs:
    return WriteOnceBlobs()


@pytest.fixture
def stages() -> FakeStages:
    return PagesStages()


@pytest.fixture
def kh_yaml(fresh_db, monkeypatch, tmp_path) -> Path:
    config = tmp_path / "kh.yaml"
    config.write_text(f"admins: []\nprocessing:\n  defaults: {{{PDF}: {PROFILE}}}\n")
    monkeypatch.setenv("KH_CONFIG_FILE", str(config))
    monkeypatch.setenv("KH_DB_HOST", str(fresh_db.sock))
    monkeypatch.setenv("KH_DB_PORT", "5432")
    monkeypatch.setenv("KH_DB_NAME", FRESH_DB)
    return config


async def kh(capsys, *argv: str) -> tuple[int, str]:
    """A command through ``knowledge_hub.cli.main``, in a thread because it runs its own event loop."""
    capsys.readouterr()
    code = await asyncio.to_thread(cli.main, list(argv))
    return code, capsys.readouterr().out


async def published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path, data=b"%PDF-1.7 repeat") -> dict:
    got = submit_pdf(admin, fresh_db, data)
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert (stages.counts["recognize"], stages.counts["derive"]) == (1, 1)
    return got


def queued(admin) -> list[dict[str, Any]]:
    rows = admin.execute(
        "SELECT payload FROM kh.index_jobs WHERE kind = 'process_revision' AND state = 'queued' ORDER BY id"
    ).fetchall()
    return [p for (p,) in rows]


def doc_ref(got: dict) -> str:
    return f"doc:{got['document_id']}"


# --- rederive -------------------------------------------------------------------------------------


async def test_rederive_calls_recognize_zero_times(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, kh_yaml, capsys
):
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    stages.derived_input["serializer"] = "triplets"
    code, out = await kh(capsys, "processing", "rederive", "--document", doc_ref(got), "--dry-run")
    assert code == 0 and "selected 1, to queue 1" in out and out.rstrip().endswith("would queue 1")
    assert queued(admin) == []  # a dry run queues nothing
    code, out = await kh(capsys, "processing", "rederive", "--document", doc_ref(got))
    assert code == 0 and out.rstrip().endswith("queued 1")
    assert queued(admin) == [{"revision_id": got["revision_id"], "start": "derive"}]
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert stages.counts["recognize"] == 1 and stages.counts["derive"] == 2
    assert len(recognitions(admin, doc)) == 1
    first, second = rendition_rows(admin, doc)
    assert first[2] == second[2] and first[3] != second[3]  # one reading, two derivations
    assert job_row(admin)[0] == "done"


async def test_rederive_reads_a_registered_legacy_native_document_and_never_calls_recognize(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, kh_yaml, capsys
):
    """Plan 3.12: a backfilled ``legacy`` recognition is rechunked without OCR; its text is never clear."""
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    # the profile now reads the original differently: the native recognition no longer matches its fingerprint
    stages.recognition_input["pipeline"] = "other"
    admin.execute(
        "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile,"
        " effective, versions, state, pages, diagnostics, artifacts, native_sha256, result_id)"
        " SELECT gen_random_uuid(), document_id, sha256, 'legacy-fp', 0, 'legacy', 'legacy-v1', '{}'::jsonb,"
        " versions, 'succeeded', '[]'::jsonb, '{\"backfill\": \"0.13.1\"}'::jsonb, artifacts, native_sha256,"
        " 'legacy-result' FROM kh.recognitions WHERE document_id = %s", (doc,)
    )
    code, out = await kh(capsys, "processing", "rederive", "--document", doc_ref(got))
    assert code == 0 and out.rstrip().endswith("queued 1")
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert stages.counts["recognize"] == 1 and stages.counts["derive"] == 2  # zero recognize calls more
    assert job_row(admin)[0] == "done"
    rows = admin.execute(
        "SELECT c.kind, r.state, a.outcome FROM kh.renditions r"
        " JOIN kh.recognitions c ON c.id = r.recognition_id"
        " LEFT JOIN kh.assessments a ON a.rendition_id = r.id WHERE r.document_id = %s ORDER BY r.created_at",
        (doc,),
    ).fetchall()
    assert [r[0] for r in rows] == ["native", "legacy"]
    assert rows[1][2] == "uncertain"  # evidence it does not have: never clear
    (checks,) = admin.execute(
        "SELECT a.checks FROM kh.assessments a JOIN kh.renditions r ON r.id = a.rendition_id"
        " JOIN kh.recognitions c ON c.id = r.recognition_id WHERE r.document_id = %s AND c.kind = 'legacy'",
        (doc,)).fetchone()
    (recovery,) = [c for c in checks if c["check"] == "text_recovery"]
    assert (recovery["outcome"], recovery["reason"]) == ("unavailable", "legacy_recognition")
    assert admin.execute(
        "SELECT count(*) FROM kh.source_facts f JOIN kh.recognitions c ON c.id = f.recognition_id"
        " WHERE c.kind = 'legacy'").fetchone()[0] == 0


async def test_a_derive_job_without_a_stored_recognition_converts_nothing(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    stages.recognition_input["pipeline"] = "other"  # a reading of another fingerprint: none is stored
    queue_job(admin, got["revision_id"], start="derive")
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert (stages.counts["recognize"], stages.counts["derive"]) == (1, 1)
    assert len(recognitions(admin, got["document_id"])) == 1 and job_row(admin)[0] == "done"


# --- reassess -------------------------------------------------------------------------------------


def assessments(admin, doc: str) -> int:
    return admin.execute(
        "SELECT count(*) FROM kh.assessments a JOIN kh.renditions r ON r.id = a.rendition_id"
        " WHERE r.document_id = %s", (doc,)).fetchone()[0]


async def test_reassess_calls_neither_recognize_nor_derive(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, kh_yaml, capsys, monkeypatch
):
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc, chunks = got["document_id"], chunk_rows(admin, got["document_id"])
    assert stages.counts["evidence"] == 1 and assessments(admin, doc) == 1
    # the same quality version: the row exists, the converter is not asked
    assert (await kh(capsys, "processing", "reassess", "--document", doc_ref(got)))[0] == 0
    assert queued(admin) == [{"revision_id": got["revision_id"], "start": "assess"}]
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert stages.counts["evidence"] == 1 and assessments(admin, doc) == 1
    # a new quality version adds a row beside the old one
    monkeypatch.setattr(verdicts, "QUALITY_VERSION", verdicts.QUALITY_VERSION + 1)
    assert (await kh(capsys, "processing", "reassess", "--document", doc_ref(got)))[0] == 0
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert stages.counts["evidence"] == 2 and assessments(admin, doc) == 2
    assert (stages.counts["recognize"], stages.counts["derive"]) == (1, 1)
    assert chunk_rows(admin, doc) == chunks  # the text did not change


# --- reindex: New embedding without chunking ----------------------------------------------------------


async def test_a_new_embedding_model_is_applied_without_recognition_or_chunking(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, kh_yaml, capsys
):
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    before_calls = dict(stages.counts)
    before = chunk_rows(admin, doc)

    def models() -> set[str]:
        rows = admin.execute("SELECT embedding_model FROM kh.chunks WHERE document_id = %s", (doc,))
        return {m for (m,) in rows.fetchall()}

    assert models() == {"fake"}
    assert (await kh(capsys, "processing", "reindex", "--document", doc_ref(got)))[0] == 0
    assert queued(admin) == [{"revision_id": got["revision_id"], "start": "index"}]
    lane = Worker(indexer_pool, None, OtherEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                  kinds=("process_revision", "validate_profiles"), stage_client=stages.client(tmp_path))
    await drain(lane)
    assert dict(stages.counts) == before_calls  # no stage route was called at all
    assert models() == {"fake-2"}
    assert chunk_rows(admin, doc) == before  # the same chunks
    builds = admin.execute(
        "SELECT embedding_model, state FROM kh.index_builds WHERE document_id = %s ORDER BY created_at",
        (doc,)).fetchall()
    assert builds == [("fake", "retired"), ("fake-2", "active")]
    assert job_row(admin)[0] == "done"


async def test_the_embedding_needs_no_profile_but_the_other_stages_do(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, kh_yaml, capsys
):
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    kh_yaml.write_text("admins: []\n")  # no default profile any more: legacy-v1 for the commands
    for action, skipped in (("rederive", "legacy_v1 1"), ("reassess", "legacy_v1 1"), ("reindex", None)):
        code, out = await kh(capsys, "processing", action, "--document", doc_ref(got), "--dry-run")
        assert code == 0
        assert (skipped in out) if skipped else ("to queue 1" in out)


# --- --all and its digest ---------------------------------------------------------------------------


async def test_all_needs_the_digest_of_the_dry_run(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, kh_yaml, capsys
):
    await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    code, out = await kh(capsys, "processing", "reindex", "--all")
    assert code == 2 and "--all needs --dry-run first" in out
    code, out = await kh(capsys, "processing", "reindex", "--all", "--dry-run")
    digest = re.search(r"digest ([0-9a-f]{64})", out).group(1)
    assert code == 0 and "selected 1, to queue 1" in out and queued(admin) == []
    code, out = await kh(capsys, "processing", "reindex", "--all", "--confirm", "f" * 64)
    assert code == 2 and "run --dry-run again" in out and queued(admin) == []
    # another document joins: the digest of the first dry run no longer fits
    submit_pdf(admin, fresh_db, b"%PDF-1.7 second", ref="drive:specs/second")
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    code, out = await kh(capsys, "processing", "reindex", "--all", "--confirm", digest)
    assert code == 2 and queued(admin) == []
    code, out = await kh(capsys, "processing", "reindex", "--all", "--dry-run", "--json")
    numbers = json.loads(out)
    assert numbers["to_queue"] == 2 and numbers["digest"] != digest
    code, out = await kh(capsys, "processing", "reindex", "--all", "--limit", "1", "--confirm",
                         numbers["digest"])
    assert code == 2  # the limit changes the selection, so the digest no longer fits
    code, out = await kh(capsys, "processing", "reindex", "--all", "--confirm", numbers["digest"])
    assert code == 0 and out.rstrip().endswith("queued 2") and len(queued(admin)) == 2


async def test_a_group_selection_and_the_limit(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, kh_yaml, capsys
):
    await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    submit_pdf(admin, fresh_db, b"%PDF-1.7 second", ref="drive:specs/second")
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    code, out = await kh(capsys, "processing", "reassess", "--group", "nobody")
    assert (code, out.strip()) == (1, "processing: unknown group nobody")
    code, out = await kh(capsys, "processing", "reassess", "--group", "all", "--limit", "1")
    assert code == 0 and "selected 2, to queue 1, skipped 1 (over_limit 1)" in out
    assert len(queued(admin)) == 1
    # a job that waits is not queued twice
    code, out = await kh(capsys, "processing", "reassess", "--group", "all")
    assert "to queue 1" in out and "already_queued 1" in out


async def test_the_content_of_a_local_only_group_is_not_printed(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, kh_yaml, capsys
):
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    admin.execute("UPDATE kh.documents SET title = %s WHERE id = %s", (HIDDEN_TITLE, got["document_id"]))
    admin.execute("UPDATE kh.groups SET local_only = true WHERE name = 'all'")
    seen = ""
    for action in ("rederive", "reassess", "reindex"):
        for flags in (["--group", "all"], ["--all"], ["--document", doc_ref(got)]):
            for mode in (["--dry-run"], ["--dry-run", "--json"]):
                code, out = await kh(capsys, "processing", action, *flags, *mode)
                assert code == 0 and "selected 1" in out.replace('"selected": 1', "selected 1")
                seen += out
    for leaked in (HIDDEN_TITLE, got["document_id"], "specs", "drive:"):
        assert leaked not in seen


# --- the job's start stage ------------------------------------------------------------------------------


async def test_a_job_with_an_unknown_start_stage_is_refused(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    with pytest.raises(ValueError, match="unknown start stage"):
        await pr.process_revision(indexer_pool, blobs, None, None,
                                  {"revision_id": got["revision_id"], "start": "recognize"})


# --- kh reprocess --profile ---------------------------------------------------------------------------


async def test_reprocess_profile_queues_one_native_run_with_that_profile(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, kh_yaml, capsys, monkeypatch
):
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    monkeypatch.setattr(reprocess_cmd, "make_stage_client", lambda settings: stages.client(tmp_path))
    argv = ("reprocess", "--doc", doc_ref(got), "--profile", "native-standard")
    assert await kh(capsys, *argv, "--dry-run") == (0, "would queue 1\n")
    assert queued(admin) == []
    assert await kh(capsys, *argv) == (0, "queued 1\n")
    assert queued(admin) == [{"revision_id": got["revision_id"], "profile": "native-standard"}]
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert (stages.counts["recognize"], stages.counts["derive"]) == (2, 2)  # this profile's own reading
    profiles = [p for (p,) in admin.execute(
        "SELECT profile FROM kh.recognitions WHERE document_id = %s ORDER BY created_at",
        (got["document_id"],)).fetchall()]
    assert profiles == [PROFILE, "native-standard"]
    assert admin.execute("SELECT count(*) FROM kh.enhancements").fetchone()[0] == 0  # never enhanced


async def test_reprocess_refuses_a_profile_that_sends_pages(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, kh_yaml, capsys, monkeypatch
):
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    monkeypatch.setattr(reprocess_cmd, "make_stage_client", lambda settings: stages.client(tmp_path))
    code, out = await kh(capsys, "reprocess", "--doc", doc_ref(got), "--profile", "granite-full")
    assert code == 2 and "sends_pages_needs_enhancement" in out and queued(admin) == []
    code, out = await kh(capsys, "reprocess", "--doc", doc_ref(got), "--profile", "nope")
    assert code == 2 and "unknown profile" in out and queued(admin) == []
    code, out = await kh(capsys, "reprocess", "--doc", doc_ref(got), "--profile", "native-standard",
                         "--retry-failed")
    assert code == 2 and "excludes" in out and queued(admin) == []


async def test_the_job_refuses_a_profile_that_sends_pages_again(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    queue_job(admin, got["revision_id"], profile="granite-full")
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    state, _attempts, error = job_row(admin)
    assert state != "done" and "sends_pages_needs_enhancement" in (error or "")
    assert (stages.counts["recognize"], stages.counts["derive"]) == (1, 1)  # nothing was sent
