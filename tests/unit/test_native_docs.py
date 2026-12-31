"""``tests/support/native_docs.py``: recognized documents, right and wrong for D1 to D12 (plan 163, 3.9)."""

from __future__ import annotations

import re

import pytest
from docling_core.types.doc import DoclingDocument

from tests.support import form_truth, layout_truth, native_docs

pytestmark = pytest.mark.unit


def layout_items(document: DoclingDocument, failed: tuple[int, ...] = ()) -> list[str]:
    """Every wrong or unresolved line of the whole layout corpus with the pages of ``document`` read anew.

    A page in ``failed`` is not given the truth as a stand-in: the document holds nothing for it.
    """
    pages = {n: page for n, page in layout_truth.truth_document().items() if n not in failed}
    pages.update(native_docs.read_layout(document))
    report = layout_truth.layout_report(pages)
    return report["wrong"] + report["unresolved"]


def form_items(document: DoclingDocument) -> list[str]:
    pages = form_truth.truth_document()
    pages.update(native_docs.read_form(document))
    report = form_truth.form_report(pages)
    return report["wrong"] + report["unresolved"] + report["leaked_hidden"]


# the fault of each class: the page, the number of report items (None: the fault moves every cell after it)
# and what an item names
FAULTS = {
    "D1": (18, None, r"head|cell|unit|group"),
    "D2": (18, 1, r"group"),
    "D3": (4, None, r"cell|scope|unit"),
    "D4": (10, 1, r"cell"),
    "D5": (6, 1, r"control"),
    "D6": (7, 4, r"cell"),
    "D7": (9, 1, r"span"),
    "D8": (11, 1, r"control"),
    "D9": (12, 1, r"control"),
    "D10": (13, 2, r"pair"),
    "D11": (20, 1, r"cell"),
    "D12": (19, 3, r"heading|scope"),
}


def test_every_class_has_a_fault() -> None:
    assert sorted(FAULTS, key=lambda c: int(c[1:])) == native_docs.D_CLASSES == list(native_docs.WRONG_PAGE)


@pytest.mark.parametrize("page", native_docs.LAYOUT_PAGES)
def test_right_layout_page_is_clean(page: int) -> None:
    assert layout_items(native_docs.right(page)) == []


@pytest.mark.parametrize("page", native_docs.FORM_PAGES)
def test_right_form_page_is_clean(page: int) -> None:
    assert form_items(native_docs.right(page, "form")) == []


@pytest.mark.parametrize("d_class", native_docs.D_CLASSES)
def test_wrong_layout_finds_the_fault(d_class: str) -> None:
    page, count, pattern = FAULTS[d_class]
    document = native_docs.wrong(d_class)
    assert list(native_docs.read_layout(document)) == [page]
    items = layout_items(document)
    assert items and (count is None or len(items) == count), items
    assert all(item.startswith(f"p{page} ") and re.search(pattern, item) for item in items), items


@pytest.mark.parametrize("d_class", ["D8", "D9"])
def test_wrong_form_finds_the_fault(d_class: str) -> None:
    items = form_items(native_docs.wrong(d_class, "form"))
    assert len(items) == 1 and items[0].startswith("p1 "), items


def test_corpus_documents_are_clean_as_a_whole() -> None:
    assert layout_items(native_docs.corpus()) == []
    assert form_items(native_docs.corpus("form")) == []


@pytest.mark.parametrize("d_class", native_docs.D_CLASSES)
def test_a_fault_changes_the_document(d_class: str) -> None:
    page = native_docs.WRONG_PAGE[d_class]
    assert native_docs.canonical_bytes(native_docs.wrong(d_class)) != native_docs.canonical_bytes(
        native_docs.right(page)
    )


def documents() -> list[tuple[str, DoclingDocument]]:
    found = [(f"right-{n}", native_docs.right(n)) for n in native_docs.LAYOUT_PAGES]
    found += [(f"form-{n}", native_docs.right(n, "form")) for n in native_docs.FORM_PAGES]
    found += [(f"wrong-{c}", native_docs.wrong(c)) for c in native_docs.D_CLASSES]
    found += [("partial", native_docs.partial(5)), ("oversize", native_docs.oversize(95))]
    return found


@pytest.mark.parametrize(("name", "document"), documents(), ids=lambda v: v if isinstance(v, str) else "")
def test_json_round_trip_is_byte_for_byte(name: str, document: DoclingDocument) -> None:
    first = native_docs.canonical_bytes(document)
    again = DoclingDocument.model_validate_json(document.model_dump_json())
    assert native_docs.canonical_bytes(again) == first


def test_partial_page_holds_nothing_and_the_others_are_clean() -> None:
    document = native_docs.partial(5)
    assert set(document.pages) == set(native_docs.LAYOUT_PAGES)
    read = native_docs.read_layout(document)
    assert 5 not in read and len(read) == len(native_docs.LAYOUT_PAGES) - 1
    items = layout_items(document, failed=(5,))
    assert items and all(item.startswith("p5 ") for item in items)


def test_oversize_has_the_cells() -> None:
    document = native_docs.oversize(95)
    (table,) = document.tables
    assert table.data.num_cols == 10 and table.data.num_rows == 11  # 10 rows of 10 cells and a heading row
    assert len(table.data.table_cells) == 110


def report_of(document: DoclingDocument) -> dict[str, list[str]]:
    pages = layout_truth.truth_document()
    pages.update(native_docs.read_layout(document))
    return layout_truth.layout_report(pages)


def test_d1_loses_the_heading_row_and_the_unit() -> None:
    report = report_of(native_docs.wrong("D1"))
    assert "p18 ('unit', 0): '' not 'Amounts in thousands, rounded.'" in report["wrong"]
    assert any("'head'" in item for item in report["unresolved"])


def test_d3_loses_the_second_table() -> None:
    report = report_of(native_docs.wrong("D3"))
    assert any("('cell', 1, " in item for item in report["unresolved"])


def test_the_same_page_gives_the_same_bytes() -> None:
    assert native_docs.canonical_bytes(native_docs.right(9)) == native_docs.canonical_bytes(
        native_docs.right(9)
    )
