"""The content checks of the evidence stage (plan 163, 3.9): controls, labels, text, headings, two readings.

The recognized documents are those of ``tests/support/native_docs.py``; the originals are the layout and the
form corpus PDFs. The OCR call (``text.read_area``) is replaced by a fake that reads what the page draws: the
text layer of the words in the area, with the one page of the corpus whose layer swaps two digits (page 20)
read as drawn. Without the fake a missing engine gives ``not_run``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from docling_core.types.doc import DoclingDocument

from kh_convert import evidence
from kh_convert.evidence import compare, controls, headings, text
from kh_convert.evidence.source import Box, Source
from tests.support import form_truth, layout_truth, native_docs

pytestmark = pytest.mark.unit

SWAP = str.maketrans("47", "74")  # page 20 of the layout corpus stores 4 where 7 is drawn and the other way
CONTENT_CHECKS = ("control_state", "label_value", "text_agreement", "heading_scope", "cross_recognition")
# the class, the check that finds it, the page of the fault
FAULTS = {
    "D5": ("control_state", 6),
    "D8": ("control_state", 11),
    "D9": ("control_state", 12),
    "D10": ("label_value", 13),
    "D11": ("text_agreement", 20),
    "D12": ("heading_scope", 19),
}


def drawn(source: Source, number: int, box: Box) -> str:
    page = source.page(number)
    assert page is not None
    inside = [
        w
        for w in page.words
        if box[0] - 2 <= w.centre[0] <= box[2] + 2 and box[1] - 2 <= w.centre[1] <= box[3] + 2
    ]
    line = " ".join(w.text for w in sorted(inside, key=lambda w: w.box[0]))
    return line.translate(SWAP) if number == 20 and source.cache.get("swap") else line


@pytest.fixture(autouse=True)
def fake_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(text, "read_area", drawn)


@pytest.fixture(scope="module")
def pdf() -> Iterator[Source]:
    source = Source(layout_truth.PDF.read_bytes())
    yield source
    source.close()


@pytest.fixture(scope="module")
def form() -> Iterator[Source]:
    source = Source(form_truth.FORM_PDF.read_bytes())
    yield source
    source.close()


def fresh(source: Source, swap: bool = False) -> Source:
    source.cache.clear()
    if swap:
        source.cache["swap"] = True
    return source


def measure(
    source: Source, document: DoclingDocument, other: DoclingDocument | None = None
) -> dict[str, Any]:
    fresh(source, swap=True)
    out: dict[str, Any] = {}
    for module in (controls, text, headings, compare):
        function = module.check
        kwargs = {"other": other} if module is compare else {}
        out.update({m.check: m for m in function(source, document, **kwargs)})
    return out


def found(source: Source, document: DoclingDocument) -> dict[str, list[evidence.Item]]:
    return {name: list(m.items) for name, m in measure(source, document).items() if m.items}


CASES = [
    *[pytest.param("wrong", d, id=d) for d in sorted(FAULTS)],
    *[pytest.param("right", n, id=f"right-{n}") for n in native_docs.LAYOUT_PAGES],
]


@pytest.mark.parametrize(("kind", "which"), CASES)
def test_each_fault_is_found_by_its_check_and_every_right_page_is_clean(
    pdf: Source, kind: str, which: Any
) -> None:
    if kind == "right":
        measurements = measure(pdf, native_docs.right(which))
        assert {m.check for m in measurements.values()} == set(CONTENT_CHECKS)
        assert {c: m.status for c, m in measurements.items() if c != "cross_recognition"} == dict.fromkeys(
            [c for c in CONTENT_CHECKS if c != "cross_recognition"], "pass"
        )
        return
    check, page = FAULTS[which]
    items = found(pdf, native_docs.wrong(which))
    assert check in items, items
    assert {i.page for i in items[check]} == {page}


def test_the_whole_corpus_in_one_document_is_clean_too(pdf: Source) -> None:
    assert found(pdf, native_docs.corpus()) == {}


def test_a_selected_an_unselected_and_an_unanswered_control_are_told_apart(form: Source) -> None:
    shown = controls.evidence(fresh(form), 2)
    assert shown is not None
    assert [m.state for m in shown.controls] == [
        "selected",
        "unselected",
        "selected",
        "unselected",
        "unanswered",
    ]
    assert found(form, native_docs.right(2, "form")) == {}
    # each of the three, read as another one, is a finding at its own control
    base = form_truth.TRUTH[2]
    for label, wrong_state in (
        ("Accept the terms", "unselected"),
        ("Send a reminder", "unanswered"),
        ("Join the panel", "unselected"),
    ):
        truth = {2: {**base, "fields": [dict(f) for f in base["fields"]]}}
        for f in truth[2]["fields"]:
            if f["label"] == label:
                f["state"] = wrong_state
        items = found(form, native_docs.build([2], "form", truth=truth))["control_state"]
        assert [i.reason for i in items] == ["control_state_differs"]


def test_a_control_whose_evidence_disagrees_is_an_item_unless_the_reading_says_so(form: Source) -> None:
    assert found(form, native_docs.right(3, "form")) == {}  # the reading gives up on both: conflict
    base = form_truth.TRUTH[3]
    for state in ("selected", "unselected"):
        truth = {3: {**base, "fields": [dict(f) for f in base["fields"]]}}
        truth[3]["fields"][0]["state"] = state
        items = found(form, native_docs.build([3], "form", truth=truth))["control_state"]
        assert [i.reason for i in items] == ["control_evidence_inconsistent"]


def test_form_variants_of_d8_and_d9_are_found(form: Source) -> None:
    assert [i.reason for i in found(form, native_docs.wrong("D8", "form"))["control_state"]] == [
        "control_state_differs"
    ]
    assert [i.reason for i in found(form, native_docs.wrong("D9", "form"))["control_state"]] == [
        "control_without_result"
    ]


def test_a_field_value_that_differs_is_an_item(form: Source) -> None:
    base = form_truth.TRUTH[1]
    truth = {1: {**base, "fields": [dict(f) for f in base["fields"]]}}
    next(f for f in truth[1]["fields"] if f["label"] == "City")["value"] = "Szolnok"
    items = found(form, native_docs.build([1], "form", truth=truth))["control_state"]
    assert [i.reason for i in items] == ["field_value_differs"]


def test_a_hidden_field_value_appears_in_no_output(form: Source) -> None:
    secret = form_truth.HIDDEN_VALUES[0]
    clean = measure(form, native_docs.right(1, "form"))
    assert clean["control_state"].status == "pass"
    shown = controls.evidence(form, 1)
    assert shown is not None and len(shown.hidden) == 1
    # a reading that shows the hidden value: counted, never named
    base = form_truth.TRUTH[1]
    truth = {1: {**base, "fields": [dict(f) for f in base["fields"]]}}
    for f in truth[1]["fields"]:
        if f["label"] == "Internal note":
            f["visible"] = True
    leaked = measure(form, native_docs.build([1], "form", truth=truth))
    items = leaked["control_state"].items
    assert [i.reason for i in items] == ["hidden_field_shown", "field_not_on_page"]
    assert items[0].numbers == (1.0,) and items[0].box is None
    wire = json.dumps([m.wire() for m in leaked.values()])
    assert secret not in wire and "Internal" not in wire
    assert secret not in json.dumps([m.wire() for m in clean.values()])


def test_a_recognized_check_box_on_a_page_that_cannot_be_checked_is_an_item(pdf: Source) -> None:
    from PIL import Image

    page = pdf._sizes[10]  # noqa: SLF001 - page 11 as a picture: no words, no widgets
    image: Image.Image = page.render(scale=1.0).to_pil().convert("RGB")
    import io

    buffer = io.BytesIO()
    image.save(buffer, format="PDF")
    scan = Source(buffer.getvalue())
    try:
        document = native_docs.right(11)
        document.pages[1] = document.pages.pop(11)
        for item, _ in document.iterate_items():
            item.prov[0].page_no = 1
        items = measure(scan, document)
        assert [i.reason for i in items["control_state"].items] == ["control_evidence_unavailable"]
        assert (items["text_agreement"].status, items["text_agreement"].reason) == (
            "not_run",
            "no_text_layer",
        )
    finally:
        scan.close()


def test_a_row_value_without_any_label_is_found_and_a_year_label_is_one(pdf: Source) -> None:
    items = found(pdf, native_docs.wrong("D6"))
    assert [i.reason for i in items["label_value"]] == ["row_value_without_label"]
    assert found(pdf, native_docs.right(1)) == {}  # rows labelled by a year


# --- text ---


def test_the_digits_of_the_text_layer_are_judged_by_the_reading_and_the_ocr(pdf: Source) -> None:
    # the layer of page 20 stores another digit than the glyph: the reading that follows the glyph is fine
    assert found(pdf, native_docs.right(20)) == {}
    items = found(pdf, native_docs.wrong("D11"))["text_agreement"]
    assert [i.reason for i in items] == ["ocr_number_not_in_reading"]
    assert items[0].box is not None and items[0].numbers == (1.0,)


def test_a_missing_ocr_engine_is_not_run(pdf: Source, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()  # the real read_area, not the fake
    pdf.cache.clear()
    pdf.cache["settings"] = SimpleNamespace(tesseract_cmd="/nonexistent/tesseract")
    m = text.text_agreement(pdf, native_docs.right(10))
    assert (m.status, m.reason) == ("not_run", "ocr_unavailable")
    assert m.wire()["status"] == "not_applicable" and m.wire()["items"][0]["reason"] == "ocr_unavailable"


def test_the_areas_are_bounded_and_the_figure_of_unread_ones_is_reported(
    pdf: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(text, "MAX_AREAS", 3)
    items = found(pdf, native_docs.right(10))["text_agreement"]
    assert [i.reason for i in items] == ["areas_not_read"]
    read, total = items[0].numbers
    assert read > 0 and total > 3
    calls: list[int] = []
    real = text.read_area
    monkeypatch.setattr(text, "read_area", lambda *args: calls.append(1) or real(*args))
    found(pdf, native_docs.right(10))
    assert len(calls) == 3


def test_unreadable_characters_of_the_layer_are_an_item_by_place(form: Source) -> None:
    items = found(form, native_docs.right(1, "form"))["text_agreement"]
    assert items and {i.reason for i in items} >= {"unreadable_characters"}
    assert all(i.page == 1 and i.box is not None for i in items)


def test_a_line_that_the_reading_lost_is_found_by_place_and_not_by_count(pdf: Source) -> None:
    lost = layout_truth.truth_document()
    lost[20]["tables"][0]["rows"].pop(2)  # the line of the third row, and no other
    items = found(pdf, native_docs.build([20], truth=lost))["text_agreement"]
    assert [i.reason for i in items] == ["ocr_number_not_in_reading"]
    assert items[0].page == 20 and items[0].box is not None and items[0].numbers == (1.0,)


# --- headings ---


def test_a_heading_inside_a_table_and_a_jump_of_level_are_found(pdf: Source) -> None:
    document = native_docs.right(23)
    levels = [i for i, _ in document.iterate_items() if type(i).__name__ == "SectionHeaderItem"]
    levels[1].level = 4  # 1 -> 4
    items = found(pdf, document)["heading_scope"]
    assert [i.reason for i in items] == ["heading_level_jump"] and items[0].numbers == (1.0, 4.0)
    document = native_docs.right(10)
    first = next(i for i, _ in document.iterate_items() if type(i).__name__ == "TableItem")
    row = next(
        c for c in first.data.table_cells if c.start_row_offset_idx == 3 and c.start_col_offset_idx == 0
    )
    document.add_heading(row.text, level=2, prov=first.prov[0])
    assert [i.reason for i in found(pdf, document)["heading_scope"]] == ["heading_in_table"]


# --- two readings ---


def reasons(source: Source, document: DoclingDocument, other: DoclingDocument | None) -> list[str]:
    return [i.reason for i in measure(source, document, other)["cross_recognition"].items]


def test_agreement_gives_no_item_and_spaces_give_none(pdf: Source) -> None:
    assert reasons(pdf, native_docs.right(18), native_docs.right(18)) == []
    spaced = layout_truth.truth_document()
    spaced[10]["tables"][0]["rows"][0][1] = " 250  "
    spaced[10]["headings"] = ["Monthly   payments"]
    document = native_docs.build([10], truth=spaced)
    assert reasons(pdf, document, native_docs.right(10)) == []
    assert measure(pdf, document, native_docs.right(10))["cross_recognition"].status == "pass"


def test_without_a_second_reading_the_check_is_not_run(pdf: Source) -> None:
    m = measure(pdf, native_docs.right(10))["cross_recognition"]
    assert (m.status, m.reason) == ("not_run", "no_second_reading")


def test_a_sound_text_layer_decides_for_the_enhanced_reading(pdf: Source) -> None:
    assert reasons(pdf, native_docs.right(10), native_docs.wrong("D4")) == ["cell_differs_enhanced"]


def test_a_sound_text_layer_decides_for_the_native_reading(pdf: Source) -> None:
    assert reasons(pdf, native_docs.wrong("D4"), native_docs.right(10)) == ["cell_differs_native"]


def test_a_scan_decides_nothing(pdf: Source) -> None:
    emptied = layout_truth.truth_document()
    emptied[1]["tables"][0]["rows"][0][1] = ""
    other = native_docs.build([1], truth=emptied)
    scan = Source(form_truth.MIXED_PDF.read_bytes())  # page 1 is an image only
    try:
        assert not scan.page(1).has_text_layer
        assert reasons(scan, native_docs.right(1), other) == ["cell_differs_none"]
    finally:
        scan.close()


def test_a_text_layer_that_is_itself_doubted_decides_nothing(pdf: Source) -> None:
    # the layer of page 20 says 1 470, the page draws 1 740. The first reading copies the layer, the second
    # follows the glyph: the layer holds the first one's number, but the OCR reading doubts the layer.
    copied = layout_truth.truth_document()
    copied[20]["tables"][0]["rows"][0][1] = "1 470"
    assert reasons(pdf, native_docs.build([20], truth=copied), native_docs.right(20)) == ["cell_differs_none"]
    # the same difference on a line that the layer and the OCR reading agree on is decided
    plain = layout_truth.truth_document()
    plain[20]["tables"][0]["rows"][1][1] = "290"
    assert reasons(pdf, native_docs.right(20), native_docs.build([20], truth=plain)) == [
        "cell_differs_enhanced"
    ]


def test_the_differences_of_numbers_identifiers_headings_controls_and_text_are_found(
    pdf: Source, form: Source
) -> None:
    other = native_docs.right(13)
    changed = layout_truth.truth_document()
    changed[13]["pairs"][0]["value"] = "46.00"
    changed[13]["headings"] = ["Fees"]
    changed[13]["not_headings"] = ["Prices apply"]
    got = set(reasons(pdf, native_docs.build([13], truth=changed), other))
    # the layer of the page holds the fee of the other reading and its heading: it decides for that one
    assert {"number_differs_native", "heading_differs_native", "text_differs_none"} <= got
    # an identifier: the code of a row of page 14 outside a table
    base = layout_truth.truth_document()
    base[14]["not_headings"] = ["See K01"]
    renamed = layout_truth.truth_document()
    renamed[14]["not_headings"] = ["See K02"]
    got = reasons(pdf, native_docs.build([14], truth=base), native_docs.build([14], truth=renamed))
    assert "identifier_differs_none" in got
    # a control: the drawn box decides it
    assert reasons(pdf, native_docs.right(11), native_docs.wrong("D8")) == ["control_differs_enhanced"]
    assert reasons(pdf, native_docs.wrong("D8"), native_docs.right(11)) == ["control_differs_native"]
    assert reasons(form, native_docs.right(1, "form"), native_docs.wrong("D8", "form")) == [
        "control_differs_enhanced"
    ]
    # a control that one reading lacks is a difference of the control, and of its label as text
    got = reasons(form, native_docs.wrong("D9", "form"), native_docs.right(1, "form"))
    assert got == ["control_differs_native", "text_differs_none"]


def test_the_registered_modules_answer_every_check_in_order(pdf: Source) -> None:
    pdf.cache.clear()
    pdf.cache["swap"] = True
    measurements = evidence.execute(pdf, native_docs.right(10), native_docs.right(10))
    assert [m.check for m in measurements] == [
        c for name in evidence.MODULES_FOR["pdf"] for c in evidence.MODULES[name]
    ]
    derived_checks = set(evidence.MODULES["derived"])  # no Markdown and no chunks were given
    assert {m.status for m in measurements if m.check not in derived_checks} == {"pass"}
    assert {(m.status, m.reason) for m in measurements if m.check in derived_checks} == {
        ("not_run", "derived_parts_missing")
    }
    evidence.validate([m.wire() for m in measurements])


def test_column_labels_read_as_one_heading_are_found_by_their_place_on_the_page(pdf: Source) -> None:
    """Page 8 with the table lost: its column labels are a heading, its rows plain lines (the right twin of
    page 8 is clean in the test above)."""
    truth = layout_truth.truth_document()
    page = truth[8]
    table = page["tables"].pop()
    page["headings"].append(" ".join(table["head"][0]))
    page["not_headings"] += [" ".join(row) for row in table["rows"]]
    items = found(pdf, native_docs.build([8], truth={8: page}))["heading_scope"]
    assert [(i.reason, i.page) for i in items] == [("heading_in_columns", 8)]
    assert items[0].box is not None


def test_a_heading_line_read_as_the_caption_of_its_table_is_found(pdf: Source) -> None:
    """Page 23 with each scope line read as the caption of the table below it and the header row as data, as
    the reference profile reads it (the right twin of page 23, and page 18 whose unit line is a caption in
    the type of the table, are clean in the test above)."""
    truth = layout_truth.truth_document()
    page = truth[23]
    for table in page["tables"]:
        page["headings"].remove(table["scope"])
        table["unit"], table["scope"] = table["scope"], ""
        table["head"], table["rows"] = [], [*table["head"], *table["rows"]]
    items = found(pdf, native_docs.build([23], truth={23: page}))["heading_scope"]
    assert [(i.reason, i.page, i.numbers) for i in items] == [
        ("caption_in_heading_type", 23, (0.0,)),
        ("caption_in_heading_type", 23, (1.0,)),
    ]
