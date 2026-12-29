"""Drawn checkboxes in the table cells of a PDF, read from the page picture (plan 154, 3.4)."""

from __future__ import annotations

import logging
import time
from typing import Any

from kh_convert.tables import View, escape

log = logging.getLogger(__name__)

SCALE = 3.0  # pixels per point
MARGIN = 4.0  # points around the text extent of a column or row
MAX_PAGES = 100
MAX_SECONDS = 30.0
MAX_CELLS = 50000  # grid positions of all tables of a document
MAX_SHAPES = 20000  # in one table
MAX_SIDE = 2000  # points of a page
SELECTED, EMPTY, UNCLEAR = "[x]", "[ ]", "[unclear mark]"
SOLID = 0.6  # a square filled beyond this cannot be told from white signs on a dark field
# what OCR reads where a box is drawn; any other text is a value and stays
BOX_SIGNS = frozenset("xXoOlLiI\u2610\u2611\u2612\u25a1\u25a0\u2713\u2714\u2717\u00d7[](){}|_-=.,:;'")


class Incomplete(Exception):
    """A limit ended the reading of a table before its last cell."""


def _cross(box: Any) -> bool:
    """Whether both diagonals of a square are drawn, as a crossed or filled box has them and a digit not."""
    height, width = box.shape
    inner = max(3, round(0.2 * min(height, width)))
    for flip in (False, True):
        hit = 0
        rows = range(inner, height - inner)
        for y in rows:
            x = round(y * (width - 1) / (height - 1))
            x = width - 1 - x if flip else x
            hit += bool(box[y, max(0, x - 2) : x + 3].any())
        if hit < 0.9 * len(rows):
            return False
    return True


def frames(ink: Any, deadline: float = float("inf")) -> list[tuple[tuple[int, int, int, int], str]]:
    """The closed squares of a black-and-white picture: (top, left, bottom, right) and what is inside.

    Shapes that touch the edge of the picture are rules of the table or a neighbour's text.
    """
    import numpy as np
    from scipy import ndimage

    labels, shapes = ndimage.label(ink, structure=np.ones((3, 3)))
    if shapes > MAX_SHAPES:
        raise Incomplete
    found = []
    for rows, columns in ndimage.find_objects(labels):
        if time.monotonic() > deadline:
            raise Incomplete
        height, width = rows.stop - rows.start, columns.stop - columns.start
        if 0 in (rows.start, columns.start) or rows.stop == ink.shape[0] or columns.stop == ink.shape[1]:
            continue
        if not (5 * SCALE <= height <= 20 * SCALE and 5 * SCALE <= width <= 20 * SCALE):
            continue
        if not 0.75 <= width / height <= 1.33:
            continue
        box = ink[rows, columns]
        edge = max(2, round(0.12 * min(height, width)))
        sides = (box[:edge].any(0), box[-edge:].any(0), box[:, :edge].any(1), box[:, -edge:].any(1))
        if min(float(s.mean()) for s in sides) < 0.95:
            continue
        inner = max(3, round(0.2 * min(height, width)))
        filled = float(box[inner:-inner, inner:-inner].mean())
        kind = EMPTY if filled <= 0.01 else SELECTED if filled < SOLID and _cross(box) else UNCLEAR
        found.append(((rows.start, columns.start, rows.stop, columns.stop), kind))
    return found


def inside(text_box: tuple[float, ...], box: tuple[float, ...], grow: float = 2.0) -> bool:
    """Whether 80% of a text's box lies in the drawn square: the text was then read from the square."""
    left, top, right, bottom = text_box
    across = max(0.0, min(right, box[2] + grow) - max(left, box[0] - grow))
    down = max(0.0, min(bottom, box[3] + grow) - max(top, box[1] - grow))
    area = (right - left) * (bottom - top)
    return area > 0 and across * down >= 0.8 * area


def settle(mark: str, text: str, from_square: bool) -> str:
    """The cell's text beside a drawn square. Text gives way only when it was read from the square itself
    and the pixels of that square say what it is: a cross (both diagonals, not solid) takes one sign, and a
    cross or an empty square takes box signs. Anything else is kept; beside a number the mark is unclear."""
    text = " ".join(text.split())
    signs = text.replace(" ", "")
    misread = set(signs) <= BOX_SIGNS or (mark == SELECTED and len(signs) == 1)
    if not text or (from_square and mark != UNCLEAR and misread):
        return mark
    if any(ch.isdigit() for ch in text):
        mark = UNCLEAR
    return f"{escape(text)} {mark}"


def place(centre: float, spans: list[tuple[float, float] | None]) -> int | None:
    """The one column (or row) whose own text extent holds ``centre``; None between two or in two."""
    found = [i for i, s in enumerate(spans) if s is not None and s[0] - MARGIN <= centre <= s[1] + MARGIN]
    return found[0] if len(found) == 1 else None


def _spans(cells: list[Any], count: int, axis: str) -> list[tuple[float, float] | None]:
    """From the cells of one column (or row) its extent on the page, in points."""
    low, high = ("l", "r") if axis == "col" else ("t", "b")
    out: list[tuple[float, float] | None] = [None] * count
    for cell in cells:
        start, end = getattr(cell, f"start_{axis}_offset_idx"), getattr(cell, f"end_{axis}_offset_idx")
        if cell.bbox is None or end - start != 1:
            continue
        a, b = getattr(cell.bbox, low), getattr(cell.bbox, high)
        known = out[start]
        out[start] = (min(a, known[0]), max(b, known[1])) if known else (a, b)
    return out


def draw(page: Any, area: Any) -> Any:
    """The black-and-white picture of the part of a page inside ``area`` (points, top left origin)."""
    import numpy as np

    width, height = page.get_size()
    cut = (area.l, max(0.0, height - area.b), max(0.0, width - area.r), area.t)
    return np.asarray(page.render(scale=SCALE, crop=cut).to_pil().convert("L")) < 128


def _table(
    item: Any, view: View, page: Any, render: Any, budget: list[int], deadline: float, found_marks: list[str]
) -> bool:
    """Fill ``view.marks``, in every position a merged cell covers, and add one mark per cell to
    ``found_marks``; False when a square could not be attributed to one cell."""
    size = item.data.num_rows * item.data.num_cols
    if size > budget[0] or len(item.data.table_cells) > MAX_CELLS:
        raise Incomplete
    budget[0] -= size
    grid = item.data.grid  # built anew on every access
    height = page.get_height()
    cells = [
        c.model_copy(update={"bbox": c.bbox.to_top_left_origin(height) if c.bbox else None})
        for c in item.data.table_cells
    ]
    columns = _spans(cells, item.data.num_cols, "col")
    rows = _spans(cells, item.data.num_rows, "row")
    area = item.prov[0].bbox.to_top_left_origin(height)
    width = page.get_width()
    area = area.model_copy(
        update={
            "l": max(0.0, area.l - MARGIN),
            "t": max(0.0, area.t - MARGIN),
            "r": min(width, area.r + MARGIN),
            "b": min(height, area.b + MARGIN),
        }
    )
    if area.r <= area.l or area.b <= area.t:
        raise Incomplete
    if time.monotonic() > deadline:  # just before the drawing, the one costly step
        raise Incomplete
    y, x = area.t, area.l  # points: the picture holds this table's area only
    found = frames(render(page, area), deadline)
    squares: dict[tuple[int, int], list[tuple[tuple[float, ...], str]]] = {}
    complete = True
    for (t, left, b, r), kind in found:
        box = (left / SCALE + x, t / SCALE + y, r / SCALE + x, b / SCALE + y)
        column = place((box[0] + box[2]) / 2, columns)
        row = place((box[1] + box[3]) / 2, rows)
        if column is None or row is None:
            complete = False
            continue
        if row < view.first_row:
            continue
        anchor = grid[row][column]
        key = (anchor.start_row_offset_idx, anchor.start_col_offset_idx)
        squares.setdefault(key, []).append((box, kind))
    by_place = {(c.start_row_offset_idx, c.start_col_offset_idx): c for c in cells}
    text_page = page.get_textpage()
    covered: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for r in range(view.first_row, item.data.num_rows):
        if time.monotonic() > deadline:
            raise Incomplete
        for c in range(item.data.num_cols):
            shown = grid[r][c]
            covered.setdefault((shown.start_row_offset_idx, shown.start_col_offset_idx), []).append((r, c))

    def put(key: tuple[int, int], mark: str) -> None:
        found_marks.append(mark)
        view.marks.update(dict.fromkeys(covered.get(key, [key]), mark))

    for key, inked in squares.items():
        if time.monotonic() > deadline:
            raise Incomplete
        cell = by_place.get(key)
        text = (cell.text or "") if cell else ""
        box, kind = inked[0]
        if len(inked) > 1:
            put(key, settle(UNCLEAR, text, False))
            continue
        typed = text_page.get_text_bounded(
            left=box[0], bottom=height - box[3], right=box[2], top=height - box[1]
        ).strip()
        if typed:
            continue  # the file itself says what the square holds
        read_from_it = (
            bool(text)
            and cell.bbox is not None
            and inside((cell.bbox.l, cell.bbox.t, cell.bbox.r, cell.bbox.b), box)
        )
        put(key, settle(kind, text, read_from_it))
    return complete


def read_marks(data: bytes, document: Any, views: dict[str, View]) -> dict[str, int]:
    """Fill ``View.marks`` from the pages of a PDF. A failure or a limit never fails the conversion: the
    table is left without marks and says that they were not read."""
    import pypdfium2
    from docling_core.types.doc import TableItem

    counts = {"marks": 0, "unclear_marks": 0, "skipped": 0, "failures": 0}
    items = [i for i, _ in document.iterate_items() if isinstance(i, TableItem) and views[i.self_ref].rows]
    if not items:
        return counts
    deadline, pages, budget = time.monotonic() + MAX_SECONDS, set(), [MAX_CELLS]
    found_marks: list[str] = []
    pdf = None
    try:
        pdf = pypdfium2.PdfDocument(data)
    except Exception as exc:
        log.warning("table marks were not read: %s", type(exc).__name__)
    for item in items:
        view = views[item.self_ref]
        numbers = {p.page_no for p in item.prov}
        page = None
        try:
            if pdf is None:
                raise ValueError("unreadable")
            if len(numbers) != 1 or len(pages | numbers) > MAX_PAGES or time.monotonic() > deadline:
                raise Incomplete
            pages |= numbers
            number = next(iter(numbers))
            page = pdf[number - 1]
            if page.get_rotation() or max(page.get_size()) > MAX_SIDE:
                raise Incomplete
            mine: list[str] = []
            complete = _table(item, view, page, draw, budget, deadline, mine)
            found_marks += mine
            if not complete:
                view.unread = True
                counts["skipped"] += 1
        except Incomplete:
            view.marks.clear()
            view.unread = True
            counts["skipped"] += 1
        except Exception as exc:
            view.marks.clear()
            view.unread = True
            counts["failures"] += 1
            log.warning("a table's marks were not read: %s", type(exc).__name__)  # never its text
        finally:
            if page is not None:
                page.close()
    if pdf is not None:
        pdf.close()
    for mark in found_marks:
        counts["unclear_marks" if UNCLEAR in mark else "marks"] += 1
    return counts
