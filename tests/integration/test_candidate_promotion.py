"""Migration 0039: promotion, rejection and rollback of a text (plan 163, 3.7 and 3.9).

Scenarios of openspec/changes/staged-document-processing/specs/document-enhancement/spec.md: "Approver
promotes", "Candidate changed since the review", "Automatic promotion", "Incomplete evidence", "Outdated
candidate", "Rollback", "Rejected text", "New native result after a promotion" and "New index of a promoted
text". The people decide through kh_review (kh.promote_candidate, kh.reject_candidate,
kh.rollback_rendition, and review/service.py on top), the rule through kh_indexer
(kh.promote_candidate_auto, and enhancement/auto.py on top). Every policy here writes ``provisional``
explicitly.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from types import SimpleNamespace

import psycopg
import pytest

from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.db.pool import make_review_pool
from knowledge_hub.enhancement import auto
from knowledge_hub.processing import assessment as verdicts
from knowledge_hub.processing import fingerprints
from knowledge_hub.review import service
from knowledge_hub.review.auth import ReviewContext
from knowledge_hub.web import content
from tests.integration.test_atomic_activation import search_hits
from tests.support.pg import FRESH_DB
from tests.support.processed import add_api_key, ensure_index_identity
from tests.support.seed import _insert, add_doc, add_policy

pytestmark = pytest.mark.integration

PDF = "application/pdf"
APPROVER = "approver@example.test"
STRANGER = "stranger@example.test"
OK_PAGES = [{"page": 1, "outcome": "ok"}, {"page": 2, "outcome": "ok"}]
PARTS = 3
PROMOTE = "SELECT kh.promote_candidate(%s, %s, %s, %s, %s, %s, %s)"
REJECT = "SELECT kh.reject_candidate(%s, %s, %s, %s)"
ROLLBACK = "SELECT kh.rollback_rendition(%s, %s, %s, %s, %s, %s)"
AUTO = "SELECT kh.promote_candidate_auto(%s)"
READY = "SELECT kh.rendition_ready(%s)"
LIVE_KEY = "feedkey234"
ALL_REQUIRES = ["source_text_layer", "no_form_controls", "recognitions_agree"]


def uid() -> str:
    return str(uuid.uuid4())


# --------------------------------------------------------------------------- the world


def policy(db, name: str, audience: str, **over) -> str:
    fields = dict(
        kind="document",
        content_types=[PDF],
        sources=["seed"],
        authority="reference",
        max_authority="reference",
        publish="auto",
        on_update="publish",
        approver_group=audience,
        enhancement="automatic",
        provisional="allow",
        verification="none",
        promotion="auto",
        auto_requires=[],
    )
    fields.update(over)
    return add_policy(db, name, audience, **fields)


@pytest.fixture
def db(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        for name in ("all", "hr", "mgmt"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        conn.execute("UPDATE kh.groups SET local_only = true WHERE name = 'hr'")
        policy(conn, "enh-all", "all")
        policy(conn, "enh-hr", "hr")
        policy(conn, "enh-review", "all", promotion="review", sources=["review"])
        policy(conn, "enh-approval", "all", publish="approval", on_update="approval", sources=["approval"])
        conn.execute(
            "INSERT INTO kh.approvers (audience, email) VALUES ('all', %s), ('hr', %s)", (APPROVER, APPROVER)
        )
        add_api_key(conn, LIVE_KEY, policy="enh-all")
        ensure_index_identity(conn)
        yield conn


def role(cluster, name: str, sub: str = f"u:{APPROVER}", zone: str = "local") -> psycopg.Connection:
    conn = psycopg.connect(cluster.dsn(name, FRESH_DB), autocommit=True)
    conn.execute(
        "SELECT set_config('kh.audiences', 'all,hr,mgmt', false), set_config('kh.zone', %s, false),"
        " set_config('kh.principal_type', 'reviewer', false), set_config('kh.sub', %s, false),"
        " set_config('kh.policy', '', false)",
        (zone, sub),
    )
    return conn


def as_review(cluster, sql: str, params: tuple, **kw) -> dict:
    with role(cluster, "kh_review", **kw) as conn:
        return conn.execute(sql, params).fetchone()[0]


def as_indexer(cluster, sql: str, params: tuple) -> dict:
    with psycopg.connect(cluster.dsn("kh_indexer", FRESH_DB), autocommit=True) as conn:
        return conn.execute(sql, params).fetchone()[0]


def refusal(cluster, name: str, sql: str, params: tuple, **kw) -> str | None:
    """The SQLSTATE the statement fails with as ``name``, or None when it succeeds."""
    with role(cluster, name, **kw) as conn:
        try:
            conn.execute(sql, params)
        except psycopg.Error as exc:
            return exc.sqlstate
    return None


def add_recognition(
    db,
    w: dict,
    *,
    kind: str,
    fingerprint: str,
    state: str = "succeeded",
    pages=None,
    result: str | None = None,
) -> dict:
    rid = uid()
    attempt = db.execute(
        "SELECT coalesce(max(attempt) + 1, 0) FROM kh.recognitions WHERE document_id = %s AND sha256 = %s"
        " AND fingerprint = %s",
        (w["doc"], w["original"], fingerprint),
    ).fetchone()[0]
    pipeline = "vlm" if kind == "enhanced" else "standard"
    db.execute(
        "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile,"
        " effective)"
        " VALUES (%s, %s, %s, %s, %s, %s, 'p', %s::jsonb)",
        (rid, w["doc"], w["original"], fingerprint, attempt, kind, json.dumps({"pipeline": pipeline})),
    )
    result = result or f"res-{rid}"
    db.execute(
        "UPDATE kh.recognitions SET state = %s, result_id = %s, native_sha256 = 'nat', pages = %s::jsonb,"
        " finished_at = now() WHERE id = %s",
        (state, result, json.dumps(OK_PAGES if pages is None else pages), rid),
    )
    return {"id": rid, "result": result, "fingerprint": fingerprint, "pipeline": pipeline}


def checks_for(pipeline: str) -> list[dict]:
    return [
        {"check": n, "version": 1, "outcome": "pass", "reason": None, "locators": []}
        for n in verdicts.applicable_checks(PDF, pipeline)
    ]


def add_assessment(
    db, text: dict, *, outcome: str = "clear", compared: str | None = None, checks: list | None = None
) -> str:
    aid = uid()
    pipeline = text["rec"]["pipeline"]
    db.execute(
        "INSERT INTO kh.assessments (id, rendition_id, recognition_id, result_id, derivation_id,"
        " chunks_sha256, compared_result_id, quality_version, applicable, outcome, checks, created_at)"
        " SELECT %s, r.id, r.recognition_id, c.result_id, r.derivation_id,"
        " r.artifacts -> 'chunks' ->> 'sha256',"
        " %s, %s, %s, %s, %s::jsonb, clock_timestamp()"
        " FROM kh.renditions r JOIN kh.recognitions c ON c.id = r.recognition_id WHERE r.id = %s",
        (
            aid,
            compared,
            verdicts.QUALITY_VERSION,
            list(verdicts.applicable_checks(PDF, pipeline)),
            outcome,
            json.dumps(checks_for(pipeline) if checks is None else checks),
            text["rendition"],
        ),
    )
    return aid


def add_build(db, w: dict, rendition: str, tag: str, content_hash: str | None, embedded: bool = False) -> str:
    fp = db.execute("SELECT kh.index_fingerprint()").fetchone()[0]
    audience = db.execute("SELECT audience FROM kh.documents WHERE id = %s", (w["doc"],)).fetchone()[0]
    build = _insert(
        db,
        "index_builds",
        dict(
            document_id=w["doc"], rendition_id=rendition, fingerprint=fp, audience=audience, embedded=embedded
        ),
    )
    for k in range(PARTS):
        text = f"alpha {tag} part{k}"
        db.execute(
            "INSERT INTO kh.staged_chunks (build_id, document_id, ordinal, heading_path, text, content_sha,"
            " embed_sha256) VALUES (%s, %s, %s, '', %s, %s, %s)",
            (
                build,
                w["doc"],
                k,
                text,
                hashlib.sha256(f"{build}|{k}".encode()).hexdigest(),
                hashlib.sha256(text.encode()).hexdigest(),
            ),
        )
    db.execute(
        "UPDATE kh.index_builds SET state = 'ready', chunks = %s, chunks_sha256 = %s WHERE id = %s",
        (PARTS, content_hash or f"content-{build}", build),
    )
    return build


def add_text(
    db,
    w: dict,
    tag: str,
    *,
    rec: dict | None = None,
    state: str = "passed",
    figures: bool = True,
    assess: bool = True,
    outcome: str = "clear",
    compared="native",
    checks: list | None = None,
    reasons: tuple[str, ...] = (),
) -> dict:
    """A rendition of ``w``'s original with a ready build whose chunks name ``tag``. With ``rec`` it is
    derived from that recognition (its derivation fits the build) and, with ``assess``, assessed; without
    one it is a legacy-v1 text (no recognition row, no derivation)."""
    rendition = uid()
    content_hash = hashlib.sha256(f"content-{tag}-{rendition}".encode()).hexdigest()
    derivation = None
    if rec is not None:
        derivation = fingerprints.derivation_id(
            result=rec["result"],
            derived_fingerprint="dfp",
            markdown_hash=f"md-{tag}",
            chunks_hash=content_hash,
        )
    quality = {"reasons": list(reasons), "metrics": {"text_integrity": {"gate": 1}} if figures else {}}
    db.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, quality,"
        " artifacts,"
        " recognition_id, derived_fingerprint, derivation_id, finished_at)"
        " VALUES (%s, %s, %s, %s, 'docling', %s, %s::jsonb, %s::jsonb, %s, %s, %s, now())",
        (
            rendition,
            w["doc"],
            w["original"],
            f"cfg-{rendition}",
            state,
            json.dumps(quality),
            json.dumps(
                {
                    "markdown": {"key": f"m/{rendition}", "sha256": f"md-{tag}"},
                    "chunks": {"key": f"c/{rendition}", "sha256": f"file-{rendition}"},
                }
            ),
            None if rec is None else rec["id"],
            None if rec is None else "dfp",
            derivation,
        ),
    )
    text = {"rendition": rendition, "rec": rec, "tag": tag, "derivation": derivation, "assessment": None}
    text["build"] = add_build(db, w, rendition, tag, content_hash)
    if rec is not None and assess:
        text["assessment"] = add_assessment(
            db,
            text,
            outcome=outcome,
            checks=checks,
            compared=w.get("native_result") if compared == "native" else compared,
        )
    return text


def world(db, cluster, *, audience: str = "all", pol: str | None = None) -> dict:
    """A published PDF whose active text is a native rendition (with its chunks in the index)."""
    pol = pol or f"enh-{audience}"
    source = db.execute("SELECT sources[1] FROM kh.policies WHERE name = %s", (pol,)).fetchone()[0]
    doc = add_doc(db, audience=audience, policy=pol, revision=False, source=source, authority="reference")
    original = hashlib.sha256(doc.encode()).hexdigest()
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
            authority="reference",
            policy=pol,
            digest=f"digest-{doc}-1",
            state="published",
            published_authority="reference",
        ),
    )
    db.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (rev, doc))
    w = {"doc": doc, "original": original, "revision": rev, "digest": f"digest-{doc}-1", "policy": pol}
    w["native_rec"] = add_recognition(db, w, kind="native", fingerprint="fp-native")
    w["native_result"] = w["native_rec"]["result"]
    w["native"] = add_text(db, w, "native", rec=w["native_rec"], assess=False)
    db.execute("UPDATE kh.documents SET active_rendition = %s WHERE id = %s", (w["native"]["rendition"], doc))
    assert as_indexer(cluster, "SELECT kh.refresh_active_build(%s)", (w["native"]["build"],))["action"] == (
        "refreshed"
    )
    return w


def candidate(
    db, w: dict, tag: str, *, fingerprint: str = "fp-vlm", rec_state: str = "succeeded", pages=None, **kw
) -> dict:
    rec = add_recognition(db, w, kind="enhanced", fingerprint=fingerprint, state=rec_state, pages=pages)
    return add_text(db, w, tag, rec=rec, **kw)


def promote(
    cluster,
    w: dict,
    text: dict,
    *,
    accept: bool = False,
    revision=None,
    digest=None,
    build="same",
    assessment="same",
    **kw,
) -> dict:
    return as_review(
        cluster,
        PROMOTE,
        (
            text["rendition"],
            text["build"] if build == "same" else build,
            text["assessment"] if assessment == "same" else assessment,
            revision or w["revision"],
            digest or w["digest"],
            "",
            accept,
        ),
        **kw,
    )


def rollback(cluster, w: dict, text: dict, **kw) -> dict:
    return as_review(
        cluster,
        ROLLBACK,
        (text["rendition"], text["build"], text["assessment"], w["revision"], w["digest"], "back"),
        **kw,
    )


def state(db, w: dict) -> dict:
    """What a reader depends on: the active text, its chunks and the active build."""
    active, pub, title = db.execute(
        "SELECT active_rendition::text, published_revision::text, title FROM kh.documents WHERE id = %s",
        (w["doc"],),
    ).fetchone()
    rows = db.execute(
        "SELECT rendition_id::text, revision_id::text, text, audience FROM kh.chunks"
        " WHERE document_id = %s ORDER BY ordinal",
        (w["doc"],),
    ).fetchall()
    build = db.execute(
        "SELECT id::text FROM kh.index_builds WHERE document_id = %s AND state = 'active'", (w["doc"],)
    ).fetchone()
    return {
        "active": active,
        "published": pub,
        "title": title,
        "chunks": rows,
        "build": None if build is None else build[0],
    }


def texts(db, w: dict) -> set[str]:
    return {r[2] for r in state(db, w)["chunks"]}


def tagged(tag: str) -> set[str]:
    return {f"alpha {tag} part{k}" for k in range(PARTS)}


def rendition_state(db, rendition: str) -> str:
    return db.execute("SELECT state FROM kh.renditions WHERE id = %s", (rendition,)).fetchone()[0]


def promotions(db, w: dict) -> list[dict]:
    rows = db.execute(
        "SELECT action, from_rendition::text, to_rendition::text, person, rule, sha256, fingerprint,"
        " derivation_id, evidence, assessment_id::text, to_build::text FROM kh.promotions"
        " WHERE document_id = %s ORDER BY created_at, id",
        (w["doc"],),
    ).fetchall()
    keys = (
        "action",
        "from",
        "to",
        "person",
        "rule",
        "sha256",
        "fingerprint",
        "derivation",
        "evidence",
        "assessment",
        "build",
    )
    return [dict(zip(keys, r, strict=True)) for r in rows]


def audit(db, action: str, w: dict) -> list[dict]:
    return [
        d
        for (d,) in db.execute(
            "SELECT detail FROM kh.audit_events WHERE action = %s AND target = %s ORDER BY id",
            (action, f"doc:{w['doc']}"),
        ).fetchall()
    ]


def view(cluster, rev: str) -> dict:
    with role(cluster, "kh_review") as conn:
        return conn.execute("SELECT kh.revision_view(%s)", (rev,)).fetchone()[0]


# --------------------------------------------------------------------------- Approver promotes


def test_approver_promotes(db, fresh_db):
    """Scenario "Approver promotes": text and index replace the published ones in one step; the history
    names the person."""
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    answer = promote(fresh_db, w, enh)
    assert answer["action"] == "promoted" and answer["published"] is False
    assert answer["previous"] == w["native"]["rendition"]
    now = state(db, w)
    assert now["active"] == enh["rendition"] and now["build"] == enh["build"]
    assert texts(db, w) == tagged("enh") and {r[1] for r in now["chunks"]} == {w["revision"]}
    assert rendition_state(db, w["native"]["rendition"]) == "superseded"
    (row,) = promotions(db, w)
    assert row["action"] == "promote" and row["person"] == APPROVER and row["rule"] is None
    assert row["from"] == w["native"]["rendition"] and row["to"] == enh["rendition"]
    assert row["fingerprint"] == "fp-vlm" and row["derivation"] == enh["derivation"]
    assert row["assessment"] == enh["assessment"] and row["build"] == enh["build"]
    assert row["evidence"]["outcome"] == "clear" and row["evidence"]["revision"] == w["revision"]
    (event,) = audit(db, "rendition_promoted", w)
    assert event["rendition"] == enh["rendition"] and event["previous"] == w["native"]["rendition"]


@pytest.mark.parametrize("what", ["build", "assessment", "digest", "revision", "foreign_build", "text"])
def test_candidate_changed_since_the_review(db, fresh_db, what):
    """Scenario "Candidate changed since the review": nothing is promoted."""
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    over: dict = {}
    if what == "build":  # a build of the same text whose chunks are not of its derivation
        over["build"] = add_build(db, w, enh["rendition"], "other", "not-the-derivation", embedded=True)
    elif what == "assessment":  # a newer assessment counts now
        add_assessment(db, enh, compared=None)
    elif what == "digest":
        over["digest"] = "digest-of-something-else"
    elif what == "revision":
        over["revision"] = uid()
    elif what == "foreign_build":
        over["build"] = w["native"]["build"]
    elif what == "text":  # the candidate was promoted and rolled back since: a person decided
        promote(fresh_db, w, enh)
        rollback(fresh_db, w, w["native"])
    before = state(db, w)
    count = len(promotions(db, w))
    code = refusal(
        fresh_db,
        "kh_review",
        PROMOTE,
        (
            enh["rendition"],
            over.get("build", enh["build"]),
            enh["assessment"],
            over.get("revision", w["revision"]),
            over.get("digest", w["digest"]),
            "",
            False,
        ),
    )
    assert code == ("P0K15" if what == "text" else "P0K12")
    assert state(db, w) == before and len(promotions(db, w)) == count


# --------------------------------------------------------------------------- Automatic promotion


def test_automatic_promotion(db, fresh_db):
    """Scenario "Automatic promotion": the history names the rule and the evidence."""
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    answer = as_indexer(fresh_db, AUTO, (enh["rendition"],))
    assert answer["action"] == "promoted" and answer["unmet"] == [] and answer["published"] is False
    assert state(db, w)["active"] == enh["rendition"] and texts(db, w) == tagged("enh")
    (row,) = promotions(db, w)
    assert row["action"] == "promote" and row["rule"] == "auto" and row["person"] is None
    evidence = row["evidence"]
    assert evidence["eligibility"] == []
    assert evidence["policy"] == {
        "name": "enh-all",
        "promotion": "auto",
        "auto_requires": [],
        "verification": "none",
    }
    assert evidence["assessment"]["id"] == enh["assessment"]
    assert evidence["assessment"]["compared_result_id"] == w["native_result"]
    assert {c["check"] for c in evidence["assessment"]["checks"]} == set(
        verdicts.applicable_checks(PDF, "vlm")
    )
    assert evidence["recognition"]["id"] == enh["rec"]["id"] and evidence["build"] == enh["build"]
    (event,) = audit(db, "rendition_promoted", w)
    assert event["rule"] == "auto"


async def test_try_promote_returns_the_answer_of_the_definer(db, fresh_db, indexer_pool):
    w = world(db, fresh_db)
    held = candidate(
        db,
        w,
        "held",
        outcome="uncertain",
        checks=[
            *checks_for("vlm")[:-1],
            {
                "check": "derived_doubt",
                "version": 1,
                "outcome": "uncertain",
                "reason": "doubt",
                "locators": [],
            },
        ],
    )
    answer = await auto.try_promote(indexer_pool, held["rendition"])
    assert answer["action"] == "held" and "finding_open" in answer["unmet"] and not auto.promoted(answer)
    enh = candidate(db, w, "enh")
    answer = await auto.try_promote(indexer_pool, enh["rendition"])
    assert auto.promoted(answer) and state(db, w)["active"] == enh["rendition"]


def test_policy_that_wants_a_person_holds_the_automatic_promotion(db, fresh_db):
    w = world(db, fresh_db, pol="enh-review")
    enh = candidate(db, w, "enh")
    answer = as_indexer(fresh_db, AUTO, (enh["rendition"],))
    assert answer == {"action": "held", "rendition": enh["rendition"], "unmet": ["promotion_review"]}
    assert state(db, w)["active"] == w["native"]["rendition"]
    (event,) = audit(db, "candidate_held", w)
    assert event["unmet"] == ["promotion_review"]


@pytest.mark.parametrize("case", ["unknown_requirement", "page_failed"])
def test_incomplete_evidence(db, fresh_db, case):
    """Scenario "Incomplete evidence": an unknown requirement or a failed page of the enhancement."""
    w = world(db, fresh_db)
    if case == "unknown_requirement":
        db.execute("UPDATE kh.policies SET auto_requires = ARRAY['page_photographed'] WHERE name = 'enh-all'")
        enh = candidate(db, w, "enh")
        want = ["unknown_requirement:page_photographed"]
    else:
        enh = candidate(db, w, "enh", pages=[{"page": 1, "outcome": "ok"}, {"page": 2, "outcome": "failed"}])
        want = ["recognition_incomplete"]
    before = state(db, w)
    answer = as_indexer(fresh_db, AUTO, (enh["rendition"],))
    assert answer["action"] == "held" and answer["unmet"] == want
    assert state(db, w) == before and promotions(db, w) == []


@pytest.mark.parametrize("requires", [[], ALL_REQUIRES], ids=["empty", "full"])
@pytest.mark.parametrize("kind", ["degraded", "no_figures", "partial"])
def test_degraded_unchecked_and_partial_candidates_promote_nothing_automatically(
    db, fresh_db, kind, requires
):
    db.execute("UPDATE kh.policies SET auto_requires = %s WHERE name = 'enh-all'", (requires,))
    w = world(db, fresh_db)
    if kind == "degraded":
        enh = candidate(db, w, "enh", state="degraded", reasons=("little_text",))
    elif kind == "no_figures":
        enh = candidate(db, w, "enh", figures=False)
    else:
        enh = candidate(db, w, "enh", rec_state="partial")
    before = state(db, w)
    answer = as_indexer(fresh_db, AUTO, (enh["rendition"],))
    assert answer["action"] == "held"
    assert {"partial": "recognition_incomplete"}.get(kind, "not_passed") in answer["unmet"]
    assert state(db, w) == before and promotions(db, w) == []


def test_an_approver_promotes_a_degraded_text_only_with_accept(db, fresh_db):
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh", state="degraded", reasons=("little_text",))
    args = (enh["rendition"], enh["build"], enh["assessment"], w["revision"], w["digest"], "")
    assert refusal(fresh_db, "kh_review", PROMOTE, (*args, False)) == "P0K15"
    assert state(db, w)["active"] == w["native"]["rendition"]
    assert promote(fresh_db, w, enh, accept=True)["action"] == "promoted"
    assert db.execute(
        "SELECT accepted_by FROM kh.renditions WHERE id = %s", (enh["rendition"],)
    ).fetchone() == (APPROVER,)
    assert promotions(db, w)[0]["evidence"]["accepted_degraded"] is True


@pytest.mark.parametrize("kind", ["no_figures", "partial", "failed", "running"])
def test_an_approver_never_promotes_a_text_without_figures_or_a_complete_recognition(db, fresh_db, kind):
    w = world(db, fresh_db)
    enh = {
        "no_figures": lambda: candidate(db, w, "enh", figures=False),
        "partial": lambda: candidate(db, w, "enh", rec_state="partial"),
        "failed": lambda: candidate(db, w, "enh", state="failed"),
        "running": lambda: candidate(db, w, "enh", state="running"),
    }[kind]()
    before = state(db, w)
    code = refusal(
        fresh_db,
        "kh_review",
        PROMOTE,
        (enh["rendition"], enh["build"], enh["assessment"], w["revision"], w["digest"], "", True),
    )
    assert code == "P0K15" and state(db, w) == before


# --------------------------------------------------------------------------- Outdated candidate


def test_outdated_candidate(db, fresh_db):
    """Scenario "Outdated candidate": a newer original was published before the enhancement finished."""
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    newer = hashlib.sha256(b"newer" + w["doc"].encode()).hexdigest()
    rev2 = _insert(
        db,
        "document_revisions",
        dict(
            document_id=w["doc"],
            number=2,
            blob_key=f"docs/{w['doc']}/rev2/{newer}",
            sha256=newer,
            size=1,
            content_type=PDF,
            title="Scan",
            labels=[],
            supersedes=[],
            derived_from=[],
            authority="reference",
            policy="enh-all",
            digest="digest-2",
            state="published",
            published_authority="reference",
            base_revision=w["revision"],
        ),
    )
    db.execute("UPDATE kh.document_revisions SET state = 'retired' WHERE id = %s", (w["revision"],))
    db.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (rev2, w["doc"]))
    before = state(db, w)
    answer = as_indexer(fresh_db, AUTO, (enh["rendition"],))
    assert answer["action"] == "held" and "outdated" in answer["unmet"]
    for rev, digest in ((w["revision"], w["digest"]), (rev2, "digest-2")):
        code = refusal(
            fresh_db,
            "kh_review",
            PROMOTE,
            (enh["rendition"], enh["build"], enh["assessment"], rev, digest, "", False),
        )
        assert code == "P0K12"
    assert state(db, w) == before and promotions(db, w) == []


# --------------------------------------------------------------------------- a pending revision


def pending_world(
    db,
    cluster,
    *,
    sub: str = f"key:{LIVE_KEY}",
    rule: str = "now",
    pol: str = "enh-all",
    authority: str = "reference",
) -> dict:
    """A new document that waits for its first publication, with a native reading of its original."""
    source = db.execute("SELECT sources[1] FROM kh.policies WHERE name = %s", (pol,)).fetchone()[0]
    doc = add_doc(
        db, audience="all", policy=pol, revision=False, source=source, state="draft", authority="reference"
    )
    original = hashlib.sha256(b"pending" + doc.encode()).hexdigest()
    rev = _insert(
        db,
        "document_revisions",
        dict(
            document_id=doc,
            number=1,
            blob_key=f"docs/_in/{doc}/{original}",
            sha256=original,
            size=1,
            content_type=PDF,
            title="Scan",
            labels=[],
            supersedes=[],
            derived_from=[],
            authority=authority,
            policy=pol,
            digest=f"digest-{doc}-1",
            state="pending",
            publish_rule=rule,
            publish_authority=authority if rule != "pending" else None,
            submitted_by_sub=sub,
            submitted_by_type="n8n_workflow" if sub.startswith("key:") else "claude_client",
        ),
    )
    w = {"doc": doc, "original": original, "revision": rev, "digest": f"digest-{doc}-1", "policy": pol}
    w["native_rec"] = add_recognition(db, w, kind="native", fingerprint="fp-native")
    w["native_result"] = w["native_rec"]["result"]
    w["native"] = add_text(db, w, "native", rec=w["native_rec"], assess=False)
    return w


def test_automatic_promotion_publishes_a_pending_revision_under_its_rules(db, fresh_db):
    w = pending_world(db, fresh_db)
    enh = candidate(db, w, "enh")
    answer = as_indexer(fresh_db, AUTO, (enh["rendition"],))
    assert (
        answer["action"] == "promoted" and answer["published"] is True and answer["revision"] == w["revision"]
    )
    assert db.execute(
        "SELECT state, decided_by FROM kh.document_revisions WHERE id = %s", (w["revision"],)
    ).fetchone() == ("published", None)
    now = state(db, w)
    assert now["active"] == enh["rendition"] and now["published"] == w["revision"]
    assert texts(db, w) == tagged("enh")
    assert promotions(db, w)[0]["evidence"]["publication_rule"] == {"rule": "now", "reason": None}


@pytest.mark.parametrize("case", ["approval", "revoked_key", "lowered_authority"])
def test_publication_rules_hold_the_automatic_promotion(db, fresh_db, case):
    """Publication by approval, a revoked key and a lowered authority each hold the candidate."""
    if case == "approval":
        w = pending_world(db, fresh_db, rule="pending", pol="enh-approval")
        want = "review_required"
    elif case == "revoked_key":
        add_api_key(db, "gonekey234", policy="enh-all", revoked=True)
        w = pending_world(db, fresh_db, sub="key:gonekey234")
        want = "submitter_revoked"
    else:
        w = pending_world(db, fresh_db)
        db.execute("UPDATE kh.policies SET max_authority = 'unverified' WHERE name = 'enh-all'")
        want = "policy_changed"
    enh = candidate(db, w, "enh")
    answer = as_indexer(fresh_db, AUTO, (enh["rendition"],))
    assert answer["action"] == "held" and answer["unmet"] == [want]
    assert db.execute(
        "SELECT state FROM kh.document_revisions WHERE id = %s", (w["revision"],)
    ).fetchone() == ("pending",)
    assert state(db, w)["active"] is None and promotions(db, w) == []


def test_an_approver_promotes_the_candidate_of_a_pending_revision(db, fresh_db):
    w = pending_world(db, fresh_db, rule="pending", pol="enh-approval")
    enh = candidate(db, w, "enh")
    with role(fresh_db, "kh_review") as conn:
        code = None
        try:  # above the policy maximum
            conn.execute(
                PROMOTE,
                (
                    enh["rendition"],
                    enh["build"],
                    enh["assessment"],
                    w["revision"],
                    w["digest"],
                    "authoritative",
                    False,
                ),
            )
        except psycopg.Error as exc:
            code = exc.sqlstate
    assert code == "P0K10" and state(db, w)["active"] is None
    answer = promote(fresh_db, w, enh)
    assert answer["published"] is True and answer["authority"] == "reference"
    assert db.execute(
        "SELECT state, decided_by FROM kh.document_revisions WHERE id = %s", (w["revision"],)
    ).fetchone() == ("published", f"u:{APPROVER}")
    assert state(db, w)["active"] == enh["rendition"] and texts(db, w) == tagged("enh")


def test_a_pending_native_text_is_approved_not_promoted(db, fresh_db):
    w = pending_world(db, fresh_db, rule="pending", pol="enh-approval")
    native = add_text(db, w, "n2", rec=w["native_rec"])
    code = refusal(
        fresh_db,
        "kh_review",
        PROMOTE,
        (native["rendition"], native["build"], native["assessment"], w["revision"], w["digest"], "", False),
    )
    assert code == "P0K15"


def test_finished_candidate_of_a_pending_revision_does_not_change_the_review_view(db, fresh_db):
    w = pending_world(db, fresh_db, rule="pending", pol="enh-approval")
    before = view(fresh_db, w["revision"])
    assert before["processing"]["rendition"] == w["native"]["rendition"] and before["candidate"] is None
    enh = candidate(db, w, "enh")
    after = view(fresh_db, w["revision"])
    assert {k: v for k, v in after.items() if k != "candidate"} == {
        k: v for k, v in before.items() if k != "candidate"
    }
    shown = after["candidate"]
    assert shown["rendition"] == enh["rendition"] and shown["origin"] == "enhanced"
    assert shown["build"] == enh["build"] and shown["assessment_id"] == enh["assessment"]
    assert shown["derivation_id"] == enh["derivation"] and shown["assessment"] == "clear"
    assert shown["index_ready"] is True
    # a rejected candidate is no longer offered
    as_review(fresh_db, REJECT, (enh["rendition"], w["revision"], w["digest"], "wrong numbers"))
    assert view(fresh_db, w["revision"])["candidate"] is None


# --------------------------------------------------------------------------- after a promotion


def test_new_native_result_after_a_promotion(db, fresh_db):
    """Scenario "New native result after a promotion": a rederived and a reconverted native result wait for
    an approver; kh_indexer cannot take them."""
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    promote(fresh_db, w, enh)
    promoted = state(db, w)
    # rederive: a new derivation of the same native reading
    rederived = add_text(db, w, "rederived", rec=w["native_rec"])
    assert as_indexer(fresh_db, READY, (rederived["rendition"],)) == {
        "action": "held",
        "reason": "promoted_text_active",
    }
    # reprocess: the superseded native text restored by the worker, and a new reading
    db.execute("UPDATE kh.renditions SET state = 'passed' WHERE id = %s", (w["native"]["rendition"],))
    assert as_indexer(fresh_db, READY, (w["native"]["rendition"],))["reason"] == "promoted_text_active"
    reread = add_text(db, w, "reread", rec=add_recognition(db, w, kind="native", fingerprint="fp-native"))
    assert as_indexer(fresh_db, READY, (reread["rendition"],))["reason"] == "promoted_text_active"
    assert state(db, w) == promoted
    assert audit(db, "rendition_held", w)[-1]["reason"] == "promoted_text_active"
    # the review view offers the newest usable native result as the candidate, with its origin
    shown = view(fresh_db, w["revision"])
    assert shown["processing"]["rendition"] == enh["rendition"]
    assert shown["candidate"]["rendition"] == reread["rendition"] and shown["candidate"]["origin"] == "native"
    # kh_indexer can neither take it through a person's definer nor through the automatic one
    assert (
        refusal(
            fresh_db,
            "kh_indexer",
            PROMOTE,
            (
                rederived["rendition"],
                rederived["build"],
                rederived["assessment"],
                w["revision"],
                w["digest"],
                "",
                False,
            ),
        )
        == "42501"
    )
    answer = as_indexer(fresh_db, AUTO, (rederived["rendition"],))
    assert answer["action"] == "held" and "not_enhanced" in answer["unmet"]
    assert state(db, w) == promoted
    # an approver takes it
    assert promote(fresh_db, w, rederived)["action"] == "promoted"
    assert state(db, w)["active"] == rederived["rendition"] and texts(db, w) == tagged("rederived")


def test_an_approver_takes_a_held_legacy_result_without_a_recognition(db, fresh_db):
    w = world(db, fresh_db)
    promote(fresh_db, w, candidate(db, w, "enh"))
    legacy = add_text(db, w, "legacy")  # legacy-v1: no recognition row, no derivation, no assessment
    assert as_indexer(fresh_db, READY, (legacy["rendition"],))["reason"] == "promoted_text_active"
    assert promote(fresh_db, w, legacy, assessment=None)["action"] == "promoted"
    assert state(db, w)["active"] == legacy["rendition"] and texts(db, w) == tagged("legacy")


def test_title_change_keeps_the_promoted_text(db, fresh_db):
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    promote(fresh_db, w, enh)
    rev2 = _insert(
        db,
        "document_revisions",
        dict(
            document_id=w["doc"],
            number=2,
            blob_key=f"docs/{w['doc']}/rev2/{w['original']}",
            sha256=w["original"],
            size=1,
            content_type=PDF,
            title="A new title",
            labels=[],
            supersedes=[],
            derived_from=[],
            authority="reference",
            policy="enh-all",
            digest="digest-2",
            state="pending",
            publish_rule="now",
            publish_authority="reference",
            base_revision=w["revision"],
            submitted_by_sub=f"key:{LIVE_KEY}",
            submitted_by_type="n8n_workflow",
        ),
    )
    # a native result of the same original does not publish it with another text
    other = add_text(db, w, "other", rec=w["native_rec"])
    assert as_indexer(fresh_db, READY, (other["rendition"],))["reason"] == "promoted_text_active"
    # the worker publishes a metadata-only revision with the active text
    assert as_indexer(fresh_db, READY, (enh["rendition"],))["action"] == "published"
    now = state(db, w)
    assert now["published"] == rev2 and now["title"] == "A new title"
    assert now["active"] == enh["rendition"] and texts(db, w) == tagged("enh")
    assert {r[1] for r in now["chunks"]} == {rev2}


def test_new_index_of_a_promoted_text(db, fresh_db):
    """Scenario "New index of a promoted text": a move and a new embedding model keep the promoted text."""
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    promote(fresh_db, w, enh)
    with psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB), autocommit=True) as conn:
        conn.execute("SELECT kh.move_document(%s, 'all', 'mgmt', false, false)", (w["doc"],))
    moved = state(db, w)
    assert moved["active"] == enh["rendition"] and moved["build"] is None
    assert {r[3] for r in moved["chunks"]} == {"mgmt"} and texts(db, w) == tagged("enh")
    assert db.execute(
        "SELECT count(*) FROM kh.index_jobs WHERE kind = 'build_index' AND payload ->> 'rendition_id' = %s",
        (enh["rendition"],),
    ).fetchone() == (1,)
    content_hash = db.execute(
        "SELECT chunks_sha256 FROM kh.index_builds WHERE id = %s", (enh["build"],)
    ).fetchone()
    assert content_hash is None  # the builds of the old group are gone
    build = add_build(db, w, enh["rendition"], "enh", "content-of-the-new-group")
    assert as_indexer(fresh_db, "SELECT kh.refresh_active_build(%s)", (build,))["action"] == "refreshed"
    assert state(db, w)["build"] == build and state(db, w)["active"] == enh["rendition"]
    # a new embedding model: a new index identity and a new build of the same text
    db.execute("UPDATE kh.index_identity SET model = 'fake-2'")
    newer = add_build(db, w, enh["rendition"], "enh", "content-of-the-new-model")
    assert as_indexer(fresh_db, "SELECT kh.refresh_active_build(%s)", (newer,))["action"] == "refreshed"
    now = state(db, w)
    assert now["active"] == enh["rendition"] and now["build"] == newer and texts(db, w) == tagged("enh")
    assert {r[3] for r in now["chunks"]} == {"mgmt"}


# --------------------------------------------------------------------------- reject and roll back


def test_rollback(db, fresh_db):
    """Scenario "Rollback": search and reads return the earlier text."""
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    promote(fresh_db, w, enh)
    answer = rollback(fresh_db, w, w["native"])
    assert answer["action"] == "rolled_back" and answer["previous"] == enh["rendition"]
    now = state(db, w)
    assert now["active"] == w["native"]["rendition"] and now["build"] == w["native"]["build"]
    assert texts(db, w) == tagged("native")
    assert rendition_state(db, w["native"]["rendition"]) == "passed"
    assert rendition_state(db, enh["rendition"]) == "superseded"
    row = promotions(db, w)[-1]
    assert row["action"] == "rollback" and row["person"] == APPROVER
    assert row["from"] == enh["rendition"] and row["to"] == w["native"]["rendition"]
    assert row["fingerprint"] == "fp-vlm" and row["derivation"] == enh["derivation"]
    assert audit(db, "rendition_rolled_back", w)[0]["rendition"] == w["native"]["rendition"]
    with psycopg.connect(fresh_db.dsn("kh_app", FRESH_DB), autocommit=True) as conn:
        conn.execute(
            "SELECT set_config('kh.audiences', 'all', false), set_config('kh.sub', 'u:a@example.test',"
            " false), set_config('kh.principal_type', 'claude_client', false),"
            " set_config('kh.policy', '', false)"
        )
        assert {h[2] for h in search_hits(conn, "alpha") if h[0] == w["doc"]} <= tagged("native")
        assert {h[1] for h in search_hits(conn, "alpha") if h[0] == w["doc"]} == {w["native"]["rendition"]}


def test_rollback_without_a_fitting_build_queues_a_rebuild(db, fresh_db):
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    promote(fresh_db, w, enh)
    db.execute("DELETE FROM kh.index_builds WHERE id = %s", (w["native"]["build"],))
    before = state(db, w)
    answer = rollback(fresh_db, w, w["native"])
    assert answer["action"] == "awaiting_index"
    assert state(db, w) == before
    assert db.execute(
        "SELECT state FROM kh.index_jobs WHERE kind = 'build_index' AND payload ->> 'rendition_id' = %s",
        (w["native"]["rendition"],),
    ).fetchall() == [("queued",)]


def test_rejected_text(db, fresh_db):
    """Scenario "Rejected text": a rejected rollback target changes nothing; a rejected candidate is never
    promoted."""
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    promote(fresh_db, w, enh)
    answer = as_review(fresh_db, REJECT, (w["native"]["rendition"], w["revision"], w["digest"], "misread"))
    assert answer["action"] == "rejected"
    before = state(db, w)
    code = refusal(
        fresh_db,
        "kh_review",
        ROLLBACK,
        (w["native"]["rendition"], w["native"]["build"], None, w["revision"], w["digest"], "back"),
    )
    assert code == "P0K15" and state(db, w) == before
    other = candidate(db, w, "other", fingerprint="fp-other")
    as_review(fresh_db, REJECT, (other["rendition"], w["revision"], w["digest"], "misread"))
    assert (
        refusal(
            fresh_db,
            "kh_review",
            PROMOTE,
            (other["rendition"], other["build"], other["assessment"], w["revision"], w["digest"], "", False),
        )
        == "P0K15"
    )
    rejected = [p for p in promotions(db, w) if p["action"] == "reject"]
    assert [p["to"] for p in rejected] == [w["native"]["rendition"], other["rendition"]]
    assert rejected[1]["evidence"]["checks"] and rejected[1]["assessment"] == other["assessment"]
    assert state(db, w) == before
    # the active text is rolled back, not rejected
    assert (
        refusal(fresh_db, "kh_review", REJECT, (enh["rendition"], w["revision"], w["digest"], "")) == "P0K12"
    )


def test_reject_then_reassess_promotes_nothing(db, fresh_db):
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh", outcome="uncertain", compared=None)
    as_review(fresh_db, REJECT, (enh["rendition"], w["revision"], w["digest"], "numbers differ"))
    add_assessment(db, enh, compared=w["native_result"])  # reassessed: clear now
    answer = as_indexer(fresh_db, AUTO, (enh["rendition"],))
    assert answer["action"] == "held" and answer["unmet"] == ["person_decided"]
    assert state(db, w)["active"] == w["native"]["rendition"]


def test_rollback_then_reassess_promotes_nothing(db, fresh_db):
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    promote(fresh_db, w, enh)
    rollback(fresh_db, w, w["native"])
    again = candidate(db, w, "again")  # the same recognition fingerprint, a new attempt, clear
    for rendition in (enh["rendition"], again["rendition"]):
        answer = as_indexer(fresh_db, AUTO, (rendition,))
        assert answer["action"] == "held" and "person_decided" in answer["unmet"]
    assert as_indexer(fresh_db, AUTO, (again["rendition"],))["unmet"] == ["person_decided"]
    assert state(db, w)["active"] == w["native"]["rendition"] and texts(db, w) == tagged("native")


async def test_history_of_a_retired_revision_shows_the_text_active_now(db, fresh_db):
    w = world(db, fresh_db)
    rev2 = _insert(
        db,
        "document_revisions",
        dict(
            document_id=w["doc"],
            number=2,
            blob_key=f"docs/{w['doc']}/rev2/{w['original']}",
            sha256=w["original"],
            size=1,
            content_type=PDF,
            title="Renamed",
            labels=[],
            supersedes=[],
            derived_from=[],
            authority="reference",
            policy="enh-all",
            digest="digest-2",
            state="published",
            published_authority="reference",
            base_revision=w["revision"],
        ),
    )
    db.execute("UPDATE kh.document_revisions SET state = 'retired' WHERE id = %s", (w["revision"],))
    db.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (rev2, w["doc"]))
    w2 = {**w, "revision": rev2, "digest": "digest-2"}
    enh = candidate(db, w2, "enh")

    async def shown() -> str | None:
        conn = await psycopg.AsyncConnection.connect(fresh_db.dsn("kh_app", FRESH_DB), autocommit=True)
        try:
            await conn.execute(
                "SELECT set_config('kh.audiences', 'all', false),"
                " set_config('kh.sub', 'u:a@example.test', false),"
                " set_config('kh.principal_type', 'claude_client', false)"
            )
            got = await content._rendition_of(
                SimpleNamespace(conn=conn), uuid.UUID(w["doc"]), {"sha256": w["original"]}
            )
        finally:
            await conn.close()
        return None if got is None else got["id"]

    assert await shown() == w["native"]["rendition"]
    promote(fresh_db, w2, enh)
    assert await shown() == enh["rendition"]
    rollback(fresh_db, w2, w["native"])
    assert await shown() == w["native"]["rendition"]


# --------------------------------------------------------------------------- who may decide


@pytest.mark.parametrize("name", ["kh_indexer", "kh_app"])
def test_only_kh_review_executes_the_person_definers(db, fresh_db, name):
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    for sql, params in (
        (PROMOTE, (enh["rendition"], enh["build"], enh["assessment"], w["revision"], w["digest"], "", False)),
        (REJECT, (enh["rendition"], w["revision"], w["digest"], "")),
        (ROLLBACK, (w["native"]["rendition"], w["native"]["build"], None, w["revision"], w["digest"], "")),
    ):
        assert refusal(fresh_db, name, sql, params) == "42501"
    assert refusal(fresh_db, "kh_review", AUTO, (enh["rendition"],)) == "42501"
    assert refusal(fresh_db, "kh_app", AUTO, (enh["rendition"],)) == "42501"
    assert state(db, w)["active"] == w["native"]["rendition"]


def test_no_approver_the_public_zone_and_a_stale_id_fail(db, fresh_db):
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    hr = world(db, fresh_db, audience="hr")
    hr_enh = candidate(db, hr, "hr-enh")
    args = (enh["rendition"], enh["build"], enh["assessment"], w["revision"], w["digest"], "", False)
    assert refusal(fresh_db, "kh_review", PROMOTE, args, sub=f"u:{STRANGER}") == "P0K13"
    assert refusal(fresh_db, "kh_review", PROMOTE, args, sub="key:feedkey234") == "P0K13"
    assert (
        refusal(
            fresh_db,
            "kh_review",
            PROMOTE,
            (
                hr_enh["rendition"],
                hr_enh["build"],
                hr_enh["assessment"],
                hr["revision"],
                hr["digest"],
                "",
                False,
            ),
            zone="public",
        )
        == "P0K13"
    )
    assert (
        refusal(
            fresh_db,
            "kh_review",
            PROMOTE,
            (uid(), enh["build"], enh["assessment"], w["revision"], w["digest"], "", False),
        )
        == "P0K13"
    )
    assert (
        refusal(
            fresh_db,
            "kh_review",
            REJECT,
            (enh["rendition"], w["revision"], w["digest"], ""),
            sub=f"u:{STRANGER}",
        )
        == "P0K13"
    )
    assert (
        refusal(
            fresh_db,
            "kh_review",
            ROLLBACK,
            (w["native"]["rendition"], w["native"]["build"], None, w["revision"], w["digest"], ""),
            sub=f"u:{STRANGER}",
        )
        == "P0K13"
    )
    # stale: the digest of an older proposal, and a withdrawn document
    assert (
        refusal(fresh_db, "kh_review", PROMOTE, (*args[:4], "digest-of-an-older-proposal", "", False))
        == "P0K12"
    )
    db.execute("UPDATE kh.documents SET state = 'withdrawn' WHERE id = %s", (w["doc"],))
    assert refusal(fresh_db, "kh_review", PROMOTE, args) == "P0K12"
    assert promotions(db, w) == [] and promotions(db, hr) == []
    # the local zone serves the local-only group
    assert promote(fresh_db, hr, hr_enh)["action"] == "promoted"


# --------------------------------------------------------------------------- at the same time


def _run_all(*jobs) -> list:
    """Run each job in its own thread, started together; the result or the SQLSTATE of each."""
    barrier = threading.Barrier(len(jobs))
    out: list = [None] * len(jobs)

    def go(i, job):
        barrier.wait()
        try:
            out[i] = job()
        except psycopg.Error as exc:
            out[i] = exc.sqlstate

    threads = [threading.Thread(target=go, args=(i, j)) for i, j in enumerate(jobs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def test_two_promotions_at_once(db, fresh_db):
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    got = _run_all(lambda: promote(fresh_db, w, enh), lambda: promote(fresh_db, w, enh))
    assert sorted(str(g if isinstance(g, str) else g["action"]) for g in got) == ["P0K12", "promoted"]
    assert len(promotions(db, w)) == 1 and texts(db, w) == tagged("enh")
    # two different candidates: one after the other, never a mix
    first, second = (
        candidate(db, w, "first", fingerprint="fp-a"),
        candidate(db, w, "second", fingerprint="fp-b"),
    )
    got = _run_all(lambda: promote(fresh_db, w, first), lambda: promote(fresh_db, w, second))
    assert [g["action"] for g in got] == ["promoted", "promoted"]
    now = state(db, w)
    winner = {first["rendition"]: first, second["rendition"]: second}[now["active"]]
    assert now["build"] == winner["build"] and texts(db, w) == tagged(winner["tag"])
    assert db.execute(
        "SELECT count(*) FROM kh.index_builds WHERE document_id = %s AND state = 'active'", (w["doc"],)
    ).fetchone() == (1,)


def test_promotion_against_a_move(db, fresh_db):
    for _ in range(3):
        w = world(db, fresh_db)
        enh = candidate(db, w, "enh")

        def move(doc=w["doc"]):
            with psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB), autocommit=True) as conn:
                return conn.execute(
                    "SELECT kh.move_document(%s, 'all', 'mgmt', false, false)", (doc,)
                ).fetchone()

        got_promote, got_move = _run_all(lambda w=w, enh=enh: promote(fresh_db, w, enh), move)
        assert got_move == ("all",)  # the move never fails, never deadlocks
        now = state(db, w)
        assert {r[3] for r in now["chunks"]} == {"mgmt"} and now["build"] is None
        if isinstance(got_promote, dict) and got_promote["action"] == "promoted":
            assert now["active"] == enh["rendition"] and texts(db, w) == tagged("enh")
        else:  # the move came first: the build of the old group is gone
            assert got_promote in ("P0K12",) or got_promote["action"] == "awaiting_index"
            assert now["active"] == w["native"]["rendition"] and texts(db, w) == tagged("native")


def test_searches_during_promotion_and_rollback_see_one_text(db, fresh_db):
    w = world(db, fresh_db)
    cands = [candidate(db, w, f"enh{i}", fingerprint=f"fp-{i}") for i in range(5)]
    tags = {w["native"]["rendition"]: "native", **{c["rendition"]: c["tag"] for c in cands}}
    errors: list[str] = []
    done = {"search": 0, "read": 0}
    lock = threading.Lock()
    stop = threading.Event()

    def reader(kind: str) -> None:
        with psycopg.connect(fresh_db.dsn("kh_app", FRESH_DB), autocommit=True) as conn:
            conn.execute(
                "SELECT set_config('kh.audiences', 'all', false), set_config('kh.sub',"
                " 'u:a@example.test', false), set_config('kh.principal_type', 'claude_client', false),"
                " set_config('kh.policy', '', false)"
            )
            while not stop.is_set():
                try:
                    if kind == "search":
                        hits = [h for h in search_hits(conn, "alpha") if h[0] == w["doc"]]
                        if not hits or len({h[1] for h in hits}) != 1:
                            raise AssertionError(f"search saw {hits}")
                        if any(tags[hits[0][1]] not in h[2].split() for h in hits):
                            raise AssertionError(f"search saw a mix: {hits}")
                    else:
                        rows = conn.execute(
                            "SELECT array_agg(ARRAY[rendition_id::text, text] ORDER BY ordinal)"
                            " FROM kh.chunks WHERE document_id = %s",
                            (w["doc"],),
                        ).fetchone()[0]
                        if not rows or len(rows) != PARTS or len({r[0] for r in rows}) != 1:
                            raise AssertionError(f"read saw {rows}")
                        if any(tags[r[0]] not in r[1].split() for r in rows):
                            raise AssertionError(f"read saw a mix: {rows}")
                except AssertionError as exc:
                    errors.append(f"{kind}: {exc}")
                with lock:
                    done[kind] += 1

    threads = [threading.Thread(target=reader, args=(k,)) for k in ("search", "read") * 2]
    for t in threads:
        t.start()
    try:
        while sum(done.values()) < 8:
            time.sleep(0.01)
        at_start = sum(done.values())
        for c in cands:
            assert promote(fresh_db, w, c)["action"] == "promoted"
            time.sleep(0.02)
            assert rollback(fresh_db, w, w["native"])["action"] == "rolled_back"
            time.sleep(0.02)
        during = sum(done.values()) - at_start
    finally:
        stop.set()
        for t in threads:
            t.join()
    assert during >= 10, during
    assert errors == []
    assert texts(db, w) == tagged("native")


# --------------------------------------------------------------------------- the review service


def review_config() -> KhConfig:
    def group(local_only: bool) -> GroupConfig:
        return GroupConfig(members=["ann"], approvers=["ann"], local_only=local_only)

    return KhConfig(
        people={"ann": APPROVER}, groups={"all": group(False), "hr": group(True), "mgmt": group(False)}
    )


@pytest.fixture
async def review_ctx(db, web_settings, tmp_path):
    pw = tmp_path / "review.pw"
    pw.write_text("unused-with-trust-auth")
    pool = make_review_pool(web_settings.model_copy(update={"db_review_password_file": pw}))
    await pool.open(wait=True)
    try:
        yield ReviewContext(
            settings=SimpleNamespace(review_session_minutes=5, trust_zone="local"),
            config=review_config(),
            signer=None,
            key=b"",
            upstream=None,
            pool=pool,
            membership=None,
        )
    finally:
        await pool.close()


async def test_review_service_promotes_rejects_and_rolls_back_with_the_ids_the_person_saw(
    db, fresh_db, review_ctx
):
    w = world(db, fresh_db)
    enh = candidate(db, w, "enh")
    shown = view(fresh_db, w["revision"])["candidate"]
    decision = service.CandidateDecision(
        "promote_candidate",
        w["digest"],
        shown["rendition"],
        build=shown["build"],
        assessment=shown["assessment_id"],
    )
    with pytest.raises(service.NotFound):
        await service.decide_candidate(review_ctx, STRANGER, w["revision"], decision)
    stale = service.CandidateDecision(
        "promote_candidate", "old-digest", enh["rendition"], build=enh["build"], assessment=enh["assessment"]
    )
    with pytest.raises(service.ProposalChanged):
        await service.decide_candidate(review_ctx, APPROVER, w["revision"], stale)
    done = await service.decide_candidate(review_ctx, APPROVER, w["revision"], decision)
    assert done == service.CandidateOutcome("promoted", w["revision"], w["doc"], enh["rendition"], False)
    assert state(db, w)["active"] == enh["rendition"]

    other = candidate(db, w, "other", fingerprint="fp-other")
    reject = service.CandidateDecision("reject_candidate", w["digest"], other["rendition"], note="misread")
    assert (await service.decide_candidate(review_ctx, APPROVER, w["revision"], reject)).state == "rejected"
    promote_rejected = service.CandidateDecision(
        "promote_candidate",
        w["digest"],
        other["rendition"],
        build=other["build"],
        assessment=other["assessment"],
    )
    with pytest.raises(service.ExtractionUnusable):
        await service.decide_candidate(review_ctx, APPROVER, w["revision"], promote_rejected)

    back = service.CandidateDecision(
        "rollback",
        w["digest"],
        w["native"]["rendition"],
        build=w["native"]["build"],
        note="the table was better",
    )
    model = db.execute("SELECT model FROM kh.index_identity").fetchone()[0]
    db.execute("UPDATE kh.index_identity SET model = 'another-model'")  # no build of the text fits
    with pytest.raises(service.IndexNotReady):
        await service.decide_candidate(review_ctx, APPROVER, w["revision"], back)
    assert state(db, w)["active"] == enh["rendition"]
    db.execute("UPDATE kh.index_identity SET model = %s", (model,))
    assert (await service.decide_candidate(review_ctx, APPROVER, w["revision"], back)).state == "rolled_back"
    assert state(db, w)["active"] == w["native"]["rendition"] and texts(db, w) == tagged("native")
