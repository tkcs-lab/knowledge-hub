"""Evidence from two readings (plan 163, 3.9, "Differences between two readings"): ``cross_recognition``, v1.

``check(source, document, other=)``: ``document`` is the reading that is assessed (the enhanced one) and
``other`` the native reading of the same original. The two are compared by place: per page, the cells of the
tables (the k-th table of a page with the k-th), the headings, the controls, and in the remaining texts the
numbers, the identifiers (a word with a letter and a digit) and the other words. Spaces, line breaks and case
are no difference. Agreement gives no item, and no credit: a check that finds no difference only passes.

Each difference is an item whose reason is ``<kind>_<support>``. The kind is ``cell_differs``,
``heading_differs``, ``control_differs``, ``number_differs``, ``identifier_differs`` or ``text_differs``;
the support says what the page itself shows at that place:

- ``enhanced``: the page supports the enhanced reading and contradicts the native one;
- ``native``: the page supports the native reading and contradicts the enhanced one;
- ``none``: the page does not decide.

The page decides in two ways only: a text layer that ``text_agreement`` did not doubt (an OCR reading of the
line agrees with it) holds the text of one reading and not of the other, or the drawn state of a control (a
form field, a drawn box, a typed sign) equals the state of one reading and not of the other. A page without a
text layer (a scan), a text layer that the OCR reading doubts, a line that was not read, and a difference that
the text layer holds on both sides or on none decide nothing. Only ``enhanced`` resolves a difference; the
hub counts every other one as unresolved. The wire has no field for the support, so it is the end of the
reason code.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from kh_convert.evidence import Item, Measurement, finish, not_run
from kh_convert.evidence.controls import align, evidence
from kh_convert.evidence.source import Box, Source
from kh_convert.evidence.text import (
    LineRead,
    Reading,
    find_line,
    find_number,
    line_readings,
    norm,
    numbers,
    read,
)

KINDS = ("pdf", "raster", "markup")
VERSION = 1
TOKEN = re.compile(r"\w+", re.UNICODE)
MAX_DIFFERENCES = 400  # per kind and page; the measurement keeps 500 in all


def _tokens(text: str) -> list[str]:
    return TOKEN.findall(norm(text))


def _squash(text: str) -> str:
    return "".join(norm(text).split())


def _kind(token: str) -> str:
    has_digit, has_letter = any(c.isdigit() for c in token), any(c.isalpha() for c in token)
    if has_digit and has_letter:
        return "identifier"
    return "number" if has_digit else "text"


def _holds(line: LineRead, tokens: set[str]) -> bool:
    mine = set(_tokens(line.text))
    runs = set(numbers(line.text))
    return all(t in mine or t in runs for t in tokens)


def _page(source: Any, number: int) -> Any:
    """The page of a source that has pages; a markup source has none, and nothing is located on it."""
    return source.page(number) if getattr(source, "kind", "pdf") in ("pdf", "raster") else None


def _support(source: Source, document: Any, page: int, enhanced: set[str], native: set[str]) -> str:
    """``enhanced``, ``native`` or ``none`` for the tokens that each reading has at a place of ``page``."""
    sized = _page(source, page)
    if sized is None or not sized.has_text_layer:
        return "none"
    done = line_readings(source, document)
    if not done.engine:
        return "none"
    lines = done.lines.get(page, [])
    for_enhanced = [ln for ln in lines if enhanced and _holds(ln, enhanced)]
    for_native = [ln for ln in lines if native and _holds(ln, native)]
    if bool(for_enhanced) == bool(for_native):
        return "none"  # the page holds both, or neither: it decides nothing
    holders = for_enhanced or for_native
    if any(ln.state != "agreed" for ln in holders):
        return "none"  # the text layer is doubted there, or was not read
    return "enhanced" if for_enhanced else "native"


def _box(source: Source, page: int, tokens: list[str]) -> Box | None:
    sized = _page(source, page)
    if sized is None or not sized.has_text_layer:
        return None
    for token in tokens:
        box = find_number(sized, token) if token.isdigit() else find_line(sized, token)
        if box is not None:
            return box
    return None


def _grids(reading: Reading, page: int) -> list[dict[tuple[int, int], str]]:
    return [{(c.row, c.col): _squash(c.text) for c in g.cells} for g in reading.grids if g.page == page]


def _cells(source: Source, document: Any, page: int, a: Reading, b: Reading, items: list[Item]) -> None:
    ga, gb = _grids(a, page), _grids(b, page)
    for index in range(max(len(ga), len(gb))):
        if index >= len(ga) or index >= len(gb):
            items.append(Item("cell_differs_none", page, None, (float(index),)))
            continue
        left, right = ga[index], gb[index]
        for key in sorted(set(left) | set(right)):
            x, y = left.get(key, ""), right.get(key, "")
            if x == y:
                continue
            tokens_a = [t for t in _tokens(x)] if x else []
            tokens_b = [t for t in _tokens(y)] if y else []
            # only what one side has, not the part that both have
            only_a = set(tokens_a) - set(tokens_b)
            only_b = set(tokens_b) - set(tokens_a)
            support = _support(source, document, page, only_a or set(tokens_a), only_b or set(tokens_b))
            place = (float(index), float(key[0]), float(key[1]))
            items.append(
                Item(f"cell_differs_{support}", page, _box(source, page, [*tokens_a, *tokens_b]), place)
            )


def _headings(source: Source, document: Any, page: int, a: Reading, b: Reading, items: list[Item]) -> None:
    left = Counter(_squash(h.text) for h in a.headings if h.page == page)
    right = Counter(_squash(h.text) for h in b.headings if h.page == page)
    texts_a = {_squash(h.text): h.text for h in a.headings if h.page == page}
    texts_b = {_squash(h.text): h.text for h in b.headings if h.page == page}
    only_a, only_b = sorted((left - right).elements()), sorted((right - left).elements())
    for k in range(max(len(only_a), len(only_b))):
        x, y = (only_a[k] if k < len(only_a) else None), (only_b[k] if k < len(only_b) else None)
        ta = set(_tokens(texts_a[x])) if x else set()
        tb = set(_tokens(texts_b[y])) if y else set()
        support = _support(source, document, page, ta - tb or ta, tb - ta or tb)
        shown = texts_a[x] if x else texts_b[y]  # type: ignore[index]
        items.append(Item(f"heading_differs_{support}", page, _heading_box(source, page, shown)))


def _heading_box(source: Source, page: int, text: str) -> Box | None:
    sized = _page(source, page)
    return find_line(sized, text) if sized is not None and sized.has_text_layer else None


def _controls(source: Source, document: Any, page: int, a: Reading, b: Reading, items: list[Item]) -> None:
    left = [c.state for c in a.controls.get(page, [])]
    right = [c.state for c in b.controls.get(page, [])]
    shown = evidence(source, page) if getattr(source, "kind", "pdf") == "pdf" else None
    marks = shown.controls if shown is not None else []
    if not marks:
        for x, y in align(left, right):
            if (x is None) != (y is None) or (x is not None and y is not None and left[x] != right[y]):
                items.append(Item("control_differs_none", page))
        return
    states = [m.state for m in marks]
    mine = {e: r for e, r in align(states, left) if e is not None}
    theirs = {e: r for e, r in align(states, right) if e is not None}
    for index, mark in enumerate(marks):
        x = left[mine[index]] if mine.get(index) is not None else None
        y = right[theirs[index]] if theirs.get(index) is not None else None
        if x == y:
            continue
        support = "enhanced" if x == mark.state else "native" if y == mark.state else "none"
        if mark.state == "conflict":
            support = "none"
        items.append(Item(f"control_differs_{support}", page, mark.box))


def _bags(reading: Reading, page: int) -> dict[str, Counter[str]]:
    bags: dict[str, Counter[str]] = {"number": Counter(), "identifier": Counter(), "text": Counter()}
    for text in reading.plain.get(page, []):
        for token in _tokens(text):
            if _kind(token) == "number":
                bags["number"].update(numbers(token))
            else:
                bags[_kind(token)][token] += 1
    return bags


def _words(source: Source, document: Any, page: int, a: Reading, b: Reading, items: list[Item]) -> None:
    left, right = _bags(a, page), _bags(b, page)
    for kind in ("number", "identifier", "text"):
        only_a = sorted((left[kind] - right[kind]).elements())[:MAX_DIFFERENCES]
        only_b = sorted((right[kind] - left[kind]).elements())[:MAX_DIFFERENCES]
        if kind == "text":  # missing text: one item for the page and side, with the counts
            if only_a or only_b:
                support = _support(source, document, page, set(only_a), set(only_b))
                counts = (float(len(only_a)), float(len(only_b)))
                items.append(
                    Item(f"text_differs_{support}", page, _box(source, page, [*only_a, *only_b]), counts)
                )
            continue
        for k in range(max(len(only_a), len(only_b))):
            x, y = (only_a[k] if k < len(only_a) else None), (only_b[k] if k < len(only_b) else None)
            support = _support(source, document, page, {x} if x else set(), {y} if y else set())
            items.append(
                Item(f"{kind}_differs_{support}", page, _box(source, page, [t for t in (x, y) if t]))
            )


def cross_recognition(source: Source, document: Any, other: Any) -> Measurement:
    a, b = read(document), read(other)
    items: list[Item] = []
    for page in sorted(set(a.pages) | set(b.pages)):
        _cells(source, document, page, a, b, items)
        _headings(source, document, page, a, b, items)
        _controls(source, document, page, a, b, items)
        _words(source, document, page, a, b, items)
    return finish("cross_recognition", VERSION, items)


def check(source: Source, document: Any, other: Any | None = None) -> list[Measurement]:
    if other is None:
        return [not_run("cross_recognition", VERSION, "no_second_reading")]
    return [cross_recognition(source, document, other)]
