"""Migration 0040: hold, verification and override rules of a policy (plan 163, 3.8 and 3.9).

Scenarios of openspec/changes/staged-document-processing/specs/document-enhancement/spec.md: "Provisional
text is not allowed", "Verification is required", "Required enhancement fails", "Ordinary approval does not
override", "Override", "Queue is full", "Ended job leaves the text provisional", "Native text is accepted"
and "Native text after a promotion". The rule decides from the policy, kh.promotions and kh.verifications;
kh.enhancements only chooses the reason. Every policy here writes ``provisional`` explicitly.
"""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import psycopg
import pytest

from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.db.pool import make_review_pool
from knowledge_hub.review import service
from knowledge_hub.review.auth import ReviewContext
from tests.integration.test_candidate_promotion import (
    APPROVER,
    PDF,
    PROMOTE,
    READY,
    REJECT,
    ROLLBACK,
    add_recognition,
    add_text,
    audit,
    candidate,
    policy,
    promotions,
    state,
    tagged,
    texts,
    uid,
    view,
    world,
)
from tests.support.pg import FRESH_DB
from tests.support.processed import add_api_key, ensure_index_identity
from tests.support.seed import _insert, add_doc

pytestmark = pytest.mark.integration

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PROFILE = "granite-full"
OVERRIDE = "SELECT kh.publish_with_override(%s, %s, %s, %s, %s, %s, %s, %s::text[], %s)"
ACCEPT_NATIVE = "SELECT kh.accept_native(%s, %s, %s, %s)"
PUBLISH = "SELECT kh.publish_revision(%s, %s, %s, %s, %s)"
VERIFY = "SELECT kh.verify_rendition(%s, %s, %s, %s, %s, %s::jsonb, 'compared page by page')"
PROVISIONAL = "SELECT kh.provisional(%s)"
WHY = "the scanned numbers were compared by hand"
ENHANCEMENT_REASONS = (
    "awaiting_enhancement",
    "enhancement_failed",
    "enhancement_unresolved",
    "enhancement_not_available",
)
# a state of the enhancement -> the reason people see under hold
CASES = {
    "succeeded": "awaiting_enhancement",
    "failed": "enhancement_failed",
    "cancelled": "enhancement_unresolved",
    "rejected": "enhancement_unresolved",
    "not_available": "enhancement_not_available",
    "queue_full": "awaiting_enhancement",
    "admission_off": "awaiting_enhancement",
    "runtime_away": "awaiting_enhancement",
}
KEYS = {"hold": "holdkey234", "allow": "allowkey23", "approval": "apprkey234", "off": "offkey2345"}


# --------------------------------------------------------------------------- the world


@pytest.fixture
def db(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        for name in ("all", "hr", "mgmt", "ovr"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        common = dict(
            content_types=[PDF, DOCX],
            promotion="review",
            enhancement_profile=PROFILE,
            override_approvers="ovr",
        )
        policy(conn, "hold", "all", provisional="hold", **common)
        policy(conn, "allow", "all", provisional="allow", **common)
        policy(
            conn, "approval", "all", provisional="hold", publish="approval", on_update="approval", **common
        )
        policy(conn, "off", "all", enhancement="off", provisional="hold", **common)
        conn.execute("INSERT INTO kh.approvers (audience, email) VALUES ('all', %s)", (APPROVER,))
        for pol, key in KEYS.items():
            add_api_key(conn, key, policy=pol)
        ensure_index_identity(conn)
        yield conn


def person(
    cluster,
    name: str = "kh_review",
    *,
    groups: str = "all,ovr",
    sub: str = f"u:{APPROVER}",
    kind: str = "reviewer",
) -> psycopg.Connection:
    """A connection as ``name`` with the caller settings of one request: ``groups`` are the person's
    groups now (the override group ovr included by default)."""
    conn = psycopg.connect(cluster.dsn(name, FRESH_DB), autocommit=True)
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false), set_config('kh.zone', 'local', false),"
        " set_config('kh.principal_type', %s, false), set_config('kh.sub', %s, false),"
        " set_config('kh.policy', '', false)",
        (groups, kind, sub),
    )
    return conn


def call(cluster, sql: str, params: tuple, **kw):
    with person(cluster, **kw) as conn:
        return conn.execute(sql, params).fetchone()[0]


def refused(cluster, sql: str, params: tuple, **kw) -> tuple[str | None, str | None, str | None]:
    """(SQLSTATE, message, detail) of the refusal, or Nones when the statement succeeds."""
    with person(cluster, **kw) as conn:
        try:
            conn.execute(sql, params)
        except psycopg.Error as exc:
            return exc.sqlstate, exc.diag.message_primary, exc.diag.message_detail
    return None, None, None


def as_indexer(cluster, sql: str, params: tuple):
    with psycopg.connect(cluster.dsn("kh_indexer", FRESH_DB), autocommit=True) as conn:
        return conn.execute(sql, params).fetchone()[0]


def seen(cluster, rev: str, **kw) -> dict:
    """kh.revision_view as the person (a member of the override group by default)."""
    with person(cluster, **kw) as conn:
        return conn.execute("SELECT kh.revision_view(%s)", (rev,)).fetchone()[0]


def provisional(cluster, doc: str):
    return as_indexer(cluster, PROVISIONAL, (doc,))


def revision_row(db, rev: str) -> tuple:
    return db.execute("SELECT state, decided_by FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone()


def new_document(db, pol: str, *, content_type: str = PDF, rule: str = "now") -> dict:
    """A new document that waits for its first publication, with a passed native text of its original."""
    doc = add_doc(
        db, audience="all", policy=pol, revision=False, source="seed", state="draft", authority="reference"
    )
    original = hashlib.sha256(b"new" + doc.encode()).hexdigest()
    key = KEYS[pol]
    rev = _insert(
        db,
        "document_revisions",
        dict(
            document_id=doc,
            number=1,
            blob_key=f"docs/_in/{doc}/{original}",
            sha256=original,
            size=1,
            content_type=content_type,
            title="Scan",
            labels=[],
            supersedes=[],
            derived_from=[],
            authority="reference",
            policy=pol,
            digest=f"digest-{doc}-1",
            state="pending",
            publish_rule=rule,
            publish_authority="reference" if rule != "pending" else None,
            submitted_by_sub=f"key:{key}",
            submitted_by_type="n8n_workflow",
        ),
    )
    w = {
        "doc": doc,
        "original": original,
        "revision": rev,
        "digest": f"digest-{doc}-1",
        "policy": pol,
        "published": None,
    }
    w["native_rec"] = add_recognition(db, w, kind="native", fingerprint="fp-native")
    w["native_result"] = w["native_rec"]["result"]
    w["text"] = add_text(db, w, "new", rec=w["native_rec"])
    return w


def update(db, w: dict, *, rule: str = "now") -> dict:
    """A pending update with another original on the published revision of ``w``, with its native text."""
    original = hashlib.sha256(b"update" + w["doc"].encode()).hexdigest()
    rev = _insert(
        db,
        "document_revisions",
        dict(
            document_id=w["doc"],
            number=2,
            blob_key=f"docs/_in/{w['doc']}/{original}",
            sha256=original,
            size=1,
            content_type=PDF,
            title="Scan 2",
            labels=[],
            supersedes=[],
            derived_from=[],
            authority="reference",
            base_revision=w["revision"],
            policy=w["policy"],
            digest=f"digest-{w['doc']}-2",
            state="pending",
            publish_rule=rule,
            publish_authority="reference" if rule != "pending" else None,
            submitted_by_sub=f"key:{KEYS[w['policy']]}",
            submitted_by_type="n8n_workflow",
        ),
    )
    u = dict(w, original=original, revision=rev, digest=f"digest-{w['doc']}-2", published=w["revision"])
    u["native_rec"] = add_recognition(db, u, kind="native", fingerprint="fp-native")
    u["native_result"] = u["native_rec"]["result"]
    u["text"] = add_text(db, u, "update", rec=u["native_rec"])
    u["before"] = w
    return u


def reprocess(db, w: dict) -> dict:
    """A new native reading and text of the published original of ``w``."""
    r = dict(w, published=w["revision"])
    r["native_rec"] = add_recognition(db, r, kind="native", fingerprint="fp-native")
    r["native_result"] = r["native_rec"]["result"]
    r["text"] = add_text(db, r, "reread", rec=r["native_rec"])
    r["before"] = w
    return r


def target(db, cluster, kind: str, pol: str) -> dict:
    """A native text ready for kh.rendition_ready: of a new document, of an update of a published one, or
    a reprocess of the published original."""
    if kind == "new":
        return new_document(db, pol)
    w = world(db, cluster, pol=pol)
    return update(db, w) if kind == "update" else reprocess(db, w)


def enhancement_state(db, cluster, w: dict, case: str) -> None:
    """Record what happened to the enhancement of ``w``'s original (3.8, "The state of the queue opens
    nothing")."""
    if case == "not_available":
        db.execute(
            "INSERT INTO kh.profile_state (kind, profile, content_type, problems) VALUES ('profile', %s, %s,"
            " %s::jsonb) ON CONFLICT (kind, profile, content_type)"
            " DO UPDATE SET problems = EXCLUDED.problems",
            (PROFILE, PDF, json.dumps([{"code": "unsupported_content_type", "message": "no"}])),
        )
        return
    row = {
        "succeeded": "succeeded",
        "failed": "failed",
        "cancelled": "cancelled",
        "rejected": "succeeded",
        "queue_full": "not_queued",
        "admission_off": "not_queued",
        "runtime_away": "waiting_runtime",
    }[case]
    db.execute(
        "INSERT INTO kh.enhancements (document_id, sha256, fingerprint, state, reason, requested_by)"
        " VALUES (%s, %s, 'fp-vlm', %s, %s, 'policy')",
        (w["doc"], w["original"], row, "queue_full" if case == "queue_full" else None),
    )
    if case == "admission_off":
        db.execute("UPDATE kh.enhancement_control SET admission = false")
    if case in ("succeeded", "rejected"):
        w["enhanced"] = candidate(db, w, "enh")
    if case == "rejected":
        call(cluster, REJECT, (w["enhanced"]["rendition"], w["revision"], w["digest"], "numbers differ"))


def snapshot(db, w: dict) -> dict:
    return {"doc": state(db, w), "revision": revision_row(db, w["revision"])}


def run_row(db, cluster, *, kind: str, case: str, provisional_rule: str, verification: str = "none") -> None:
    """One row of the table of 3.8 for one state of the enhancement."""
    pol = provisional_rule
    db.execute("UPDATE kh.policies SET verification = %s WHERE name = %s", (verification, pol))
    if case == "admission_off":
        db.execute("INSERT INTO kh.enhancement_control (id) VALUES (true) ON CONFLICT DO NOTHING")
    w = target(db, cluster, kind, pol)
    enhancement_state(db, cluster, w, case)
    before = snapshot(db, w)
    held = []
    if pol == "hold":
        held.append(CASES[case])
    if verification == "required":
        held.append("verification_required")
    for _ in range(2):  # a repeated kh.rendition_ready changes nothing
        answer = as_indexer(cluster, READY, (w["text"]["rendition"],))
        if held:
            assert answer == {"action": "held", "reason": held[0]}
            assert snapshot(db, w) == before
    if held:
        event = audit(db, "rendition_held", w)[-1]
        assert event["requirements"] == held and event["rendition"] == w["text"]["rendition"]
        # the earlier accepted text stays published (nothing for a new document)
        if kind == "new":
            assert state(db, w)["published"] is None and revision_row(db, w["revision"])[0] == "pending"
        else:
            assert state(db, w)["active"] == w["before"]["native"]["rendition"]
            assert texts(db, w) == tagged("native")
        return
    # allow: the native text is published or activated and stays provisional
    assert state(db, w)["active"] == w["text"]["rendition"]
    assert texts(db, w) == tagged(w["text"]["tag"])
    assert provisional(cluster, w["doc"]) is True


# --------------------------------------------------------------------------- the table of 3.8


@pytest.mark.parametrize("verification", ["none", "required"])
@pytest.mark.parametrize("provisional_rule", ["hold", "allow"])
@pytest.mark.parametrize("case", sorted(CASES))
@pytest.mark.parametrize("kind", ["new", "update", "reprocess"])
def test_each_row_of_the_table_for_each_state_of_the_enhancement(
    db, fresh_db, kind, case, provisional_rule, verification
):
    run_row(db, fresh_db, kind=kind, case=case, provisional_rule=provisional_rule, verification=verification)


@pytest.mark.parametrize("kind", ["new", "update", "reprocess"])
def test_provisional_text_is_not_allowed(db, fresh_db, kind):
    """Scenario "Provisional text is not allowed": the new revision stays pending and the earlier
    published revision stays searchable."""
    run_row(db, fresh_db, kind=kind, case="queue_full", provisional_rule="hold")
    run_row(db, fresh_db, kind=kind, case="runtime_away", provisional_rule="hold")


@pytest.mark.parametrize("kind", ["new", "update", "reprocess"])
def test_required_enhancement_fails(db, fresh_db, kind):
    """Scenario "Required enhancement fails": held with enhancement_failed; the earlier text stays."""
    run_row(db, fresh_db, kind=kind, case="failed", provisional_rule="hold")


@pytest.mark.parametrize("rule", ["hold", "allow"])
@pytest.mark.parametrize("case", ["queue_full", "admission_off"])
def test_queue_is_full(db, fresh_db, case, rule):
    """Scenario "Queue is full": held under hold, published as provisional under allow, and an earlier
    accepted text of a held document stays published."""
    run_row(db, fresh_db, kind="update", case=case, provisional_rule=rule)


@pytest.mark.parametrize("case", ["succeeded", "failed", "cancelled", "rejected"])
def test_ended_job_leaves_the_text_provisional(db, fresh_db, case):
    """Scenario "Ended job leaves the text provisional"."""
    run_row(db, fresh_db, kind="reprocess", case=case, provisional_rule="allow")
    doc = db.execute("SELECT document_id FROM kh.enhancements ORDER BY created_at DESC LIMIT 1").fetchone()[0]
    assert provisional(fresh_db, str(doc)) is True


def test_mode_off_behaves_as_before(db, fresh_db):
    """``mode: off``: published by today's rules, never provisional, nothing held, nothing to override."""
    new = new_document(db, "off")
    assert as_indexer(fresh_db, READY, (new["text"]["rendition"],))["action"] == "published"
    assert provisional(fresh_db, new["doc"]) is False
    w = world(db, fresh_db, pol="off")
    again = reprocess(db, w)
    assert as_indexer(fresh_db, READY, (again["text"]["rendition"],))["action"] == "activated"
    assert provisional(fresh_db, w["doc"]) is False
    shown = view(fresh_db, w["revision"])
    assert shown["hold_reason"] is None and shown["may_override"] is False and shown["provisional"] is False
    approval = new_document(db, "off", rule="pending")
    db.execute("UPDATE kh.policies SET publish = 'approval' WHERE name = 'off'")
    answer = call(
        fresh_db,
        PUBLISH,
        (approval["revision"], approval["digest"], "", approval["text"]["rendition"], False),
    )
    assert answer["state"] == "published" and audit(db, "publication_overridden", approval) == []


def test_authored_text_is_never_held_and_no_role_runs_the_internal_functions(db, fresh_db):
    """Verification and enhancement cover converted documents; Markdown follows publish as today."""
    db.execute("UPDATE kh.policies SET verification = 'required' WHERE name = 'hold'")
    w = world(db, fresh_db, pol="hold")
    rendition = w["native"]["rendition"]
    assert db.execute("SELECT kh.hold_reasons(%s, 'text/markdown', false)", (rendition,)).fetchone() == ([],)
    assert db.execute("SELECT kh.hold_reasons(%s, %s, false)", (rendition, PDF)).fetchone() == (
        ["awaiting_enhancement", "verification_required"],
    )
    for name in (
        "hold_reasons(uuid, text, boolean)",
        "check_hold(uuid, text, text[], boolean)",
        "decision_counts(uuid, text)",
        "text_provisional(uuid)",
        "publish_revision_as(uuid, text, text, uuid, boolean, text[])",
        "promote_candidate_as(uuid, uuid, uuid, uuid, text, text, boolean, text[])",
        "rollback_rendition_as(uuid, uuid, uuid, uuid, text, text, text[])",
    ):
        for role_name in ("kh_app", "kh_review", "kh_indexer", "kh_bi"):
            assert db.execute(
                "SELECT has_function_privilege(%s, %s, 'EXECUTE')", (role_name, f"kh.{name}")
            ).fetchone() == (False,), (role_name, name)


# --------------------------------------------------------------------------- ordinary approval and override


def held_revision(db, cluster, reason: str) -> dict:
    """A new document under a policy that publishes by approval, whose native text one rule holds."""
    content_type = DOCX if reason == "enhancement_not_available" else PDF
    if reason == "verification_required":
        db.execute(
            "UPDATE kh.policies SET provisional = 'allow', verification = 'required' WHERE name = 'approval'"
        )
    w = new_document(db, "approval", content_type=content_type, rule="pending")
    if reason == "enhancement_not_available":  # a vlm enhancement profile does not take a Word file
        db.execute(
            "INSERT INTO kh.profile_state (kind, profile, content_type, problems) VALUES ('profile', %s, %s,"
            " %s::jsonb)",
            (PROFILE, DOCX, json.dumps([{"code": "unsupported_combination", "message": "vlm needs pages"}])),
        )
    elif reason in ("enhancement_failed", "enhancement_unresolved"):
        db.execute(
            "INSERT INTO kh.enhancements (document_id, sha256, fingerprint, state, requested_by)"
            " VALUES (%s, %s, 'fp-vlm', %s, 'policy')",
            (w["doc"], w["original"], "failed" if reason == "enhancement_failed" else "cancelled"),
        )
    return w


def override_args(w: dict, text: dict, unmet, *, reason: str = WHY, accept: bool = False) -> tuple:
    return (
        w["revision"],
        w["digest"],
        text["rendition"],
        text["build"],
        text["assessment"],
        "",
        accept,
        list(unmet),
        reason,
    )


@pytest.mark.parametrize(
    "reason",
    [
        "awaiting_enhancement",
        "enhancement_failed",
        "enhancement_unresolved",
        "enhancement_not_available",
        "verification_required",
    ],
)
def test_ordinary_approval_does_not_override(db, fresh_db, reason):
    """Scenario "Ordinary approval does not override": P0K18 with the reason, nothing is published, also with
    the accept decision for a degraded text."""
    w = held_revision(db, fresh_db, reason)
    before = snapshot(db, w)
    publish = (w["revision"], w["digest"], "", w["text"]["rendition"], False)
    assert refused(fresh_db, PUBLISH, publish, groups="all") == ("P0K18", reason, reason)
    assert refused(fresh_db, PUBLISH, publish) == ("P0K18", reason, reason)  # also for an override member
    degraded = add_text(db, w, "degraded", rec=w["native_rec"], state="degraded", reasons=("little_text",))
    accept = (w["revision"], w["digest"], "", degraded["rendition"], True)
    assert refused(fresh_db, PUBLISH, accept, groups="all")[:2] == ("P0K18", reason)
    assert db.execute(
        "SELECT accepted_by FROM kh.renditions WHERE id = %s", (degraded["rendition"],)
    ).fetchone() == (None,)
    assert snapshot(db, w) == before and promotions(db, w) == []


@pytest.mark.parametrize(
    "reason",
    [
        "awaiting_enhancement",
        "enhancement_failed",
        "enhancement_unresolved",
        "enhancement_not_available",
        "verification_required",
    ],
)
def test_override(db, fresh_db, reason):
    """Scenario "Override": a permitted person publishes with a reason; the assessment stays as it is and the
    audit row names the requirement, the person, the reason and the derivation."""
    w = held_revision(db, fresh_db, reason)
    checks = db.execute(
        "SELECT outcome, checks FROM kh.assessments WHERE id = %s", (w["text"]["assessment"],)
    ).fetchone()
    answer = call(fresh_db, OVERRIDE, override_args(w, w["text"], [reason]))
    assert answer["action"] == "overridden" and answer["published"] is True and answer["unmet"] == [reason]
    assert revision_row(db, w["revision"]) == ("published", f"u:{APPROVER}")
    assert state(db, w)["active"] == w["text"]["rendition"] and texts(db, w) == tagged("new")
    (row,) = promotions(db, w)
    assert row["action"] == "override" and row["person"] == APPROVER and row["to"] == w["text"]["rendition"]
    assert row["derivation"] == w["text"]["derivation"] and row["evidence"]["unmet"] == [reason]
    assert row["evidence"]["outcome"] == "clear" and row["evidence"]["path"] == "publish"
    (event,) = audit(db, "publication_overridden", w)
    assert event["requirements"] == [reason] and event["person"] == APPROVER and event["reason"] == WHY
    assert event["derivation_id"] == w["text"]["derivation"]
    assert (
        db.execute(
            "SELECT outcome, checks FROM kh.assessments WHERE id = %s", (w["text"]["assessment"],)
        ).fetchone()
        == checks
    )
    assert audit(db, "published", w)[-1]["approver"] == f"u:{APPROVER}"


def test_an_override_needs_a_degraded_text_to_be_accepted(db, fresh_db):
    w = held_revision(db, fresh_db, "awaiting_enhancement")
    degraded = add_text(db, w, "degraded", rec=w["native_rec"], state="degraded", reasons=("little_text",))
    unmet = ["awaiting_enhancement"]
    assert refused(fresh_db, OVERRIDE, override_args(w, degraded, unmet))[0] == "P0K15"
    answer = call(fresh_db, OVERRIDE, override_args(w, degraded, unmet, accept=True))
    assert answer["action"] == "overridden" and state(db, w)["active"] == degraded["rendition"]


@pytest.mark.parametrize(
    "who",
    [
        "ordinary_approver",
        "administrator",
        "hub_key",
        "former_member",
        "no_override_group",
        "no_reason",
        "short_reason",
        "names_one_of_two",
        "stale_list",
        "nothing_held",
        "indexer",
    ],
)
def test_who_cannot_override(db, fresh_db, who):
    """An ordinary approver, an administrator identity, a hub key and a former group member cannot
    override; nor anyone without override_approvers, without a reason, or with another list than the
    present one."""
    if who in ("names_one_of_two", "nothing_held"):
        db.execute("UPDATE kh.policies SET verification = 'required' WHERE name = 'approval'")
    if who == "nothing_held":
        db.execute(
            "UPDATE kh.policies SET verification = 'none', enhancement = 'off' WHERE name = 'approval'"
        )
    w = held_revision(db, fresh_db, "awaiting_enhancement")
    unmet = ["awaiting_enhancement"]
    args = override_args(w, w["text"], unmet)
    kw: dict = {}
    want = "P0K20"
    if who in ("ordinary_approver", "former_member"):
        kw["groups"] = "all"
        if who == "former_member":  # a member a moment ago: the earlier request could override
            other = held_revision(db, fresh_db, "awaiting_enhancement")
            assert (
                call(fresh_db, OVERRIDE, override_args(other, other["text"], unmet))["action"] == "overridden"
            )
    elif who == "administrator":
        kw["kind"] = "admin"
    elif who == "hub_key":
        kw.update(sub=f"key:{KEYS['approval']}", kind="n8n_workflow")
        want = "P0K13"
    elif who == "no_override_group":
        db.execute("UPDATE kh.policies SET override_approvers = NULL WHERE name = 'approval'")
    elif who == "no_reason":
        args = override_args(w, w["text"], unmet, reason="")
        want = "22023"
    elif who == "short_reason":
        args = override_args(w, w["text"], unmet, reason="  because  ")
        want = "22023"
    elif who in ("names_one_of_two", "stale_list"):
        args = override_args(w, w["text"], ["enhancement_failed"] if who == "stale_list" else unmet)
        want = "P0K12"
    elif who == "nothing_held":
        want = "P0K12"
    before = snapshot(db, w)
    if who == "indexer":
        with psycopg.connect(fresh_db.dsn("kh_indexer", FRESH_DB), autocommit=True) as conn:
            with pytest.raises(psycopg.Error) as exc:
                conn.execute(OVERRIDE, args)
        assert exc.value.sqlstate == "42501"
    else:
        assert refused(fresh_db, OVERRIDE, args, **kw)[0] == want
    assert snapshot(db, w) == before and promotions(db, w) == []
    assert audit(db, "publication_overridden", w) == []


def test_both_requirements_are_named_by_one_override(db, fresh_db):
    db.execute("UPDATE kh.policies SET verification = 'required' WHERE name = 'approval'")
    w = held_revision(db, fresh_db, "enhancement_failed")
    both = ["enhancement_failed", "verification_required"]
    assert refused(fresh_db, OVERRIDE, override_args(w, w["text"], both[1:]))[0] == "P0K12"
    answer = call(fresh_db, OVERRIDE, override_args(w, w["text"], list(reversed(both))))
    assert answer["action"] == "overridden" and answer["unmet"] == both
    assert audit(db, "publication_overridden", w)[0]["requirements"] == both


# --------------------------------------------------------------------------- verification


@pytest.mark.parametrize("rule", ["hold", "allow"])
def test_verification_is_required(db, fresh_db, rule):
    """Scenario "Verification is required": held also when the assessment is clear, until a person
    verified this exact text; an ordinary approval is no verification."""
    db.execute("UPDATE kh.policies SET verification = 'required' WHERE name = %s", (rule,))
    w = new_document(db, rule)
    outcome = db.execute("SELECT outcome FROM kh.assessments WHERE id = %s", (w["text"]["assessment"],))
    assert outcome.fetchone() == ("clear",)
    held = (["awaiting_enhancement"] if rule == "hold" else []) + ["verification_required"]
    assert as_indexer(fresh_db, READY, (w["text"]["rendition"],)) == {"action": "held", "reason": held[0]}
    assert audit(db, "rendition_held", w)[-1]["requirements"] == held
    call(
        fresh_db,
        VERIFY,
        (
            w["text"]["rendition"],
            w["text"]["derivation"],
            w["text"]["assessment"],
            w["revision"],
            w["digest"],
            "[]",
        ),
        groups="all",
    )
    answer = as_indexer(fresh_db, READY, (w["text"]["rendition"],))
    if rule == "hold":
        assert answer == {"action": "held", "reason": "awaiting_enhancement"}
        assert state(db, w)["published"] is None
    else:
        assert answer["action"] == "published" and state(db, w)["active"] == w["text"]["rendition"]
        assert provisional(fresh_db, w["doc"]) is True  # a verification is no acceptance of the native text


def test_verification_holds_a_candidate_until_it_is_verified(db, fresh_db):
    db.execute("UPDATE kh.policies SET verification = 'required' WHERE name = 'allow'")
    w = world(db, fresh_db, pol="allow")
    enh = candidate(db, w, "enh")
    args = (enh["rendition"], enh["build"], enh["assessment"], w["revision"], w["digest"], "", False)
    assert refused(fresh_db, PROMOTE, args, groups="all")[:2] == ("P0K18", "verification_required")
    assert view(fresh_db, w["revision"])["candidate"]["hold_reasons"] == ["verification_required"]
    call(
        fresh_db,
        VERIFY,
        (enh["rendition"], enh["derivation"], enh["assessment"], w["revision"], w["digest"], "[]"),
        groups="all",
    )
    assert call(fresh_db, PROMOTE, args, groups="all")["action"] == "promoted"
    assert provisional(fresh_db, w["doc"]) is False


# --------------------------------------------------------------------------- after a promotion


def test_native_text_after_a_promotion(db, fresh_db):
    """Scenario "Native text after a promotion": under hold an ordinary approver can neither take a new
    native result nor roll back to a native text; the promoted text stays and the answer names the rule.
    An override does both."""
    w = world(db, fresh_db, pol="hold")
    enh = candidate(db, w, "enh")
    promote = (enh["rendition"], enh["build"], enh["assessment"], w["revision"], w["digest"], "", False)
    assert call(fresh_db, PROMOTE, promote, groups="all")["action"] == "promoted"
    assert provisional(fresh_db, w["doc"]) is False
    promoted = state(db, w)
    reread = add_text(db, w, "reread", rec=add_recognition(db, w, kind="native", fingerprint="fp-native"))
    assert as_indexer(fresh_db, READY, (reread["rendition"],))["action"] == "held"
    take = (reread["rendition"], reread["build"], reread["assessment"], w["revision"], w["digest"], "", False)
    back = (w["native"]["rendition"], w["native"]["build"], None, w["revision"], w["digest"], "better table")
    for sql, args in ((PROMOTE, take), (ROLLBACK, back)):
        for groups in ("all", "all,ovr"):
            assert refused(fresh_db, sql, args, groups=groups)[:2] == ("P0K18", "awaiting_enhancement")
    assert state(db, w) == promoted
    shown = seen(fresh_db, w["revision"])
    assert shown["candidate"]["rendition"] == reread["rendition"]
    assert shown["hold_reason"] == "awaiting_enhancement" and shown["may_override"] is True
    # an override takes the new native result
    answer = call(fresh_db, OVERRIDE, override_args(w, reread, ["awaiting_enhancement"]))
    assert answer["action"] == "overridden" and answer["path"] == "promote" and answer["published"] is False
    assert state(db, w)["active"] == reread["rendition"] and texts(db, w) == tagged("reread")
    assert provisional(fresh_db, w["doc"]) is False  # the override named the enhancement for this text
    # and rolls back to a native text that was active before
    native = dict(w["native"], assessment=None)
    answer = call(fresh_db, OVERRIDE, override_args(w, native, ["awaiting_enhancement"]))
    assert answer["path"] == "rollback" and state(db, w)["active"] == w["native"]["rendition"]
    assert [p["action"] for p in promotions(db, w)] == [
        "promote",
        "promote",
        "override",
        "rollback",
        "override",
    ]
    assert provisional(fresh_db, w["doc"]) is False


def test_rollback_to_an_enhanced_text_needs_no_override(db, fresh_db):
    """A decision counts for what it names: under hold an enhanced text meets the enhancement."""
    w = world(db, fresh_db, pol="hold")
    enh = candidate(db, w, "enh")
    promote = (enh["rendition"], enh["build"], enh["assessment"], w["revision"], w["digest"], "", False)
    call(fresh_db, PROMOTE, promote, groups="all")
    other = candidate(db, w, "other", fingerprint="fp-other")
    call(
        fresh_db,
        PROMOTE,
        (other["rendition"], other["build"], other["assessment"], w["revision"], w["digest"], "", False),
        groups="all",
    )
    back = (
        enh["rendition"],
        enh["build"],
        enh["assessment"],
        w["revision"],
        w["digest"],
        "the first was better",
    )
    assert call(fresh_db, ROLLBACK, back, groups="all")["action"] == "rolled_back"
    assert state(db, w)["active"] == enh["rendition"]


def test_an_override_publishes_a_metadata_only_revision_on_the_active_enhanced_text(db, fresh_db):
    """Review finding F8: a new title on the same original reuses the active (enhanced) text; a strict rule
    holds it, and the override publishes the revision through the publication path, not a promotion."""
    w = world(db, fresh_db, pol="hold")
    enh = candidate(db, w, "enh")
    promote = (enh["rendition"], enh["build"], enh["assessment"], w["revision"], w["digest"], "", False)
    assert call(fresh_db, PROMOTE, promote, groups="all")["action"] == "promoted"
    db.execute("UPDATE kh.policies SET verification = 'required' WHERE name = 'hold'")
    rev = _insert(
        db,
        "document_revisions",
        dict(document_id=w["doc"], number=2, blob_key=f"docs/{w['doc']}/rev1/{w['original']}",
             sha256=w["original"], size=1, content_type=PDF, title="Scan, renamed", labels=[], supersedes=[],
             derived_from=[], authority="reference", base_revision=w["revision"], policy="hold",
             digest=f"digest-{w['doc']}-meta", state="pending", publish_rule="pending",
             submitted_by_sub=f"key:{KEYS['hold']}", submitted_by_type="n8n_workflow"),
    )
    meta = dict(w, revision=rev, digest=f"digest-{w['doc']}-meta")
    publish = (rev, meta["digest"], "", enh["rendition"], False)
    assert refused(fresh_db, PUBLISH, publish, groups="all")[:2] == ("P0K18", "verification_required")
    answer = call(fresh_db, OVERRIDE, override_args(meta, enh, ["verification_required"]))
    assert answer["action"] == "overridden" and answer["path"] == "publish" and answer["published"] is True
    assert revision_row(db, rev) == ("published", f"u:{APPROVER}")
    assert state(db, w)["active"] == enh["rendition"] and state(db, w)["published"] == rev
    assert [p["action"] for p in promotions(db, w)][-1] == "override"


# --------------------------------------------------------------------------- the provisional mark


def test_native_text_is_accepted(db, fresh_db):
    """Scenario "Native text is accepted": only a member of override_approvers with a reason; the mark ends
    for exactly this text and the audit log names the person and the reason."""
    w = world(db, fresh_db, pol="allow")
    args = (w["native"]["rendition"], w["revision"], w["digest"], WHY)
    assert provisional(fresh_db, w["doc"]) is True
    assert refused(fresh_db, ACCEPT_NATIVE, args, groups="all")[0] == "P0K20"
    assert refused(fresh_db, ACCEPT_NATIVE, args[:3] + ("",))[0] == "22023"
    db.execute("UPDATE kh.policies SET override_approvers = NULL WHERE name = 'allow'")
    assert refused(fresh_db, ACCEPT_NATIVE, args)[0] == "P0K20"
    db.execute("UPDATE kh.policies SET override_approvers = 'ovr' WHERE name = 'allow'")
    assert promotions(db, w) == [] and provisional(fresh_db, w["doc"]) is True
    answer = call(fresh_db, ACCEPT_NATIVE, args)
    assert answer["action"] == "accepted_native" and provisional(fresh_db, w["doc"]) is False
    (row,) = promotions(db, w)
    assert row["action"] == "accept_native" and row["person"] == APPROVER
    assert row["derivation"] == w["native"]["derivation"]
    (event,) = audit(db, "enhancement_waived", w)
    assert event["person"] == APPROVER and event["reason"] == WHY
    assert event["derivation_id"] == w["native"]["derivation"]
    assert refused(fresh_db, ACCEPT_NATIVE, args)[0] == "P0K12"  # no longer provisional
    # a new derivation is provisional again
    again = reprocess(db, w)
    assert as_indexer(fresh_db, READY, (again["text"]["rendition"],))["action"] == "activated"
    assert provisional(fresh_db, w["doc"]) is True


def test_a_rollback_makes_the_native_text_provisional_again(db, fresh_db):
    w = world(db, fresh_db, pol="allow")
    call(fresh_db, ACCEPT_NATIVE, (w["native"]["rendition"], w["revision"], w["digest"], WHY))
    assert provisional(fresh_db, w["doc"]) is False
    enh = candidate(db, w, "enh")
    call(
        fresh_db,
        PROMOTE,
        (enh["rendition"], enh["build"], enh["assessment"], w["revision"], w["digest"], "", False),
        groups="all",
    )
    assert provisional(fresh_db, w["doc"]) is False
    back = (w["native"]["rendition"], w["native"]["build"], None, w["revision"], w["digest"], "better table")
    assert call(fresh_db, ROLLBACK, back, groups="all")["action"] == "rolled_back"
    assert provisional(fresh_db, w["doc"]) is True  # whatever was decided before the rollback
    rows = db.execute(
        "SELECT action FROM kh.promotions WHERE document_id = %s ORDER BY created_at, id", (w["doc"],)
    ).fetchall()
    assert [r[0] for r in rows] == ["accept_native", "promote", "rollback"]


def test_an_ordinary_approval_leaves_the_text_provisional(db, fresh_db):
    db.execute("UPDATE kh.policies SET publish = 'approval' WHERE name = 'allow'")
    w = new_document(db, "allow", rule="pending")
    call(fresh_db, PUBLISH, (w["revision"], w["digest"], "", w["text"]["rendition"], False), groups="all")
    assert revision_row(db, w["revision"])[0] == "published" and provisional(fresh_db, w["doc"]) is True


def test_an_override_of_the_enhancement_ends_the_mark_one_of_verification_does_not(db, fresh_db):
    held = new_document(db, "hold")
    call(fresh_db, OVERRIDE, override_args(held, held["text"], ["awaiting_enhancement"]))
    assert provisional(fresh_db, held["doc"]) is False
    db.execute("UPDATE kh.policies SET verification = 'required' WHERE name = 'allow'")
    w = new_document(db, "allow")
    assert as_indexer(fresh_db, READY, (w["text"]["rendition"],))["reason"] == "verification_required"
    answer = call(fresh_db, OVERRIDE, override_args(w, w["text"], ["verification_required"]))
    assert answer["action"] == "overridden" and provisional(fresh_db, w["doc"]) is True
    assert db.execute(
        "SELECT count(*) FROM kh.verifications WHERE document_id = %s", (w["doc"],)
    ).fetchone() == (0,)


def test_provisional_answers_only_for_a_readable_document(db, fresh_db):
    w = world(db, fresh_db, pol="allow")
    for name in ("kh_app", "kh_review"):
        assert call(fresh_db, PROVISIONAL, (w["doc"],), name=name, groups="all") is True
        assert call(fresh_db, PROVISIONAL, (w["doc"],), name=name, groups="mgmt") is None
    assert call(fresh_db, PROVISIONAL, (uid(),), name="kh_app", groups="all") is None
    pending = new_document(db, "allow", rule="pending")  # not published: kh_app cannot read it
    assert call(fresh_db, PROVISIONAL, (pending["doc"],), name="kh_app", groups="all") is None
    assert provisional(fresh_db, pending["doc"]) is False
    assert provisional(fresh_db, w["doc"]) is True


def test_revision_view_computes_hold_reason_and_may_override(db, fresh_db):
    w = held_revision(db, fresh_db, "enhancement_failed")
    with person(fresh_db) as conn:
        shown = conn.execute("SELECT kh.revision_view(%s)", (w["revision"],)).fetchone()[0]
    assert shown["hold_reason"] == "enhancement_failed" and shown["hold_reasons"] == ["enhancement_failed"]
    assert shown["may_override"] is True and shown["provisional"] is None
    with person(fresh_db, groups="all") as conn:
        assert (
            conn.execute("SELECT kh.revision_view(%s)", (w["revision"],)).fetchone()[0]["may_override"]
            is False
        )
    db.execute("UPDATE kh.policies SET override_approvers = NULL WHERE name = 'approval'")
    with person(fresh_db) as conn:
        shown = conn.execute("SELECT kh.revision_view(%s)", (w["revision"],)).fetchone()[0]
    assert shown["may_override"] is False and shown["hold_reason"] == "enhancement_failed"


# --------------------------------------------------------------------------- the review service


def review_config() -> KhConfig:
    return KhConfig(
        people={"ann": APPROVER},
        groups={
            "all": GroupConfig(members=["ann"], approvers=["ann"]),
            "hr": GroupConfig(members=["ann"], approvers=["ann"], local_only=True),
            "mgmt": GroupConfig(members=["ann"], approvers=["ann"]),
            "ovr": GroupConfig(members=["ann"], approvers=["ann"]),
        },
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


async def test_review_service_holds_verifies_overrides_and_accepts(db, fresh_db, review_ctx):
    db.execute("UPDATE kh.policies SET verification = 'required' WHERE name = 'approval'")
    w = held_revision(db, fresh_db, "enhancement_failed")
    approve = service.Decision("approve", w["digest"], rendition=w["text"]["rendition"])
    with pytest.raises(service.PublicationHeld) as held:
        await service.decide(review_ctx, APPROVER, w["revision"], approve)
    assert held.value.code == "publication_held" and held.value.reason == "enhancement_failed"
    assert held.value.reasons == ("enhancement_failed", "verification_required")
    assert revision_row(db, w["revision"])[0] == "pending"
    verify = service.CandidateDecision(
        "verify",
        w["digest"],
        w["text"]["rendition"],
        assessment=w["text"]["assessment"],
        derivation=w["text"]["derivation"],
        note="compared page by page",
    )
    assert (await service.decide_candidate(review_ctx, APPROVER, w["revision"], verify)).state == "verified"
    with pytest.raises(service.PublicationHeld) as held:
        await service.decide(review_ctx, APPROVER, w["revision"], approve)
    assert held.value.reasons == ("enhancement_failed",)
    stale = service.CandidateDecision(
        "override",
        w["digest"],
        w["text"]["rendition"],
        build=w["text"]["build"],
        assessment=w["text"]["assessment"],
        unmet=("enhancement_failed", "verification_required"),
        note=WHY,
    )
    with pytest.raises(service.ProposalChanged):
        await service.decide_candidate(review_ctx, APPROVER, w["revision"], stale)
    override = service.CandidateDecision(
        "override",
        w["digest"],
        w["text"]["rendition"],
        build=w["text"]["build"],
        assessment=w["text"]["assessment"],
        unmet=("enhancement_failed",),
        note=WHY,
    )
    done = await service.decide_candidate(review_ctx, APPROVER, w["revision"], override)
    assert done.state == "overridden" and done.published is True
    assert revision_row(db, w["revision"])[0] == "published"

    allow = world(db, fresh_db, pol="allow")
    accept = service.CandidateDecision(
        "accept_native", allow["digest"], allow["native"]["rendition"], note=WHY
    )
    done = await service.decide_candidate(review_ctx, APPROVER, allow["revision"], accept)
    assert done.state == "accepted_native" and provisional(fresh_db, allow["doc"]) is False


async def test_review_service_refuses_an_override_without_the_group(db, fresh_db, review_ctx):
    w = held_revision(db, fresh_db, "awaiting_enhancement")
    config = review_config()
    config = KhConfig(
        people={**config.people, "bob": "bob@example.test"},
        groups={**config.groups, "ovr": GroupConfig(members=["bob"], approvers=["bob"])},
    )
    ctx = ReviewContext(**{**review_ctx.__dict__, "config": config})
    override = service.CandidateDecision(
        "override",
        w["digest"],
        w["text"]["rendition"],
        build=w["text"]["build"],
        assessment=w["text"]["assessment"],
        unmet=("awaiting_enhancement",),
        note=WHY,
    )
    with pytest.raises(service.OverrideRefused):
        await service.decide_candidate(ctx, APPROVER, w["revision"], override)
    assert revision_row(db, w["revision"])[0] == "pending"
