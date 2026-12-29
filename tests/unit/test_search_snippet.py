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


def test_long_notes_do_not_push_the_snippet_past_its_limit() -> None:
    notes = "\n".join(f"[Column headings {i} " + "n" * 270 + "]" for i in range(4))
    rows = [[f"r{i}", "word " * 80] for i in range(9)]
    for query in ("word", "r5", "nothing"):
        got = snippet(notes + "\n\n" + t.render(["a", "b"], rows), query)
        assert len(got) <= 1200, len(got)


def test_a_long_heading_still_shows_the_first_row_when_no_row_matches() -> None:
    heading = ["a" * 300, "b" * 300, "c"]
    rows = [["first " + "w" * 200, "second " + "w" * 200, "third"], ["x", "y", "z"]]
    got = snippet(t.render(heading, rows), "nothing")
    assert "first" in got and len(got) <= 1200, got


def test_a_match_only_in_the_text_after_the_table_is_shown() -> None:
    text = t.render(["a", "b"], [["x", "1"], ["y", "2"]]) + "\n\nSee the footnote about zirconium implants."
    got = snippet(text, "zirconium")
    assert "zirconium" in got and "| x |" in got and len(got) <= 1200
    assert "zirconium" not in snippet(text, "nothing")
