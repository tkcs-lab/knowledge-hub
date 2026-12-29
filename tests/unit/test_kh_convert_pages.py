"""The page figures of a conversion answer (plan 142, 3.3), checked with small fake Docling objects."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from kh_convert.worker import _document_chars, _page_numbers, _text_repair, failure

pytestmark = pytest.mark.unit


def _cell(text: str, ocr: bool) -> NS:
    return NS(text=text, from_ocr=ocr)


def _page(number: int, cells: list[NS], broken: bool = False) -> NS:
    page = NS(page_no=number, assembled=NS(elements=[NS(cluster=NS(cells=cells))]))
    page._broken_text_layer = broken
    return page


def _document(pages: list[int], with_text: list[int]) -> NS:
    items = [(NS(text="x", prov=[NS(page_no=n)]), 0) for n in with_text]
    return NS(pages={n: None for n in pages}, iterate_items=lambda: iter(items))


def test_ocr_page_numbers_start_at_one() -> None:
    result = NS(pages=[_page(1, [_cell("scan", True)]), _page(2, [_cell("text", False)])], input=None)
    count, without_text, ocr, replaced = _page_numbers(result, _document([1, 2], [2]))
    assert (count, without_text, ocr, replaced) == (2, [1], [1], [])


def test_replaced_page_gives_both_counts() -> None:
    shared = _cell("alpha beta", True)  # one cell in two clusters counts once
    page = _page(2, [shared, _cell("gamma", True), _cell("ignored", False)], broken=True)
    page.assembled.elements.append(NS(cluster=NS(cells=[shared])))
    backend = NS(broken_chars={2: 40})
    result = NS(pages=[_page(1, [_cell("fine", False)]), page], input=NS(_backend=backend, page_count=2))
    _count, _without, ocr, replaced = _page_numbers(result, _document([1, 2], [1, 2]))
    assert ocr == [2]
    assert replaced == [{"page": 2, "chars_before": 40, "chars_after": 14}]


def test_replaced_pages_are_sorted_and_survive_a_gone_backend() -> None:
    pages = [_page(3, [_cell("c", True)], broken=True), _page(1, [_cell("a", True)], broken=True)]
    result = NS(pages=pages, input=NS(_backend=None, page_count=3))
    replaced = _page_numbers(result, _document([1, 2, 3], []))[3]
    assert replaced == [
        {"page": 1, "chars_before": 0, "chars_after": 1},
        {"page": 3, "chars_before": 0, "chars_after": 1},
    ]


def _table_document(cell_texts: list[str]) -> NS:
    table = NS(
        text="",
        prov=[NS(page_no=1)],
        data=NS(table_cells=[NS(text=t) for t in cell_texts]),
    )
    return NS(pages={1: None}, iterate_items=lambda: iter([(table, 0)]))


def test_page_with_only_a_table_with_cell_text_is_not_without_text() -> None:
    result = NS(pages=[_page(1, [])], input=None)
    assert _page_numbers(result, _table_document(["", "Total"]))[1] == []


def test_page_with_a_table_of_empty_cells_is_without_text() -> None:
    result = NS(pages=[_page(1, [])], input=None)
    assert _page_numbers(result, _table_document(["", "  "]))[1] == [1]


def test_failure_answer_has_no_replaced_pages() -> None:
    assert failure("other", "x")["pages"] == {"count": 0, "without_text": [], "ocr": [], "ocr_replaced": []}


def _backend(repairs: dict[str, int], pages: set[int]) -> NS:
    return NS(input=NS(_backend=NS(repairs=repairs, repaired_pages=pages)))


def test_text_repair_is_none_without_a_backend() -> None:
    assert _text_repair(NS(input=None)) is None
    assert _text_repair(NS()) is None


def test_text_repair_is_none_when_all_counts_are_zero() -> None:
    assert _text_repair(_backend({"symbols": 0, "failures": 0}, {3})) is None


def test_text_repair_gives_counts_and_sorted_pages() -> None:
    answer = _text_repair(_backend({"symbols": 4, "failures": 0}, {5, 1, 3}))
    assert answer == {"symbols": 4, "failures": 0, "pages": [1, 3, 5]}


def _items(*items: NS) -> NS:
    return NS(iterate_items=lambda: iter([(item, 0) for item in items]))


def test_document_chars_count_texts_and_table_cells() -> None:
    table = NS(text=None, data=NS(table_cells=[NS(text="a\uf0d2"), NS(text="\ufffd\ufffd")]))
    text = NS(text="b\ue000c\U000f0001\ufffd")
    assert _document_chars(_items(text, table)) == {
        "document_replacement_chars": 3,
        "document_private_use_chars": 3,
    }


def test_document_chars_leave_zero_keys_out() -> None:
    assert _document_chars(_items(NS(text="clean"))) == {}
    assert _document_chars(_items(NS(text="x\uf0d2"))) == {"document_private_use_chars": 1}
