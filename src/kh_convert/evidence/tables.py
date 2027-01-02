"""Evidence checks for tables (plan 163, 3.9 and 3.14): the first five checks, each version 1.

Each check reads the recognized document and the original's words and ruled lines, and changes neither. A
finding is an item with a reason code, the page, a box and numbers; it never holds a word. Row and column
numbers are 0-based offsets of the recognized table.

How a table is located. A recognized table carries no reliable position in every document (a synthetic or
a repaired one has none), so the cells are matched with the words of the page by their text, row by row and
cell by cell: the first free word with the cell's first token, preferring the cell's column and the rows
below the row before, then the nearest free words for the other tokens. A cell that finds no words has no box.
The words that remain, and that lie in the table's rows, are the ink that no cell holds. A word in a cell that
does hold a different text is a disagreement of the text layer and the reading, which ``text_agreement`` owns,
and is not reported here.

A table cell that holds a control that the page shows and whose state ``control_state`` doubts (its
findings in ``controls.DOUBTED_CONTROL``) is ``control_doubted_in_cell`` of ``table_text_coverage``: the
cell's text does not carry what the page shows there. The item only adds doubt to a cell that
``control_state`` already doubts.

The checks are heuristics: they find doubt, they do not prove an error. A page without a text layer is not
guessed: with no page of the tables readable the check answers ``not_run`` with ``no_text_layer``.
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from kh_convert.evidence import Item, Measurement, finish, not_run
from kh_convert.evidence.source import Box, Rule, Source, SourcePage, Word

VERSION = 1
KINDS = ("pdf", "raster")
TOLERANCE = 6.0  # points: columns and edges that differ by less are the same
LINE_TOLERANCE = 5.0  # points: words whose centres differ by less in height are on one text line
MAX_TABLES = 500
MAX_CELLS = 100000  # per document
LINE_GAP = 1.3  # row pitches below or above a table in which a free word still belongs to it
UNIT = re.compile(
    r"\b(thousands?|millions?|billions?|rounded|amounts?|eur|huf|usd|gbp|chf|ft|currency|units?|period|"
    r"quarter|fiscal|ending|ended)\b|[€$£%]|^q[1-4]$|^(19|20)\d{2}$",
    re.IGNORECASE,
)
NUMERIC = re.compile(r"^[-+(]?\d[\d\s.,]*\)?%?$")
YEAR = re.compile(r"^(19|20)\d{2}$")


def tokens(text: str) -> list[str]:
    """The comparable words of a text: compatibility-normalized, case-folded, split at spaces."""
    return unicodedata.normalize("NFKC", text).casefold().split()


@dataclass
class Cell:
    row: int
    col: int
    text: str
    header: bool
    section: bool
    spans: bool  # a label over more than one row or column
    rows: int
    doc_box: Box | None  # the recognized box of the cell in the page's points, when there is one
    box: Box | None = None  # the box of the words that were matched
    words: list[int] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.text.strip()


@dataclass
class View:
    page: int
    index: int
    rows: int
    cols: int
    cells: dict[tuple[int, int], Cell]
    captions: list[str]
    source: SourcePage
    row_y: dict[int, float] = field(default_factory=dict)
    col_x: dict[int, tuple[float, float]] = field(default_factory=dict)  # left and right edge of a column
    pitch: float = 12.0
    region: Box | None = None
    follows: int | None = None  # the table of the page before that this one may continue (see ``analyse``)

    @property
    def head_rows(self) -> set[int]:
        return {c.row for c in self.cells.values() if c.header}

    def box(self, ids: list[int] | None = None) -> Box:
        return self.region or (0.0, 0.0, self.source.width, self.source.height)


@dataclass
class Analysis:
    tables: list[View]
    unread_pages: list[int]  # pages of a table without a text layer
    owner: dict[
        tuple[int, int], tuple[str, int]
    ]  # (page, word index) -> ("cell"|"caption"|"heading"|"text", table)


# --- reading the document ---


def _page_scale(document: Any, page: SourcePage, number: int) -> tuple[float, float, float]:
    """Factor from the document's points to the original's, and the document page height."""
    size = document.pages.get(number).size if number in document.pages else None
    if not size or not size.width or not size.height:
        return 1.0, 1.0, page.height
    return page.width / size.width, page.height / size.height, float(size.height)


def _doc_box(cell: Any, document: Any, page: SourcePage, number: int) -> Box | None:
    bbox = getattr(cell, "bbox", None)
    if bbox is None:
        return None
    sx, sy, height = _page_scale(document, page, number)
    top = bbox.to_top_left_origin(height)
    return (top.l * sx, top.t * sy, top.r * sx, top.b * sy)


def _lines(page: SourcePage) -> list[int]:
    """Word indexes in reading order: by text line, then left to right."""
    order = sorted(range(len(page.words)), key=lambda i: page.words[i].centre[1])
    lines: list[list[int]] = []
    for i in order:
        w = page.words[i]
        if lines:
            last = page.words[lines[-1][0]]
            if abs(w.centre[1] - last.centre[1]) < 0.5 * max(w.box[3] - w.box[1], 1.0):
                lines[-1].append(i)
                continue
        lines.append([i])
    return [i for line in lines for i in sorted(line, key=lambda j: page.words[j].box[0])]


class _Pool:
    """The words of one page that no cell or text has taken yet."""

    def __init__(self, page: SourcePage) -> None:
        self.page = page
        self.norm = [" ".join(tokens(w.text)) for w in page.words]
        self.order = _lines(page)
        self.rank = {i: n for n, i in enumerate(self.order)}
        self.free = set(range(len(page.words)))

    def take(
        self,
        toks: list[str],
        floor: float | None = None,
        near_x: float | None = None,
        anywhere: bool = False,
        line: float | None = None,
    ) -> list[int] | None:
        """The free words for ``toks``, or None. The first token takes the first word in reading order below
        ``floor`` (in the column at ``near_x`` when one has that text); each next token the nearest."""
        words = self.page.words
        first = [i for i in self.order if i in self.free and self.norm[i] == toks[0]]
        if floor is not None and not anywhere:
            first = [i for i in first if words[i].centre[1] >= floor]
        if line is not None and not anywhere:  # the line of the cells of this row that were found already
            on_line = [i for i in first if abs(words[i].centre[1] - line) <= LINE_TOLERANCE]
            first = on_line or first
        if near_x is not None and not anywhere:
            column = [i for i in first if abs(words[i].box[0] - near_x) <= 2 * TOLERANCE]
            first = column or first
        if not first:
            return None
        got = [first[0]]
        for token in toks[1:]:
            last = words[got[-1]]
            best: tuple[float, int] | None = None
            for i in self.free:
                if i in got or self.norm[i] != token:
                    continue
                other = words[i]
                dy = abs(other.centre[1] - last.centre[1])
                dx = abs(other.box[0] - last.box[2])
                if dy > 40 or dx > 400:
                    continue
                cost = 2 * dy + dx
                if best is None or (cost, self.rank[i]) < (best[0], self.rank[best[1]]):
                    best = (cost, i)
            if best is None:
                return None
            got.append(best[1])
        self.free.difference_update(got)
        return got


def _union(boxes: list[Box]) -> Box:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _match(view: View, pool: _Pool, owner: dict[tuple[int, int], tuple[str, int]]) -> None:
    page = view.page
    words = pool.page.words
    floor: float | None = None
    col_left: dict[int, list[float]] = {}
    for r in range(view.rows):
        row_cells = sorted((c for (rr, _), c in view.cells.items() if rr == r), key=lambda c: c.col)
        centres: list[float] = []
        for cell in row_cells:
            toks = tokens(cell.text)
            if not toks:
                continue
            near = statistics.median(col_left[cell.col]) if cell.col in col_left and not cell.spans else None
            got = pool.take(
                toks, floor, near, anywhere=cell.spans, line=statistics.median(centres) if centres else None
            )
            if got is None:
                continue
            cell.words = got
            cell.box = _union([words[i].box for i in got])
            for i in got:
                owner[(page, i)] = ("cell", view.index)
            if not cell.spans:
                centres.append((cell.box[1] + cell.box[3]) / 2)
                col_left.setdefault(cell.col, []).append(cell.box[0])
        if centres:
            view.row_y[r] = statistics.median(centres)
            floor = min(centres) - 3.0
    gaps = sorted(
        b - a for a, b in zip(sorted(view.row_y.values()), sorted(view.row_y.values())[1:], strict=False)
    )
    gaps = [g for g in gaps if g > 2.0]
    if gaps:
        view.pitch = statistics.median(gaps)
    for c, lefts in col_left.items():
        rights = [
            cell.box[2] for cell in view.cells.values() if cell.col == c and cell.box and not cell.spans
        ]
        view.col_x[c] = (statistics.median(lefts), statistics.median(rights))
    boxes = [c.box for c in view.cells.values() if c.box]
    view.region = _union(boxes) if boxes else None


def _claim_text(
    document: Any, page_no: int, pool: _Pool, owner: dict[tuple[int, int], tuple[str, int]], single: bool
) -> None:
    """The other texts of the page take their words: headings, lines. Lines of several words go before the
    cells (a heading must not give a cell its word), single words, controls and pairs after them."""
    from docling_core.types.doc import KeyValueItem, SectionHeaderItem, TableItem, TextItem

    for item, _ in document.iterate_items():
        if not item.prov or item.prov[0].page_no != page_no or isinstance(item, TableItem):
            continue
        texts: list[str] = []
        if isinstance(item, KeyValueItem):
            texts = [c.text for c in item.graph.cells]
        elif isinstance(item, TextItem):
            texts = [item.text]
        kind = "heading" if isinstance(item, SectionHeaderItem) else "text"
        # a control or a pair repeats the label of a row: it takes its words after the cells
        late = isinstance(item, KeyValueItem) or "checkbox" in str(getattr(item, "label", ""))
        for text in texts:
            toks = tokens(text)
            if not toks or (len(toks) == 1 or late) != single:
                continue
            for i in pool.take(toks, anywhere=True) or []:
                owner[(page_no, i)] = (kind, -1)


def _extend(view: View, pool: _Pool) -> None:
    """Grow the region over free words a text line above and below it that stand in its columns."""
    if view.region is None:
        return
    words = pool.page.words
    for _ in range(3):
        left, top, right, bottom = view.region
        grown = False
        for i in sorted(pool.free, key=lambda j: words[j].box[1]):
            box = words[i].box
            cy = (box[1] + box[3]) / 2
            if not (left - TOLERANCE <= (box[0] + box[2]) / 2 <= right + TOLERANCE):
                continue
            if top - LINE_GAP * view.pitch <= cy < top or bottom < cy <= bottom + LINE_GAP * view.pitch:
                view.region = _union([view.region, box])
                grown = True
                break
        if not grown:
            return


def analyse(source: Source, document: Any) -> Analysis:
    """Locate every table of ``document`` in the original's words; kept on the source for the five checks."""
    cached = source.cache.get("tables")
    if cached is not None and cached[0] is document:
        return cached[1]
    from docling_core.types.doc import TableItem

    views: list[View] = []
    unread: list[int] = []
    owner: dict[tuple[int, int], tuple[str, int]] = {}
    pools: dict[int, _Pool] = {}
    budget = MAX_CELLS
    previous: Any = None  # the item before, in reading order, with its view when it is a located table
    captions_of: set[str] = set()
    for item, _ in document.iterate_items():
        if not getattr(item, "prov", None) or getattr(item, "self_ref", None) in captions_of:
            continue  # a group, or the caption of a table, which belongs to its table
        before, previous = previous, (item, None)
        if not isinstance(item, TableItem) or len(views) >= MAX_TABLES:
            continue
        captions_of.update(ref.cref for ref in item.captions)
        number = item.prov[0].page_no
        page = source.page(number)
        if page is None or not page.has_words:
            if number not in unread:
                unread.append(number)
            continue
        cells: dict[tuple[int, int], Cell] = {}
        for tc in item.data.table_cells:
            budget -= 1
            if budget < 0:
                break
            rows = tc.end_row_offset_idx - tc.start_row_offset_idx
            cols = tc.end_col_offset_idx - tc.start_col_offset_idx
            cells[(tc.start_row_offset_idx, tc.start_col_offset_idx)] = Cell(
                row=tc.start_row_offset_idx,
                col=tc.start_col_offset_idx,
                text=tc.text,
                header=bool(tc.column_header),
                section=bool(tc.row_section),
                spans=rows > 1 or cols > 1,
                rows=rows,
                doc_box=_doc_box(tc, document, page, number),
            )
        captions = [ref.resolve(document).text for ref in item.captions]
        view = View(number, len(views), item.data.num_rows, item.data.num_cols, cells, captions, page)
        # a table that is the first item of its page, right after a table that ended the page before with as
        # many columns, may continue it: nothing stands between the two, not even a heading
        if before is not None and before[1] is not None:
            last = before[1]
            if last.page == number - 1 and last.cols == view.cols:
                view.follows = last.index
        pool = pools.setdefault(number, _Pool(page))
        views.append(view)
        previous = (item, view)
    for number in sorted({v.page for v in views}):
        pool = pools[number]
        for view in (v for v in views if v.page == number):
            for text in view.captions:
                toks = tokens(text)
                if len(toks) > 1:
                    for i in pool.take(toks, anywhere=True) or []:
                        owner[(number, i)] = ("caption", view.index)
        _claim_text(document, number, pool, owner, single=False)
        for view in (v for v in views if v.page == number):
            _match(view, pool, owner)
        _claim_text(document, number, pool, owner, single=True)
        for view in (v for v in views if v.page == number):
            for text in view.captions:
                toks = tokens(text)
                if len(toks) == 1:
                    for i in pool.take(toks, anywhere=True) or []:
                        owner[(number, i)] = ("caption", view.index)
            _extend(view, pool)
    result = Analysis(views, unread, owner)
    source.cache["tables"] = (document, result)
    return result


# --- the checks ---


def _no_words(source: Source, number: int) -> str:
    """The reason of a page without words: no text layer for a PDF page, no OCR words for a picture."""
    page = source.page(number)
    return "no_ocr_words" if page is not None and page.origin == "ocr" else "no_text_layer"


def _run(source: Source, document: Any, check: str, find: Any) -> Measurement:
    analysis = analyse(source, document)
    if analysis.unread_pages and not analysis.tables:
        return not_run(check, VERSION, _no_words(source, analysis.unread_pages[0]))
    items: list[Item] = [Item(_no_words(source, p), page=p) for p in analysis.unread_pages]
    for view in analysis.tables:
        items += find(analysis, view)
    return finish(check, VERSION, items)


def _free_words(analysis: Analysis, view: View) -> list[int]:
    """Words inside the table's region that no cell, caption or other text of the document holds."""
    if view.region is None:
        return []
    left, top, right, bottom = view.region
    found = []
    for i, w in enumerate(view.source.words):
        if (view.page, i) in analysis.owner:
            continue
        cx, cy = w.centre
        if left - TOLERANCE <= cx <= right + TOLERANCE and top - 1 <= cy <= bottom + 1:
            found.append(i)
    return found


def _locate(view: View, word: Word) -> tuple[int | None, int | None]:
    """The row and the column of the recognized grid at which ``word`` stands."""
    return _locate_point(view, *word.centre)


def _locate_point(view: View, cx: float, cy: float) -> tuple[int | None, int | None]:
    row = None
    if view.row_y:
        r, y = min(view.row_y.items(), key=lambda kv: abs(kv[1] - cy))
        if abs(y - cy) <= 0.6 * view.pitch:
            row = r
    col = None
    best = float("inf")
    for c, (left, right) in view.col_x.items():
        gap = 0.0 if left - TOLERANCE <= cx <= right + TOLERANCE else min(abs(cx - left), abs(cx - right))
        if gap < best:
            col, best = c, gap
    return row, col if best <= 4 * TOLERANCE else None


def _coverage(analysis: Analysis, view: View, doubted: Sequence[Box] = ()) -> list[Item]:
    items: list[Item] = []
    for i in _free_words(analysis, view):
        word = view.source.words[i]
        row, col = _locate(view, word)
        if row is not None and col is not None:
            cell = view.cells.get((row, col))
            if cell is None or cell.empty:
                items.append(Item("ink_in_empty_cell", view.page, word.box, (view.index, row, col)))
            # a cell with another text: a difference of the text layer, for text_agreement
        elif row is None:
            items.append(Item("word_in_no_cell", view.page, word.box, (view.index,)))
    marked: set[tuple[int, int]] = set()
    for box in doubted:
        cell = _cell_at(view, box)
        if cell is not None and (cell.row, cell.col) not in marked:
            marked.add((cell.row, cell.col))
            where = cell.doc_box or cell.box or box
            items.append(Item("control_doubted_in_cell", view.page, where, (view.index, cell.row, cell.col)))
    return items


def _cell_at(view: View, box: Box) -> Cell | None:
    """The cell of ``view`` that holds the centre of ``box``: by the recognized cell boxes, the smallest that
    holds it, else by the rows and columns that the words located; None outside the table."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    holding = [
        c
        for c in view.cells.values()
        if c.doc_box is not None and c.doc_box[0] <= cx <= c.doc_box[2] and c.doc_box[1] <= cy <= c.doc_box[3]
    ]
    if holding:
        return min(holding, key=lambda c: (c.doc_box[2] - c.doc_box[0]) * (c.doc_box[3] - c.doc_box[1]))
    if view.region is None or not (view.region[1] - 1 <= cy <= view.region[3] + 1):
        return None
    row, col = _locate_point(view, cx, cy)
    return view.cells.get((row, col)) if row is not None and col is not None else None


def _numeric(text: str) -> bool:
    return bool(NUMERIC.match(text.strip())) and not YEAR.match(text.strip())


def _head_tokens(view: View) -> list[str]:
    """The words of the header rows of a table, row by row and column by column."""
    cells = sorted((c for c in view.cells.values() if c.header), key=lambda c: (c.row, c.col))
    return [t for c in cells for t in tokens(c.text)]


def _continued(analysis: Analysis, view: View) -> View | None:
    """The table of the page before that ``view`` continues: same columns where both were located."""
    if view.follows is None:
        return None
    before = analysis.tables[view.follows]
    for c in view.col_x.keys() & before.col_x.keys():
        if abs(view.col_x[c][0] - before.col_x[c][0]) > 2 * TOLERANCE:
            return None
    return before


def _header(analysis: Analysis, view: View) -> list[Item]:
    items: list[Item] = []
    body = view.rows - len(view.head_rows)
    shape = (float(view.index), float(view.rows), float(view.cols))
    if not view.head_rows and view.rows >= 2:
        items.append(Item("no_header", view.page, view.box(), shape))
    else:
        first = [c for c in view.cells.values() if c.row == min(view.head_rows, default=0) and not c.empty]
        rows_text = [
            c
            for r in view.head_rows
            for c in view.cells.values()
            if c.row == r and not c.empty and not _numeric(c.text)
        ]
        if first and body > 0 and not rows_text and all(_numeric(c.text) for c in first):
            items.append(Item("header_is_data", view.page, view.box(), shape))
        before = _continued(analysis, view)
        if before is not None and view.head_rows and _head_tokens(view) != _head_tokens(before):
            # the rows continue a table of the page before, yet their header is not that table's: a first data
            # row taken as the header, or a table of its own whose header is not known
            items.append(
                Item("continued_header_differs", view.page, view.box(), (*shape, float(before.index)))
            )
    # a unit or period line that stands directly above the table and that no cell or caption holds
    if view.region is not None:
        top = view.region[1]
        above = [
            i
            for i, w in enumerate(view.source.words)
            if w.box[3] <= top and top - w.box[3] <= LINE_GAP * view.pitch and abs(w.box[1] - w.box[3]) > 0
        ]
        if above:
            line_y = max(view.source.words[i].centre[1] for i in above)
            line = [i for i in above if abs(view.source.words[i].centre[1] - line_y) < 0.5 * view.pitch]
            kinds = {analysis.owner.get((view.page, i), ("none", -1))[0] for i in line}
            held = any(
                analysis.owner.get((view.page, i)) in {("caption", view.index), ("cell", view.index)}
                for i in line
            )
            text = [t for i in line for t in tokens(view.source.words[i].text)]
            if not held and "heading" not in kinds and any(UNIT.search(t) for t in text):
                box = _union([view.source.words[i].box for i in line])
                items.append(Item("unit_line_outside", view.page, box, (float(view.index),)))
    return items


def _inner_rules(view: View) -> list[Rule]:
    """Vertical ruled lines inside the table: they cover much of its rows and are not its outer edges."""
    if view.region is None:
        return []
    left, top, right, bottom = view.region
    height = max(bottom - top, 1.0)
    found: dict[float, float] = {}
    for rule in view.source.rules:
        if rule.horizontal or rule.x0 < left - 2 * TOLERANCE or rule.x0 > right + 3 * TOLERANCE:
            continue
        overlap = min(rule.y1, bottom + view.pitch) - max(rule.y0, top - view.pitch)
        if overlap > 0:
            found[round(rule.x0)] = found.get(round(rule.x0), 0.0) + overlap
    xs = sorted(x for x, length in found.items() if length >= 0.4 * height)
    if len(xs) < 3:
        return []  # no grid of columns to judge a full-width row against
    inner = xs[1:-1]
    return [
        r
        for r in view.source.rules
        if not r.horizontal
        and round(r.x0) in inner
        and r.y1 > top - view.pitch
        and r.y0 < bottom + view.pitch
    ]


def _crossed(rules: list[Rule], y: float) -> bool:
    return any(r.y0 - 1 <= y <= r.y1 + 1 for r in rules)


def _groups(analysis: Analysis, view: View) -> list[Item]:
    items: list[Item] = []
    inner = _inner_rules(view)
    rows_of: dict[int, list[Cell]] = {}
    for cell in view.cells.values():
        rows_of.setdefault(cell.row, []).append(cell)
    if inner:
        for r, cells in sorted(rows_of.items()):
            y = view.row_y.get(r)
            if y is None or any(c.header for c in cells):
                continue
            filled = [c for c in cells if not c.empty]
            marked = any(c.section for c in cells)
            full = not _crossed(inner, y)
            if len(filled) == 1 and filled[0].col == 0 and not filled[0].spans and full and not marked:
                items.append(
                    Item(
                        "group_row_unmarked",
                        view.page,
                        filled[0].box or view.box(),
                        (float(view.index), float(r)),
                    )
                )
            elif marked and not full:
                items.append(
                    Item("group_mark_against_rules", view.page, view.box(), (float(view.index), float(r)))
                )
    # a label over several rows against the rows that the ruled lines give it
    for cell in view.cells.values():
        if cell.header or cell.section or cell.rows < 2 or cell.box is None:
            continue
        cx, cy = (cell.box[0] + cell.box[2]) / 2, (cell.box[1] + cell.box[3]) / 2
        crossing = sorted(r.y0 for r in view.source.rules if r.horizontal and r.x0 <= cx <= r.x1)
        above = [y for y in crossing if y <= cy]
        below = [y for y in crossing if y >= cy]
        if not above or not below:
            continue
        low, high = above[-1], below[0]
        covered = [r for r, y in view.row_y.items() if low < y < high and r not in view.head_rows]
        if covered and len(covered) != cell.rows:
            box = (cell.box[0], low, cell.box[2], high)
            items.append(
                Item(
                    "span_against_rules",
                    view.page,
                    box,
                    (float(view.index), float(cell.rows), float(len(covered))),
                )
            )
    return items


def _blank_band(view: View, by_col: dict[int, dict[int, Box]], rows: list[int]) -> list[Item]:
    """A picture whose ruled rows stop and start again: two long ruled lines, further apart than a row, with
    no row between them, are the bottom of one table and the top of the next (two tables read as one)."""
    assert view.region is not None
    left, _, right, _ = view.region
    long = [
        r.y0
        for r in view.source.rules
        if r.horizontal and r.x1 - r.x0 >= 0.5 * max(right - left, 1.0) and r.x1 >= left and r.x0 <= right
    ]
    tops = [min(b[1] for b in by_col[r].values()) for r in rows]
    if len(tops) < 3:
        return []
    pitch = statistics.median(b - a for a, b in zip(tops, tops[1:], strict=False))
    items: list[Item] = []
    for prev, nxt in zip(rows, rows[1:], strict=False):
        bottom = max(b[3] for b in by_col[prev].values())
        top = min(b[1] for b in by_col[nxt].values())
        inside = sorted(y for y in long if bottom < y < top)
        if len(inside) >= 2 and inside[-1] - inside[0] > 1.2 * pitch:
            box = _union([*by_col[prev].values(), *by_col[nxt].values()])
            items.append(Item("blank_band_between_rules", view.page, box, (float(view.index), float(nxt))))
    return items


def _boundary(analysis: Analysis, view: View) -> list[Item]:
    items: list[Item] = []
    head = sorted(view.head_rows)
    heads = {tuple(tokens(c.text)) for c in view.cells.values() if c.row in head and not c.empty}
    body = [r for r in range(view.rows) if r not in head]
    for r in body:
        texts = [tuple(tokens(c.text)) for c in view.cells.values() if c.row == r and not c.empty]
        if head and len(texts) >= 2 and all(t in heads for t in texts):
            items.append(Item("header_repeated", view.page, view.box(), (float(view.index), float(r))))

    # the columns of the rows: two neighbouring rows that share no column pattern belong to two tables
    def same(a: Box, b: Box) -> bool:
        return (
            abs(a[0] - b[0]) <= TOLERANCE
            or abs(a[2] - b[2]) <= TOLERANCE
            or abs((a[0] + a[2]) - (b[0] + b[2])) <= 2 * TOLERANCE
        )

    by_col: dict[int, dict[int, Box]] = {}
    for r in body:
        by_col[r] = {c.col: c.box for c in view.cells.values() if c.row == r and c.box and not c.spans}
    rows = sorted(r for r in by_col if by_col[r])
    for prev, nxt in zip(rows, rows[1:], strict=False):
        a, b = by_col[prev], by_col[nxt]
        if any(not same(a[c], b[c]) for c in a.keys() & b.keys()):
            box = _union([*a.values(), *b.values()])
            items.append(
                Item(
                    "column_pattern_change",
                    view.page,
                    box,
                    (float(view.index), float(nxt), float(len(a)), float(len(b))),
                )
            )
    if view.region is not None and view.source.origin == "ocr":
        items += _blank_band(view, by_col, rows)
    # a different right end of the ruled rows
    if view.region is not None:
        left, top, right, bottom = view.region
        ends: dict[int, int] = {}
        for rule in view.source.rules:
            long = rule.x1 - rule.x0 >= 0.5 * max(right - left, 1.0)  # not the side of a drawn box
            if (
                long
                and rule.horizontal
                and top < rule.y0 < bottom
                and rule.x1 >= left
                and rule.x0 <= right + 3 * TOLERANCE
            ):
                ends[round(rule.x1 / TOLERANCE)] = ends.get(round(rule.x1 / TOLERANCE), 0) + 1
        big = sorted(k for k, n in ends.items() if n >= 2)
        if len(big) >= 2 and big[-1] - big[0] >= 2:
            items.append(
                Item(
                    "ruled_width_change",
                    view.page,
                    view.box(),
                    (float(view.index), big[0] * TOLERANCE, big[-1] * TOLERANCE),
                )
            )
    return items


def _alignment(analysis: Analysis, view: View) -> list[Item]:
    items: list[Item] = []
    rows = sorted(view.row_y)
    for prev, nxt in zip(rows, rows[1:], strict=False):
        if abs(view.row_y[nxt] - view.row_y[prev]) < 0.35 * view.pitch:
            boxes = [c.box for c in view.cells.values() if c.row in (prev, nxt) and c.box]
            items.append(
                Item(
                    "rows_on_one_line", view.page, _union(boxes), (float(view.index), float(prev), float(nxt))
                )
            )
    for cell in view.cells.values():
        if cell.doc_box is None or cell.box is None or cell.spans:
            continue
        cy = (cell.box[1] + cell.box[3]) / 2
        crossing = sorted(r.y0 for r in view.source.rules if r.horizontal and r.x0 <= cell.box[0] <= r.x1 + 1)
        above = [y for y in crossing if y <= cy]
        below = [y for y in crossing if y >= cy]
        dy = (cell.doc_box[1] + cell.doc_box[3]) / 2
        if above and below:
            off = not (above[-1] - 1 <= dy <= below[0] + 1)
        else:
            off = abs(dy - cy) > 0.75 * view.pitch
        if off:
            items.append(
                Item(
                    "cell_box_off_line",
                    view.page,
                    cell.doc_box,
                    (float(view.index), float(cell.row), float(cell.col)),
                )
            )
    return items


def table_text_coverage(source: Source, document: Any) -> Measurement:
    """Words of the page inside a table that are in no cell; ink in a cell recorded as empty (D1, D4); a cell
    that holds a control whose state ``control_state`` doubts: its text does not carry what the page shows."""
    doubted = _doubted_controls(source, document)
    return _run(
        source, document, "table_text_coverage", lambda a, v: _coverage(a, v, doubted.get(v.page, ()))
    )


def _doubted_controls(source: Source, document: Any) -> dict[int, list[Box]]:
    from kh_convert.evidence import controls

    if not source.pages:
        return {}
    try:
        return controls.doubted_controls(source, document)
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - control_state reports its own failure; no cell is marked for it
        return {}


def table_header(source: Source, document: Any) -> Measurement:
    """No header recorded, a header that is data, a unit or period line that no cell holds (D1)."""
    return _run(source, document, "table_header", _header)


def table_groups(source: Source, document: Any) -> Measurement:
    """Full-width or label-only rows without a group mark, spans against ruled lines (D2, D7)."""
    return _run(source, document, "table_groups", _groups)


def table_boundary(source: Source, document: Any) -> Measurement:
    """A second header or a change of the column pattern inside one table; two tables joined (D3)."""
    return _run(source, document, "table_boundary", _boundary)


def table_alignment(source: Source, document: Any) -> Measurement:
    """The cell against the text line and the ruled row that it is on (D6, D7)."""
    return _run(source, document, "table_alignment", _alignment)


CHECKS = (table_text_coverage, table_header, table_groups, table_boundary, table_alignment)


def check(source: Source, document: Any) -> list[Measurement]:
    """The five table checks, in the order of ``MODULES['tables']``."""
    return [function(source, document) for function in CHECKS]
