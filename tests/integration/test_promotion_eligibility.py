"""Migration 0038: the fixed conditions of an automatic promotion and a person's verification (plan 163, 3.9).

Scenarios of openspec/changes/staged-document-processing/specs/document-enhancement/spec.md:
"Fixed conditions", "Conditions cannot be configured away", "Outdated evidence", "Unresolved difference" and
"What counts as verification". Nothing calls these functions yet, so kh.auto_eligibility and kh.is_verified
are called as the superuser (no role may execute them) and kh.verify_rendition as kh_review.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg import errors

from knowledge_hub.processing import assessment as verdicts
from knowledge_hub.processing import fingerprints
from tests.support.pg import FRESH_DB
from tests.support.processed import ensure_index_identity
from tests.support.seed import _insert, add_doc, add_policy

pytestmark = pytest.mark.integration

FIXED = [
    "recognition_incomplete",
    "not_passed",
    "evidence_missing",
    "evidence_stale",
    "finding_open",
    "difference_unresolved",
    "verification_required",
    "person_decided",
    "outdated",
]
INTERNAL = ("auto_eligibility", "is_verified", "open_findings", "derivation_hash", "counting_assessment")
ROLES = ("kh_app", "kh_indexer", "kh_review", "kh_bi")
APPROVER = "approver@example.test"
PDF = "application/pdf"
OK_PAGES = [{"page": 1, "outcome": "ok"}, {"page": 2, "outcome": "ok"}]
NUMBER = {"reason": "number_differs", "page": 2, "box": [10.0, 20.0, 30.0, 40.0], "numbers": [3.0]}
T0 = datetime(2027, 1, 1, tzinfo=UTC)


def uid() -> str:
    return str(uuid.uuid4())


@pytest.fixture
def db(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for name in ("all", "hr"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        add_policy(conn, "wf-all", "all", kind="document", content_types=[PDF])
        add_policy(conn, "wf-hr", "hr", kind="document", content_types=[PDF])
        conn.execute(
            "INSERT INTO kh.approvers (audience, email) VALUES ('all', %s), ('hr', %s)", (APPROVER, APPROVER)
        )
        ensure_index_identity(conn)
        conn.commit()
        yield conn
        conn.commit()


def role_conn(cluster, role: str, sub: str = f"u:{APPROVER}"):
    conn = psycopg.connect(cluster.dsn(role, FRESH_DB))
    conn.execute(
        "SELECT set_config('kh.audiences', 'all,hr', false),"
        " set_config('kh.principal_type', 'claude_client', false),"
        " set_config('kh.sub', %s, false)",
        (sub,),
    )
    return conn


def sqlstate(conn, query, params=(), *, keep: bool = False) -> str | None:
    """The SQLSTATE the statement fails with, or None; rolled back unless it succeeds with ``keep``."""
    try:
        with conn.transaction():
            conn.execute(query, params)
            if not keep:
                raise errors.QueryCanceled
    except errors.QueryCanceled:
        return None
    except psycopg.Error as exc:
        return exc.sqlstate
    return None


# --------------------------------------------------------------------------- building a candidate


def required() -> list[str]:
    """The checks of the current quality version for an enhanced PDF (kh.required_checks; the PDF rows of
    migration 0043 equal those of 0032)."""
    return list(verdicts.applicable_checks(PDF, "vlm"))


def passing_checks(**over) -> list[dict]:
    """Every check of (PDF, vlm) passed; ``over`` replaces one check's entry (None drops it)."""
    rows = []
    for name in required():
        entry = over.get(
            name, {"check": name, "version": 1, "outcome": "pass", "reason": None, "locators": []}
        )
        if entry is not None:
            rows.append(entry)
    return rows


def add_recognition(
    db,
    doc,
    original,
    *,
    kind,
    fingerprint,
    attempt=0,
    state="succeeded",
    result=None,
    pages=None,
    finished=None,
    effective=None,
) -> str:
    rid = uid()
    db.execute(
        "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile,"
        " effective, created_at) VALUES (%s, %s, %s, %s, %s, %s, 'p', %s::jsonb, %s)",
        (rid, doc, original, fingerprint, attempt, kind, json.dumps(effective or {}), finished or T0),
    )
    db.execute(
        "UPDATE kh.recognitions SET state = %s, result_id = %s, native_sha256 = %s, pages = %s::jsonb,"
        " artifacts = %s::jsonb, finished_at = %s WHERE id = %s",
        (
            state,
            result or f"res-{rid}",
            "nat",
            json.dumps(OK_PAGES if pages is None else pages),
            json.dumps({"document": {"key": f"k/{rid}", "sha256": "nat"}}),
            finished or T0,
            rid,
        ),
    )
    return rid


def base(db, *, audience="all", original=None, native="succeeded") -> dict:
    """A published PDF, with a native reading of its original in state ``native`` (None: no reading)."""
    doc = add_doc(db, audience=audience, revision=False)
    original = original or hashlib.sha256(doc.encode()).hexdigest()
    rev = _insert(
        db,
        "document_revisions",
        dict(
            document_id=doc,
            number=1,
            blob_key=f"docs/{doc}/rev1/{original}",
            sha256=original,
            size=1,
            content_type=PDF,
            title="Scan",
            labels=[],
            supersedes=[],
            derived_from=[],
            authority="authoritative",
            policy=f"wf-{audience}",
            digest=f"digest-{doc}",
            state="published",
            published_authority="authoritative",
            created_at=T0,
        ),
    )
    db.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (rev, doc))
    ids = {
        "doc": doc,
        "original": original,
        "revision": rev,
        "digest": f"digest-{doc}",
        "native": None,
        "native_result": None,
    }
    if native is not None:
        ids["native_result"] = "res-native"
        ids["native"] = add_recognition(
            db,
            doc,
            original,
            kind="native",
            fingerprint="fp-native",
            state=native,
            result="res-native",
            effective={"pipeline": "standard"},
        )
    return ids


def candidate(
    db,
    b: dict,
    *,
    attempt=0,
    result="res-enh",
    rec_state="succeeded",
    pages=None,
    checks=None,
    outcome="clear",
    compared="native",
    quality_version=verdicts.QUALITY_VERSION,
    build_sha="same",
    created=None,
) -> dict:
    """An enhanced rendition of ``b``'s original with a ready build and an assessment; by default every
    fixed condition is met."""
    doc, original = b["doc"], b["original"]
    rec = add_recognition(
        db,
        doc,
        original,
        kind="enhanced",
        fingerprint="fp-vlm",
        attempt=attempt,
        state=rec_state,
        result=result,
        pages=pages,
        effective={"pipeline": "vlm"},
    )
    content = f"content-of-{result}"
    derivation = fingerprints.derivation_id(
        result=result, derived_fingerprint="dfp", markdown_hash="md-hash", chunks_hash=content
    )
    rendition = uid()
    db.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, quality,"
        " artifacts, recognition_id, derived_fingerprint, derivation_id)"
        " VALUES (%s, %s, %s, %s, 'docling', 'passed', %s::jsonb, %s::jsonb, %s, 'dfp', %s)",
        (
            rendition,
            doc,
            original,
            f"cfg-{rendition}",
            json.dumps({"metrics": {"text_integrity": {}, "chunks": 1}}),
            json.dumps(
                {
                    "markdown": {"key": f"m/{rendition}", "sha256": "md-hash"},
                    "chunks": {"key": f"c/{rendition}", "sha256": f"file-{rendition}"},
                }
            ),
            rec,
            derivation,
        ),
    )
    build = None
    if build_sha is not None:
        fp = db.execute("SELECT kh.index_fingerprint()").fetchone()[0]
        build = _insert(
            db,
            "index_builds",
            dict(
                document_id=doc,
                rendition_id=rendition,
                fingerprint=fp,
                audience=db.execute("SELECT audience FROM kh.documents WHERE id = %s", (doc,)).fetchone()[0],
                embedded=False,
                state="building",
            ),
        )
        db.execute(
            "INSERT INTO kh.staged_chunks (build_id, document_id, ordinal, text, content_sha, embed_sha256)"
            " VALUES (%s, %s, 0, 'text', 'c', 'e')",
            (build, doc),
        )
        db.execute(
            "UPDATE kh.index_builds SET state = 'ready', chunks = 1, chunks_sha256 = %s WHERE id = %s",
            (content if build_sha == "same" else build_sha, build),
        )
    ids = {
        **b,
        "rec": rec,
        "rendition": rendition,
        "derivation": derivation,
        "build": build,
        "content": content,
    }
    ids["assessment"] = add_assessment(
        db,
        ids,
        checks=passing_checks() if checks is None else checks,
        outcome=outcome,
        compared=b["native_result"] if compared == "native" else compared,
        quality_version=quality_version,
        created=created,
    )
    return ids


def add_assessment(
    db, c: dict, *, checks, outcome="clear", compared=None, quality_version=verdicts.QUALITY_VERSION,
    created=None,
):
    aid = uid()
    db.execute(
        "INSERT INTO kh.assessments (id, rendition_id, recognition_id, result_id, derivation_id,"
        " chunks_sha256, compared_result_id, quality_version, applicable, outcome, checks, created_at)"
        " SELECT %s, r.id, r.recognition_id, c.result_id, r.derivation_id,"
        " r.artifacts -> 'chunks' ->> 'sha256',"
        " %s, %s, %s, %s, %s::jsonb, %s"
        " FROM kh.renditions r JOIN kh.recognitions c ON c.id = r.recognition_id WHERE r.id = %s",
        (
            aid,
            compared,
            quality_version,
            required(),
            outcome,
            json.dumps(checks),
            created or T0,
            c["rendition"],
        ),
    )
    return aid


def add_fact(db, c: dict, fact: str, state: str = "confirmed") -> None:
    """A source fact (migration 0042) of the candidate's document, result and original."""
    db.execute(
        "INSERT INTO kh.source_facts (document_id, recognition_id, result_id, sha256, fact, version, state)"
        " SELECT c.document_id, c.id, c.result_id, c.sha256, %s, v.version, %s"
        " FROM kh.recognitions c, kh.fact_versions v WHERE c.id = %s AND v.fact = %s",
        (fact, state, c["rec"], fact),
    )


def codes(db, rendition: str) -> list[str]:
    return db.execute("SELECT kh.auto_eligibility(%s)", (rendition,)).fetchone()[0]


def promotion(db, c: dict, action: str, **cols) -> None:
    row = dict(document_id=c["doc"], action=action, sha256=c["original"], person=APPROVER, reason="test")
    row.update(cols)
    _insert(db, "promotions", row)


# --------------------------------------------------------------------------- Fixed conditions


def test_everything_met_gives_an_empty_list(db):
    c = candidate(db, base(db))
    assert codes(db, c["rendition"]) == []


def test_an_unknown_rendition_meets_nothing(db):
    assert codes(db, uid()) == FIXED


def _quality(value):
    def change(db, c):
        db.execute(
            "UPDATE kh.renditions SET quality = %s::jsonb WHERE id = %s", (json.dumps(value), c["rendition"])
        )

    return change


def _sql(statement):
    def change(db, c):
        db.execute(statement.format(**c))

    return change


def _newer_native(db, c):
    add_recognition(
        db,
        c["doc"],
        c["original"],
        kind="native",
        fingerprint="fp-native",
        attempt=1,
        result="res-native-2",
        finished=T0 + timedelta(hours=1),
    )


def _earlier_derivation(db, c):
    # a rederivation with another derived fingerprint gives the same chunks: the build still fits the new
    # derivation, but the assessment is of the earlier one
    new = fingerprints.derivation_id(
        result="res-enh", derived_fingerprint="dfp-2", markdown_hash="md-hash", chunks_hash=c["content"]
    )
    db.execute(
        "UPDATE kh.renditions SET derived_fingerprint = 'dfp-2', derivation_id = %s WHERE id = %s",
        (new, c["rendition"]),
    )


def _republished(db, c):
    rev = _insert(
        db,
        "document_revisions",
        dict(
            document_id=c["doc"],
            number=2,
            blob_key="docs/x",
            sha256="another-original",
            size=1,
            content_type=PDF,
            title="Scan",
            labels=[],
            supersedes=[],
            derived_from=[],
            authority="authoritative",
            policy="wf-all",
            digest="d2",
            state="published",
            published_authority="authoritative",
        ),
    )
    db.execute("UPDATE kh.document_revisions SET state = 'retired' WHERE id = %s", (c["revision"],))
    db.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (rev, c["doc"]))


def _quality_v2(db, c):
    """A quality version newer than the candidate's assessment."""
    db.execute(
        "INSERT INTO kh.required_checks (quality_version, content_type, pipeline, checks)"
        " VALUES (%s, %s, 'vlm', %s)",
        (verdicts.QUALITY_VERSION + 1, PDF, required()),
    )


BROKEN_AFTER = {
    # the rendition
    "degraded": (_sql("UPDATE kh.renditions SET state = 'degraded' WHERE id = '{rendition}'"), "not_passed"),
    "no text check figures": (_quality({"metrics": {}}), "not_passed"),
    # the evidence
    "old quality version": (_quality_v2, "evidence_stale"),
    "assessment of an earlier derivation": (_earlier_derivation, "evidence_missing"),
    "newer native result after the assessment": (_newer_native, "evidence_stale"),
    # the policy and people
    "verification required": (
        _sql("UPDATE kh.policies SET verification = 'required' WHERE name = 'wf-all'"),
        "verification_required",
    ),
    "rejection": (
        lambda db, c: promotion(db, c, "reject", to_rendition=c["rendition"], fingerprint="fp-vlm"),
        "person_decided",
    ),
    "rollback": (
        lambda db, c: promotion(db, c, "rollback", from_rendition=c["rendition"], fingerprint="fp-vlm"),
        "person_decided",
    ),
    "accepted native text": (
        lambda db, c: promotion(db, c, "accept_native", fingerprint="fp-native"),
        "person_decided",
    ),
    "override": (lambda db, c: promotion(db, c, "override", fingerprint="fp-native"), "person_decided"),
    # the original
    "newer original published": (_republished, "outdated"),
    "withdrawn": (_sql("UPDATE kh.documents SET state = 'withdrawn' WHERE id = '{doc}'"), "outdated"),
}


@pytest.mark.parametrize("case", sorted(BROKEN_AFTER))
def test_each_condition_broken_alone_gives_exactly_its_code(db, case):
    change, code = BROKEN_AFTER[case]
    c = candidate(db, base(db))
    change(db, c)
    assert codes(db, c["rendition"]) == [code]


def _without(name):
    return passing_checks(**{name: None})


def _entry(name, outcome, reason=None, locators=()):
    return {"check": name, "version": 1, "outcome": outcome, "reason": reason, "locators": list(locators)}


BROKEN_AT_BIRTH = {
    "partial recognition": (dict(rec_state="partial"), "recognition_incomplete"),
    "page cut by the token limit": (
        dict(pages=[OK_PAGES[0], {"page": 2, "outcome": "limit"}]),
        "recognition_incomplete",
    ),
    "repetition stop": (dict(pages=[{"page": 1, "outcome": "repetition"}]), "recognition_incomplete"),
    "no page list": (dict(pages=[]), "recognition_incomplete"),
    "missing native check": (dict(checks=_without("table_header"), outcome="uncertain"), "evidence_missing"),
    "missing derived check": (
        dict(checks=_without("derived_doubt"), outcome="uncertain"),
        "evidence_missing",
    ),
    "check not run": (
        dict(
            checks=passing_checks(derived_tables=_entry("derived_tables", "not_run", "check_error")),
            outcome="uncertain",
        ),
        "evidence_missing",
    ),
    "finding hidden behind clear": (
        dict(
            checks=passing_checks(
                table_header=_entry(
                    "table_header",
                    "uncertain",
                    "header_missing",
                    [{"reason": "header_missing", "page": 1, "box": None, "numbers": []}],
                )
            ),
            outcome="clear",
        ),
        "finding_open",
    ),
    "pass with an unresolved locator": (
        dict(
            checks=passing_checks(
                label_value=_entry(
                    "label_value", "pass", None, [{"reason": "value_without_label", "page": 1}]
                )
            )
        ),
        "finding_open",
    ),
    "stored outcome uncertain": (dict(outcome="uncertain"), "finding_open"),
    "build with another chunk hash": (dict(build_sha="another-content-hash"), "evidence_stale"),
    "no build": (dict(build_sha=None), "evidence_stale"),
}


@pytest.mark.parametrize("case", sorted(BROKEN_AT_BIRTH))
def test_each_fault_of_the_candidate_alone_gives_exactly_its_code(db, case):
    opts, code = BROKEN_AT_BIRTH[case]
    c = candidate(db, base(db), **opts)
    assert codes(db, c["rendition"]) == [code]


def test_not_comparing_the_existing_native_reading_is_stale_and_unresolved(db):
    c = candidate(db, base(db), compared=None)
    assert codes(db, c["rendition"]) == ["evidence_stale", "difference_unresolved"]


def test_an_unknown_pipeline_or_content_type_is_missing_evidence(db):
    c = candidate(db, base(db))
    _insert(
        db,
        "document_revisions",
        dict(
            document_id=c["doc"],
            number=2,
            blob_key="docs/y",
            sha256=c["original"],
            size=1,
            content_type="image/png",
            title="Scan",
            labels=[],
            supersedes=[],
            derived_from=[],
            authority="authoritative",
            policy="wf-all",
            digest="d3",
            state="retired",
        ),
    )
    assert codes(db, c["rendition"]) == ["evidence_missing"]


# --------------------------------------------------------------------------- Unresolved difference


def test_an_unresolved_number_gives_exactly_difference_unresolved_and_names_the_place(db):
    cross = _entry("cross_recognition", "uncertain", "number_differs", [NUMBER])
    c = candidate(db, base(db), checks=passing_checks(cross_recognition=cross), outcome="uncertain")
    assert codes(db, c["rendition"]) == ["difference_unresolved"]
    found = db.execute(
        "SELECT kh.open_findings(checks) FROM kh.assessments WHERE id = %s", (c["assessment"],)
    ).fetchone()[0]
    assert found == [
        {"check": "cross_recognition", "reason": "number_differs", "page": 2, "box": [10.0, 20.0, 30.0, 40.0]}
    ]


def test_a_resolved_difference_meets_the_fixed_conditions_but_not_recognitions_agree(db):
    cross = _entry(
        "cross_recognition",
        "pass",
        "differences_resolved",
        [{**NUMBER, "reason": "number_differs_enhanced", "resolved": True}],
    )
    c = candidate(db, base(db), checks=passing_checks(cross_recognition=cross))
    assert codes(db, c["rendition"]) == []
    db.execute("UPDATE kh.policies SET auto_requires = '{recognitions_agree}' WHERE name = 'wf-all'")
    assert codes(db, c["rendition"]) == ["recognitions_agree"]


def test_a_pass_that_keeps_an_unresolved_difference_is_unresolved(db):
    cross = _entry("cross_recognition", "pass", "differences_resolved", [NUMBER])
    c = candidate(db, base(db), checks=passing_checks(cross_recognition=cross))
    assert codes(db, c["rendition"]) == ["difference_unresolved"]


@pytest.mark.parametrize("native", [None, "partial", "failed"])
def test_without_a_succeeded_native_reading_the_difference_is_unresolved(db, native):
    c = candidate(db, base(db, native=native), compared=None)
    assert codes(db, c["rendition"]) == ["difference_unresolved"]


# ----------------------------------------------------------------- a decision stays with the original


@pytest.mark.parametrize("action", ["reject", "rollback", "accept_native", "override"])
def test_a_person_decision_holds_for_a_new_attempt_with_another_result(db, action):
    b = base(db)
    first = candidate(db, b)
    if action == "reject":
        promotion(db, first, action, to_rendition=first["rendition"], fingerprint="fp-vlm")
    elif action == "rollback":
        promotion(db, first, action, from_rendition=first["rendition"], fingerprint="fp-vlm")
    else:
        promotion(db, first, action, fingerprint="fp-native")
    second = candidate(db, b, attempt=1, result="res-enh-2")
    assert second["derivation"] != first["derivation"]
    assert codes(db, second["rendition"]) == ["person_decided"]


def test_a_rejection_of_another_original_or_fingerprint_does_not_count(db):
    c = candidate(db, base(db))
    promotion(db, c, "reject", sha256="another-original", fingerprint="fp-vlm")
    promotion(db, c, "reject", fingerprint="fp-other-profile")
    promotion(db, c, "promote", to_rendition=c["rendition"], fingerprint="fp-vlm")
    assert codes(db, c["rendition"]) == []


def test_the_original_of_the_newest_pending_revision_is_not_outdated(db):
    c = candidate(db, base(db))
    _republished(db, c)
    _insert(
        db,
        "document_revisions",
        dict(
            document_id=c["doc"],
            number=3,
            blob_key="docs/z",
            sha256=c["original"],
            size=1,
            content_type=PDF,
            title="Scan again",
            labels=[],
            supersedes=[],
            derived_from=[],
            authority="authoritative",
            policy="wf-all",
            digest="d4",
            state="pending",
            created_at=T0 + timedelta(days=1),
        ),
    )
    assert codes(db, c["rendition"]) == []


# ----------------------------------------------------------------- Conditions cannot be configured away

FURTHER = ["source_text_layer", "no_form_controls", "recognitions_agree", "no_such_condition"]


def _expected_further(subset, facts: bool) -> list[str]:
    out = []
    for name in subset:
        if name in ("source_text_layer", "no_form_controls"):
            if not facts:
                out.append(name)  # only a confirmed source fact meets them
        elif name == "no_such_condition":
            out.append("unknown_requirement:no_such_condition")
    return out


@pytest.mark.parametrize("facts", [False, True], ids=["without_facts", "confirmed_facts"])
@pytest.mark.parametrize("size", range(len(FURTHER) + 1))
def test_every_combination_of_auto_requires_keeps_the_fixed_codes(db, size, facts):
    """source_text_layer and no_form_controls are unmet without a confirmed source fact and met with one."""
    met = candidate(db, base(db))
    uncertain = candidate(
        db,
        base(db),
        checks=passing_checks(
            heading_scope=_entry(
                "heading_scope", "uncertain", "heading_in_table", [{"reason": "heading_in_table"}]
            )
        ),
        outcome="uncertain",
    )
    db.execute("UPDATE kh.renditions SET state = 'degraded' WHERE id = %s", (uncertain["rendition"],))
    if facts:
        for c in (met, uncertain):
            add_fact(db, c, "source_text_layer")
            add_fact(db, c, "no_form_controls")
    for subset in itertools.combinations(FURTHER, size):
        db.execute(
            "UPDATE kh.policies SET promotion = 'auto', enhancement = 'automatic', auto_requires = %s"
            " WHERE name = 'wf-all'",
            (list(subset),),
        )
        further = _expected_further(subset, facts)
        assert codes(db, met["rendition"]) == further, subset
        assert codes(db, uncertain["rendition"]) == ["not_passed", "finding_open", *further], subset


def test_no_setting_of_the_policy_removes_a_fixed_code(db):
    c = candidate(db, base(db), rec_state="partial")
    for column, value in (
        ("promotion", "auto"),
        ("enhancement", "automatic"),
        ("provisional", "allow"),
        ("auto_requires", []),
    ):
        db.execute(f"UPDATE kh.policies SET {column} = %s WHERE name = 'wf-all'", (value,))
        assert codes(db, c["rendition"]) == ["recognition_incomplete"], column


# --------------------------------------------------------------------------- rights and identities


def test_no_role_may_execute_the_internal_functions(db):
    for fn in INTERNAL:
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
        assert acl is not None and "{=X" not in acl and ",=X" not in acl, fn  # PUBLIC has no EXECUTE


def test_kh_indexer_cannot_run_auto_eligibility(fresh_db, db):
    c = candidate(db, base(db))
    db.commit()
    with role_conn(fresh_db, "kh_indexer", "svc:worker") as conn:
        assert sqlstate(conn, "SELECT kh.auto_eligibility(%s)", (c["rendition"],)) == "42501"


@pytest.mark.parametrize("result", ["res-enh", 'q"uo\\te', "ü"])
def test_derivation_hash_equals_the_hub_computation(db, result):
    want = fingerprints.derivation_id(
        result=result, derived_fingerprint="dfp", markdown_hash="md", chunks_hash="ch"
    )
    got = db.execute("SELECT kh.derivation_hash(%s, 'dfp', 'md', 'ch')", (result,)).fetchone()[0]
    assert got == want
    assert db.execute("SELECT kh.derivation_hash(%s, 'dfp', NULL, 'ch')", (result,)).fetchone()[0] is None


# --------------------------------------------------------------------------- What counts as verification


def verify(
    cluster,
    c: dict,
    *,
    accepted=(),
    derivation=None,
    assessment="same",
    digest=None,
    revision=None,
    sub=f"u:{APPROVER}",
    role="kh_review",
):
    with role_conn(cluster, role, sub) as conn:
        return sqlstate(
            conn,
            "SELECT kh.verify_rendition(%s, %s, %s, %s, %s, %s::jsonb, 'compared page by page')",
            (
                c["rendition"],
                derivation or c["derivation"],
                c["assessment"] if assessment == "same" else assessment,
                revision or c["revision"],
                digest or c["digest"],
                json.dumps(list(accepted)),
            ),
            keep=True,
        )


def verified(db, rendition) -> bool:
    return db.execute("SELECT kh.is_verified(%s)", (rendition,)).fetchone()[0]


def test_a_clear_assessment_an_approval_or_a_promotion_is_no_verification(db):
    c = candidate(db, base(db))
    db.execute(
        "UPDATE kh.document_revisions SET decided_by = %s WHERE id = %s", (f"u:{APPROVER}", c["revision"])
    )
    promotion(db, c, "promote", to_rendition=c["rendition"], fingerprint="fp-vlm")
    promotion(db, c, "accept_native", fingerprint="fp-native")
    assert verified(db, c["rendition"]) is False


def test_a_verification_counts_for_its_derivation_only(fresh_db, db):
    b = base(db)
    first = candidate(db, b)
    second = candidate(db, b, attempt=1, result="res-enh-2")
    db.commit()
    assert verify(fresh_db, first) is None
    assert verified(db, first["rendition"]) is True
    assert verified(db, second["rendition"]) is False  # a new derivation needs a new verification
    row = db.execute(
        "SELECT derivation_id, assessment_id::text, sha256, fingerprint, revision_digest, person,"
        " note FROM kh.verifications"
    ).fetchone()
    assert row == (
        first["derivation"],
        first["assessment"],
        b["original"],
        "fp-vlm",
        b["digest"],
        APPROVER,
        "compared page by page",
    )
    audit = db.execute(
        "SELECT actor_sub, detail ->> 'rendition' FROM kh.audit_events WHERE action = 'rendition_verified'"
    ).fetchall()
    assert audit == [(f"u:{APPROVER}", first["rendition"])]
    # verification never satisfies the fixed condition: an automatic rule does not stand for a person
    db.execute("UPDATE kh.policies SET verification = 'required' WHERE name = 'wf-all'")
    assert codes(db, first["rendition"]) == ["verification_required"]


def test_a_new_title_and_a_new_index_keep_the_verification(fresh_db, db):
    c = candidate(db, base(db))
    db.commit()
    assert verify(fresh_db, c) is None
    _insert(
        db,
        "document_revisions",
        dict(
            document_id=c["doc"],
            number=2,
            blob_key="docs/t",
            sha256=c["original"],
            size=1,
            content_type=PDF,
            title="A new title",
            labels=[],
            supersedes=[],
            derived_from=[],
            authority="authoritative",
            policy="wf-all",
            digest="d-title",
            state="pending",
        ),
    )
    db.execute("UPDATE kh.index_identity SET model = 'another-model'")
    fp = db.execute("SELECT kh.index_fingerprint()").fetchone()[0]
    _insert(
        db,
        "index_builds",
        dict(
            document_id=c["doc"],
            rendition_id=c["rendition"],
            fingerprint=fp,
            audience="all",
            embedded=False,
            state="building",
        ),
    )
    assert verified(db, c["rendition"]) is True


def test_same_original_and_derivation_in_two_documents_under_two_policies(fresh_db, db):
    original = hashlib.sha256(b"one original").hexdigest()
    a = candidate(db, base(db, audience="all", original=original))
    b = candidate(db, base(db, audience="hr", original=original))
    assert a["derivation"] == b["derivation"]
    db.commit()
    assert verify(fresh_db, a) is None
    assert verified(db, a["rendition"]) is True
    assert verified(db, b["rendition"]) is False


def test_every_open_finding_must_be_accepted_exactly(fresh_db, db):
    locator = {"reason": "header_missing", "page": 1, "box": [1.0, 2.0, 3.0, 4.0], "numbers": []}
    c = candidate(
        db,
        base(db),
        checks=passing_checks(table_header=_entry("table_header", "uncertain", "header_missing", [locator])),
        outcome="uncertain",
    )
    db.commit()
    finding = {"check": "table_header", "reason": "header_missing", "page": 1, "box": [1.0, 2.0, 3.0, 4.0]}
    assert verify(fresh_db, c) == "P0K12"
    assert verify(fresh_db, c, accepted=[{"check": "table_header"}]) == "P0K12"
    assert verify(fresh_db, c, accepted=[{**finding, "page": 2}]) == "P0K12"
    assert db.execute("SELECT count(*) FROM kh.verifications").fetchone()[0] == 0
    assert verify(fresh_db, c, accepted=[finding]) is None
    assert verified(db, c["rendition"]) is True


def test_a_newer_assessment_with_a_new_finding_ends_it_and_one_without_does_not(fresh_db, db):
    c = candidate(db, base(db))
    db.commit()
    assert verify(fresh_db, c) is None
    later = datetime.now(UTC) + timedelta(minutes=5)
    # a new quality version finds nothing new: still verified
    add_assessment(
        db,
        c,
        checks=passing_checks(),
        compared=c["native_result"],
        quality_version=verdicts.QUALITY_VERSION + 1,
        created=later,
    )
    assert verified(db, c["rendition"]) is True
    add_assessment(
        db,
        c,
        checks=passing_checks(
            label_value=_entry(
                "label_value",
                "uncertain",
                "value_without_label",
                [{"reason": "value_without_label", "page": 2}],
            )
        ),
        outcome="uncertain",
        compared=c["native_result"],
        quality_version=verdicts.QUALITY_VERSION + 2,
        created=later,
    )
    assert verified(db, c["rendition"]) is False


@pytest.mark.parametrize(
    "case",
    [
        "not an approver",
        "another zone",
        "wrong derivation",
        "wrong digest",
        "another original's revision",
        "assessment not shown",
        "no subject",
    ],
)
def test_verification_is_refused_unless_it_names_what_was_shown(fresh_db, db, case):
    c = candidate(db, base(db))
    other = base(db)
    db.commit()
    kwargs, want = {}, "P0K12"
    if case == "not an approver":
        kwargs, want = {"sub": "u:someone@example.test"}, "P0K13"
    elif case == "another zone":
        db.execute("UPDATE kh.groups SET local_only = true WHERE name = 'all'")
        db.commit()
        want = "P0K13"
    elif case == "wrong derivation":
        kwargs = {"derivation": "der-other"}
    elif case == "wrong digest":
        kwargs = {"digest": "digest-other"}
    elif case == "another original's revision":
        kwargs = {"revision": other["revision"], "digest": other["digest"]}
    elif case == "assessment not shown":
        kwargs = {"assessment": None}
    elif case == "no subject":
        kwargs, want = {"sub": ""}, "P0K13"
    assert verify(fresh_db, c, **kwargs) == want
    assert db.execute("SELECT count(*) FROM kh.verifications").fetchone()[0] == 0


def test_the_worker_role_cannot_write_a_verification(fresh_db, db):
    c = candidate(db, base(db))
    db.commit()
    assert verify(fresh_db, c, role="kh_indexer") == "42501"
    with role_conn(fresh_db, "kh_indexer", "svc:worker") as conn:
        assert (
            sqlstate(
                conn,
                "INSERT INTO kh.verifications (document_id, rendition_id, derivation_id, sha256,"
                " revision_digest, person) VALUES (%s, %s, %s, %s, 'd', 'w')",
                (c["doc"], c["rendition"], c["derivation"], c["original"]),
            )
            == "42501"
        )
    got = {
        role: db.execute(
            "SELECT has_function_privilege(%s,"
            " 'kh.verify_rendition(uuid, text, uuid, uuid, text, jsonb, text)', 'EXECUTE')",
            (role,),
        ).fetchone()[0]
        for role in ROLES
    }
    assert got == {"kh_app": False, "kh_indexer": False, "kh_review": True, "kh_bi": False}
    assert verified(db, c["rendition"]) is False
