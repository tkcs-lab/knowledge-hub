"""Edge cases of the table module (plan 154): limits, split tables, continuation and group rows."""

from __future__ import annotations

import pytest

from kh_convert import tables as t

pytestmark = pytest.mark.unit
count = lambda s: len(s.split())  # noqa: E731


def v(h, rows, **k):
    return t.View("#/tables/0", 3, h, rows, **k)


def test_split_limits_and_continuation() -> None:
    # wide: every value once, every piece labelled with rows and columns, column 0 repeated
    H = ["Name"] + [f"H{i}" for i in range(1, 13)]
    R = [[f"r{r}"] + [f"v{r}_{i}" for i in range(1, 13)] for r in range(30)]
    p = t.pack(v(H, R), "", count, 60)
    assert all(x.startswith("[Table on page 3; rows ") and "columns " in x for x in p), p[0]
    seen = {}
    for x in p:
        _, h, rows, _ = t.parse(x)
        for r in rows:
            for name, val in zip(h[1:], r[1:], strict=True):
                assert (r[0], name) not in seen or seen[(r[0], name)] == val
                seen[(r[0], name)] = val
    assert seen == {(R[r][0], H[i]): R[r][i] for r in range(30) for i in range(1, 13)}, len(seen)
    # one long row: no word lost, parts numbered
    long = " ".join(f"w{i}" for i in range(500))
    p = t.pack(v(["Code", "Text"], [["A", long], ["B", "short"]]), "", count, 80)
    assert any("part 1 of" in x for x in p)
    assert set(long.split()) <= set(w for x in p for w in x.split())
    # long heading: written out under its column, not as a header fragment
    head = " ".join(f"h{i}" for i in range(300))
    p = t.pack(v(["Code", head], [["A", "1"]]), "", count, 80)
    full = [x for x in p if "full heading of column 2 of 2" in x.split("\n")[0]]
    assert full and set(head.split()) <= set(w for x in full for w in x.split())
    # limits: rows, cells, document pieces, long prose
    for bad in (
        lambda: t.pack(v(["a", "b"], [["x", "y"]] * 1000), "", count, 20, limit=10),
        lambda: t.pack(v(["a"] * 100, [["x"] * 100] * 600), "", count, 500),
        lambda: t.pack(v(["a", "b"], [["x", long * 20]]), "", count, 40, limit=50),
    ):
        try:
            bad()
            raise AssertionError("no limit")
        except t.CannotSplit:
            pass
    # continuation: nothing inherited; headings repeated on the page stay
    a = v(["Band", "100"], [["x", "1"]])
    b = v(["Region", "300"], [["n", "7"]])
    t.continued(b, a, True)
    assert (
        b.headings == ["", ""]
        and b.rows == [["Region", "300"], ["n", "7"]]
        and b.state == "unclear"
        and b.continues == 3
    )
    c = v(["Band", "100"], [["y", "2"]])
    t.continued(c, a, True)
    assert c.state == "marked"
    # with text between: rows stay, flagged when the heading row could be one more row of the table above
    a = v(["Option", "Selected"], [["Glass", "Yes"], ["Fire", "No"]])
    b = v(["Dental", "Yes"], [["Life", "No"]])
    t.continued(b, a, False)
    assert b.state == "unclear" and b.headings == ["Dental", "Yes"] and not b.demoted
    a = v(["Code", "Class"], [["A1", "3"], ["A2", "4"]])
    b = v(["Code2", "Procedure"], [["x", "y"]])
    t.continued(b, a, False)
    assert b.state == "marked"
    # several heading rows that differ are flagged too
    a = v(["a", "b"], [["x", "y"]])
    b = v(["Dental - Vision", "10 - 20"], [["p", "q"]])
    b.first_row = 2
    t.continued(b, a, True)
    assert b.uncertain and not b.demoted
    # blank heading row demoted: marks stay on their row
    a = v(["H", "I"], [["x", "y"]])
    b = v(["", ""], [["Dental", ""], ["Vision", ""]])
    t.continued(b, a, True)
    b.marks = {(1, 1): "[x]"}
    out = t.rewritten(t.render(["", ""], [["Dental", ""], ["Vision", ""]]), b)
    assert "| Dental | [x] |" in out, out
    # a group row is never left out of a later piece, and one long cell stops at the limit
    g = v(["a", "b"], [["G" * 200, ""], *[[f"r{i}", "y " * 90] for i in range(3)]], sections={0})
    p = t.pack(g, "", lambda s: len(s) // 4, 128)
    assert all("GGGG" in x for x in p if "| r" in x), p
    calls = [0]

    def counting(s):
        calls[0] += 1
        return len(s.split())

    try:
        t.pack(v(["a", "b"], [["x", "w " * 20000]]), "", counting, 40, limit=3)
        raise AssertionError("no limit")
    except t.CannotSplit:
        assert calls[0] < 600, calls


def test_group_rows_have_no_column_kind() -> None:
    # a group row spanning every column does not hide the number column above
    a = v(["Code", "Class"], [["Group", "Group"], ["A1", "3"], ["A2", "4"]], sections={0})
    b = v(["Code", "Procedure"], [["x", "y"]])
    t.continued(b, a, False)
    assert b.state == "marked"


def test_lists_side_by_side_are_never_mixed() -> None:
    h = ["Code", "Procedure"] * 3
    assert t.blocks(h) == [[0, 1], [2, 3], [4, 5]]
    assert t.blocks(["A - Code", "A - Procedure | ", "B - Code |", "B - Procedure"]) == [[0, 1], [2, 3]]
    assert t.blocks(["Code", "Procedure", "Class"]) == [] == t.blocks(["", "x", "", "y"])
    rows = [["[group] Surgery", "", "", "", "", ""]]
    rows = [["Surgery"] * 6] + [[f"A{i}", "a b c", f"B{i}", "d e f", f"C{i}", "g h i"] for i in range(4)]
    view = v(h, rows, sections={0})
    pieces = t.pack(view, "", count, 40)
    assert not view.split_columns and not view.uncertain
    for piece in pieces:
        assert not ("| A" in piece and ("B1" in piece or "C1" in piece)), piece
    assert all("Surgery" in p for p in pieces), pieces  # the group goes with every list


def test_a_list_cut_by_columns_is_flagged() -> None:
    h = ["Code", *[f"Part{i}" for i in range(1, 9)]] * 2
    assert len(t.blocks(h)) == 2
    rows = [[f"A{i}", *["a b c d e"] * 8, f"B{i}", *["f g h i j"] * 8] for i in range(4)]
    view = v(h, rows)
    pieces = t.pack(view, "", count, 64)
    assert view.split_columns and view.uncertain
    assert any(t.NOTE_COLUMNS in p for p in pieces)


def test_other_column_splits_are_marked() -> None:
    view = v(["Code", "Left", "Right code", "Right"], [["A1", "a b c d e", "B1", "f g h i j"]] * 4)
    pieces = t.pack(view, "", count, 64)
    assert view.split_columns and view.uncertain
    assert all(t.NOTE_COLUMNS in p for p in pieces if "| - |" in p)


@pytest.mark.parametrize("budget", [32, 64, 128])
def test_no_piece_is_over_the_budget(budget: int) -> None:
    view = v(
        ["Code", " ".join(f"h{i}" for i in range(200))],
        [["Group", "Group"], ["A1", " ".join(f"w{i}" for i in range(500))]],
        sections={0},
    )
    try:
        pieces = t.pack(view, "intro " * 100, count, budget)
    except t.CannotSplit:  # said, and then cut by lines
        pieces = t.by_lines(t.render(view.headings, view.rows), count, budget)
    assert max(map(count, pieces)) <= budget
    assert all(f"w{i}" in " ".join(pieces).split() for i in range(500))


def test_by_lines_cuts_a_word_longer_than_the_budget() -> None:
    pieces = t.by_lines("x" * 100 + "\nshort line", len, 16)
    assert max(map(len, pieces)) <= 16 and "".join(pieces).count("x") == 100
