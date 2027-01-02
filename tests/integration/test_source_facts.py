"""Migration 0042 and the hub: the source facts of the further conditions (plan 163, 3.17, 3.3 and 3.9).

Scenarios of openspec/changes/staged-document-processing/specs/document-enhancement/spec.md:
"Text layer of every page", "No form controls", "Facts bound to one result" and "Results without facts".
kh.auto_eligibility is called as the superuser (no role may execute it); the facts are written as the
superuser for the rules of the table, and by ``ensure_assessment`` through the fake converter of contract v2
for the collection. All data is synthetic.
"""

from __future__ import annotations

import json

import psycopg
import pytest
from psycopg import errors
from starlette.responses import JSONResponse

from knowledge_hub.processing import assessment as verdicts
from knowledge_hub.processing import stages as staged
from tests.integration.test_assessment_store import context
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_process_revision import chunk_rows, drain
from tests.integration.test_process_revision import fake as _fake
from tests.integration.test_processing_repeat import doc_ref, kh, published, queued
from tests.integration.test_processing_repeat import kh_yaml as _kh_yaml
from tests.integration.test_processing_stages import WriteOnceBlobs, recognitions, rendition_rows, stage_lane
from tests.integration.test_promotion_eligibility import FIXED, add_recognition, base, candidate, codes
from tests.integration.test_promotion_eligibility import db as _db
from tests.integration.test_rendition_definers import policies as _policies
from tests.support import fake_stages as fs
from tests.support.fake_stages import FakeStages
from tests.support.pg import FRESH_DB

pytestmark = pytest.mark.integration
admin = _admin
fake = _fake
policies = _policies
kh_yaml = _kh_yaml
db = _db

FACTS = ("source_text_layer", "no_form_controls")
ROLES = ("kh_app", "kh_indexer", "kh_review", "kh_bi")
TABLES = ("kh.source_facts", "kh.fact_versions")


def add_fact(db, rec: str, fact: str, state: str = "confirmed", *, version: int | None = None, **over):
    """A source fact of the recognition ``rec``, bound to its own document, result and original unless
    ``over`` names another document_id, result_id or sha256."""
    doc, result, original = db.execute(
        "SELECT document_id, result_id, sha256 FROM kh.recognitions WHERE id = %s", (rec,)
    ).fetchone()
    row = {"document_id": doc, "result_id": result, "sha256": original, **over}
    if version is None:
        version = verdicts.FACT_VERSIONS.get(fact, 1)
    db.execute(
        "INSERT INTO kh.source_facts (document_id, recognition_id, result_id, sha256, fact, version, state,"
        " reason, pages, numbers) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, '[]', '[]')",
        (
            row["document_id"],
            rec,
            row["result_id"],
            row["sha256"],
            fact,
            version,
            state,
            None if state == "confirmed" else "no_text_layer",
        ),
    )


def refused(db, fn, *args, **kw) -> str | None:
    """The SQLSTATE that ``fn`` fails with in a savepoint, or None."""
    try:
        with db.transaction():
            fn(db, *args, **kw)
    except psycopg.Error as exc:
        return exc.sqlstate
    return None


def set_requires(db, requires: list[str], policy: str = "wf-all") -> None:
    db.execute(
        "UPDATE kh.policies SET promotion = 'auto', enhancement = 'automatic', auto_requires = %s"
        " WHERE name = %s",
        (requires, policy),
    )


def facts_of(db, doc: str) -> list[tuple]:
    return db.execute(
        "SELECT fact, version, state, result_id, sha256, recognition_id FROM kh.source_facts"
        " WHERE document_id = %s ORDER BY fact",
        (doc,),
    ).fetchall()


# --------------------------------------------------------------------------- the versions


def test_the_fact_versions_of_the_hub_are_those_of_the_database(db):
    rows = db.execute("SELECT fact, version FROM kh.fact_versions").fetchall()
    assert dict(rows) == dict(verdicts.FACT_VERSIONS)
    assert set(verdicts.FACT_STATES) == {"confirmed", "disproven", "unknown", "not_applicable"}


# --------------------------------------------------------------------------- the guard


def test_a_fact_cannot_change(db):
    c = candidate(db, base(db))
    add_fact(db, c["rec"], "source_text_layer")
    assert (
        refused(
            db,
            lambda d: d.execute(
                "UPDATE kh.source_facts SET state = 'disproven' WHERE recognition_id = %s", (c["rec"],)
            ),
        )
        == "23514"
    )
    assert (
        refused(db, lambda d: d.execute("DELETE FROM kh.source_facts WHERE recognition_id = %s", (c["rec"],)))
        == "23514"
    )


def test_a_fact_of_another_document_result_or_original_is_refused(db):
    c = candidate(db, base(db))
    other = base(db)
    assert refused(db, add_fact, c["rec"], "source_text_layer", document_id=other["doc"]) == "23514"
    assert refused(db, add_fact, c["rec"], "source_text_layer", result_id="res-another") == "23514"
    assert refused(db, add_fact, c["rec"], "source_text_layer", sha256="f" * 64) == "23514"
    assert refused(db, add_fact, c["rec"], "source_text_layer") is None  # its own binding is taken


def test_a_fact_of_an_unfinished_recognition_or_an_unknown_fact_or_version_is_refused(db):
    b = base(db)
    failed = add_recognition(
        db,
        b["doc"],
        b["original"],
        kind="native",
        fingerprint="fp-x",
        attempt=1,
        state="failed",
        result="res-failed",
    )
    partial = add_recognition(
        db,
        b["doc"],
        b["original"],
        kind="native",
        fingerprint="fp-x",
        attempt=2,
        state="partial",
        result="res-partial",
    )
    assert refused(db, add_fact, failed, "source_text_layer") == "23514"
    assert refused(db, add_fact, partial, "source_text_layer") is None
    assert refused(db, add_fact, b["native"], "no_such_fact", version=1) == "23514"
    assert refused(db, add_fact, b["native"], "no_form_controls", version=3) == "23514"
    # version 1 is no longer current since 0046 (IR06)
    assert refused(db, add_fact, b["native"], "no_form_controls", version=1) == "23514"
    # an old version: the current one moved on (a migration would do it)
    db.execute("UPDATE kh.fact_versions SET version = 3 WHERE fact = 'no_form_controls'")
    assert refused(db, add_fact, b["native"], "no_form_controls", version=2) == "23514"
    assert refused(db, add_fact, b["native"], "no_form_controls", version=3) is None


def test_a_fact_goes_with_its_recognition(db):
    b = base(db)
    add_fact(db, b["native"], "source_text_layer")
    db.execute("DELETE FROM kh.recognitions WHERE id = %s", (b["native"],))
    assert facts_of(db, b["doc"]) == []


@pytest.mark.parametrize("purge", ["administrator", "retention"])
def test_a_fact_goes_with_a_purge(db, purge):
    c = candidate(db, base(db))
    for fact in FACTS:
        add_fact(db, c["rec"], fact)
        add_fact(db, c["native"], fact)
    db.execute(
        "UPDATE kh.documents SET state = 'withdrawn', withdrawn_at = now() - interval '30 days'"
        " WHERE id = %s",
        (c["doc"],),
    )
    if purge == "administrator":
        assert (
            db.execute("SELECT kh.admin_purge_documents(ARRAY[%s]::uuid[])", (c["doc"],)).fetchone()[0] == 1
        )
    else:
        db.execute("SELECT * FROM kh.documents_purge(1)").fetchall()
    assert facts_of(db, c["doc"]) == []


# --------------------------------------------------------------------------- rights


def app_conn(cluster, audiences: str):
    conn = psycopg.connect(cluster.dsn("kh_app", FRESH_DB))
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false),"
        " set_config('kh.principal_type', 'claude_client', false),"
        " set_config('kh.sub', 'u:reader@example.test', false)",
        (audiences,),
    )
    return conn


def test_kh_app_sees_the_facts_of_the_active_rendition_only(fresh_db, db):
    c = candidate(db, base(db))
    hidden = candidate(db, base(db, audience="hr"))
    for x in (c, hidden):
        for fact in FACTS:
            add_fact(db, x["rec"], fact)
            add_fact(db, x["native"], fact)  # the native result is not the active text
        db.execute("UPDATE kh.documents SET active_rendition = %s WHERE id = %s", (x["rendition"], x["doc"]))
    db.commit()
    with app_conn(fresh_db, "all") as conn:
        rows = conn.execute(
            "SELECT document_id::text, result_id, fact FROM kh.source_facts ORDER BY fact"
        ).fetchall()
        assert rows == [(c["doc"], "res-enh", "no_form_controls"), (c["doc"], "res-enh", "source_text_layer")]
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("SELECT * FROM kh.fact_versions")
    # another active text: the facts of the old one are no longer read
    db.execute("UPDATE kh.documents SET active_rendition = NULL WHERE id = %s", (c["doc"],))
    db.commit()
    with app_conn(fresh_db, "all,hr") as conn:
        rows = conn.execute("SELECT DISTINCT document_id::text FROM kh.source_facts").fetchall()
        assert rows == [(hidden["doc"],)]


def test_the_rights_on_the_tables(db):
    for table in TABLES:
        for role in ("kh_bi", "kh_review"):
            for right in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
                assert (
                    db.execute("SELECT has_table_privilege(%s, %s, %s)", (role, table, right)).fetchone()[0]
                    is False
                ), (table, role, right)
        acl = db.execute("SELECT relacl::text FROM pg_class WHERE oid = %s::regclass", (table,)).fetchone()[0]
        assert acl is not None and "{=" not in acl and ",=" not in acl, table  # nothing for PUBLIC
        forced = db.execute(
            "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid = %s::regclass", (table,)
        ).fetchone()[0]
        assert forced is True, table
    grants = {
        (role, table, right): db.execute(
            "SELECT has_table_privilege(%s, %s, %s)", (role, table, right)
        ).fetchone()[0]
        for role in ("kh_indexer", "kh_app")
        for table in TABLES
        for right in ("SELECT", "INSERT", "UPDATE", "DELETE")
    }
    assert {k for k, v in grants.items() if v} == {
        ("kh_indexer", "kh.source_facts", "SELECT"),
        ("kh_indexer", "kh.source_facts", "INSERT"),
        ("kh_indexer", "kh.fact_versions", "SELECT"),
        ("kh_app", "kh.source_facts", "SELECT"),
    }


def test_no_role_may_execute_auto_eligibility_or_the_guard(db):
    for fn in ("auto_eligibility", "source_facts_guard"):
        for role in ROLES:
            got = db.execute(
                "SELECT bool_or(has_function_privilege(%s, p.oid, 'EXECUTE')) FROM pg_proc p"
                " WHERE p.pronamespace = 'kh'::regnamespace AND p.proname = %s",
                (role, fn),
            ).fetchone()[0]
            assert got is False, (fn, role)
        acl = db.execute(
            "SELECT proacl::text FROM pg_proc WHERE pronamespace = 'kh'::regnamespace AND proname = %s", (fn,)
        ).fetchone()[0]
        assert acl is not None and "{=X" not in acl and ",=X" not in acl, fn


# --------------------------------------------------------------------------- eligibility

REQUIRES = [["source_text_layer"], ["no_form_controls"], ["source_text_layer", "no_form_controls"]]


def confirmed(db, rec: str) -> None:
    for fact in FACTS:
        add_fact(db, rec, fact)


@pytest.mark.parametrize("requires", REQUIRES, ids=["text_layer", "form_controls", "both"])
def test_confirmed_facts_meet_the_further_conditions(db, requires):
    """Scenarios "Text layer of every page" and "No form controls": confirmed facts of the current version
    for exactly this document, result and original, and every fixed condition met."""
    c = candidate(db, base(db))
    set_requires(db, requires)
    assert codes(db, c["rendition"]) == requires
    confirmed(db, c["rec"])
    assert codes(db, c["rendition"]) == []
    # the fixed codes stay: a candidate whose recognition is incomplete keeps its code with the facts
    incomplete = candidate(db, base(db), rec_state="partial")
    confirmed(db, incomplete["rec"])
    assert codes(db, incomplete["rendition"]) == ["recognition_incomplete"]


def _state(db, c, name, state):
    for fact in FACTS:
        add_fact(db, c["rec"], fact, "confirmed" if fact != name else state)


def _no_row(db, c, name):
    for fact in FACTS:
        if fact != name:
            add_fact(db, c["rec"], fact)


def _another_attempt(db, c, name):
    _no_row(db, c, name)
    other = add_recognition(
        db,
        c["doc"],
        c["original"],
        kind="enhanced",
        fingerprint="fp-vlm",
        attempt=1,
        result="res-enh-attempt-1",
        effective={"pipeline": "vlm"},
    )
    add_fact(db, other, name)


def _another_document(db, c, name):
    _no_row(db, c, name)
    twin = candidate(db, base(db, original=c["original"]))  # the same original and result in another document
    assert twin["original"] == c["original"]
    add_fact(db, twin["rec"], name)


def _old_version(db, c, name):
    confirmed(db, c["rec"])
    db.execute("UPDATE kh.fact_versions SET version = version + 1 WHERE fact = %s", (name,))


CASES = {
    "disproven": lambda db, c, n: _state(db, c, n, "disproven"),
    "unknown": lambda db, c, n: _state(db, c, n, "unknown"),
    "not_applicable": lambda db, c, n: _state(db, c, n, "not_applicable"),
    "no_row": _no_row,
    "another_attempt": _another_attempt,
    "another_document": _another_document,
    "old_version": _old_version,
}


@pytest.mark.parametrize("name", FACTS)
@pytest.mark.parametrize("case", sorted(CASES))
def test_anything_but_a_confirmed_fact_of_this_result_leaves_exactly_the_name(db, case, name):
    """Scenario "Facts bound to one result": only the fact that is not confirmed for this document, result,
    original and current version is reported, under its own name, for every requirement list."""
    c = candidate(db, base(db))
    CASES[case](db, c, name)
    for requires in REQUIRES:
        set_requires(db, requires)
        assert codes(db, c["rendition"]) == ([name] if name in requires else []), (case, requires)
    # the fixed codes stay in every answer
    db.execute("UPDATE kh.policies SET verification = 'required' WHERE name = 'wf-all'")
    set_requires(db, list(FACTS))
    got = codes(db, c["rendition"])
    assert got == ["verification_required", name] and set(got) - {name} <= set(FIXED)


def test_a_rendition_without_a_recognition_is_unmet(db):
    c = candidate(db, base(db))
    confirmed(db, c["rec"])
    set_requires(db, list(FACTS))
    db.execute("ALTER TABLE kh.renditions DISABLE TRIGGER USER")
    try:
        db.execute("UPDATE kh.renditions SET recognition_id = NULL WHERE id = %s", (c["rendition"],))
    finally:
        db.execute("ALTER TABLE kh.renditions ENABLE TRIGGER USER")
    assert codes(db, c["rendition"])[-2:] == list(FACTS)


# --------------------------------------------------------------------------- collection by the hub


@pytest.fixture
def blobs() -> WriteOnceBlobs:
    return WriteOnceBlobs()


@pytest.fixture
def stages() -> FakeStages:
    return FakeStages()


def eligibility(admin, doc: str) -> list[str]:
    (rendition,) = [r[6] for r in rendition_rows(admin, doc)]
    return admin.execute("SELECT kh.auto_eligibility(%s)", (rendition,)).fetchone()[0]


def assessment_ids(admin, doc: str) -> list[str]:
    return [
        r[0]
        for r in admin.execute(
            "SELECT a.id FROM kh.assessments a JOIN kh.renditions r ON r.id = a.rendition_id"
            " WHERE r.document_id = %s ORDER BY a.created_at",
            (doc,),
        ).fetchall()
    ]


async def test_the_facts_are_stored_with_the_assessment_bound_to_the_result(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    stages.facts = [
        fs.fact("source_text_layer"),
        fs.fact("no_form_controls", "unknown", reason="pictures_present"),
        fs.fact("source_text_layer", version=2),
        fs.fact("recognitions_agree"),
    ]
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    ((_s, _a, result, *_r),) = recognitions(admin, doc)
    (rec_id,) = {r[5] for r in facts_of(admin, doc)}
    rows = [r[:5] for r in facts_of(admin, doc)]
    sha = admin.execute(
        "SELECT sha256 FROM kh.document_revisions WHERE id = %s", (got["revision_id"],)
    ).fetchone()[0]
    # only the names and versions of FACT_VERSIONS, bound to the rendition's recognition, result and original
    assert rows == [
        ("no_form_controls", 2, "unknown", result, sha),
        ("source_text_layer", 1, "confirmed", result, sha),
    ]
    assert str(rec_id) == str(rendition_rows(admin, doc)[0][2])
    # the evidence call named the content type and how the original was read
    (manifest,) = [r["manifest"] for r in stages.requests if r["route"] == "evidence"]
    assert manifest["content_type"] == "application/pdf"
    assert manifest["reading"] == {"pipeline": "standard", "ocr_engine": None}
    # a further run finds the row and both facts: no converter call
    deps, ctx = context(admin, stages.client(tmp_path), indexer_pool, blobs, doc)
    again = await staged.ensure_assessment(deps, ctx, str(rendition_rows(admin, doc)[0][6]))
    assert again.created is False and stages.counts["evidence"] == 1


async def test_a_rendition_assessed_without_facts_is_unmet_until_reassess(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path, kh_yaml, capsys
):
    """Scenario "Results without facts": an assessment row without a fact (as every rendition assessed before
    0042) leaves both conditions unmet; ``kh processing reassess`` stores the facts without a new recognition,
    derivation or assessment row."""
    stages.facts = []
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    policy = admin.execute("SELECT policy FROM kh.documents WHERE id = %s", (doc,)).fetchone()[0]
    set_requires(admin, list(FACTS), policy)
    before = (
        recognitions(admin, doc),
        rendition_rows(admin, doc),
        chunk_rows(admin, doc),
        assessment_ids(admin, doc),
    )
    assert len(before[3]) == 1 and facts_of(admin, doc) == []
    assert eligibility(admin, doc)[-2:] == list(FACTS)

    stages.facts = fs.confirmed_facts()
    assert (await kh(capsys, "processing", "reassess", "--document", doc_ref(got)))[0] == 0
    assert queued(admin) == [{"revision_id": got["revision_id"], "start": "assess"}]
    await drain(stage_lane(indexer_pool, blobs, stages, tmp_path))
    assert [(r[0], r[2]) for r in facts_of(admin, doc)] == [
        ("no_form_controls", "confirmed"),
        ("source_text_layer", "confirmed"),
    ]
    assert not set(FACTS) & set(eligibility(admin, doc))
    after = (
        recognitions(admin, doc),
        rendition_rows(admin, doc),
        chunk_rows(admin, doc),
        assessment_ids(admin, doc),
    )
    assert after == before
    assert (stages.counts["recognize"], stages.counts["derive"], stages.counts["evidence"]) == (1, 1, 2)


@pytest.mark.parametrize("outcome", ["busy", "gone", "wrong_hash"])
async def test_evidence_that_is_not_available_stores_no_fact(
    outcome, admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    """A busy or refused stage and an answer about other hashes store no fact, on the first assessment and
    beside an assessment row that exists."""
    stages.script("evidence", outcome)
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    assert facts_of(admin, doc) == []
    rows = assessment_ids(admin, doc)
    assert len(rows) == (0 if outcome == "busy" else 1)
    if outcome == "busy":
        return
    deps, ctx = context(admin, stages.client(tmp_path), indexer_pool, blobs, doc)
    stages.script("evidence", outcome)
    kept = await staged.ensure_assessment(deps, ctx, str(rendition_rows(admin, doc)[0][6]))
    assert kept.id == str(rows[0]) and kept.created is False
    assert facts_of(admin, doc) == [] and assessment_ids(admin, doc) == rows
    assert stages.counts["evidence"] == 2


async def test_an_unavailable_stage_beside_an_existing_row_keeps_the_row(
    admin, fresh_db, policies, blobs, stages, indexer_pool, tmp_path
):
    stages.facts = []
    got = await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    doc = got["document_id"]
    (row,) = assessment_ids(admin, doc)
    deps, ctx = context(admin, stages.client(tmp_path), indexer_pool, blobs, doc)
    stages.facts = fs.confirmed_facts()
    stages.script("evidence", "busy")
    kept = await staged.ensure_assessment(deps, ctx, str(rendition_rows(admin, doc)[0][6]))
    assert kept.id == str(row) and facts_of(admin, doc) == []
    # once the stage answers, only the facts are added
    added = await staged.ensure_assessment(deps, ctx, str(rendition_rows(admin, doc)[0][6]))
    assert added.id == str(row) and added.created is False and len(facts_of(admin, doc)) == 2
    assert assessment_ids(admin, doc) == [row]


class OcrStages(FakeStages):
    """A converter whose resolver reports a Tesseract OCR in the effective configuration."""

    async def _resolve(self, request, outcome):  # noqa: ANN001
        answer = await super()._resolve(request, outcome)
        body = json.loads(answer.body)
        body["effective"] = {
            **body["effective"],
            "pipeline": "standard",
            "recognition": {"options": {"ocr_options": {"kind": "tesseract"}}},
        }
        return JSONResponse(body)


async def test_the_reading_names_the_ocr_engine_of_the_recognition(
    admin, fresh_db, policies, blobs, indexer_pool, tmp_path
):
    stages = OcrStages()
    await published(admin, fresh_db, blobs, indexer_pool, stages, tmp_path)
    (manifest,) = [r["manifest"] for r in stages.requests if r["route"] == "evidence"]
    assert manifest["reading"] == {"pipeline": "standard", "ocr_engine": "tesseract"}
