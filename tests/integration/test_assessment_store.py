"""Assessments in the store (plan 163, 3.7 step 3, 3.9 and 3.18): one row per rendition, quality version and
compared native result; the text is sent as stored and never changes; a new version adds a row and calls
neither ``recognize`` nor ``derive``. The converter is the fake of contract v2, with an evidence route that
answers with the hashes of what it received.

Scenarios of openspec/changes/staged-document-processing/specs/document-indexing/spec.md: "Office document and
HTML", "Picture", "Inapplicable and not run" and "Existing assessments after the new check set"."""

from __future__ import annotations

import json
import uuid
from typing import Any

import psycopg
import pytest

from knowledge_hub.db.migrate import migrate
from knowledge_hub.processing import assessment as verdicts
from knowledge_hub.processing import stages as staged
from knowledge_hub.search.sql import ASSESSED_SQL
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_process_revision import chunk_rows, drain, submit_pdf
from tests.integration.test_process_revision import fake as _fake
from tests.integration.test_processing_repeat import doc_ref, kh, queued
from tests.integration.test_processing_repeat import kh_yaml as _kh_yaml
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
from tests.integration.test_promotion_eligibility import APPROVER, add_assessment, base, candidate, codes
from tests.integration.test_rendition_definers import policies as _policies
from tests.support import fake_stages as fs
from tests.support.fake_stages import FakeStages
from tests.support.processed import ensure_index_identity
from tests.support.seed import add_policy

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies
fake = _fake
kh_yaml = _kh_yaml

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


def required_rows(admin, version: int) -> dict[tuple[str, str], tuple[tuple[str, ...], dict[str, str]]]:
    rows = admin.execute(
        "SELECT content_type, pipeline, checks, not_applicable FROM kh.required_checks"
        " WHERE quality_version = %s",
        (version,),
    ).fetchall()
    return {(c, p): (tuple(checks), skipped) for c, p, checks, skipped in rows}


def test_applicable_checks_are_the_required_checks_of_the_database(admin, fresh_db):
    """The rows of the current quality version (2, migration 0043) are APPLICABLE and NOT_APPLICABLE."""
    assert verdicts.QUALITY_VERSION == 2
    rows = required_rows(admin, verdicts.QUALITY_VERSION)
    assert {k: checks for k, (checks, _) in rows.items()} == dict(verdicts.APPLICABLE)
    assert {k: skipped for k, (_, skipped) in rows.items()} == {
        k: dict(v) for k, v in verdicts.NOT_APPLICABLE.items()
    }
    assert admin.execute("SELECT max(quality_version) FROM kh.required_checks").fetchone()[0] == 2


def test_the_rows_of_version_1_stay_and_the_pdf_rows_are_unchanged(admin, fresh_db):
    first, second = required_rows(admin, 1), required_rows(admin, 2)
    assert set(first) == set(second) and all(skipped == {} for _, skipped in first.values())
    for pipeline in ("standard", "vlm"):
        assert second[(PDF, pipeline)][0] == first[(PDF, pipeline)][0]


@pytest.mark.parametrize(
    "not_applicable",
    ['{"table_header": "no_second_reading"}', '["cross_recognition"]', '"no_second_reading"'],
)
def test_a_check_is_never_both_required_and_not_applicable(admin, fresh_db, not_applicable):
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            "INSERT INTO kh.required_checks (quality_version, content_type, pipeline, checks, not_applicable)"
            " VALUES (9, 'x', 'y', ARRAY['table_header'], %s::jsonb)",
            (not_applicable,),
        )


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


async def test_a_busy_evidence_stage_stores_nothing_and_the_job_waits_for_it(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    """Review finding F11: a staged text is built only with its assessment. A busy evidence stage stores no
    row; the job goes back to the queue without using an attempt, and its next run assesses and publishes
    without recognizing or deriving again."""
    stages.script("evidence", "busy")
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    assert assessments(admin, got["document_id"]) == []  # not assessed; that word is never stored
    assert revision_state(admin, got["revision_id"]) == "pending"
    assert job_row(admin)[0] == "queued"
    assert admin.execute("SELECT count(*) FROM kh.index_builds").fetchone()[0] == 0
    counts = {k: stages.counts[k] for k in ("recognize", "derive")}
    admin.execute("UPDATE kh.index_jobs SET run_after = now()")
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert len(assessments(admin, got["document_id"])) == 1
    assert revision_state(admin, got["revision_id"]) == "published" and job_row(admin)[0] == "done"
    assert {k: stages.counts[k] for k in ("recognize", "derive")} == counts


async def test_an_evidence_stage_that_never_answers_ends_with_uncertain_on_the_last_attempt(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    """F11 stays bounded: a 5xx uses an attempt, and the last attempt stores ``evidence_unavailable`` so the
    job ends and publication follows the policy, as for a converter without the stage."""
    from knowledge_hub.indexer.worker import MAX_ATTEMPTS

    stages.script("evidence", *["down"] * MAX_ATTEMPTS)
    got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    assert assessments(admin, got["document_id"]) == [] and job_row(admin)[0] == "failed"
    lane = stage_lane(indexer_pool, blobs, stages, tmp_path)
    for _ in range(MAX_ATTEMPTS):
        admin.execute("UPDATE kh.index_jobs SET run_after = now() WHERE state = 'failed'")
        await drain(lane)
    (row,) = admin.execute(
        "SELECT a.outcome, a.checks::text FROM kh.assessments a JOIN kh.renditions r ON r.id = a.rendition_id"
        " WHERE r.document_id = %s", (got["document_id"],)).fetchall()
    assert row[0] == "uncertain" and "evidence_unavailable" in row[1]
    assert job_row(admin)[0] == "done" and revision_state(admin, got["revision_id"]) == "published"
    assert stages.counts["recognize"] == 1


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

    current = verdicts.QUALITY_VERSION
    monkeypatch.setattr(verdicts, "QUALITY_VERSION", current + 1)
    stages.findings["table_header"] = ["no_header"]
    second = await staged.ensure_assessment(deps, ctx, str(rendition_id))
    assert second.created is True and second.quality_version == current + 1 and second.outcome == "uncertain"
    rows = assessments(admin, doc)
    assert [r[1] for r in rows] == [current, current + 1] and [r[0] for r in rows] == ["clear", "uncertain"]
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


# --- quality version 2: the check set per format and pipeline (3.18) ----------------------------------

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PNG = "image/png"


async def assessed_before_0043(admin, fresh_db, blobs, indexer_pool, stages, tmp_path, monkeypatch,
                               data: bytes) -> dict:
    """A text published and assessed by a hub of quality version 1 (as before 0043): its only row is of
    version 1. Afterwards the hub is of the current version again."""
    with monkeypatch.context() as patch:
        patch.setattr(verdicts, "QUALITY_VERSION", 1)
        got = await run(admin, fresh_db, blobs, indexer_pool, stages, tmp_path, data)
    assert [r[1] for r in assessments(admin, got["document_id"])] == [1]
    return got


def ctx_for(admin, stages_client, indexer_pool, blobs, doc: str, content_type: str, pipeline: str):
    """The stage context of ``doc`` with the content type the hub stored for the original and the pipeline
    the profile resolved to."""
    deps, ctx = context(admin, stages_client, indexer_pool, blobs, doc)
    res = staged.Resolution(PROFILE, content_type, "fp", "dfp", 512, {"pipeline": pipeline})
    return deps, staged.StageCtx(ctx.document_id, ctx.sha256, ctx.blob_key, content_type, res)


@pytest.mark.parametrize(("content_type", "pipeline"), [(DOCX, "simple"), (PNG, "vlm")])
async def test_office_documents_and_pictures_reach_clear_with_the_fake_evidence(
    content_type, pipeline, admin, fresh_db, policies, blobs, indexer_pool, tmp_path, monkeypatch
):
    """Scenarios "Office document and HTML" and "Picture": the evidence stage is asked with the content type
    and the reading; every check of quality version 2 that applies runs and finds nothing, so the text is
    clear. A check that does not apply is neither required nor stored."""
    stages = FakeStages()  # the shared fake: it measures the applicable checks of the given content type
    got = await assessed_before_0043(admin, fresh_db, blobs, indexer_pool, stages, tmp_path, monkeypatch,
                                     data=f"%PDF-1.7 {content_type}".encode())
    doc = got["document_id"]
    deps, ctx = ctx_for(admin, stages.client(tmp_path), indexer_pool, blobs, doc, content_type, pipeline)
    (rendition_id,) = [r[6] for r in rendition_rows(admin, doc)]
    made = await staged.ensure_assessment(deps, ctx, str(rendition_id))
    assert made.created is True and (made.quality_version, made.outcome) == (2, "clear")
    manifest = [r["manifest"] for r in stages.requests if r["route"] == "evidence"][-1]
    assert manifest["content_type"] == content_type and manifest["reading"]["pipeline"] == pipeline
    (_old, (outcome, version, _c, _r, _d, _h, applicable, checks, *_)) = assessments(admin, doc)
    assert (outcome, version) == ("clear", 2)
    assert applicable == list(verdicts.applicable_checks(content_type, pipeline))
    assert [c["check"] for c in checks] == applicable and {c["outcome"] for c in checks} == {"pass"}
    skipped = verdicts.not_applicable_checks(content_type, pipeline)
    assert not set(skipped) & set(applicable) and set(skipped) | set(applicable) == set(ALL_CHECKS)


class NotApplicableStages(EvidenceStages):
    """Evidence that answers ``not_applicable`` with a reason for some checks (``Measurement.wire``)."""

    def __init__(self, answers: dict[str, str]) -> None:
        super().__init__()
        self.answers = answers

    async def _evidence(self, request, outcome):  # noqa: ANN001
        response = await super()._evidence(request, outcome)
        limits = fs.FrameLimits(1 << 20, 5, fs._BIG, fs._BIG)
        manifest, _ = fs.decode(bytes(response.body), limits, frozenset())
        for m in manifest["measurements"]:
            if m["check"] in self.answers:
                m["status"] = "not_applicable"
                m["items"] = [{"reason": self.answers[m["check"]], "page": None, "box": None, "numbers": []}]
        return self._reply(manifest, [])


@pytest.mark.parametrize(
    ("content_type", "pipeline", "answers"),
    [
        (DOCX, "simple", {"table_header": "grid_from_source"}),
        (DOCX, "simple", {"text_agreement": "source_kind_unsupported"}),
        (PNG, "standard", {"text_agreement": "ocr_not_independent"}),
        (PNG, "vlm", {"table_alignment": "no_ocr_words"}),
        (PDF, "standard", {"table_alignment": "no_ocr_words"}),
    ],
)
async def test_an_applicable_check_the_converter_calls_not_applicable_is_not_run(
    content_type, pipeline, answers, admin, fresh_db, policies, blobs, indexer_pool, tmp_path, monkeypatch
):
    """Scenario "Inapplicable and not run": only the fixed list of the quality version leaves a check out;
    the converter's not_applicable for an applicable check is stored as not run with its reason, and the
    text is uncertain with incomplete_checks, never clear."""
    stages = NotApplicableStages(answers)
    got = await assessed_before_0043(admin, fresh_db, blobs, indexer_pool, stages, tmp_path, monkeypatch,
                                     data=f"%PDF-1.7 {content_type} {pipeline} {sorted(answers)}".encode())
    doc = got["document_id"]
    deps, ctx = ctx_for(admin, stages.client(tmp_path), indexer_pool, blobs, doc, content_type, pipeline)
    (rendition_id,) = [r[6] for r in rendition_rows(admin, doc)]
    made = await staged.ensure_assessment(deps, ctx, str(rendition_id))
    assert (made.quality_version, made.outcome) == (2, "uncertain")
    (_old, (outcome, _v, _c, _r, _d, _h, applicable, checks, *_)) = assessments(admin, doc)
    assert outcome == "uncertain" and set(answers) <= set(applicable)
    assert applicable == list(verdicts.applicable_checks(content_type, pipeline))
    by = {c["check"]: c for c in checks}
    for check, reason in answers.items():
        assert (by[check]["outcome"], by[check]["reason"]) == ("not_run", reason)
    # no finding: the text is uncertain only because checks that apply did not run (incomplete_checks)
    assert {c["outcome"] for c in checks} == {"pass", "not_run"}


def read_assessment(admin, rendition) -> tuple:
    """The read of a rendition's assessment that searches and document reads use (search/sql.py)."""
    (_id, outcome, checks, _kind) = admin.execute(ASSESSED_SQL, {"renditions": [str(rendition)]}).fetchone()
    return outcome, [c["check"] for c in checks]


async def test_reassess_adds_a_row_of_version_2_without_recognition_or_derivation(
    admin, fresh_db, policies, blobs, indexer_pool, tmp_path, monkeypatch, kh_yaml, capsys
):
    """Scenario "Existing assessments after the new check set": the row of version 1 stays readable until
    a row of version 2 exists; ``kh processing reassess`` adds that row and calls neither recognize nor
    derive."""
    stages = EvidenceStages()
    stages.findings["table_header"] = ["header_missing"]
    got = await assessed_before_0043(admin, fresh_db, blobs, indexer_pool, stages, tmp_path, monkeypatch,
                                     data=b"%PDF-1.7 reassess")
    doc = got["document_id"]
    (rendition_id,) = [r[6] for r in rendition_rows(admin, doc)]
    (first,) = assessments(admin, doc)
    assert read_assessment(admin, rendition_id)[0] == "uncertain"
    before = (recognitions(admin, doc), rendition_rows(admin, doc), chunk_rows(admin, doc))
    counts = (stages.counts["recognize"], stages.counts["derive"], stages.counts["evidence"])

    stages.findings.clear()
    assert (await kh(capsys, "processing", "reassess", "--document", doc_ref(got)))[0] == 0
    assert queued(admin) == [{"revision_id": got["revision_id"], "start": "assess"}]
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    rows = assessments(admin, doc)
    assert [(r[0], r[1]) for r in rows] == [("uncertain", 1), ("clear", 2)] and rows[0] == first
    assert read_assessment(admin, rendition_id)[0] == "clear"  # the newest version is read
    assert (stages.counts["recognize"], stages.counts["derive"], stages.counts["evidence"]) == (
        counts[0], counts[1], counts[2] + 1)
    assert before == (recognitions(admin, doc), rendition_rows(admin, doc), chunk_rows(admin, doc))


UPGRADE_DB = "kh_upgrade_0043"
BEFORE = "0042_source_facts.sql"


@pytest.fixture
def before_0043(migrated_db):
    """``(world, dsn)``: an empty database migrated to 0042; the test fills it and migrates on."""
    with psycopg.connect(migrated_db.admin_dsn(), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {UPGRADE_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {UPGRADE_DB} OWNER kh_migrator")
    with psycopg.connect(migrated_db.admin_dsn(UPGRADE_DB), autocommit=True) as conn:
        conn.execute("CREATE EXTENSION vector")
    dsn = migrated_db.dsn("kh_migrator", UPGRADE_DB)
    migrate(dsn, stop_after=BEFORE)
    yield migrated_db, dsn
    with psycopg.connect(migrated_db.admin_dsn(), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {UPGRADE_DB} WITH (FORCE)")


def test_an_assessment_of_version_1_is_stale_after_0043_and_still_read(before_0043):
    """Scenario "Existing assessments after the new check set": a candidate whose assessment of version 1
    met every fixed condition before 0043 is evidence_stale after it, and the migration changes no
    assessment; the read still returns it. A row of version 2 makes it current again."""
    world, dsn = before_0043
    with psycopg.connect(world.admin_dsn(UPGRADE_DB), autocommit=True) as db:
        db.execute("INSERT INTO kh.groups (name) VALUES ('all') ON CONFLICT DO NOTHING")
        add_policy(db, "wf-all", "all", kind="document", content_types=[PDF])
        db.execute("INSERT INTO kh.approvers (audience, email) VALUES ('all', %s)", (APPROVER,))
        ensure_index_identity(db)
        c = candidate(db, base(db), quality_version=1)
        assert codes(db, c["rendition"]) == []
        stored = db.execute("SELECT * FROM kh.assessments ORDER BY id").fetchall()
        read = read_assessment(db, c["rendition"])
        assert read[0] == "clear"

        assert migrate(dsn) == [
            "0043_format_assessment.sql", "0044_expired_grants.sql", "0045_rollback_targets.sql",
            "0046_ingest_provenance.sql", "0047_publication_fixes.sql",
            "0048_form_facts_v2.sql",
        ]
        assert codes(db, c["rendition"]) == ["evidence_stale"]
        assert db.execute("SELECT * FROM kh.assessments ORDER BY id").fetchall() == stored
        assert read_assessment(db, c["rendition"]) == read

        add_assessment(db, c, checks=[
            {"check": n, "version": 1, "outcome": "pass", "reason": None, "locators": []}
            for n in verdicts.applicable_checks(PDF, "vlm")
        ], compared=c["native_result"], quality_version=2)
        assert codes(db, c["rendition"]) == []
