"""The base checks for Word, PowerPoint, Excel and HTML originals (plan 163, 3.9 and 3.18):
``kh_convert.evidence.markup_checks``.

The recognized documents are those of ``tests/support/markup_docs.py``: ``right(name)`` is what Docling's
backend reads from the original, ``wrong(name, fault)`` the same with one deliberate fault. Every document
goes through ``evidence.run`` with the content type of its format, as the stage is called.
"""

from __future__ import annotations

import gzip
import io
import json
from collections import Counter
from collections.abc import Callable
from typing import Any

import pytest
from docling_core.types.doc import (
    DocItemLabel,
    DoclingDocument,
    SectionHeaderItem,
    TableCell,
    TableData,
    TableItem,
    TextItem,
)

from kh_convert import derive, evidence
from kh_convert.evidence import derived, markup_checks
from kh_convert.evidence.tables import UNIT, tokens
from tests.support import markup_docs as docs
from tests.unit.test_kh_convert_derive import TOKENIZER, options

pytestmark = pytest.mark.unit

BASE = list(evidence.MODULES["markup_checks"])
FAULT_CHECK = {
    "cell_lost": ("table_text_coverage", "cell_not_in_reading"),
    "cell_moved": ("table_text_coverage", "cell_moved"),
    "header_lost": ("table_header", "header_not_recognized"),
    "span_lost": ("table_groups", "span_differs"),
    "tables_joined": ("table_boundary", "tables_joined"),
    "control_flipped": ("control_state", "control_state_differs"),
    "control_missing": ("control_state", "control_not_recognized"),
    "heading_level": ("heading_scope", "heading_level_differs"),
    "text_as_heading": ("heading_scope", "text_recognized_as_heading"),
    "digit_changed": ("text_agreement", "number_not_in_reading"),
    "paragraph_lost": ("text_agreement", "source_text_not_in_reading"),
    "label_lost": ("label_value", "value_without_label"),
}
assert tuple(FAULT_CHECK) == docs.FAULTS

# What Docling's readings differ in from the source, and what the checks therefore say on a right fixture
# (p22c lists the differences). Each entry is proven below by comparing the reading with ``docs.truth(name)``.
KNOWN_READING_DIFFERENCES: list[tuple[str, str, str, str]] = [
    (
        "docx",
        "table_header",
        "unit_line_outside_table",
        "a paragraph with a unit word stands directly before the second table, in the source and in the "
        "reading, and no cell of the table holds it (the check reports it by design, it repairs nothing)",
    ),
    (
        "html",
        "table_header",
        "unit_line_outside_table",
        "the same paragraph stands directly before the second table of the page and no cell holds it",
    ),
    (
        "docx",
        "control_state",
        "control_not_recognized",
        "Docling reads the legacy check box of the form as a plain text and has no check box item for it",
    ),
    (
        "xlsx",
        "control_state",
        "control_not_recognized",
        "Docling's workbook reading has no check box items for the two check boxes of the sheet",
    ),
    (
        "xlsx",
        "control_state",
        "control_unreadable",
        "the sheet holds a control whose state the markup does not say",
    ),
    (
        "html",
        "control_state",
        "control_unreadable",
        "the page holds a control of kind other (a button) whose state cannot be compared",
    ),
    (
        "html",
        "control_state",
        "hidden_controls",
        "the page holds controls that are hidden, which are counted and never paired",
    ),
]


# -- the reading and the truth, read here without the checks ------------------------------------------------


def check_boxes(document: DoclingDocument) -> int:
    labels = (DocItemLabel.CHECKBOX_SELECTED, DocItemLabel.CHECKBOX_UNSELECTED)
    return sum(1 for i, _ in document.iterate_items() if isinstance(i, TextItem) and i.label in labels)


def cell_texts(document: DoclingDocument) -> set[str]:
    return {
        " ".join(c.text.split())
        for i, _ in document.iterate_items()
        if isinstance(i, TableItem)
        for c in i.data.table_cells
    }


def proven_unit_line(truth: docs.Truth, document: DoclingDocument, numbers: tuple[float, ...]) -> bool:
    for (text, kind), (_, after) in zip(truth.units, truth.units[1:], strict=False):
        if kind != "cell" and after == "cell" and len(text.split()) <= 8:
            if any(UNIT.search(t) for t in tokens(text)):
                return text not in cell_texts(document)
    return False


def proven_unrecognized(truth: docs.Truth, document: DoclingDocument, numbers: tuple[float, ...]) -> bool:
    asked = [c for c in truth.controls if not c[2] and c[0] in ("checkbox", "radio")]
    return len(asked) > check_boxes(document)


def proven_unreadable(truth: docs.Truth, document: DoclingDocument, numbers: tuple[float, ...]) -> bool:
    return any(
        not hidden and (kind == "other" or state == "unknown") for kind, state, hidden in truth.controls
    )


def proven_hidden(truth: docs.Truth, document: DoclingDocument, numbers: tuple[float, ...]) -> bool:
    return numbers[0] == sum(1 for c in truth.controls if c[2]) > 0


PROOF: dict[tuple[str, str, str], Callable[[docs.Truth, DoclingDocument, tuple[float, ...]], bool]] = {
    ("docx", "table_header", "unit_line_outside_table"): proven_unit_line,
    ("html", "table_header", "unit_line_outside_table"): proven_unit_line,
    ("docx", "control_state", "control_not_recognized"): proven_unrecognized,
    ("xlsx", "control_state", "control_not_recognized"): proven_unrecognized,
    ("xlsx", "control_state", "control_unreadable"): proven_unreadable,
    ("html", "control_state", "control_unreadable"): proven_unreadable,
    ("html", "control_state", "hidden_controls"): proven_hidden,
}
assert set(PROOF) == {entry[:3] for entry in KNOWN_READING_DIFFERENCES}


# -- the stage ----------------------------------------------------------------------------------------------


def stage_parts(name: str, document: DoclingDocument, **more: bytes) -> dict[str, bytes]:
    native = json.dumps(json.loads(document.model_dump_json())).encode()
    return {"original": docs.original(name), "native0": gzip.compress(native), **more}


# ``wrong("docx_table", "tables_joined")`` leaves a group of the deleted table behind, so that the document
# does not survive its own JSON (the stage refuses it): the checks are called on it directly.
UNSERIALIZABLE = {("docx_table", "tables_joined")}


def run(name: str, document: DoclingDocument, fault: str | None = None) -> dict[str, dict[str, Any]]:
    if (name, fault) in UNSERIALIZABLE:
        with pytest.raises(ValueError):
            DoclingDocument.model_validate_json(document.model_dump_json())
        source = evidence.markup.MarkupSource(docs.original(name), docs.content_type(name))
        return {m["check"]: m for m in (x.wire() for x in evidence.execute(source, document, kind="markup"))}
    manifest, parts = evidence.run(
        {"content_type": docs.content_type(name)}, stage_parts(name, document), None
    )
    assert parts == []
    return {m["check"]: m for m in manifest["measurements"]}


def found(measurements: dict[str, dict[str, Any]], check: str) -> Counter[tuple[str, tuple[float, ...]]]:
    return Counter((i["reason"], tuple(i["numbers"])) for i in measurements[check]["items"])


def reasons(measurements: dict[str, dict[str, Any]]) -> dict[str, set[str]]:
    return {c: {i["reason"] for i in measurements[c]["items"]} for c in BASE if measurements[c]["items"]}


def measure(name: str, document: DoclingDocument) -> dict[str, list[Any]]:
    """The items of every base check, read directly from the module (they are ``Item`` objects)."""
    source = evidence.markup.MarkupSource(docs.original(name), docs.content_type(name))
    return {m.check: list(m.items) for m in markup_checks.check(source, document)}


# -- the right fixtures -------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", docs.NAMES)
def test_a_right_fixture_gives_no_item_but_the_known_reading_differences(name: str) -> None:
    fmt = docs.format_of(name)
    truth = docs.truth(name)
    document = docs.right(name)
    measurements = run(name, document)
    assert [c for c in measurements if c in BASE] == BASE
    assert {measurements[c]["version"] for c in BASE} == {1}
    known = {(c, r): why for f, c, r, why in KNOWN_READING_DIFFERENCES if f == fmt}
    for check in BASE:
        if check == "table_alignment":
            continue
        for item in measurements[check]["items"]:
            key = (check, item["reason"])
            assert key in known, (name, key, item)
            assert PROOF[(fmt, *key)](truth, document, tuple(item["numbers"])), (name, key)
            assert item["page"] is None and item["box"] is None
        assert measurements[check]["status"] == ("uncertain" if measurements[check]["items"] else "pass")


def test_every_known_reading_difference_is_seen_and_no_other_is_listed() -> None:
    seen: set[tuple[str, str, str]] = set()
    for name in docs.NAMES:
        for check, items in measure(name, docs.right(name)).items():
            seen |= {(docs.format_of(name), check, i.reason) for i in items}
    assert seen == set(PROOF)
    assert all(why for *_, why in KNOWN_READING_DIFFERENCES)


def test_table_alignment_is_not_run_with_grid_from_source() -> None:
    for name in docs.NAMES:
        measurements = run(name, docs.right(name))
        m = measurements["table_alignment"]
        assert (m["status"], [i["reason"] for i in m["items"]]) == ("not_applicable", ["grid_from_source"])
    source = evidence.markup.MarkupSource(docs.original("docx_table"), docs.content_type("docx_table"))
    direct = {m.check: m for m in markup_checks.check(source, docs.right("docx_table"))}
    assert (direct["table_alignment"].status, direct["table_alignment"].reason) == (
        "not_run",
        "grid_from_source",
    )
    assert markup_checks.KINDS == ("markup",) and markup_checks.VERSION == 1


# -- the wrong twins ----------------------------------------------------------------------------------------

CASES = [(name, fault) for name in docs.NAMES for fault in docs.faults_of(name)]


def test_every_fault_is_tried_on_every_fixture_that_holds_it() -> None:
    assert {fault for _, fault in CASES} == set(docs.FAULTS)
    assert len(CASES) == sum(len(docs.APPLIES[f]) for f in docs.FAULTS)


@pytest.mark.parametrize(("name", "fault"), CASES)
def test_a_wrong_twin_gives_an_item_of_its_check_that_the_right_twin_does_not(name: str, fault: str) -> None:
    check, reason = FAULT_CHECK[fault]
    before = found(run(name, docs.right(name)), check)
    after = found(run(name, docs.wrong(name, fault), fault), check)
    new = after - before
    assert new, (name, fault, dict(after), dict(before))
    assert reason in {r for r, _ in new}


# -- what the checks say in other cases ---------------------------------------------------------------------


def table_doc(*tables: list[list[str]]) -> DoclingDocument:
    document = DoclingDocument(name="hand")
    for rows in tables:
        cells = [
            TableCell(
                text=text,
                start_row_offset_idx=r,
                end_row_offset_idx=r + 1,
                start_col_offset_idx=c,
                end_col_offset_idx=c + 1,
                row_span=1,
                col_span=1,
            )
            for r, row in enumerate(rows)
            for c, text in enumerate(row)
        ]
        document.add_table(data=TableData(num_rows=len(rows), num_cols=len(rows[0]), table_cells=cells))
    return document


def sheet(*sheets: list[list[Any]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    for n, rows in enumerate(sheets):
        ws = wb.active if n == 0 else wb.create_sheet()
        for r, row in enumerate(rows, start=1):
            for c, value in enumerate(row, start=1):
                if value is not None:
                    ws.cell(row=r, column=c, value=value)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def items_of(data: bytes, content_type: str, document: DoclingDocument) -> dict[str, list[str]]:
    source = evidence.markup.MarkupSource(data, content_type)
    # the name of a sheet is a heading of the source that a hand-made document does not have: not asked here
    return {
        m.check: [i.reason for i in m.items]
        for m in markup_checks.check(source, document)
        if m.items and m.check != "heading_scope"
    }


def test_a_text_in_a_cell_that_is_empty_in_the_source_is_filled_in_the_reading() -> None:
    data = sheet([["Name", "Note"], ["first", None], ["second", "done"]])
    right = table_doc([["Name", "Note"], ["first", ""], ["second", "done"]])
    assert items_of(data, docs.CONTENT_TYPES["xlsx"], right) == {}
    filled = table_doc([["Name", "Note"], ["first", "extra"], ["second", "done"]])
    assert items_of(data, docs.CONTENT_TYPES["xlsx"], filled)["table_text_coverage"] == [
        "cell_filled_in_reading"
    ]


def test_a_block_of_a_sheet_is_placed_where_its_texts_are() -> None:
    data = sheet([["left", "x"], ["y", "z"], [None, None], ["Item", "Count"], ["Widgets", 7]])
    block = table_doc([["Item", "Count"], ["Widgets", "7"]])
    found_items = items_of(data, docs.CONTENT_TYPES["xlsx"], block)
    assert "table_text_coverage" not in found_items
    elsewhere = table_doc([["Nothing", "Here"], ["at", "all"]])
    assert items_of(data, docs.CONTENT_TYPES["xlsx"], elsewhere)["table_text_coverage"] == [
        "table_not_in_source"
    ]


def test_a_table_read_as_three_is_split_and_the_count_is_said() -> None:
    main, second = docs.MAIN_CELLS, docs.SECOND_CELLS
    document = table_doc(main[:3], main[3:], second)
    got = measure("docx_table", document)
    assert [i.reason for i in got["table_boundary"]] == ["table_count_differs", "table_split"]
    assert got["table_boundary"][0].numbers == (2.0, 3.0)
    assert got["table_boundary"][1].numbers == (0.0, 0.0, 1.0)


def test_a_row_that_is_in_two_source_tables_votes_for_none() -> None:
    same = [["a", "b"], ["c", "d"]]
    assert items_of(sheet(same, same), docs.CONTENT_TYPES["xlsx"], table_doc(same, same)) == {}
    once = table_doc(same)  # the count says it; no row can be placed
    assert items_of(sheet(same, same), docs.CONTENT_TYPES["xlsx"], once) == {
        "table_boundary": ["table_count_differs"]
    }


def test_a_row_marked_as_header_only_in_the_reading_is_data_as_header() -> None:
    document = docs.right("docx_table")
    table = next(i for i, _ in document.iterate_items() if isinstance(i, TableItem))
    for cell in table.data.table_cells:
        if cell.start_row_offset_idx == 2:
            cell.column_header = True
    assert "data_as_header" in {i.reason for i in measure("docx_table", document)["table_header"]}


def test_a_table_whose_source_marks_no_header_gives_no_header_item() -> None:
    document = docs.right("xlsx_table")  # the second sheet has no defined table: Docling marks a header there
    second = [i for i, _ in document.iterate_items() if isinstance(i, TableItem)][1]
    assert any(c.column_header for c in second.data.table_cells)
    assert measure("xlsx_table", document)["table_header"] == []


def test_a_check_box_read_as_text_has_lost_its_glyph() -> None:
    document = docs.right("docx_form")
    box = next(
        i
        for i, _ in document.iterate_items()
        if isinstance(i, TextItem) and i.label == DocItemLabel.CHECKBOX_SELECTED
    )
    assert "box_glyph_lost" not in {i.reason for i in measure("docx_form", document)["control_state"]}
    box.label = DocItemLabel.TEXT
    assert "box_glyph_lost" in {i.reason for i in measure("docx_form", document)["control_state"]}
    box.text = "\u2612 " + box.text  # the glyph is kept in the text
    assert "box_glyph_lost" not in {i.reason for i in measure("docx_form", document)["control_state"]}


def test_a_heading_that_is_a_table_cell_is_a_heading_in_a_table() -> None:
    document = docs.right("docx_table")
    heading = [i for i, _ in document.iterate_items() if isinstance(i, SectionHeaderItem)][1]
    heading.text = "Alpha"
    got = {i.reason for i in measure("docx_table", document)["heading_scope"]}
    assert {"heading_in_table", "heading_not_recognized"} <= got


def test_unreadable_characters_of_the_reading_that_the_source_does_not_have() -> None:
    document = docs.right("docx_picture")
    item = next(i for i, _ in document.iterate_items() if isinstance(i, TextItem) and "Revenue" in i.text)
    item.text = item.text + " \ufffd"
    got = measure("docx_picture", document)["text_agreement"]
    assert [i.reason for i in got] == ["unreadable_characters"]
    assert got[0].numbers == (1.0, 0.0)


def test_units_beyond_the_bound_are_said(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(markup_checks, "MAX_UNITS", 3)
    got = measure("docx_picture", docs.right("docx_picture"))["text_agreement"]
    assert [i.reason for i in got] == ["units_not_read"]
    assert got[0].numbers[1] == 3.0 and got[0].numbers[0] > 3.0


def test_a_sheet_name_is_a_heading_when_the_reading_has_the_sheet() -> None:
    assert measure("xlsx_table", docs.right("xlsx_table"))["heading_scope"] == []
    bare = docs.right("xlsx_table")
    for group in bare.groups:
        group.name = "other " + group.name
    assert [i.reason for i in measure("xlsx_table", bare)["heading_scope"]] == ["heading_not_recognized"] * 2


# -- no text leaves, the stage and the derived checks -------------------------------------------------------


def corpus_words() -> set[str]:
    words: set[str] = {"alice", "example", "kept", "hidden", "element", "secret", "token"}
    for name in docs.NAMES:
        truth = docs.truth(name)
        texts = [t for t, _ in truth.units] + [c for t in truth.tables for row in t["rows"] for c in row]
        texts += [t for t, _ in truth.headings]
        for text in texts:
            words |= {w.casefold() for w in text.split()}
    return words


def strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return []


def test_no_measurement_holds_a_word_of_a_fixture_and_a_hidden_value_is_in_none() -> None:
    allowed: set[str] = set()
    for name, fault in [(n, None) for n in docs.NAMES] + CASES:
        document = docs.right(name) if fault is None else docs.wrong(name, fault)
        wire = list(run(name, document, fault).values())
        evidence.validate(wire)
        assert docs.SECRET not in json.dumps(wire)
        for text in strings(wire):
            assert evidence.CODE.match(text), text
            allowed.add(text)
    assert len(corpus_words()) > 50
    # a code that is also a word of the fixtures would hide a word: none is
    assert not allowed & corpus_words(), allowed & corpus_words()


def test_the_stage_answer_is_taken_by_the_strict_model() -> None:
    from knowledge_hub.processing.contract_v2 import EvidenceV2

    manifest, _ = evidence.run(
        {"content_type": docs.content_type("html_form")},
        stage_parts("html_form", docs.right("html_form")),
        None,
    )
    EvidenceV2.model_validate(manifest)


def test_the_derived_checks_run_on_markup_without_a_source(monkeypatch: pytest.MonkeyPatch) -> None:
    document = docs.right("docx_table")
    result = derive.derive_document(document, options("markdown", 512), TOKENIZER, 512)
    chunks = json.dumps(result.chunks, sort_keys=True, separators=(",", ":")).encode()
    seen: list[Any] = []
    real = derived.check

    def spy(source: Any, doc: Any, derived: Any = None, findings: Any = None) -> Any:
        seen.append(source)
        return real(source, doc, derived, findings)

    monkeypatch.setattr(derived, "check", spy)
    parts = stage_parts(
        "docx_table", document, markdown=result.markdown.encode(), chunks=gzip.compress(chunks)
    )
    manifest, _ = evidence.run(
        {"content_type": docs.content_type("docx_table"), "token_budget": 512}, parts, None
    )
    assert seen == [None]
    by_check = {m["check"]: m for m in manifest["measurements"]}
    for check in evidence.MODULES["derived"]:
        assert by_check[check]["status"] in ("pass", "uncertain"), check
    assert {by_check[c]["items"][0]["reason"] for c in BASE if by_check[c]["status"] == "not_applicable"} == {
        "grid_from_source"
    }
