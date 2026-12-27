"""The line-then-word decision of ``PageBackend._repair`` (plan 144, 3.2 and 3.3), with Docling stubbed."""

from __future__ import annotations

import importlib
import sys
import types
from types import SimpleNamespace as NS
from typing import Any

import pytest

pytestmark = pytest.mark.unit


class Box:
    def __init__(self, l: float, t: float, r: float, b: float) -> None:  # noqa: E741
        self.l, self.t, self.r, self.b = l, t, r, b


def _stub(name: str, **attrs: Any) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    return module


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> Any:
    class Base:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

    stubs = {
        "PIL": _stub("PIL"),
        "PIL.Image": _stub("PIL.Image", Image=object),
        "pypdfium2": _stub("pypdfium2", PdfDocument=object),
        "docling": _stub("docling"),
        "docling.backend": _stub("docling.backend"),
        "docling.backend.docling_parse_backend": _stub(
            "docling.backend.docling_parse_backend",
            ThreadedDoclingParseDocumentBackend=Base,
            ThreadedDoclingParsePageBackend=Base,
            _visible_text_cells=lambda cells: cells,
        ),
        "docling.backend.pypdfium2_backend": _stub(
            "docling.backend.pypdfium2_backend", PyPdfiumPageBackend=object
        ),
        "docling.utils": _stub("docling.utils"),
        "docling.utils.locks": _stub("docling.utils.locks", pypdfium2_lock=None),
        "docling.utils.text_quality": _stub(
            "docling.utils.text_quality", is_broken_text_layer=lambda text: False
        ),
        "docling_core": _stub("docling_core"),
        "docling_core.types": _stub("docling_core.types"),
        "docling_core.types.doc": _stub("docling_core.types.doc", BoundingBox=Box, CoordOrigin=object),
        "docling_core.types.doc.page": _stub("docling_core.types.doc.page", SegmentedPdfPage=object),
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, "kh_convert.pdf_backend", raising=False)
    module = importlib.import_module("kh_convert.pdf_backend")
    yield module
    sys.modules.pop("kh_convert.pdf_backend", None)


def _cell(text: str, l: float, r: float) -> NS:  # noqa: E741
    box = Box(l, 0, r, 10)
    return NS(text=text, rect=NS(to_bounding_box=lambda: box))


class Owner:
    def __init__(self) -> None:
        self.repair = True
        self.counts: dict[str, int] = {}
        self.pages: set[int] = set()
        self.shaped = True
        self.spent = False
        self.opened = 0

    def count(self, kind: str, number: int, page_no: int | None) -> None:
        self.counts[kind] = self.counts.get(kind, 0) + number
        if page_no is not None:
            self.pages.add(page_no)

    def pdfium_page(self, page_no: int) -> Any:
        self.opened += 1
        return NS(unload=lambda: None)

    def shapes_left(self) -> bool:
        return not self.spent

    def hyphen_shaped(self, page: Any, glyph: Any) -> bool:
        return self.shaped


def _run(
    backend: Any, glyphs: list[Any], lines: list[NS], words: list[NS], owner: Owner | None = None
) -> tuple[Owner, int]:
    owner = owner or Owner()
    page = backend.PageBackend.__new__(backend.PageBackend)
    page._owner, page.page_no = owner, 3
    page._glyphs = lambda height: glyphs
    page._repair(NS(textline_cells=lines, word_cells=words, dimension=NS(height=10)))
    return owner, 3


def _glyph(backend: Any, text: str, font: str | None, left: float) -> Any:
    return backend.Glyph(text, font, left, 0, left + 1, 10)


def test_one_code_in_two_fonts_changes_neither_line_nor_word(backend: Any) -> None:
    glyphs = [_glyph(backend, "\uf031", "symbol", 1), _glyph(backend, "\uf031", None, 6)]
    line = _cell("\uf031000 \uf031000", 0, 10)
    first, second = _cell("\uf031000", 0, 4), _cell("\uf031000", 5, 9)
    owner, _ = _run(backend, glyphs, [line], [first, second])
    assert (line.text, first.text, second.text) == ("\uf031000 \uf031000",) * 1 + ("\uf031000",) * 2
    assert owner.counts == {} and owner.pages == set()


def test_a_known_code_changes_line_and_words_and_counts_once(backend: Any) -> None:
    glyphs = [_glyph(backend, "\uf0d2", "wingdings3", 4)]
    line = _cell("a \uf0d2 b", 0, 10)
    word = _cell("\uf0d2", 3, 6)
    owner, page = _run(backend, glyphs, [line], [word])
    assert (line.text, word.text) == ("a \u2192 b", "\u2192")
    assert owner.counts == {"symbols": 1} and owner.pages == {page}


def test_a_word_outside_every_line_is_decided_alone_and_counted(backend: Any) -> None:
    glyphs = [_glyph(backend, "\uf0d2", "wingdings3", 4)]
    word = _cell("\uf0d2", 3, 6)
    owner, page = _run(backend, glyphs, [], [word])
    assert word.text == "\u2192"
    assert owner.counts == {"symbols": 1} and owner.pages == {page}


def test_a_word_keeps_a_hyphen_whose_line_neighbour_is_a_digit(backend: Any) -> None:
    glyphs = [_glyph(backend, "\ufffd", "symbol", 4)]
    line = _cell("ab\ufffd1", 0, 10)  # the line shows a digit after the lost character
    word = _cell("ab\ufffd", 0, 6)  # the word ends at it
    owner, _ = _run(backend, glyphs, [line], [word])
    assert (line.text, word.text) == ("ab\ufffd1", "ab\ufffd")
    assert owner.counts == {}


def test_a_hyphen_a_line_approves_comes_back_in_its_word_once(backend: Any) -> None:
    glyphs = [_glyph(backend, "\ufffd", None, 4)]
    line = _cell("ab\ufffdcd", 0, 10)
    word = _cell("ab\ufffdcd", 0, 10)
    owner, page = _run(backend, glyphs, [line], [word])
    assert (line.text, word.text) == ("ab-cd", "ab-cd")
    assert owner.counts == {"hyphens": 1} and owner.pages == {page}


def test_a_glyph_count_mismatch_in_the_line_stops_the_word(backend: Any) -> None:
    glyphs = [_glyph(backend, "\ufffd", None, 4)]
    line = _cell("ab\ufffdcd\ufffdef", 0, 10)  # two lost characters, one glyph
    word = _cell("ab\ufffdcd", 0, 6)
    owner, _ = _run(backend, glyphs, [line], [word])
    assert (line.text, word.text) == ("ab\ufffdcd\ufffdef", "ab\ufffdcd")
    assert owner.counts == {}


def test_a_word_box_past_its_line_ignores_glyphs_the_line_lacks(backend: Any) -> None:
    # the first lost character is inside the line, the second only inside the word box
    glyphs = [_glyph(backend, "\ufffd", None, 4), _glyph(backend, "\ufffd", None, 12)]
    line = _cell("ab\ufffdcd", 0, 10)
    word = _cell("ab\ufffdcd", 0, 14)
    owner, _ = _run(backend, glyphs, [line], [word])
    assert (line.text, word.text) == ("ab-cd", "ab-cd")
    assert owner.counts == {"hyphens": 1}


def test_a_repair_that_raises_leaves_line_and_word_text_and_is_counted(
    backend: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: Any) -> Any:
        raise RuntimeError("injected")

    monkeypatch.setattr(backend.text_repair, "resolve_symbols", broken)
    glyphs = [_glyph(backend, "\uf0d2", "wingdings3", 4)]
    line, word = _cell("a \uf0d2 b", 0, 10), _cell("\uf0d2", 3, 6)
    owner = Owner()
    page = backend.PageBackend.__new__(backend.PageBackend)
    page._owner, page.page_no, page._repaired = owner, 3, False
    page._glyphs = lambda height: glyphs
    segmented = NS(textline_cells=[line], word_cells=[word], dimension=NS(height=10))
    monkeypatch.setattr(
        backend.ThreadedDoclingParsePageBackend, "get_segmented_page", lambda self: segmented, raising=False
    )
    assert page.get_segmented_page() is segmented
    assert (line.text, word.text) == ("a \uf0d2 b", "\uf0d2")
    assert owner.counts == {"failures": 1}


def test_a_page_with_too_many_damaged_cells_is_skipped_and_counted(
    backend: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(backend, "MAX_CELLS", 3)
    glyphs = [_glyph(backend, "\uf0d2", "wingdings3", 1)]
    lines = [_cell("\uf0d2", 0, 10) for _ in range(4)]
    owner, _ = _run(backend, glyphs, lines, [])
    assert [c.text for c in lines] == ["\uf0d2"] * 4
    assert owner.counts == {"skipped": 4}


def test_a_page_with_too_many_damaged_glyphs_is_skipped_and_counted(
    backend: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(backend, "MAX_GLYPHS", 1)
    glyphs = [_glyph(backend, "\uf0d2", "wingdings3", 1), _glyph(backend, "\uf0d2", "wingdings3", 3)]
    line = _cell("\uf0d2\uf0d2", 0, 10)
    owner, _ = _run(backend, glyphs, [line], [])
    assert line.text == "\uf0d2\uf0d2" and owner.counts == {"skipped": 2}


def test_glyphs_of_a_cell_are_found_by_their_middle(backend: Any) -> None:
    index = backend.GlyphIndex([_glyph(backend, "a", None, x) for x in (9, 1, 5)])
    assert [g.left for g in index.inside(Box(0, 0, 6.5, 10))] == [1, 5]
    assert [g.left for g in index.inside(Box(0, 0, 3, 10))] == [1]
    assert index.inside(Box(20, 0, 30, 10)) == []


def test_a_spent_shape_budget_opens_no_pdfium_page(backend: Any) -> None:
    owner = Owner()
    owner.spent = True
    glyphs = [_glyph(backend, "\ufffd", None, 4)]
    line = _cell("ab\ufffdcd", 0, 10)
    _run(backend, glyphs, [line], [], owner)
    assert line.text == "ab\ufffdcd"
    assert owner.opened == 0 and owner.counts == {"skipped": 1}


def test_the_shape_budget_of_a_document_ends_at_max_shapes(
    backend: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    monkeypatch.setattr(backend, "MAX_SHAPES", 2)
    monkeypatch.setattr(backend, "CoordOrigin", NS(TOPLEFT=1))
    monkeypatch.setattr(backend, "BoundingBox", lambda **kwargs: NS(**kwargs))
    monkeypatch.setattr(backend, "measure_ink", lambda picture: None)
    doc = backend.PdfBackend.__new__(backend.PdfBackend)
    doc._shapes, doc._lock = 0, threading.Lock()
    doc.repairs = {"skipped": 0}
    drawn = NS(get_page_image=lambda scale, box: NS(convert=lambda mode: "picture"))
    glyph = backend.Glyph("\ufffd", None, 0, 0, 3, 10)
    assert [doc.hyphen_shaped(drawn, glyph) for _ in range(4)] == [False] * 4
    assert doc._shapes == 2 and doc.repairs["skipped"] == 2
    assert doc.shapes_left() is False
