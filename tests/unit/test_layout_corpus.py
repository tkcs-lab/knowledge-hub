"""The layout corpus (plan 163, 3.9): the committed PDF is a fresh run, and its truth is exact."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.support.layout_truth import D_CLASS, PDF, ROOT, TRUTH, layout_report, truth_document

pytestmark = pytest.mark.unit

MAX_BYTES = 400 * 1024


def test_committed_layout_pdf_equals_a_fresh_run(tmp_path: Path) -> None:
    fresh = tmp_path / "fresh.pdf"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "make_layout_pdf.py"), str(fresh)], check=True)
    committed = PDF.read_bytes()
    assert committed == fresh.read_bytes()
    assert committed.count(b"/Type /Page ") == 23
    assert len(committed) < MAX_BYTES


def test_every_page_has_a_class_and_a_truth() -> None:
    assert sorted(TRUTH) == sorted(D_CLASS) == list(range(1, 24))
    assert {D_CLASS[n] for n in D_CLASS} == {f"D{i}" for i in range(1, 13)}
    assert [D_CLASS[n] for n in (1, 2, 3)] == ["D1"] * 3


def test_a_perfect_reading_is_clean() -> None:
    assert layout_report(truth_document()) == {"wrong": [], "unresolved": []}


def test_the_75_pairs_are_in_the_truth_by_row_heading_and_value() -> None:
    page = TRUTH[16]
    table = page["tables"][0]
    assert len(page["pairs"]) == 75
    assert len(table["head"][0]) == 10 and len(table["rows"]) == 15
    for pair in page["pairs"]:
        row, col = pair["row"], pair["col"]
        assert table["head"][0][col] == "Rate" and table["head"][0][col - 1] == "Band"
        assert table["rows"][row][col - 1] == pair["label"] and table["rows"][row][col] == pair["value"]
    assert len({p["label"] for p in page["pairs"]}) == 75


def test_the_matrix_has_16_cells_with_dash_blank_zero_and_repeats() -> None:
    table = TRUTH[17]["tables"][0]
    assert table["head"] == [["From \\ To", "North", "East", "South", "West"]]
    cells = {
        (row[0], table["head"][0][c]): value for row in table["rows"] for c, value in enumerate(row) if c > 0
    }
    assert len(cells) == 16
    assert cells[("North", "South")] == "-" and cells[("East", "North")] == ""
    assert cells[("West", "North")] == "0"
    assert cells[("South", "South")] == "" and cells[("North", "East")] == cells[("North", "North")] == "5"
    assert sum(1 for v in cells.values() if v == "5") == 6


def test_text_layer_digits_differ_from_the_drawn_ones() -> None:
    page = TRUTH[20]
    assert page["tables"][0]["rows"][0] == ["Rent", "1 740"]
    assert page["layer"] == [[0, 1, "1 470"], [3, 1, "1 040"]]


def _change(mutate: Any) -> dict[str, list[str]]:
    document = truth_document()
    mutate(document)
    return layout_report(document)


def test_a_changed_cell_is_wrong() -> None:
    report = _change(lambda d: d[10]["tables"][0]["rows"][7].__setitem__(2, "251"))
    assert len(report["wrong"]) == 1 and report["unresolved"] == [] and "p10" in report["wrong"][0]


def test_a_missing_cell_is_unresolved() -> None:
    report = _change(lambda d: d[17]["tables"][0]["rows"][1].pop())
    assert report["wrong"] == [] and len(report["unresolved"]) == 1


def test_an_inverted_control_is_wrong() -> None:
    def invert(d: dict[int, dict[str, Any]]) -> None:
        d[11]["controls"][0]["state"] = "unselected"

    report = _change(invert)
    assert len(report["wrong"]) == 1 and "Dental basic" in report["wrong"][0]


def test_a_value_without_its_label_and_period_is_wrong_and_leaves_the_pair_unresolved() -> None:
    def strip(d: dict[int, dict[str, Any]]) -> None:
        d[13]["pairs"][0].update(label="", period="")

    report = _change(strip)
    assert len(report["wrong"]) == 1 and len(report["unresolved"]) == 1


def test_a_column_label_line_as_heading_is_wrong() -> None:
    report = _change(lambda d: d[19]["headings"].append("Code Procedure"))
    assert len(report["wrong"]) == 1 and report["unresolved"] == []


def test_a_span_one_row_short_is_wrong() -> None:
    report = _change(lambda d: d[9]["tables"][0]["spans"][0].__setitem__("rows", 2))
    assert len(report["wrong"]) == 1 and "span" in report["wrong"][0]
