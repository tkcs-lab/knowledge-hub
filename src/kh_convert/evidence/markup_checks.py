"""Evidence: the nine base checks for a Word, PowerPoint, Excel or HTML original (plan 163, 3.9 and 3.18).

``check(source, document)`` compares the recognized document with a ``MarkupSource`` (``evidence/markup.py``,
whose module text says how orders, grids and header marks are counted). Every check detects; none changes the
document. An item holds a reason and numbers (a table index, a row, a column, an order), never a text, a page
or a box: a markup cell has a grid position and no box, and a finding on a format without pages belongs to the
whole document. Texts are compared NFKC with white space collapsed, as the source reader writes them.

The recognized side is read here (``_read``) and not by ``text.read``: that function keeps only items with a
provenance, and Docling gives none to the items of Word and HTML files.

How the parts meet:

- Source tables and recognized tables are paired in order. For a workbook each recognized table is placed in
  the grid of a sheet at the offset where most of its texts equal the sheet's texts (at least half), because
  Docling cuts a sheet into its blocks; a table with no such offset is ``table_not_in_source``. A grid
  position is compared where its source cell starts; a span that differs is ``table_groups``' to report.
- Controls: the source controls that are not hidden and are check boxes or radio buttons are paired, in order,
  with the recognized check boxes (a text, a key-value or a form item whose state is a check box). The value
  of a text or choice control is a text of the reading, not a state, and is compared by ``text_agreement``. A
  control of kind ``other`` or with an unknown state cannot be compared and is ``control_unreadable``. Hidden
  controls are counted and never paired (a hidden input's value is never read).
- ``tables_joined`` and ``table_split`` are found by the rows: a recognized row that equals a row of exactly
  one source table votes for that table (leading and trailing empty cells left out, so a block of a sheet
  may match a row of the sheet); two consecutive source tables voted for by one recognized table are joined,
  one source table voted for by two recognized tables is split. A row that occurs in two source tables votes
  for none.
- Headings are compared by their level only as an order: two headings that keep their order, where the source
  levels go up and the recognized ones go down or the other way, are ``heading_level_differs`` (Docling reads
  an HTML ``h1`` as a title and shifts the levels below it; the sheet names of a workbook are the names of the
  sheet groups of the reading).
"""

from __future__ import annotations

import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from kh_convert.evidence import Item, Measurement, finish, not_run
from kh_convert.evidence.markup import GLYPHS, MarkupSource, MCell, MTable
from kh_convert.evidence.tables import UNIT, tokens
from kh_convert.evidence.text import DIGITS, UNREADABLE, WORD

KINDS = ("markup",)
VERSION = 1
MAX_UNITS = 20000
MAX_UNIT_LINE = 8  # tokens of a paragraph that may be the unit or period line of the table below it
CELL_UNITS = frozenset({"cell", "sheet_cell"})
STATES = ("selected", "unselected")


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text or "").split())


def _has(hay: str, needle: str) -> bool:
    """``needle`` is a run of the words of ``hay`` (so ``10`` is not in ``100``)."""
    a, b = hay.split(), needle.split()
    n = len(b)
    if n == 0:
        return True
    return any(a[i : i + n] == b for i in range(len(a) - n + 1))


# --- the recognized document ---


@dataclass(frozen=True)
class RCell:
    row: int
    col: int
    row_span: int
    col_span: int
    text: str
    header: bool


@dataclass
class RTable:
    index: int
    rows: int
    cols: int
    grid: list[list[RCell]]
    cells: list[RCell]  # the cells that start somewhere, in reading order

    def at(self, row: int, col: int) -> RCell | None:
        if 0 <= row < self.rows and 0 <= col < self.cols:
            return self.grid[row][col]
        return None


@dataclass
class Reading:
    tables: list[RTable] = field(default_factory=list)
    headings: list[tuple[str, int]] = field(default_factory=list)  # section headers and titles (title is 0)
    sheets: set[str] = field(default_factory=set)
    texts: list[str] = field(default_factory=list)  # every text of the reading, each once
    boxes: list[str] = field(default_factory=list)  # check boxes in order: selected, unselected or unknown
    box_texts: set[str] = field(default_factory=set)  # texts of items that are check boxes
    unkeyed: list[int] = field(default_factory=list)  # key-value items with a value and no key (their number)


def _box_state(raw: str) -> str:
    word = _norm(raw).casefold()
    if word.startswith("unselected") or word.startswith("unchecked"):
        return "unselected"
    if word.startswith("selected") or word.startswith("checked"):
        return "selected"
    return "unknown"


def _read(document: Any) -> Reading:
    from docling_core.types.doc import (
        DocItemLabel,
        FormItem,
        GroupLabel,
        KeyValueItem,
        SectionHeaderItem,
        TableItem,
        TextItem,
        TitleItem,
    )
    from docling_core.types.doc.items.key_value import GraphCellLabel

    out = Reading()
    box_labels = {
        DocItemLabel.CHECKBOX_SELECTED: "selected",
        DocItemLabel.CHECKBOX_UNSELECTED: "unselected",
    }
    for group in getattr(document, "groups", []):
        if getattr(group, "label", None) == GroupLabel.SHEET and group.name:
            out.sheets.add(_norm(group.name))
    kv_count = 0
    for item, _ in document.iterate_items():
        if isinstance(item, TableItem):
            data = item.data
            grid = [
                [
                    RCell(
                        int(c.start_row_offset_idx),
                        int(c.start_col_offset_idx),
                        max(1, int(c.row_span)),
                        max(1, int(c.col_span)),
                        _norm(c.text),
                        bool(c.column_header),
                    )
                    for c in row
                ]
                for row in data.grid
            ]
            cells = [
                RCell(
                    int(c.start_row_offset_idx),
                    int(c.start_col_offset_idx),
                    max(1, int(c.row_span)),
                    max(1, int(c.col_span)),
                    _norm(c.text),
                    bool(c.column_header),
                )
                for c in data.table_cells
            ]
            out.tables.append(RTable(len(out.tables), int(data.num_rows), int(data.num_cols), grid, cells))
            out.texts += [c.text for c in cells if c.text]
            for ref in item.captions:
                out.texts.append(_norm(ref.resolve(document).text))
        elif isinstance(item, KeyValueItem | FormItem):
            kv_count += 1
            by_label: dict[Any, str] = {}
            for cell in item.graph.cells:
                by_label.setdefault(cell.label, _norm(cell.text))
                if cell.label != GraphCellLabel.CHECKBOX and _norm(cell.text):
                    out.texts.append(_norm(cell.text))
            if GraphCellLabel.CHECKBOX in by_label:
                out.boxes.append(_box_state(by_label[GraphCellLabel.CHECKBOX]))
                if by_label.get(GraphCellLabel.KEY):
                    out.box_texts.add(by_label[GraphCellLabel.KEY])
            elif GraphCellLabel.VALUE in by_label and not by_label.get(GraphCellLabel.KEY):
                out.unkeyed.append(kv_count)
        elif isinstance(item, TextItem):
            text = _norm(item.text)
            if item.label in box_labels:
                out.boxes.append(box_labels[item.label])
                out.box_texts.add(text)
            if isinstance(item, SectionHeaderItem):
                out.headings.append((text, int(item.level)))
            elif isinstance(item, TitleItem):
                out.headings.append((text, 0))
            if text:
                out.texts.append(text)
    return out


# --- pairing of the tables ---


@dataclass
class Pair:
    rec: RTable
    src: MTable
    dr: int  # the recognized position (r, c) is the source position (r + dr, c + dc)
    dc: int
    placed: bool  # a workbook: only the source positions the recognized table covers are compared

    def source_at(self, row: int, col: int) -> MCell | None:
        r, c = row + self.dr, col + self.dc
        if 0 <= r < len(self.src.rows) and 0 <= c < len(self.src.rows[r]):
            return self.src.rows[r][c]
        return None


def _origins(table: MTable) -> list[MCell]:
    return [
        cell
        for r, row in enumerate(table.rows)
        for c, cell in enumerate(row)
        if cell.row == r and cell.col == c
    ]


def _place(rec: RTable, sheets: list[MTable]) -> tuple[MTable, int, int] | None:
    """The sheet and offset where most texts of ``rec`` equal the sheet's; ``None`` below one half."""
    want = [(c.row, c.col, c.text) for c in rec.cells if c.text]
    if not want:
        return None
    best: tuple[int, MTable, int, int] | None = None
    for sheet in sheets:
        where: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for cell in _origins(sheet):
            if cell.text:
                where[cell.text].append((cell.row, cell.col))
        # the anchor is the text of the recognized table that the sheet holds at the fewest places
        anchors = sorted(((len(where.get(text, ())), r, c, text) for r, c, text in want if text in where))
        if not anchors:
            continue
        _, ar, ac, atext = anchors[0]
        for sr, sc in where[atext][:200]:
            dr, dc = sr - ar, sc - ac
            if dr < 0 or dc < 0:
                continue
            score = 0
            for r, c, text in want:
                r2, c2 = r + dr, c + dc
                if r2 < len(sheet.rows) and c2 < len(sheet.rows[r2]) and sheet.rows[r2][c2].text == text:
                    score += 1
            if best is None or score > best[0]:
                best = (score, sheet, dr, dc)
    if best is None or best[0] * 2 < len(want):
        return None
    return best[1], best[2], best[3]


def _pairs(source: MarkupSource, reading: Reading) -> tuple[list[Pair], list[RTable]]:
    """The pairs, and the recognized tables that are in no source table (workbooks only)."""
    if source.format == "xlsx":
        pairs: list[Pair] = []
        unplaced: list[RTable] = []
        for rec in reading.tables:
            found = _place(rec, source.tables)
            if found is None:
                unplaced.append(rec)
            else:
                pairs.append(Pair(rec, found[0], found[1], found[2], True))
        return pairs, unplaced
    return [Pair(r, s, 0, 0, False) for r, s in zip(reading.tables, source.tables, strict=False)], []


def _number(*values: int) -> tuple[float, ...]:
    return tuple(float(v) for v in values)


# --- the table checks ---


def _coverage(pairs: list[Pair], unplaced: list[RTable]) -> list[Item]:
    items = [Item("table_not_in_source", numbers=_number(rec.index)) for rec in unplaced]
    for p in pairs:
        elsewhere = [c for c in p.rec.cells if c.text]
        for cell in _origins(p.src):
            rr, rc = cell.row - p.dr, cell.col - p.dc
            if p.placed and not (0 <= rr < p.rec.rows and 0 <= rc < p.rec.cols):
                continue
            here = p.rec.at(rr, rc)
            has = here.text if here is not None and (here.row, here.col) == (rr, rc) else ""
            where = _number(p.src.index, cell.row, cell.col)
            if cell.text:
                if not _has(has, cell.text):
                    others = [o for o in elsewhere if (o.row, o.col) != (rr, rc) and _has(o.text, cell.text)]
                    items.append(Item("cell_moved" if others else "cell_not_in_reading", numbers=where))
            elif has:
                items.append(Item("cell_filled_in_reading", numbers=where))
    return items


def _unit_before(source: MarkupSource) -> dict[int, str]:
    """For each source table the text of the unit directly before its first cell, when that is a paragraph
    (not a cell, not a heading). The first cell of a table is the first unit, from the end of the table
    before, that is a cell with the text of the table's first text."""
    heading_orders = {h.order for h in source.headings}
    units = source.units
    out: dict[int, str] = {}
    at = 0
    for table in source.tables:
        cells = [c.text for c in _origins(table) if c.text]
        if not cells:
            continue
        i = next(
            (j for j in range(at, len(units)) if units[j].kind in CELL_UNITS and units[j].text == cells[0]),
            None,
        )
        if i is None:
            continue
        before = units[i - 1] if i > 0 else None
        if before is not None and before.kind not in CELL_UNITS and before.order not in heading_orders:
            out[table.index] = before.text
        at = i + len(cells)
    return out


def _header(source: MarkupSource, pairs: list[Pair]) -> list[Item]:
    items: list[Item] = []
    before = _unit_before(source)
    for p in pairs:
        marked = p.src.header_rows
        if marked is None:  # a table whose source marks no header gives no item
            continue
        for h in sorted(marked):
            rr = h - p.dr
            if p.placed and not 0 <= rr < p.rec.rows:
                continue
            if not (0 <= rr < p.rec.rows) or not any(c.header for c in p.rec.grid[rr]):
                items.append(Item("header_not_recognized", numbers=_number(p.src.index, h)))
        for rr, row in enumerate(p.rec.grid):
            sr = rr + p.dr
            if any(c.header for c in row) and sr < len(p.src.rows) and sr not in marked:
                items.append(Item("data_as_header", numbers=_number(p.src.index, sr)))
        line = before.get(p.src.index)
        if (
            line is not None
            and len(line.split()) <= MAX_UNIT_LINE
            and any(UNIT.search(t) for t in tokens(line))
        ):
            held = any(_has(c.text, line) for c in p.rec.cells)
            if not held:
                items.append(Item("unit_line_outside_table", numbers=_number(p.src.index)))
    return items


def _groups(pairs: list[Pair]) -> list[Item]:
    items: list[Item] = []
    for p in pairs:
        seen: set[tuple[int, int]] = set()

        def differs(r: int, c: int, p: Pair = p, seen: set[tuple[int, int]] = seen) -> None:
            if (r, c) not in seen:
                seen.add((r, c))
                items.append(Item("span_differs", numbers=_number(p.src.index, r, c)))

        for cell in _origins(p.src):
            if (cell.row_span, cell.col_span) == (1, 1):
                continue
            rr, rc = cell.row - p.dr, cell.col - p.dc
            if p.placed and not (0 <= rr < p.rec.rows and 0 <= rc < p.rec.cols):
                continue
            here = p.rec.at(rr, rc)
            if here is None or (here.row, here.col, here.row_span, here.col_span) != (
                rr,
                rc,
                cell.row_span,
                cell.col_span,
            ):
                differs(cell.row, cell.col)
        for cell in p.rec.cells:
            if (cell.row_span, cell.col_span) == (1, 1):
                continue
            there = p.source_at(cell.row, cell.col)
            if there is None:
                continue
            r, c = cell.row + p.dr, cell.col + p.dc
            if (there.row, there.col, there.row_span, there.col_span) != (r, c, cell.row_span, cell.col_span):
                differs(r, c)
        width = len(p.src.rows[0]) if p.src.rows else 0
        for r, row in enumerate(p.src.rows):
            first = row[0] if row else None
            if not (
                first is not None
                and width >= 2
                and first.col_span == width
                and first.text
                and first.row_span == 1
            ):
                continue
            rr = r - p.dr
            if not 0 <= rr < p.rec.rows:
                if not p.placed:
                    items.append(Item("group_row_lost", numbers=_number(p.src.index, r)))
                continue
            starts = {(c.row, c.col): c for c in p.rec.grid[rr]}
            only = next(iter(starts.values())) if len(starts) == 1 else None
            if only is None or only.col_span != p.rec.cols or p.rec.cols < 2:
                items.append(Item("group_row_lost", numbers=_number(p.src.index, r)))
    return items


def _key(row: list[str]) -> tuple[str, ...]:
    cells = list(row)
    while cells and not cells[-1]:
        cells.pop()
    lead = 0
    while lead < len(cells) and not cells[lead]:
        lead += 1
    return tuple(cells[lead:])


def _boundary(source: MarkupSource, reading: Reading) -> list[Item]:
    items: list[Item] = []
    if len(source.tables) != len(reading.tables):
        items.append(Item("table_count_differs", numbers=_number(len(source.tables), len(reading.tables))))
    owners: dict[tuple[str, ...], set[int]] = defaultdict(set)
    for table in source.tables:
        for row in table.rows:
            key = _key([c.text for c in row])
            if key:
                owners[key].add(table.index)
    votes: dict[int, set[int]] = defaultdict(set)  # recognized table -> source tables
    for rec in reading.tables:
        for row in rec.grid:
            key = _key([c.text for c in row])
            found = owners.get(key)
            if key and found is not None and len(found) == 1:
                votes[rec.index] |= found
    for rec_index in sorted(votes):
        tables = sorted(votes[rec_index])
        for a, b in zip(tables, tables[1:], strict=False):
            if b == a + 1:
                items.append(Item("tables_joined", numbers=_number(rec_index, a, b)))
    by_source: dict[int, set[int]] = defaultdict(set)
    for rec_index, tables in votes.items():
        for s in tables:
            by_source[s].add(rec_index)
    for s in sorted(by_source):
        recs = sorted(by_source[s])
        for a, b in zip(recs, recs[1:], strict=False):
            items.append(Item("table_split", numbers=_number(s, a, b)))
    return items


# --- controls and labels ---


def _controls(source: MarkupSource, reading: Reading) -> list[Item]:
    items: list[Item] = []
    hidden = [c for c in source.controls if c.hidden]
    paired = []
    for index, control in enumerate(c for c in source.controls if not c.hidden):
        if control.kind == "other" or control.state == "unknown":
            items.append(Item("control_unreadable", numbers=_number(index, control.order)))
        elif control.kind in ("checkbox", "radio"):
            paired.append((index, control))
    for position, (index, control) in enumerate(paired):
        where = _number(index, control.order)
        if position >= len(reading.boxes):
            items.append(Item("control_not_recognized", numbers=where))
            continue
        state = reading.boxes[position]
        if state not in STATES:
            items.append(Item("control_unreadable", numbers=where))
        elif state != control.state:
            items.append(Item("control_state_differs", numbers=where))
    if source.glyphs:
        items += _glyphs(source, reading)
    if hidden:
        items.append(Item("hidden_controls", numbers=_number(len(hidden), len(source.controls))))
    return items


def _glyphs(source: MarkupSource, reading: Reading) -> list[Item]:
    """A unit with a check box glyph whose text the reading holds without the glyph, as a text that is not a
    check box item (an item that is one carries the state in its label)."""
    items: list[Item] = []
    for unit in source.units:
        count = sum(1 for ch in unit.text if ch in GLYPHS)
        if not count:
            continue
        rest = _norm("".join(ch for ch in unit.text if ch not in GLYPHS))
        holding = [t for t in reading.texts if rest and _has(t, rest)]
        if not holding:
            continue  # the text itself is missing: ``text_agreement`` says so
        carried = any(t in reading.box_texts or sum(1 for ch in t if ch in GLYPHS) >= count for t in holding)
        if not carried:
            items.append(Item("box_glyph_lost", numbers=_number(unit.order)))
    return items


def _labels(pairs: list[Pair], reading: Reading) -> list[Item]:
    items: list[Item] = []
    for p in pairs:
        for rr, row in enumerate(p.rec.grid):
            if not row or row[0].text or not any(c.text for c in row[1:]):
                continue
            label = p.source_at(rr, 0)
            if label is not None and label.text:
                items.append(Item("value_without_label", numbers=_number(p.src.index, rr + p.dr)))
    items += [Item("value_without_label", numbers=_number(n)) for n in reading.unkeyed]
    return items


# --- text and headings ---


def _text(source: MarkupSource, reading: Reading) -> list[Item]:
    items: list[Item] = []
    units = source.units[:MAX_UNITS]
    words = {w for text in reading.texts for w in WORD.findall(text.casefold())}
    runs: Counter[str] = Counter(d for text in reading.texts for d in DIGITS.findall(text))
    for unit in units:
        mine = WORD.findall(unit.text.casefold())
        if mine and sum(1 for w in mine if w in words) * 2 < len(mine):
            items.append(Item("source_text_not_in_reading", numbers=_number(unit.order)))
        for run in DIGITS.findall(unit.text):
            if runs[run] > 0:
                runs[run] -= 1
            else:
                items.append(Item("number_not_in_reading", numbers=_number(unit.order)))
    have = sum(len(UNREADABLE.findall(t)) for t in reading.texts)
    had = sum(len(UNREADABLE.findall(u.text)) for u in source.units)
    if have > had:
        items.append(Item("unreadable_characters", numbers=_number(have, had)))
    if len(source.units) > MAX_UNITS:
        items.append(Item("units_not_read", numbers=_number(len(source.units), MAX_UNITS)))
    return items


def _headings(source: MarkupSource, reading: Reading) -> list[Item]:
    items: list[Item] = []
    known = {t for t, _ in reading.headings} | reading.sheets
    for h in source.headings:
        if h.text not in known:
            items.append(Item("heading_not_recognized", numbers=_number(h.order)))
    marked = {h.text for h in source.headings}
    plain = {u.text for u in source.units if u.kind not in CELL_UNITS} - marked
    cells = {u.text for u in source.units if u.kind in CELL_UNITS}
    for index, (text, _) in enumerate(reading.headings):
        if text in marked:
            continue
        if text in plain:
            items.append(Item("text_recognized_as_heading", numbers=_number(index)))
        elif text in cells:
            items.append(Item("heading_in_table", numbers=_number(index)))
    # the headings of both sides that are the same text, in order, and whether their levels move alike
    matched: list[tuple[int, int]] = []
    at = 0
    for s, h in enumerate(source.headings):
        for r in range(at, len(reading.headings)):
            if reading.headings[r][0] == h.text:
                matched.append((s, r))
                at = r + 1
                break
    for (s1, r1), (s2, r2) in zip(matched, matched[1:], strict=False):
        up = source.headings[s2].level - source.headings[s1].level
        down = reading.headings[r2][1] - reading.headings[r1][1]
        if up * down < 0:
            items.append(Item("heading_level_differs", numbers=_number(source.headings[s2].order)))
    return items


def check(source: MarkupSource, document: Any) -> list[Measurement]:
    """The nine base checks, in the order of 3.9."""
    reading = _read(document)
    pairs, unplaced = _pairs(source, reading)
    return [
        finish("table_text_coverage", VERSION, _coverage(pairs, unplaced)),
        finish("table_header", VERSION, _header(source, pairs)),
        finish("table_groups", VERSION, _groups(pairs)),
        finish("table_boundary", VERSION, _boundary(source, reading)),
        not_run("table_alignment", VERSION, "grid_from_source"),  # a markup cell has a position and no box
        finish("control_state", VERSION, _controls(source, reading)),
        finish("label_value", VERSION, _labels(pairs, reading)),
        finish("text_agreement", VERSION, _text(source, reading)),
        finish("heading_scope", VERSION, _headings(source, reading)),
    ]
