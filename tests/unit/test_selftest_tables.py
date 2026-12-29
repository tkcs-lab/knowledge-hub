"""The table oracle of the self-test refuses a wrong association (plan 154)."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from kh_convert.selftest import tables_problem, wide_problem

pytestmark = pytest.mark.unit
FIXTURES = Path(__file__).parent.parent / "fixtures" / "table_structure"


@pytest.mark.parametrize("mode", ["text", "scan"])
def test_the_recorded_answer_passes(mode: str) -> None:
    result = json.loads((FIXTURES / f"{mode}.json").read_text())
    assert tables_problem(result, mode == "scan") is None


@pytest.mark.parametrize(
    "old,new",
    [
        ("| Service fee | | 85 |", "| Service fee | 85 | |"),  # a value under the other heading
        ("| Vision | | | |", "| [group] Vision | | | |"),  # a name-only row taken for a group
        ("| Region | 300 | 400 |", "| Band | 100 | 200 |"),  # another table's headings bound to rows
    ],
)
def test_a_false_association_is_refused(old: str, new: str) -> None:
    result = copy.deepcopy(json.loads((FIXTURES / "text.json").read_text()))
    result["markdown"] = re.sub(" +", " ", result["markdown"])  # the export pads its cells
    assert tables_problem(result, False) is None and old in result["markdown"]
    result["markdown"] = result["markdown"].replace(old, new, 1)
    assert tables_problem(result, False) is not None


def _wide(mode: str) -> dict:
    return json.loads((FIXTURES / f"wide-{mode}.json").read_text())


@pytest.mark.parametrize("mode", ["text", "scan"])
def test_the_recorded_wide_answer_passes(mode: str) -> None:
    assert wide_problem(_wide(mode), mode == "scan") is None


@pytest.mark.parametrize(
    "page,old,new",
    [
        (1, "| B10 |", "| A10 |"),  # a right-hand procedure beside a left-hand code
        (1, "columns 3-4 of 6", "columns 1, 4 of 6"),
        (3, "[Split by columns", "[Columns"),
        (4, "; part 2 of 2 of this row", ""),  # a partial row that does not say so
        (5, "[Column headings", "[Headings"),
    ],
)
def test_a_wrong_wide_piece_is_refused(page: int, old: str, new: str) -> None:
    result = _wide("text")
    chunk = next(c for c in result["chunks"] if c["page_from"] == page and old in c["text"])
    chunk["text"] = chunk["text"].replace(old, new)
    assert wide_problem(result, False) is not None
