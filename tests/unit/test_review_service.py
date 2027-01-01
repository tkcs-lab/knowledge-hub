"""The review service without a database: diff markers, metadata rows, allowed decisions (plan 115, 3.13)."""

from __future__ import annotations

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
