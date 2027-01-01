"""The review service without a database: diff markers, metadata rows, allowed decisions (plan 115, 3.13)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from knowledge_hub.review import service

pytestmark = pytest.mark.unit


def test_marked_diff_shows_bidi_and_zero_width_characters():
    diff = service.marked_diff("", "a‮b\nc​d")
    texts = [line.text for line in diff.lines if line.kind == "add"]
    assert texts == ["a⟨U+202E⟩b", "c⟨U+200B⟩d"]
    assert not diff.truncated


def test_marked_diff_kinds_and_raw_diff_lines_stay_raw():
    diff = service.marked_diff("one\ntwo", "one\n2")
    assert {line.kind for line in diff.lines} == {"hunk", "context", "del", "add"}
    raw, _ = service.diff_lines("", "x‮y")
    assert ("add", "x‮y") in raw


def test_marked_diff_is_cut_at_the_limit():
    diff = service.marked_diff("", "\n".join(str(i) for i in range(50)), limit=10)
    assert diff.truncated and len(diff.lines) == 10


def test_meta_rows_changed_flags():
    rev = {"title": "New", "authority": "reference", "labels": ["a", "b"]}
    base = {"title": "Old", "published_authority": "reference", "labels": ["a", "b"]}
    rows = {r.field: r for r in service.meta_rows(rev, base)}
    assert rows["title"] == service.MetaRow("title", "Old", "New", True)
    assert rows["authority"].changed is False
    assert rows["labels"] == service.MetaRow("labels", "a, b", "a, b", False)
    assert [r.field for r in service.meta_rows(rev, base)] == [k for k, _ in service.META_FIELDS]


def test_meta_rows_without_a_base_are_never_changed():
    rows = service.meta_rows({"title": "T"}, None)
    assert all(not r.changed and r.published == "" for r in rows)
    assert rows[0].proposed == "T"


def test_facts_pairs():
    got = dict(service.facts({"number": 3, "source": "drive", "source_ref": "x"}))
    assert got["Revision"] == 3 and got["Source"] == "drive:x"


@pytest.mark.parametrize(
    ("state", "allowed"),
    [
        (None, ("approve", "reject", "changes")),
        ("passed", ("approve", "reject", "changes")),
        ("degraded", ("accept_degraded", "reject", "changes")),
        ("failed", ("reject", "changes")),
        ("superseded", ("reject", "changes")),
    ],
)
def test_allowed_decisions(state, allowed):
    assert service.allowed_decisions(state, checked=True) == allowed


def test_degraded_extraction_cannot_be_approved_plainly():
    assert "approve" not in service.allowed_decisions("degraded", checked=True)
    assert "accept_degraded" in service.allowed_decisions("degraded", checked=True)


@pytest.mark.parametrize("state", [None, "passed", "degraded", "failed"])
def test_unchecked_extraction_offers_only_reject_and_changes(state):
    assert service.allowed_decisions(state, checked=False) == ("reject", "changes")


def test_index_not_ready_carries_the_code_and_text_of_plan_163():
    exc = service.IndexNotReady("rev")
    assert isinstance(exc, service.ReviewError)
    assert exc.code == "index_not_ready"
    assert exc.text == "The index of this text is being prepared. Try again in a moment."


# --- decisions on a text of a converted original (plan 163, 3.9) -----------------------------------------

REV = "11111111-1111-4111-8111-111111111111"
TEXT = "22222222-2222-4222-8222-222222222222"
BUILD = "33333333-3333-4333-8333-333333333333"
ASSESSMENT = "44444444-4444-4444-8444-444444444444"
CHECKED = "44444444-4444-4444-8444-444444444444"


def test_promotion_names_every_id_the_person_saw():
    decision = service.CandidateDecision(
        "promote_candidate", "digest", TEXT, build=BUILD, assessment=CHECKED, authority=" reference ",
        accept=True,
    )
    sql, params = service.candidate_statement(REV, decision)
    assert sql.startswith("SELECT kh.promote_candidate(")
    assert params == (TEXT, BUILD, CHECKED, REV, "digest", "reference", True)


def test_rollback_and_rejection_call_their_own_definers():
    rollback = service.CandidateDecision("rollback", "d", TEXT, build=BUILD, note="wrong table")
    sql, params = service.candidate_statement(REV, rollback)
    assert sql.startswith("SELECT kh.rollback_rendition(")
    assert params == (TEXT, BUILD, None, REV, "d", "wrong table")  # a text without an assessment
    reject = service.CandidateDecision("reject_candidate", "d", TEXT, note="numbers differ")
    sql, params = service.candidate_statement(REV, reject)
    assert sql.startswith("SELECT kh.reject_candidate(")
    assert params == (TEXT, REV, "d", "numbers differ")


@pytest.mark.parametrize(
    "decision",
    [
        service.CandidateDecision("approve", "d", TEXT, build=BUILD),
        service.CandidateDecision("promote_candidate", "d", "", build=BUILD),
        service.CandidateDecision("promote_candidate", "d", TEXT),
        service.CandidateDecision("rollback", "d", TEXT),
        service.CandidateDecision("promote_candidate", "d", "not-a-uuid", build=BUILD),
        service.CandidateDecision("promote_candidate", "d", TEXT, build=BUILD, assessment="x"),
        service.CandidateDecision("rollback", "d", TEXT, build=BUILD, accept=True),
        service.CandidateDecision("reject_candidate", "d", TEXT, accept=True),
    ],
)
def test_candidate_decision_without_the_ids_it_needs_is_invalid(decision):
    with pytest.raises(service.InvalidDecision):
        service.candidate_statement(REV, decision)


def test_candidate_decision_needs_a_well_formed_revision():
    with pytest.raises(service.InvalidDecision):
        service.candidate_statement("rev", service.CandidateDecision("reject_candidate", "d", TEXT))


def test_candidate_decisions_lead_to_their_states():
    assert service.CANDIDATE_DECISIONS == {
        "promote_candidate": "promoted",
        "reject_candidate": "rejected",
        "rollback": "rolled_back",
    }
    assert not set(service.CANDIDATE_DECISIONS) & set(service.DECISION_STATES)


# --- strict rules of a policy: hold, verification and override (plan 163, 3.8) ---------------------------


@pytest.mark.parametrize("state", ["passed", "degraded"])
def test_a_held_text_is_never_approved_or_accepted_plainly(state):
    held = ("awaiting_enhancement",)
    offered = service.allowed_decisions(state, checked=True, held=held)
    assert offered == ("reject", "changes")
    assert "override" not in offered and "accept_native" not in offered


def test_verification_required_offers_verify():
    offered = service.allowed_decisions("passed", checked=True, held=("verification_required",))
    assert offered == ("reject", "changes", "verify")


def test_override_and_accept_native_are_offered_only_with_may_override():
    held = ("enhancement_failed", "verification_required")
    without = service.allowed_decisions("passed", checked=True, held=held, provisional=True)
    assert "override" not in without and "accept_native" not in without
    offered = service.allowed_decisions("passed", checked=True, held=held, may_override=True)
    assert offered == ("reject", "changes", "verify", "override")
    provisional = service.allowed_decisions("passed", checked=True, may_override=True, provisional=True)
    assert provisional == ("approve", "reject", "changes", "accept_native")
    # an unchecked or unusable text is never overridden
    assert "override" not in service.allowed_decisions("failed", checked=True, held=held, may_override=True)
    assert "override" not in service.allowed_decisions("passed", checked=False, held=held, may_override=True)


def test_hold_of_reads_the_list_of_the_view():
    assert service.hold_of({"hold_reasons": ["awaiting_enhancement"]}) == ("awaiting_enhancement",)
    assert service.hold_of({"hold_reasons": None}) == () and service.hold_of({}) == ()


def test_the_refusal_p0k18_becomes_publication_held_with_the_reason():
    diag = SimpleNamespace(
        message_primary="enhancement_failed", message_detail="enhancement_failed,verification_required"
    )
    exc = SimpleNamespace(sqlstate="P0K18", diag=diag)
    held = service._refusal(exc, REV)
    assert isinstance(held, service.PublicationHeld) and isinstance(held, service.ReviewError)
    assert held.code == "publication_held" and held.reason == "enhancement_failed"
    assert held.reasons == ("enhancement_failed", "verification_required")
    only = service.held_error(SimpleNamespace(diag=SimpleNamespace(message_primary="awaiting_enhancement",
                                                                      message_detail=None)), REV)
    assert only.reasons == ("awaiting_enhancement",)
    refused = service._refusal(SimpleNamespace(sqlstate="P0K20", diag=None), REV)
    assert isinstance(refused, service.OverrideRefused)


def test_override_names_the_unmet_list_the_reason_and_every_id():
    decision = service.CandidateDecision(
        "override", "digest", TEXT, build=BUILD, assessment=CHECKED, unmet=("enhancement_failed",),
        note="  the scan is clear enough  ", accept=True,
    )
    sql, params = service.candidate_statement(REV, decision)
    assert sql.startswith("SELECT kh.publish_with_override(")
    assert params == (REV, "digest", TEXT, BUILD, CHECKED, "", True, ["enhancement_failed"],
                      "the scan is clear enough")


def test_accept_native_and_verify_call_their_definers():
    sql, params = service.candidate_statement(
        REV, service.CandidateDecision("accept_native", "d", TEXT, note="native text is good")
    )
    assert sql.startswith("SELECT kh.accept_native(") and params == (TEXT, REV, "d", "native text is good")
    finding = {"check": "table_header", "reason": "r", "page": 1, "box": None}
    sql, params = service.candidate_statement(
        REV,
        service.CandidateDecision(
            "verify", "d", TEXT, assessment=CHECKED, derivation="der", accepted_findings=(finding,), note="ok"
        ),
    )
    assert sql.startswith("SELECT kh.verify_rendition(")
    assert params[:5] == (TEXT, "der", CHECKED, REV, "d") and params[5].obj == [finding] and params[6] == "ok"


@pytest.mark.parametrize(
    "decision",
    [
        service.CandidateDecision("override", "d", TEXT, build=BUILD, note="a long enough reason"),
        service.CandidateDecision("override", "d", TEXT, unmet=("not_a_rule",), note="a long enough reason"),
        service.CandidateDecision("override", "d", TEXT, unmet=("awaiting_enhancement",), note="short"),
        service.CandidateDecision("accept_native", "d", TEXT, note="   too short  "),
        service.CandidateDecision("accept_native", "d", TEXT, note="a long enough reason", accept=True),
        service.CandidateDecision("verify", "d", TEXT),
    ],
)
def test_policy_decisions_without_what_they_need_are_invalid(decision):
    with pytest.raises(service.InvalidDecision):
        service.candidate_statement(REV, decision)


def test_policy_decisions_lead_to_their_states():
    assert service.POLICY_DECISIONS == {
        "verify": "verified",
        "override": "overridden",
        "accept_native": "accepted_native",
    }
    others = set(service.CANDIDATE_DECISIONS) | set(service.DECISION_STATES)
    assert not set(service.POLICY_DECISIONS) & others


def _offered(**kw):
    base = dict(state="passed", origin="enhanced", index_ready=True, assessed=True, derived=True,
                held=(), may_override=False)
    return service.candidate_decisions(**{**base, **kw})


def test_a_ready_assessed_candidate_is_promoted_or_rejected():
    assert _offered() == ("promote_candidate", "reject_candidate")
    assert _offered(state="degraded") == ("promote_candidate", "reject_candidate")


def test_a_candidate_without_a_ready_index_cannot_be_promoted():
    assert _offered(index_ready=False) == ("reject_candidate",)


def test_an_enhanced_candidate_without_assessment_is_only_rejected():
    assert _offered(assessed=False) == ("reject_candidate",)
    held = ("verification_required",)
    assert _offered(assessed=False, held=held, may_override=True) == ("reject_candidate",)
    # a native text needs no assessment to be offered
    native = _offered(origin="native", assessed=False, derived=False)
    assert native == ("promote_candidate", "reject_candidate")


def test_a_held_candidate_is_never_promoted_plainly():
    held = ("verification_required",)
    assert _offered(held=held) == ("verify", "reject_candidate")
    assert _offered(held=held, may_override=True) == ("verify", "override", "reject_candidate")
    # the other holds offer no verify; only a permitted person may override
    assert _offered(held=("awaiting_enhancement",)) == ("reject_candidate",)
    assert _offered(held=("awaiting_enhancement",), may_override=True) == ("override", "reject_candidate")
    # override is no decision without a hold
    assert "override" not in _offered(may_override=True)
    # verify names a derivation
    assert "verify" not in _offered(held=held, derived=False)


def test_an_unreadable_candidate_is_only_rejected():
    offered = _offered(state="failed", may_override=True, held=("awaiting_enhancement",))
    assert offered == ("reject_candidate",)


def test_the_candidate_block_reads_the_view_and_the_findings():
    cand = {"rendition": TEXT, "origin": "enhanced", "state": "degraded", "reasons": ["little_text"],
            "build": BUILD, "index_ready": True, "assessment_id": ASSESSMENT, "assessment": "uncertain",
            "derivation_id": "dv", "hold_reasons": ["verification_required"]}
    found = {"outcome": "uncertain", "open_findings": [{"check": "table_header", "reason": "r", "page": 2,
                                                       "box": [1, 2, 3, 4]}]}
    got = service._candidate(cand, found, "a\nb\n", "a\nc\n", may_override=False)
    assert (got.rendition, got.build, got.assessment, got.outcome) == (TEXT, BUILD, ASSESSMENT, "uncertain")
    assert got.hold_reasons == ("verification_required",) and got.decisions == ("verify", "reject_candidate")
    assert got.open_findings == tuple(found["open_findings"])
    assert [(ln.kind, ln.text) for ln in got.differences.lines if ln.kind in ("add", "del")] == [
        ("del", "b"), ("add", "c")]
    # an index without a build is not ready, whatever the flag says
    assert service._candidate({**cand, "build": None}, None, "", "", may_override=False).index_ready is False
