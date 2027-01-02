"""The table checks of the evidence stage (plan 163, 3.9 and 3.14): ``kh_convert.evidence`` and ``.tables``.

The recognized documents are those of ``tests/support/native_docs.py``; the original is the layout corpus PDF,
whose page ``n`` is the page that the document's page ``n`` was built from.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
from collections.abc import Iterator
from typing import Any

import pytest
from docling_core.types.doc import BoundingBox, CoordOrigin, DoclingDocument, TableItem

from kh_convert import evidence
from kh_convert.evidence import source as source_module
from kh_convert.evidence import tables
from kh_convert.evidence.source import Source
from tests.support import layout_truth, native_docs

pytestmark = pytest.mark.unit

TABLE_CHECKS = (
    "table_text_coverage",
    "table_header",
    "table_groups",
    "table_boundary",
    "table_alignment",
)
# the check that the plan lists for the class, the page of the fault, and the reasons that may answer it
FAULTS = {
    "D1": ("table_header", 18, {"no_header", "unit_line_outside"}),
    "D2": ("table_groups", 18, {"group_row_unmarked"}),
    "D3": ("table_boundary", 4, {"column_pattern_change", "ruled_width_change"}),
    "D4": ("table_text_coverage", 10, {"ink_in_empty_cell"}),
    "D6": ("table_alignment", 7, {"rows_on_one_line"}),
    "D7": ("table_groups", 9, {"span_against_rules"}),
}
TABLE_PAGES = [
    n for n in native_docs.LAYOUT_PAGES if layout_truth.TRUTH[n]["tables"]
]  # the positive controls with a table


@pytest.fixture(scope="module")
def pdf() -> Iterator[Source]:
    source = Source(layout_truth.PDF.read_bytes())
    yield source
    source.close()


def measure(source: Source, document: DoclingDocument) -> dict[str, evidence.Measurement]:
    source.cache.clear()
    return {m.check: m for m in tables.check(source, document)}


def items_of(source: Source, document: DoclingDocument) -> dict[str, list[evidence.Item]]:
    return {name: list(m.items) for name, m in measure(source, document).items() if m.items}


@pytest.mark.parametrize("d_class", sorted(FAULTS))
def test_the_wrong_twin_gives_an_item_of_the_listed_check_on_its_page(pdf: Source, d_class: str) -> None:
    check, page, reasons = FAULTS[d_class]
    found = items_of(pdf, native_docs.wrong(d_class))
    assert check in found, found
    assert {i.reason for i in found[check]} & reasons
    assert {i.page for items in found.values() for i in items} == {page}
    assert all(i.box is not None for i in found[check])


@pytest.mark.parametrize("page", native_docs.LAYOUT_PAGES)
def test_the_right_twin_of_every_page_gives_no_item(pdf: Source, page: int) -> None:
    measurements = measure(pdf, native_docs.right(page))
    assert list(measurements) == list(TABLE_CHECKS)
    assert {m.status for m in measurements.values()} == {"pass"}
    assert page in TABLE_PAGES or not layout_truth.TRUTH[page]["tables"]


def test_the_whole_corpus_in_one_document_is_clean_too(pdf: Source) -> None:
    assert items_of(pdf, native_docs.corpus()) == {}


def test_a_true_blank_a_dash_and_a_zero_give_no_item(pdf: Source) -> None:
    rows = layout_truth.TRUTH[17]["tables"][0]["rows"]
    cells = [cell for row in rows for cell in row]
    assert "" in cells and "-" in cells and "0" in cells
    assert items_of(pdf, native_docs.right(17)) == {}
    # the same cells with the dash and the zero taken out are found: the cell that is ink, not the blank
    emptied = layout_truth.truth_document()
    emptied[17]["tables"][0]["rows"][0][3] = ""  # the dash
    found = items_of(pdf, native_docs.build([17], truth=emptied))
    assert [i.reason for i in found["table_text_coverage"]] == ["ink_in_empty_cell"]
    emptied = layout_truth.truth_document()
    emptied[17]["tables"][0]["rows"][0][4] = ""  # the zero
    found = items_of(pdf, native_docs.build([17], truth=emptied))
    assert [i.reason for i in found["table_text_coverage"]] == ["ink_in_empty_cell"]


def test_a_word_in_no_row_of_the_table_is_ink_that_no_cell_holds(pdf: Source) -> None:
    document = native_docs.right(10)
    table = next(i for i, _ in document.iterate_items() if isinstance(i, TableItem))
    last = max(c.start_row_offset_idx for c in table.data.table_cells)
    table.data.table_cells = [c for c in table.data.table_cells if c.start_row_offset_idx != last]
    table.data.num_rows -= 1
    found = items_of(pdf, document)["table_text_coverage"]
    assert {i.reason for i in found} == {"word_in_no_cell"}


def test_the_checks_change_nothing(pdf: Source) -> None:
    for document in (native_docs.corpus(), native_docs.wrong("D1"), native_docs.wrong("D6")):
        before = native_docs.canonical_bytes(document)
        measure(pdf, document)
        assert native_docs.canonical_bytes(document) == before


def test_a_cell_box_off_its_ruled_row_is_found(pdf: Source) -> None:
    def with_boxes(shift: float) -> DoclingDocument:
        document = native_docs.right(7)
        table = next(i for i, _ in document.iterate_items() if isinstance(i, TableItem))
        scale = document.pages[7].size.height / pdf.page(7).height
        for cell in table.data.table_cells:
            top = (142 + 22 * (cell.start_row_offset_idx)) + (shift if cell.start_row_offset_idx == 3 else 0)
            cell.bbox = BoundingBox(
                l=60, t=top * scale, r=350, b=(top + 22) * scale, coord_origin=CoordOrigin.TOPLEFT
            )
        return document

    assert items_of(pdf, with_boxes(0.0)) == {}
    found = items_of(pdf, with_boxes(22.0))["table_alignment"]
    assert [i.reason for i in found] == ["cell_box_off_line"]  # the row of the option line, one filled cell


def test_a_page_without_a_text_layer_is_not_run(pdf: Source) -> None:
    from PIL import Image

    page = pdf._sizes[17]  # noqa: SLF001 - the picture of a page of the corpus
    image: Image.Image = page.render(scale=1.5).to_pil().convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="PDF")
    scan = Source(buffer.getvalue())
    try:
        assert not scan.page(1).has_text_layer
        document = native_docs.right(18)
        document.pages[1] = document.pages.pop(18)
        for item, _ in document.iterate_items():
            item.prov[0].page_no = 1
        for m in tables.check(scan, document):
            assert (m.status, m.reason, m.items) == ("not_run", "no_text_layer", ())
            assert m.wire()["status"] == "not_applicable"
            assert m.wire()["items"][0]["reason"] == "no_text_layer"
    finally:
        scan.close()


def test_a_document_that_is_no_pdf_is_refused_by_the_source() -> None:
    with pytest.raises(source_module.SourceError) as caught:
        Source(b"PK\x03\x04 a word file")
    assert caught.value.code == "not_a_pdf"


def test_the_source_reads_words_rules_areas_and_the_page_size(pdf: Source) -> None:
    page = pdf.page(18)
    assert (round(page.width), round(page.height)) == (595, 842)
    assert page.has_text_layer and any(w.text == "Operating" for w in page.words)
    assert any(r.horizontal for r in page.rules) and any(not r.horizontal for r in page.rules)
    assert pdf.page(1).areas, "the dots under the first table are filled paths"
    assert pdf.page(99) is None


def test_a_module_that_is_not_installed_is_not_run(monkeypatch: pytest.MonkeyPatch, pdf: Source) -> None:
    real = evidence._load  # noqa: SLF001

    monkeypatch.setattr(evidence, "_load", lambda name: real(name) if name == "tables" else None)
    measurements = evidence.execute(pdf, native_docs.right(18))
    by_check = {m.check: m for m in measurements}
    assert list(by_check) == [c for name in evidence.MODULES_FOR["pdf"] for c in evidence.MODULES[name]]
    for name in evidence.MODULES_FOR["pdf"]:
        for check in evidence.MODULES[name]:
            if name == "tables":
                assert by_check[check].status == "pass"
            else:
                assert (by_check[check].status, by_check[check].reason) == ("not_run", "not_installed")


def corpus_words(document: DoclingDocument) -> set[str]:
    words: set[str] = set()
    for item, _ in document.iterate_items():
        texts = [getattr(item, "text", "")]
        if isinstance(item, TableItem):
            texts = [c.text for c in item.data.table_cells]
        for text in texts:
            words.update(w.casefold() for w in tables.tokens(text))
    return {w for w in words if w}


def strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for inner in value.values():  # the keys are the fixed names of the wire shape
            yield from strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from strings(inner)


def test_no_measurement_holds_a_word_of_the_document(pdf: Source) -> None:
    documents = [native_docs.corpus(), *(native_docs.wrong(d) for d in FAULTS)]
    words = set().union(*(corpus_words(d) for d in documents))
    assert len(words) > 100
    allowed = set()
    for document in documents:
        pdf.cache.clear()
        wire = [m.wire() for m in evidence.execute(pdf, document)]
        evidence.validate(wire)
        for text in strings(wire):
            assert evidence.CODE.match(text), "a measurement holds only codes"
            allowed.add(text)
    # a code that is also a word of the corpus would hide a word: none is
    assert not allowed & words, allowed & words


def test_validate_refuses_text() -> None:
    good = {"check": "table_header", "version": 1, "status": "pass", "items": []}
    evidence.validate([good])
    item = {"reason": "no_header", "page": 1, "box": [0, 0, 1, 1], "numbers": [1.0]}
    evidence.validate([{**good, "status": "uncertain", "items": [item]}])
    for bad in (
        {**item, "reason": "Annual figures"},
        {**item, "text": "Annual"},
        {**item, "numbers": ["12"]},
        {**item, "box": [0, 0, 1]},
        {**item, "page": "1"},
    ):
        with pytest.raises(ValueError):
            evidence.validate([{**good, "status": "uncertain", "items": [bad]}])
    with pytest.raises(ValueError):
        evidence.validate([{**good, "check": "Annual figures"}])


def stage_parts(document: DoclingDocument) -> dict[str, bytes]:
    native = json.dumps(json.loads(document.model_dump_json())).encode()
    return {
        "original": layout_truth.PDF.read_bytes(),
        "markdown": b"",
        "chunks": gzip.compress(b"[]"),
        "native0": gzip.compress(native),
    }


def test_run_answers_with_measurements_and_no_part() -> None:
    manifest, parts = evidence.run({"job_id": "j1"}, stage_parts(native_docs.wrong("D2")), None)
    assert parts == [] and set(manifest) == {
        "measurements",
        "facts",
        "markdown_sha256",
        "chunks_sha256",
    }
    assert manifest["markdown_sha256"] == hashlib.sha256(b"").hexdigest()
    assert manifest["chunks_sha256"] == hashlib.sha256(b"[]").hexdigest()
    by_check = {m["check"]: m for m in manifest["measurements"]}
    assert [m["check"] for m in manifest["measurements"][:5]] == list(TABLE_CHECKS)
    assert by_check["table_groups"]["status"] == "uncertain"
    assert by_check["table_groups"]["items"][0]["page"] == 18
    assert by_check["table_header"]["status"] == "pass"
    # the strict model of the hub takes the answer
    from knowledge_hub.processing.contract_v2 import EvidenceV2

    EvidenceV2.model_validate(manifest)


def test_run_of_a_scan_and_of_a_word_file() -> None:
    parts = stage_parts(native_docs.right(18))
    manifest, _ = evidence.run({}, {**parts, "original": b"PK\x03\x04 no pdf"}, None)
    tables_only = [m for m in manifest["measurements"] if m["check"] in TABLE_CHECKS]
    assert {m["status"] for m in tables_only} == {"not_applicable"}


def test_run_refuses_a_native_document_that_is_not_one() -> None:
    from kh_convert import child

    parts = stage_parts(native_docs.right(18))
    for bad in ({**parts, "native0": gzip.compress(b"{}")}, {**parts, "native0": b"not gzip"}):
        with pytest.raises(child.StageFailure) as caught:
            evidence.run({}, bad, None)
        assert caught.value.code == "document_invalid"
    with pytest.raises(child.StageFailure):
        evidence.run({}, {"original": parts["original"]}, None)


def test_a_check_that_fails_is_fail_with_a_code(monkeypatch: pytest.MonkeyPatch, pdf: Source) -> None:
    def broken(source: Any, document: Any) -> list[Any]:
        raise RuntimeError("Annual figures")

    monkeypatch.setattr(tables, "check", broken)
    by_check = {m.check: m for m in evidence.execute(pdf, native_docs.right(18))}
    assert {by_check[c].status for c in TABLE_CHECKS} == {"fail"}
    assert by_check["table_header"].items[0].reason == "check_error"


# --- a table that continues on the next page ---


def continued(head_of_page_15: str) -> DoclingDocument:
    """Pages 14 and 15 of the corpus: the list of page 14 goes on at the top of page 15 under its header
    (``repeated``), or the first row of page 15 is taken as that header (``data``)."""
    truth = layout_truth.truth_document()
    table = truth[15]["tables"][0]
    if head_of_page_15 == "data":
        table["head"], table["rows"] = table["rows"][:1], table["rows"][1:]
    return native_docs.build([14, 15], truth={14: truth[14], 15: truth[15]})


def test_a_continued_table_whose_header_is_its_first_data_row_is_found(pdf: Source) -> None:
    right = measure(pdf, continued("repeated"))
    assert right["table_header"].status == "pass", right["table_header"].items
    wrong = items_of(pdf, continued("data"))
    reasons = {(i.reason, i.page) for i in wrong["table_header"]}
    assert ("continued_header_differs", 15) in reasons
    item = next(i for i in wrong["table_header"] if i.reason == "continued_header_differs")
    assert item.box is not None and item.numbers[-1] == 0.0  # the table of page 14 that it continues


def test_a_table_after_a_heading_continues_nothing(pdf: Source) -> None:
    truth = layout_truth.truth_document()
    table = truth[15]["tables"][0]
    table["head"], table["rows"] = table["rows"][:1], table["rows"][1:]
    truth[15]["headings"] = ["Item list, continued"]  # a heading of its own between the two tables
    document = native_docs.build([14, 15], truth={14: truth[14], 15: truth[15]})
    found = items_of(pdf, document).get("table_header", [])
    assert "continued_header_differs" not in {i.reason for i in found}


# --- a cell that holds a control whose state control_state doubts (plan 163, fix-5) ---


@pytest.mark.parametrize(("d_class", "page"), [("D8", 11), ("D9", 12)])
def test_a_cell_that_holds_a_doubted_control_is_marked_by_table_text_coverage(
    pdf: Source, d_class: str, page: int
) -> None:
    from kh_convert.evidence import controls

    document = native_docs.wrong(d_class)
    found = items_of(pdf, document)["table_text_coverage"]
    assert [(i.reason, i.page) for i in found] == [("control_doubted_in_cell", page)]
    doubted = controls.doubted_controls(pdf, document)[page]
    cell = found[0].box
    assert cell is not None
    centres = [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for b in doubted]
    assert any(cell[0] <= x <= cell[2] and cell[1] <= y <= cell[3] for x, y in centres)
    right = native_docs.right(page)
    assert controls.doubted_controls(pdf, right) == {}
    assert "table_text_coverage" not in items_of(pdf, right)


def test_a_doubted_control_outside_every_table_marks_no_cell(
    pdf: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kh_convert.evidence import controls

    page = next(n for n in TABLE_PAGES if n not in (11, 12))
    outside = (1.0, 1.0, 9.0, 9.0)  # the top left corner of the page, above every table
    monkeypatch.setattr(controls, "doubted_controls", lambda source, document: {page: [outside]})
    assert items_of(pdf, native_docs.right(page)) == {}


def test_a_failing_control_reading_leaves_the_table_checks_as_they_were(
    pdf: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kh_convert.evidence import controls

    def broken(source: Source, document: DoclingDocument) -> dict[int, list[tuple[float, ...]]]:
        raise RuntimeError("control reading failed")

    monkeypatch.setattr(controls, "doubted_controls", broken)
    measurements = measure(pdf, native_docs.wrong("D8"))
    assert {m.status for m in measurements.values()} == {"pass"}


def test_only_findings_that_place_a_shown_control_count_as_doubted(monkeypatch: pytest.MonkeyPatch) -> None:
    from kh_convert.evidence import Item, controls, finish

    items = (
        Item("control_state_differs", 2, (1.0, 1.0, 2.0, 2.0)),
        Item("control_without_mark", 2, (5.0, 5.0, 9.0, 9.0)),  # the box of a label, not of a control
        Item("field_value_differs", 2, (3.0, 3.0, 4.0, 4.0)),
        Item("control_without_result", 3, None),
        Item("mark_unreadable", 4, (6.0, 6.0, 7.0, 7.0)),
    )
    calls: list[object] = []

    def measured(source: object, document: object) -> evidence.Measurement:
        calls.append(document)
        return finish("control_state", 1, items)

    monkeypatch.setattr(controls, "_measure_control_state", measured)
    source, document = type("S", (), {"cache": {}})(), object()
    expected = {2: [(1.0, 1.0, 2.0, 2.0)], 4: [(6.0, 6.0, 7.0, 7.0)]}
    assert controls.doubted_controls(source, document) == expected
    controls.control_state(source, document)
    assert calls == [document]  # measured once per document; the check and the table cells share it
    controls.control_state(source, object())
    assert len(calls) == 2
