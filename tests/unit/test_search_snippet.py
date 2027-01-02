"""Edge cases of the search snippet of a table hit (plan 154)."""

from __future__ import annotations

import pytest

from kh_convert import tables as t
from knowledge_hub.search.snippet import snippet

pytestmark = pytest.mark.unit


def test_snippet_is_bounded_and_keeps_the_association() -> None:
    H = ["Name"] + [f"H{i}" for i in range(1, 13)]
    R = [[f"r{r}"] + [f"v{r}_{i}" for i in range(1, 13)] for r in range(30)]
    long = " ".join(f"w{i}" for i in range(500))
    # snippet: bounded, notes kept, columns kept, too wide said
    note = t.NOTE_UNCLEAR
    s = snippet(note + "\n\n" + t.render(H, R), "r17")
    assert note in s and "| r17 |" in s and len(s) <= 1300 and s.count("|") > 13, len(s)
    s = snippet(t.render(["a", "b"], [["x", long], ["y", "z"]]), "w300")
    assert "w300" in s and len(s) <= 1200 and s.splitlines()[-2].count("|") == 3, s[-200:]
    w = [f"column{i}" for i in range(150)]
    assert "too wide" in snippet(t.render(w, [w]), "column3")
    # a name-only row is never context or a group
    s = snippet(t.render(["Benefit", "Sum"], [["Dental", ""], ["Travel", "9"]]), "travel")
    assert "Dental" not in s
    assert len(snippet("[" + "z" * 9000 + "]\n\n" + t.render(["a"], [["q"]]), "q")) <= 1300
    s = snippet(t.render(["a", "b"], [["[group] " + "long words " * 300, ""], ["q", "1"]]), "words")
    assert "| [group] " in s, s[:200]


def test_snippet_never_exceeds_its_limit_and_says_why() -> None:
    notes = "\n".join([t.NOTE_NO_HEADINGS, t.NOTE_UNREAD, t.NOTE_WHOLE, t.NOTE_COLUMNS])
    rows = [["[group] " + "g " * 900, "", ""], *[[f"r{i} " + "word " * 300, "x", "1"] for i in range(9)]]
    for heading in (["a", "b", "c"], [" ".join(f"h{i}" for i in range(400)), "b", "c"], ["a"] * 90):
        text = "intro " * 200 + "\n\n" + notes + "\n\n" + t.render(heading, [r[:3] for r in rows])
        for query in ("word r5", "nothing", "g"):
            got = snippet(text, query)
            assert len(got) <= 1200, len(got)
            assert t.NOTE_NO_HEADINGS in got and ("…" in got or "too wide" in got or "too long" in got)


def test_snippet_cost_does_not_grow_with_the_query(monkeypatch: pytest.MonkeyPatch) -> None:
    from knowledge_hub.search import snippet as mod

    rows = [[f"row{i}", f"cell{i}"] for i in range(20)]
    text = t.render(["a", "b"], rows)
    seen: list[str] = []
    real = mod._words
    monkeypatch.setattr(mod, "_words", lambda x: (seen.append(x), real(x))[1])
    snippet(text, " ".join(f"q{i}" for i in range(500)) + " row19")
    row_calls = [x for x in seen if x.startswith("| row")]
    assert len(row_calls) == len(rows) == len(set(row_calls))  # each row's words are computed once

    # words past the cap are not used, whatever the query length
    late = " ".join(f"q{i}" for i in range(mod.QUERY_WORDS)) + " row19"
    assert "row19" not in snippet(text, late)
    assert "| row19 |" in snippet(text, "row19 " + late)
    far = "x" * mod.QUERY_CHARS + " row19"
    assert "| row19 |" not in snippet(text, far)


# --- doubt beside a passage (plan 163, 3.11) ---------------------------------------------------------------

from knowledge_hub.search.snippet import NOTICE, Doubt, Place, carry_orphans, doubt, merge, place_of  # noqa: E402


def _check(name: str, outcome: str, *locators: dict, reason: str | None = None) -> dict:
    return {"check": name, "version": 1, "outcome": outcome, "reason": reason, "locators": list(locators)}


def _loc(reason: str, page: int | None = None, box: list[float] | None = None, **extra) -> dict:
    return {"reason": reason, "page": page, "box": box, "numbers": [], **extra}


CHUNK = place_of("Year | Index", {"boxes": [[2, 50.0, 100.0, 300.0, 200.0]]}, 2, 2)


def _one(checks: list[dict], outcome: str = "uncertain", place: Place | None = CHUNK, **kw) -> Doubt:
    return doubt(converted=True, outcome=outcome, checks=checks, recognition="native", place=place, **kw)


def test_a_passage_that_is_not_converted_has_no_fields() -> None:
    got = doubt(converted=False, outcome=None, checks=None, recognition=None, place=CHUNK)
    assert got.fields() == {
        "assessment": None, "assessment_reasons": None, "recognition": None, "form_uncertain": None,
    }


def test_a_converted_passage_without_an_assessment_is_not_assessed_and_never_clear() -> None:
    got = doubt(converted=True, outcome=None, checks=None, recognition="legacy", place=CHUNK)
    assert (got.assessment, got.reasons, got.recognition, got.form_uncertain) == (
        "not_assessed", (), "legacy", None,
    )


def test_only_findings_that_touch_the_chunk_are_reported() -> None:
    near = _loc("no_header", 2, [60.0, 110.0, 120.0, 150.0])
    far = _loc("ink_in_empty_cell", 2, [400.0, 400.0, 500.0, 500.0])
    other_page = _loc("word_in_no_cell", 3, [60.0, 110.0, 120.0, 150.0])
    header = _check("table_header", "uncertain", near)
    got = _one([header, _check("table_text_coverage", "uncertain", far, other_page)])
    assert got.reasons == ("header_unknown", "no_header")
    assert got.assessment == "uncertain"


def test_a_finding_without_a_page_lies_on_every_passage_and_a_page_finding_on_its_page() -> None:
    checks = [_check("heading_scope", "uncertain", _loc("heading_in_table")),
              _check("label_value", "uncertain", _loc("value_without_label", 2))]
    assert _one(checks).reasons == ("heading_in_table", "value_without_label")
    elsewhere = place_of("x", {"boxes": []}, 5, 5)
    assert _one(checks, place=elsewhere).reasons == ("heading_in_table",)


def test_a_box_with_its_origin_at_the_bottom_counts_as_touching() -> None:
    bottom = place_of("x", {"boxes": [[1, 10.0, 700.0, 90.0, 650.0]]}, 1, 1)  # top below bottom
    finding = _loc("span_against_rules", 1, [500.0, 10.0, 520.0, 20.0])
    got = _one([_check("table_groups", "uncertain", finding)], place=bottom)
    assert got.reasons == ("span_against_rules",)


def test_a_resolved_difference_is_no_finding() -> None:
    difference = _loc("digit_enhanced", 2, [60.0, 110.0, 120.0, 150.0], resolved=True)
    checks = [_check("cross_recognition", "pass", difference)]
    assert _one(checks, outcome="clear").reasons == ()


def test_reasons_are_at_most_five_in_check_order_without_repeats() -> None:
    locs = [_loc(f"r{i}", 2, [60.0, 110.0, 120.0, 150.0]) for i in range(8)] + [_loc("r0", 2)]
    assert _one([_check("table_groups", "uncertain", *locs)]).reasons == ("r0", "r1", "r2", "r3", "r4")


def test_header_unknown_survives_a_cut_notice_and_a_cut_snippet() -> None:
    rows = "\n".join(f"| r{i} | {i} |" for i in range(200))
    body = "Preface. " * 60 + f"\n{NOTICE}\n| a | b |\n| - | - |\n" + rows
    assert len(snippet(body, "r150")) < len(body) and NOTICE not in snippet(body, "r150")
    cut = place_of(body, {}, 1, 1)
    got = doubt(converted=True, outcome="uncertain", checks=[], recognition="native", place=cut)
    assert got.reasons[0] == "header_unknown"
    flagged = place_of("| 7 | 8 |", {"header_unknown": True}, 1, 1)
    assert doubt(converted=True, outcome="clear", checks=[], recognition="native", place=flagged).reasons == (
        "header_unknown",
    )


def test_form_uncertain_is_true_false_or_unknown() -> None:
    mark = _loc("control_state_differs", 2, [60.0, 110.0, 120.0, 150.0])
    assert _one([_check("control_state", "uncertain", mark)]).form_uncertain is True
    assert _one([_check("control_state", "pass")], outcome="clear").form_uncertain is False
    elsewhere = _check("control_state", "uncertain", _loc("control_state_differs", 9, [1.0, 1.0, 2.0, 2.0]))
    assert _one([elsewhere]).form_uncertain is False
    assert _one([_check("control_state", "not_run", reason="no_text_layer")]).form_uncertain is None
    assert _one([_check("table_header", "pass")], outcome="clear").form_uncertain is None


def test_a_check_that_did_not_run_adds_incomplete_checks_unless_clear() -> None:
    checks = [_check("text_agreement", "not_run", reason="ocr_not_independent")]
    assert _one(checks).reasons == ("incomplete_checks",)
    assert _one([_check("table_header", "pass")], outcome="clear").reasons == ()


def test_a_whole_read_reports_every_finding_and_a_section_joins_its_passages() -> None:
    checks = [_check("table_groups", "uncertain", _loc("g1", 2, [60.0, 110.0, 120.0, 150.0]), _loc("g2", 9))]
    assert _one(checks, place=None).reasons == ("g1", "g2")
    a = _one(checks, place=CHUNK)
    b = _one(checks, place=place_of("x", {"boxes": []}, 9, 9))
    joined = merge([a, b])
    assert joined.reasons == ("g1", "g2") and joined.assessment == "uncertain"
    assert merge([]) == Doubt()


# --- a finding that no chunk box touches (p38) ---------------------------------------------

TABLE = place_of("| A | B |", {"boxes": [[2, 50.0, 100.0, 300.0, 200.0]]}, 2, 2, "Part 1 > Prices")
LATER = place_of("More", {"boxes": [[3, 50.0, 40.0, 300.0, 90.0]]}, 3, 3, "Part 1 > Tail")
OTHER = place_of("Other", {"boxes": [[3, 50.0, 100.0, 300.0, 150.0]]}, 3, 3, "Part 2")
ABOVE = [50.0, 60.0, 200.0, 75.0]  # a heading above the table: no chunk box touches it


def _carried(checks: list[dict], places: list[Place], place: Place) -> Doubt:
    return _one(carry_orphans(checks, places), place=place)


def test_a_heading_finding_above_the_table_is_carried_to_the_passages_under_it() -> None:
    checks = [_check("heading_scope", "uncertain", _loc("column_labels_as_heading", 2, ABOVE))]
    assert _one(checks, place=TABLE).reasons == ()  # the fault: the mark would name no reason
    places = [TABLE, LATER, OTHER]
    assert _carried(checks, places, TABLE).reasons == ("column_labels_as_heading",)
    assert _carried(checks, places, LATER).reasons == ("column_labels_as_heading",)
    assert _carried(checks, places, OTHER).reasons == ("column_labels_as_heading",)


def test_a_heading_finding_is_not_carried_to_passages_far_away() -> None:
    far = place_of("Far", {"boxes": [[9, 50.0, 100.0, 300.0, 150.0]]}, 9, 9, "Part 3")
    checks = [_check("heading_scope", "uncertain", _loc("column_labels_as_heading", 2, ABOVE))]
    assert _carried(checks, [TABLE, OTHER, far], far).reasons == ()


def test_a_finding_whose_place_cannot_be_told_lies_on_every_passage() -> None:
    after_all = [_check("heading_scope", "uncertain", _loc("heading_in_columns", 7, ABOVE))]
    for place in (TABLE, LATER):
        assert _carried(after_all, [TABLE, LATER], place).reasons == ("heading_in_columns",)


def test_carrying_never_clears_and_never_drops_a_reason() -> None:
    touching = _loc("column_labels_as_heading", 2, [60.0, 110.0, 120.0, 150.0])
    checks = [_check("heading_scope", "uncertain", touching, _loc("heading_in_columns", 2, ABOVE))]
    got = _carried(checks, [TABLE], TABLE)
    assert got.assessment == "uncertain" and got.reasons == ("column_labels_as_heading", "heading_in_columns")
    bad = [_check("heading_scope", "failed", _loc("heading_in_columns", 2, ABOVE))]
    failed = _one(carry_orphans(bad, [TABLE]), outcome="failed")
    assert failed.assessment == "failed"  # the outcome is the stored one; only reasons are added
    clear = carry_orphans([_check("heading_scope", "pass")], [TABLE])
    assert _one(clear, outcome="clear").reasons == ()


def test_a_resolved_or_other_check_finding_is_left_as_stored() -> None:
    gone = _loc("column_labels_as_heading", 2, ABOVE, resolved=True)
    resolved = _check("heading_scope", "uncertain", gone)
    assert _carried([resolved], [TABLE], TABLE).reasons == ()
    other = _check("table_header", "uncertain", _loc("no_header", 2, ABOVE))
    assert carry_orphans([other], [TABLE]) == [other]  # limited to the heading checks (HEADING_CHECKS)
    assert carry_orphans([resolved], []) == [resolved]
