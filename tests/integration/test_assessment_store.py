"""Assessments in the store (plan 163, 3.7 step 3 and 3.9): one row per rendition, quality version and
compared native result; the text is sent as stored and never changes; a new version adds a row and calls
neither ``recognize`` nor ``derive``. The converter is the fake of contract v2, with an evidence route that
answers with the hashes of what it received."""

from __future__ import annotations

import json
import uuid
from typing import Any

import psycopg
import pytest

from knowledge_hub.processing import assessment as verdicts
from knowledge_hub.processing import stages as staged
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
    revision_state,
    stage_lane,
)
from tests.integration.test_rendition_definers import policies as _policies
from tests.support import fake_stages as fs
from tests.support.fake_stages import FakeStages

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies
fake = _fake

ALL_CHECKS = sorted(verdicts.CHECK_VERSIONS)


class EvidenceStages(FakeStages):
    """A fake whose evidence route answers with the hashes of the Markdown and chunk file it received and one
    measurement per known check; ``findings`` maps a check to the reasons it reports."""

    def __init__(self) -> None:
        super().__init__()
        self.findings: dict[str, list[str]] = {}
        self.seen: list[dict[str, Any]] = []

    async def _evidence(self, request, outcome):  # noqa: ANN001
        manifest, parts = await self._framed(
            request, "evidence", {"original", "markdown", "chunks", "native0", "native1"}
        )
        raw = fs.gunzip(parts["chunks"], fs._BIG)
        self.seen.append({"natives": manifest["natives"], "token_budget": manifest.get("token_budget"),
                          "parts": sorted(parts)})
        markdown_sha = "0" * 64 if outcome == "wrong_hash" else fs._sha(parts["markdown"])
        measurements = []
        for check in ALL_CHECKS:
            reasons = self.findings.get(check, [])
            items = [{"reason": r, "page": 2, "box": [1.0, 2.0, 3.0, 4.0], "numbers": [1.0]} for r in reasons]
            measurements.append({"check": check, "version": 1, "status": "uncertain" if items else "pass",
                                 "items": items})
        body = {"measurements": measurements, "markdown_sha256": markdown_sha, "chunks_sha256": fs._sha(raw)}
        return self._reply(body, [])


@pytest.fixture
def blobs() -> WriteOnceBlobs:
    return WriteOnceBlobs()


@pytest.fixture
def stages() -> EvidenceStages:
    return EvidenceStages()


async def run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path, data=b"%PDF-1.7 assess") -> dict:
    got = submit_pdf(admin, fresh_db, data)
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    return got


def assessments(admin, doc: str) -> list[tuple]:
    return admin.execute(
        "SELECT a.outcome, a.quality_version, a.compared_result_id, a.result_id, a.derivation_id,"
        " a.chunks_sha256, a.applicable, a.checks, a.id, a.rendition_id FROM kh.assessments a"
        " JOIN kh.renditions r ON r.id = a.rendition_id WHERE r.document_id = %s ORDER BY a.created_at, a.id",
        (doc,)).fetchall()


def context(admin, stages_client, indexer_pool, blobs, doc: str):
    blob_key, sha = admin.execute(
        "SELECT blob_key, sha256 FROM kh.document_revisions WHERE document_id = %s LIMIT 1", (doc,)
    ).fetchone()
    res = staged.Resolution(PROFILE, PDF, "fp", "dfp", 512, {"pipeline": "standard"})
    deps = staged.StageDeps(indexer_pool, blobs, stages_client, None)
    return deps, staged.StageCtx(doc, sha, blob_key, PDF, res)


# --- the list of checks is the one the database requires ------------------------------------------


def test_applicable_checks_are_the_required_checks_of_the_database(admin, fresh_db):
    rows = admin.execute(
        "SELECT content_type, pipeline, checks FROM kh.required_checks WHERE quality_version = %s",
        (verdicts.QUALITY_VERSION,),
    ).fetchall()
    assert {(c, p): tuple(checks) for c, p, checks in rows} == dict(verdicts.APPLICABLE)


# --- the stage runs between derive and build ------------------------------------------------------


async def test_the_assessment_is_stored_for_exactly_the_derived_text(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    ((outcome, version, compared, result_id, derivation, chunks_hash, applicable, checks, *_),) = assessments(
        admin, doc)
    ((_s, _a, rec_result, *_r),) = recognitions(admin, doc)
    ((_st, _q, _rec, _fp, artifacts, r_derivation, _rid),) = rendition_rows(admin, doc)
    assert (outcome, version, compared) == ("clear", verdicts.QUALITY_VERSION, None)
    assert result_id == rec_result and derivation == r_derivation
    assert chunks_hash == artifacts["chunks"]["sha256"]
    assert applicable == list(verdicts.applicable_checks(PDF, "standard"))
    assert [c["check"] for c in checks] == applicable and {c["outcome"] for c in checks} == {"pass"}
    # the evidence call carried the token budget, the original's reading only, and nothing else changed
    assert stages.seen == [{"natives": 1, "token_budget": 512,
                            "parts": ["chunks", "markdown", "native0", "original"]}]
    assert stages.counts["recognize"] == 1 and stages.counts["derive"] == 1
    assert revision_state(admin, got["revision_id"]) == "published"
    assert len(chunk_rows(admin, doc)) == 2


async def test_a_finding_of_the_converter_gives_uncertain_and_publication_follows_the_policy(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    stages.findings["derived_headings"] = ["headings_differ"]
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    ((outcome, *_rest, checks, _id, _rendition),) = assessments(admin, got["document_id"])
    assert outcome == "uncertain"
    hit = next(c for c in checks if c["check"] == "derived_headings")
    assert hit["outcome"] == "uncertain" and hit["locators"][0]["page"] == 2
    assert revision_state(admin, got["revision_id"]) == "published"


@pytest.mark.parametrize("outcome", ["gone", "wrong_hash"])
async def test_evidence_that_is_refused_is_uncertain_with_incomplete_checks(
    outcome, admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    """A refused answer and an answer that names other hashes are stored as no evidence; the text is built
    and published as before."""
    stages.script("evidence", outcome)
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    ((result, *_rest, checks, _id, _rendition),) = assessments(admin, got["document_id"])
    assert result == "uncertain" and {c["outcome"] for c in checks} == {"not_run"}
    expected = "evidence_rejected" if outcome == "gone" else "evidence_hash_mismatch"
    assert {c["reason"] for c in checks} == {expected}
    assert revision_state(admin, got["revision_id"]) == "published"
    assert admin.execute("SELECT count(*) FROM kh.index_builds").fetchone()[0] == 1


async def test_a_busy_evidence_stage_stores_nothing_and_does_not_hold_the_text(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    stages.script("evidence", "busy")
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    assert assessments(admin, got["document_id"]) == []  # not assessed; that word is never stored
    assert revision_state(admin, got["revision_id"]) == "published"
    assert job_row(admin)[0] == "done"


# --- a new version of the checks ------------------------------------------------------------------


async def test_a_new_version_adds_a_row_and_calls_neither_recognize_nor_derive(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, monkeypatch
):
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    (first,) = assessments(admin, doc)
    before = {k: stages.counts[k] for k in ("recognize", "derive", "evidence")}
    rows_before = (recognitions(admin, doc), rendition_rows(admin, doc), chunk_rows(admin, doc))
    deps, ctx = context(admin, stages.client(tmp_path), indexer_pool, blobs, doc)
    (rendition_id,) = [r[6] for r in rendition_rows(admin, doc)]

    again = await staged.ensure_assessment(deps, ctx, str(rendition_id))  # same version: no call, no row
    assert again.created is False and again.id == str(first[8])
    assert stages.counts["evidence"] == before["evidence"]

    monkeypatch.setattr(verdicts, "QUALITY_VERSION", verdicts.QUALITY_VERSION + 1)
    stages.findings["table_header"] = ["no_header"]
    second = await staged.ensure_assessment(deps, ctx, str(rendition_id))
    assert second.created is True and second.quality_version == 2 and second.outcome == "uncertain"
    rows = assessments(admin, doc)
    assert [r[1] for r in rows] == [1, 2] and [r[0] for r in rows] == ["clear", "uncertain"]
    assert rows[0] == first  # the old row stands beside the new one
    assert stages.counts["recognize"] == before["recognize"] and stages.counts["derive"] == before["derive"]
    assert stages.counts["evidence"] == before["evidence"] + 1
    assert rows_before == (recognitions(admin, doc), rendition_rows(admin, doc), chunk_rows(admin, doc))


async def test_a_second_derivation_has_no_assessment_until_it_was_checked_itself(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    stages.derived_input["serializer"] = "triplets"
    queue_job(admin, got["revision_id"])
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    rows = assessments(admin, doc)
    assert len(rows) == 2 and rows[0][9] != rows[1][9] and rows[0][4] != rows[1][4]
    assert stages.counts["recognize"] == 1


# --- a row belongs to one text --------------------------------------------------------------------


async def test_the_database_refuses_a_row_for_another_derivation(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    (row,) = assessments(admin, got["document_id"])
    foreign = (("derivation_id", "another"), ("result_id", "another"), ("chunks_sha256", "f" * 64))
    for column, other in foreign:
        values = {"derivation_id": row[4], "result_id": row[3], "chunks_sha256": row[5], column: other}
        with pytest.raises(psycopg.errors.CheckViolation):
            admin.execute(
                "INSERT INTO kh.assessments (id, rendition_id, recognition_id, result_id, derivation_id,"
                " chunks_sha256, quality_version, applicable, outcome)"
                " SELECT gen_random_uuid(), r.id, r.recognition_id, %s, %s, %s, 9, ARRAY['x'], 'clear'"
                " FROM kh.renditions r WHERE r.id = %s",
                (values["result_id"], values["derivation_id"], values["chunks_sha256"], row[9]),
            )


# --- an open candidate is assessed again against a new native result ------------------------------


def add_candidate(admin, doc: str) -> str:
    """An enhanced rendition of the same original that shares the native one's files."""
    sha, rec_id, artifacts, rec_artifacts, native_sha = admin.execute(
        "SELECT r.sha256, r.recognition_id, r.artifacts, c.artifacts, c.native_sha256"
        " FROM kh.renditions r JOIN kh.recognitions c ON c.id = r.recognition_id WHERE r.document_id = %s",
        (doc,)).fetchone()
    enhanced = str(uuid.uuid4())
    admin.execute(
        "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile, state,"
        " result_id, native_sha256, artifacts, finished_at)"
        " VALUES (%s, %s, %s, 'fp-enhanced', 0, 'enhanced', 'vlm', 'succeeded', 'res-enhanced', %s,"
        " %s::jsonb, now())", (enhanced, doc, sha, native_sha, json.dumps(rec_artifacts)))
    candidate = str(uuid.uuid4())
    admin.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, recognition_id,"
        " derivation_id, artifacts, quality, config)"
        " VALUES (%s, %s, %s, 'cfg-enhanced', 'docling', 'passed', %s, 'der-enhanced', %s::jsonb, %s::jsonb,"
        " %s::jsonb)",
        (candidate, doc, sha, enhanced, json.dumps(artifacts),
         json.dumps({"metrics": {"text_integrity": {}}}), json.dumps({"token_budget": 512})))
    return candidate


async def test_a_new_native_result_queues_a_new_assessment_of_an_open_candidate(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    candidate = add_candidate(admin, doc)
    deps, ctx = context(admin, stages.client(tmp_path), indexer_pool, blobs, doc)
    first = await staged.ensure_assessment(deps, ctx, candidate)
    natives = {r[2] for r in recognitions(admin, doc) if r[0] == "succeeded" and r[5] != "fp-enhanced"}
    (native_result,) = natives
    assert first.compared_result_id == native_result and stages.seen[-1]["natives"] == 2
    assert "cross_recognition" in verdicts.applicable_checks(PDF, "vlm")
    # a changed recognition input gives a new native result; the run that stores it assesses the candidate
    stages.recognition_input["pipeline"] = "standard-2"
    queue_job(admin, got["revision_id"])
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    rows = [r for r in assessments(admin, doc) if str(r[9]) == candidate]
    assert len(rows) == 2 and rows[0][2] == native_result and rows[1][2] not in (None, native_result)
    assert stages.counts["recognize"] == 2
    # nothing is assessed twice: a further run finds the rows it needs
    calls = stages.counts["evidence"]
    await staged.assess_open_candidates(deps, ctx)
    assert stages.counts["evidence"] == calls
