"""The form and mixed corpus (plan 163, 3.9): the committed PDFs are a fresh run, and the truth is exact."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.support.form_truth import (
    FORM_KINDS,
    FORM_PDF,
    HIDDEN_VALUES,
    LOST_SENTENCE,
    MIXED,
    MIXED_KINDS,
    MIXED_PDF,
    ROOT,
    TRUTH,
    form_report,
    truth_document,
)

pytestmark = pytest.mark.unit

MAX_BYTES = 300 * 1024


def test_committed_pdfs_equal_a_fresh_run(tmp_path: Path) -> None:
    form, mixed = tmp_path / "form.pdf", tmp_path / "mixed.pdf"
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "make_form_pdf.py"), str(form), str(mixed)], check=True
    )
    assert FORM_PDF.read_bytes() == form.read_bytes()
    assert MIXED_PDF.read_bytes() == mixed.read_bytes()
    assert FORM_PDF.read_bytes().count(b"/Type /Page ") == 4
    assert MIXED_PDF.read_bytes().count(b"/Type /Page ") == 3
    assert len(MIXED_PDF.read_bytes()) < MAX_BYTES and len(FORM_PDF.read_bytes()) < MAX_BYTES


def test_the_page_kinds_are_the_expected_ones() -> None:
    assert list(FORM_KINDS.values()) == ["form_unreadable_layer", "form", "form_conflict", "unreadable_layer"]
    assert list(MIXED_KINDS.values()) == ["scan", "text_and_picture", "no_text"]
    assert MIXED[1]["text_layer"] == [] and MIXED[3] == {
        "kind": "no_text",
        "text_layer": [],
        "image_text": [],
    }
    assert MIXED[2]["text_layer"] and MIXED[2]["image_text"]


def test_the_truth_lists_each_control_once_with_its_state() -> None:
    labels = [f["label"] for page in TRUTH.values() for f in page["fields"]]
    assert len(labels) == len(set(labels)) == 17
    pages = {n: [f for f in TRUTH[n]["fields"]] for n in TRUTH}
    assert [len(pages[n]) for n in (1, 2, 3, 4)] == [10, 5, 2, 0]
    page1 = pages[1]
    assert sum(1 for f in page1 if f["kind"] == "text" and f["visible"]) == 5
    assert [f["label"] for f in page1 if not f["visible"]] == ["Internal note"]
    assert [f["state"] for f in page1 if f["kind"] == "box"] == ["selected", "unselected"] * 2
    assert [f["state"] for f in pages[2]] == [
        "selected",
        "unselected",
        "selected",
        "unselected",
        "unanswered",
    ]
    assert [f["state"] for f in pages[3]] == ["conflict", "conflict"]
    assert pages[3][0]["value"] != pages[3][0]["appearance"] and pages[3][1]["mark"] is True
    assert TRUTH[4]["sentences"] == [LOST_SENTENCE] and HIDDEN_VALUES == ["HIDDEN-7391"]


def test_the_pdf_holds_each_field_once_and_the_hidden_one_is_flagged() -> None:
    data = FORM_PDF.read_bytes()
    assert data.count(b"/Subtype /Widget") == 17
    assert data.count(b"/F 2 ") == 1 and data.count(b"(HIDDEN-7391)") == 2  # /V and the appearance
    assert b"/Kids [" in data and data.count(b"/Parent ") >= 4  # the option group value is on the parent


def test_a_perfect_reading_is_clean() -> None:
    assert form_report(truth_document()) == {"wrong": [], "unresolved": [], "leaked_hidden": []}


def _change(mutate: Any) -> dict[str, list[str]]:
    document = truth_document()
    mutate(document)
    return form_report(document)


def _field(document: dict[int, dict[str, Any]], page: int, label: str) -> dict[str, Any]:
    return next(f for f in document[page]["fields"] if f["label"] == label)


def test_a_swapped_state_is_wrong() -> None:
    report = _change(lambda d: _field(d, 1, "Newsletter").update(state="unselected"))
    assert len(report["wrong"]) == 1 and "Newsletter" in report["wrong"][0]
    assert report["unresolved"] == [] and report["leaked_hidden"] == []


def test_a_conflicting_control_read_as_one_state_is_wrong() -> None:
    report = _change(lambda d: _field(d, 3, "Renew the contract").update(state="selected"))
    assert len(report["wrong"]) == 1


def test_a_changed_value_is_wrong() -> None:
    report = _change(lambda d: _field(d, 1, "City").update(value="Szegedd"))
    assert len(report["wrong"]) == 1 and "City" in report["wrong"][0]


def test_a_missing_control_is_unresolved() -> None:
    def drop(d: dict[int, dict[str, Any]]) -> None:
        d[2]["fields"] = [f for f in d[2]["fields"] if f["label"] != "Join the panel"]

    report = _change(drop)
    assert (
        report["wrong"] == []
        and len(report["unresolved"]) == 1
        and "Join the panel" in report["unresolved"][0]
    )


def test_a_control_without_a_result_is_unresolved() -> None:
    report = _change(lambda d: _field(d, 2, "Join the panel").update(state="unresolved"))
    assert report["wrong"] == [] and len(report["unresolved"]) == 1


def test_the_lost_sentence_missing_is_unresolved() -> None:
    report = _change(lambda d: d[4].update(sentences=[]))
    assert (
        report["wrong"] == []
        and len(report["unresolved"]) == 1
        and "transfer deadline" in report["unresolved"][0]
    )


def test_a_hidden_value_in_the_output_is_reported() -> None:
    def leak_field(d: dict[int, dict[str, Any]]) -> None:
        d[1]["fields"].append(
            {"label": "Internal note", "value": "HIDDEN-7391", "state": "filled", "visible": True}
        )

    report = _change(leak_field)
    assert len(report["leaked_hidden"]) == 2 and report["wrong"] == []
    report = _change(lambda d: d[1]["text"].append("Note: HIDDEN-7391"))
    assert report["leaked_hidden"] == ["p1 holds the hidden value 'HIDDEN-7391'"]
    report = _change(lambda d: d[1]["fields"][0].update(value="Kovács Anna HIDDEN-7391"))
    assert len(report["leaked_hidden"]) == 1 and len(report["wrong"]) == 1


def test_a_field_not_in_the_truth_is_wrong() -> None:
    def add(d: dict[int, dict[str, Any]]) -> None:
        d[2]["fields"].append({"label": "Invented", "value": "", "state": "selected", "visible": True})

    report = _change(add)
    assert len(report["wrong"]) == 1 and "Invented" in report["wrong"][0]
