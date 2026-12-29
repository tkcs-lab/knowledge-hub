"""The checkbox rules that need no page picture (plan 154); the self-test covers the rest in the image."""

from __future__ import annotations

import pytest

from kh_convert import table_marks as m
from kh_convert import tables as t

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "mark,text,from_square,expected",
    [
        (m.SELECTED, "4", True, "[x]"),  # one sign read from a cross is the cross
        (m.SELECTED, "25", True, "25 [unclear mark]"),
        (m.SELECTED, "4", False, "4 [unclear mark]"),  # not read from the square
        (m.EMPTY, "7", True, "7 [unclear mark]"),
        (m.EMPTY, "L]", True, "[ ]"),
        (m.EMPTY, "A", True, "A [ ]"),
        (m.SELECTED, "Yes", False, "Yes [x]"),
        (m.UNCLEAR, "4", True, "4 [unclear mark]"),
        (m.SELECTED, "", False, "[x]"),
    ],
)
def test_settle_replaces_only_what_the_square_explains(mark, text, from_square, expected) -> None:
    assert m.settle(mark, text, from_square) == expected


def test_a_square_belongs_to_one_column_only() -> None:
    spans = [(10.0, 40.0), (45.0, 90.0), None]
    assert m.place(20.0, spans) == 0 and m.place(60.0, spans) == 1
    assert m.place(42.0, spans) is None  # within the margin of both
    assert m.place(120.0, spans) is None  # outside every text


def test_a_table_over_the_cell_limit_is_not_walked() -> None:
    from types import SimpleNamespace as NS

    item = NS(data=NS(num_rows=1000, num_cols=1000, table_cells=[]))
    with pytest.raises(m.Incomplete):  # before the grid of a million cells is built
        m._table(item, None, None, None, [m.MAX_CELLS], float("inf"), [])


def test_a_table_without_detected_headings_is_marked() -> None:
    from types import SimpleNamespace as NS

    from kh_convert import table_chunks

    def cell(text: str, row: int, header: bool) -> NS:
        return NS(text=text, start_row_offset_idx=row, col_span=1, column_header=header)

    def view(headers: bool, header_rows: int):
        grid = [
            [cell("Dental", 0, headers), cell("Yes", 0, headers)],
            [cell("Travel", 1, False), cell("No", 1, False)],
        ]
        data = NS(grid=grid, table_cells=[c for r in grid for c in r])
        return table_chunks._view(NS(self_ref="#/tables/0", prov=[], data=data), header_rows)

    for header_rows in (0, 1):  # 1: Docling shows the first row as headings without having detected any
        got = view(False, header_rows)
        assert got.headings == ["", ""] and got.rows[0] == ["Dental", "Yes"]
        assert got.uncertain and got.note == t.NOTE_NO_HEADINGS
    assert view(True, 1).headings == ["Dental", "Yes"] and not view(True, 1).uncertain


def test_only_the_table_area_is_drawn() -> None:
    from types import SimpleNamespace as NS

    pdfium = pytest.importorskip("pypdfium2")
    pytest.importorskip("numpy")
    document = pdfium.PdfDocument.new()
    page = document.new_page(600, 800)
    ink = m.draw(page, NS(l=100.0, t=200.0, r=300.0, b=400.0))
    assert ink.shape == (round(200 * m.SCALE), round(200 * m.SCALE))  # not the 2400 x 1800 of the page


def test_the_deadline_is_checked_before_the_drawing() -> None:
    from types import SimpleNamespace as NS

    class Box(NS):
        def to_top_left_origin(self, _height):
            return NS(l=10.0, t=10.0, r=50.0, b=50.0, model_copy=lambda update: NS(**update))

    cell = NS(bbox=None, text="", start_row_offset_idx=0, start_col_offset_idx=0, col_span=1, row_span=1)
    item = NS(
        data=NS(num_rows=1, num_cols=1, table_cells=[], grid=[[cell]]),
        prov=[NS(bbox=Box())],
    )
    page = NS(get_height=lambda: 100.0, get_width=lambda: 100.0)

    def never(*_a):
        raise AssertionError("drawn after the deadline")

    with pytest.raises(m.Incomplete):
        m._table(item, NS(first_row=0, marks={}), page, never, [10], 0.0, [])
