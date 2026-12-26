"""The page figures of a conversion answer (plan 142, 3.3), checked with small fake Docling objects."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from kh_convert.worker import _page_numbers, failure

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


def test_failure_answer_has_no_replaced_pages() -> None:
    assert failure("other", "x")["pages"] == {"count": 0, "without_text": [], "ocr": [], "ocr_replaced": []}
