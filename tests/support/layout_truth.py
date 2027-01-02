"""The exact truth of the layout corpus (plan 163, 3.9): the 23 pages of ``selftest-layout.pdf``.

The truth is built by ``scripts/make_layout_pdf.py`` with each page, so it cannot drift from the file.
A *document* is read as ``{page: {headings, tables, controls, pairs, layer}}`` in the shape of ``TRUTH[page]``
(1-based page numbers); a converter result is brought to that shape by the caller. ``layout_report`` says what
differs: ``wrong`` is any cell, span, group, heading, state or pair that differs or is not in the truth,
``unresolved`` one that is absent.
"""

from __future__ import annotations

import copy
import importlib.util
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "make_layout_pdf.py"
PDF = ROOT / "src" / "kh_convert" / "selftest-layout.pdf"


def _load() -> Any:
    sys.path.insert(0, str(SCRIPT.parent))
    try:
        spec = importlib.util.spec_from_file_location("make_layout_pdf", SCRIPT)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(SCRIPT.parent))
    return module


_SOURCE = _load()
TRUTH: dict[int, dict[str, Any]] = {n: page.truth for n, page in enumerate(_SOURCE.PAGES, start=1)}
D_CLASS: dict[int, str] = {n: page.d_class for n, page in enumerate(_SOURCE.PAGES, start=1)}


def truth_document() -> dict[int, dict[str, Any]]:
    """A copy of the truth that a test may change: the document a perfect reader would give."""
    return copy.deepcopy(TRUTH)


def _facts(page: dict[str, Any]) -> dict[tuple[Any, ...], Any]:
    """Every checkable fact of a page under a key that says where it is."""
    facts: dict[tuple[Any, ...], Any] = {}
    for heading in page.get("headings", []):
        facts[("heading", heading)] = True
    for line in page.get("not_headings", []):
        facts[("not_heading", line)] = True
    for t, table in enumerate(page.get("tables", [])):
        facts[("scope", t)] = table.get("scope", "")
        facts[("unit", t)] = table.get("unit", "")
        for part in ("head", "rows"):
            for r, row in enumerate(table.get(part, [])):
                for c, cell in enumerate(row):
                    facts[("cell", t, part, r, c)] = cell
        for span in table.get("spans", []):
            facts[("span", t, span["row"], span["col"], span["label"])] = span["rows"]
        for group in table.get("groups", []):
            facts[("group", t, group["row"])] = group["label"]
    for control in page.get("controls", []):
        facts[("control", control["label"])] = control["state"]
    for pair in page.get("pairs", []):
        facts[("pair", pair["label"], pair["period"])] = pair["value"]
    for r, c, text in page.get("layer", []):
        facts[("layer", r, c)] = text
    return facts


def layout_report(document: dict[int, dict[str, Any]]) -> dict[str, list[str]]:
    """``{wrong, unresolved}``: facts that differ from the truth, and truth facts the document lacks."""
    wrong: list[str] = []
    unresolved: list[str] = []
    for number, expected_page in TRUTH.items():
        expected = _facts(expected_page)
        found = _facts(document.get(number, {}))
        for key, value in expected.items():
            if key not in found:
                if key[0] in ("scope", "unit") and not value:
                    continue
                unresolved.append(f"p{number} {key}")
            elif found[key] != value:
                wrong.append(f"p{number} {key}: {found[key]!r} not {value!r}")
        for key, value in found.items():
            extra_scope = key[0] in ("scope", "unit") and not value
            if key not in expected and not extra_scope:
                wrong.append(f"p{number} {key}: {value!r} not in the truth")
    return {"wrong": wrong, "unresolved": unresolved}
