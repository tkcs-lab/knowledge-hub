"""Evidence for the derived text (plan 163, 3.9): the five ``derived_`` checks, each version 1.

They look at the stored Markdown, the chunk file and the embedding texts of one exact derivation and compare
them with the reading they were made from. They change nothing and they never compare with a guess.

The comparison reads the Markdown and the triplets back by itself. This module does not import ``derive``:
what the serializers write is described here again (the notice, the triplet ``row, heading = value``, the
pipe table), so a fault in ``derive`` cannot hide itself by being the yardstick.

- ``derived_tables``: each cell of a table of the reading (row label, column headings, value) is in the
  Markdown, in a chunk and in the embedding text of that chunk, under its row label and its headings.
  Items: ``markdown_cell_missing``, ``markdown_cell_other_heading``, ``chunk_cell_missing``,
  ``chunk_cell_other_heading``, ``embedding_cell_missing``, ``table_missing_in_markdown``.
- ``derived_headings``: the headings of a chunk are the headings of its place in the reading and its
  embedding text begins with them. Items: ``headings_differ``, ``embedding_not_headed``,
  ``chunk_place_unknown``.
- ``derived_unknown_header``: a table without recognized headings says so in the Markdown, in every chunk
  that holds a part of it and in its embedding text, and its first data row is nowhere presented as headings.
  Items: ``notice_missing_markdown``, ``notice_missing_chunk``, ``notice_missing_embedding``,
  ``first_row_as_headings``.
- ``derived_coverage``: every text of the reading is in the Markdown and in the chunks, nothing was cut and
  no embedding text is above the budget. The upstream triplet form leaves out the heading of the first
  column; that is ``first_column_heading_absent`` and is reported, not repaired. Items:
  ``text_not_in_markdown``, ``text_not_in_chunk``, ``embedding_lacks_text``, ``embedding_over_budget``,
  ``budget_unknown``, ``first_column_heading_absent``.
  The label and value texts of a key-value or form item are texts of the reading like any other: docling-core
  writes a comment for them, so the derivation writes them itself and a loss is a finding.
- ``derived_doubt``: each finding of the other checks that has a place lies on at least one chunk; a finding
  of a whole page or of the document (no box) is kept as it is. Item: ``finding_not_on_chunk``.

An item holds a code, a page, a box in points with the origin at the top left (the table, the text or the
chunk) and numbers; never a word of the document.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from kh_convert.evidence import Item, Measurement, finish

KINDS = ("pdf", "raster", "markup")
VERSION = 1
CHECKS = (
    "derived_tables",
    "derived_headings",
    "derived_unknown_header",
    "derived_coverage",
    "derived_doubt",
)
NOTICE = "(table without recognized column headings)"  # written again on purpose, see the module text
TOLERANCE = 1.0  # points around a chunk box
SEPARATOR = re.compile(r"^\|(\s*:?-+:?\s*\|)+\s*$")
CELL_SPLIT = re.compile(r"(?<!\\)\|")
LOOSE = re.compile(r"[\W_]+")

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Derived:
    """The stored derivation: the Markdown, the chunks, and the token budget when the caller named it."""

    markdown: str
    chunks: list[dict[str, Any]]
    budget: int | None = None


# --- text ------------------------------------------------------------------------------------------------


def _n(text: str) -> str:
    """Compared text: no tag escape of the stored form, NFKC, one space for any run of white space."""
    return " ".join(unicodedata.normalize("NFKC", text.replace("&lt;", "<")).split())


def _loose(text: str) -> str:
    """Words only: case folded, any run of other characters one space (for running text)."""
    return " ".join(
        LOOSE.sub(" ", unicodedata.normalize("NFKC", text.replace("&lt;", "<")).casefold()).split()
    )


def _cells(line: str) -> list[str]:
    body = line.strip()
    body = body[1:] if body.startswith("|") else body
    body = body[:-1] if body.endswith("|") and not body.endswith("\\|") else body
    return [_n(c.replace("\\|", "|")) for c in CELL_SPLIT.split(body)]


@dataclass
class _Pipe:
    header: list[str] | None
    rows: list[list[str]]
    before: str  # the last non-blank line before the table, compared form


def _pipes(text: str) -> list[_Pipe]:
    out: list[_Pipe] = []
    lines = text.splitlines()
    i, previous = 0, ""
    while i < len(lines):
        if not lines[i].lstrip().startswith("|"):
            if lines[i].strip():
                previous = _n(lines[i])
            i += 1
            continue
        j = i
        while j < len(lines) and lines[j].lstrip().startswith("|"):
            j += 1
        run = lines[i:j]
        heads = [k - 1 for k in range(1, len(run)) if SEPARATOR.match(run[k].strip())]
        if not heads or heads[0] > 0:  # rows of a table whose heading is in another chunk
            out.append(_Pipe(None, [_cells(x) for x in run[: heads[0] if heads else len(run)]], previous))
        for number, head in enumerate(heads):  # two tables may follow each other without a blank line
            end = heads[number + 1] if number + 1 < len(heads) else len(run)
            out.append(_Pipe(_cells(run[head]), [_cells(x) for x in run[head + 2 : end]], previous))
            previous = ""
        previous, i = "", j
    return out


def _heading_ok(header: str | None, parts: Sequence[str], unknown: bool) -> bool:
    """A pipe header cell holds the heading parts in order and nothing but separators besides."""
    if header is None:
        return False
    if unknown or not parts:
        return header == ""
    rest, at = header, 0
    for part in parts:
        found = rest.find(part, at)
        if found < 0:
            return False
        rest = rest[:found] + " " + rest[found + len(part) :]
        at = found + 1
    return not any(ch.isalnum() for ch in rest)


class _Index:
    """One text (a Markdown file, a chunk, an embedding text) read for pipe rows and triplets."""

    def __init__(self, text: str) -> None:
        self.norm = _n(text)
        self.loose = _loose(text)
        self.pipes = _pipes(text)
        self.rows: dict[tuple[str, int, str], list[str | None]] = {}
        self.labelled: set[tuple[str, str]] = set()  # (row label, text) of any column of a pipe row
        for pipe in self.pipes:
            for row in pipe.rows:
                for col, value in enumerate(row):
                    self.labelled.add((row[0], value))
                    self.rows.setdefault((row[0], col, value), []).append(
                        pipe.header[col] if pipe.header is not None and col < len(pipe.header) else None
                    )
        self.pieces = set(self.norm.split(". "))

    def piece(self, piece: str) -> bool:
        if piece in self.pieces:
            return True
        start = 0
        while (at := self.norm.find(piece, start)) >= 0:
            before_ok = at == 0 or self.norm[at - 1] == " "
            end = at + len(piece)
            after_ok = (
                self.norm[end:] in ("", ".") or self.norm[end] == " " or self.norm.startswith(". ", end)
            )
            if before_ok and after_ok:
                return True
            start = at + 1
        return False

    def cell(self, table: _Table, label: str, col: int, text: str, any_heading: bool = False) -> bool:
        """The cell under its row label and its headings, as a pipe row or as a triplet; with ``any_heading``
        the text under its row label in any column."""
        if table.ncols == 1:
            return text in self.norm
        if any_heading and (label, text) in self.labelled:
            return True
        for header in self.rows.get((label, col, text), ()):
            if _heading_ok(header, table.parts[col], table.unknown):
                return True
        if table.unknown:
            return self.piece(f"{label} = {text}".strip() if text else f"{label} =")
        heading = ".".join(table.parts[col])
        if not any_heading:
            return self.piece(_n(f"{label}, {heading} = {text}"))
        pattern = rf"(?:^| ){re.escape(label)}, [^=]*= {re.escape(text)}(?: |$)"
        return re.search(pattern, self.norm) is not None


# --- the reading -----------------------------------------------------------------------------------------


@dataclass
class _Table:
    index: int
    ref: str
    page: int | None
    box: Box | None
    ncols: int
    unknown: bool
    parts: list[list[str]]  # per column: the texts of its heading cells, top to bottom, without repeats
    rows: list[list[str]]  # data rows as the grid gives them (a spanned cell repeats)
    numbers: list[int]  # the grid row of each data row


@dataclass
class _Text:
    page: int
    box: Box | None
    text: str


@dataclass
class _Reading:
    tables: list[_Table] = field(default_factory=list)
    texts: list[_Text] = field(default_factory=list)
    places: dict[tuple[int, float, float, float, float], list[list[str]]] = field(default_factory=dict)
    boxes: dict[tuple[int, float, float, float, float], Box] = field(default_factory=dict)
    sizes: dict[int, tuple[float, float]] = field(default_factory=dict)


def _top_left(prov: Any, sizes: dict[int, tuple[float, float]]) -> Box | None:
    page = int(prov.page_no)
    height = sizes.get(page, (0.0, 0.0))[1]
    try:
        box = prov.bbox.to_top_left_origin(height)
    except Exception:  # noqa: BLE001 - an origin that cannot be turned over leaves the item without a box
        return None
    return (float(box.l), float(box.t), float(box.r), float(box.b))


def _key(prov: Any) -> tuple[int, float, float, float, float]:
    b = prov.bbox
    return (
        int(prov.page_no),
        round(float(b.l), 2),
        round(float(b.t), 2),
        round(float(b.r), 2),
        round(float(b.b), 2),
    )


def _union(boxes: list[Box]) -> Box | None:
    if not boxes:
        return None
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _table(document: Any, item: Any, index: int, reading: _Reading) -> _Table:
    data = item.data
    grid = data.grid
    header_rows = data._count_column_header_rows(grid) if data.num_rows and data.num_cols else 0  # noqa: SLF001
    ncols = int(data.num_cols)
    parts: list[list[str]] = []
    for col in range(ncols):
        seen: list[str] = []
        for row in range(header_rows):
            text = _n(grid[row][col].text) if col < len(grid[row]) else ""
            if text and (not seen or seen[-1] != text):
                seen.append(text)
        parts.append(seen)
    rows = [[_n(c.text) for c in grid[r]] for r in range(header_rows, len(grid))]
    provs = list(item.prov or [])
    page = int(provs[0].page_no) if provs else None
    box = _top_left(provs[0], reading.sizes) if provs else None
    return _Table(
        index, str(item.self_ref), page, box, ncols, header_rows == 0 and bool(ncols and data.num_rows),
        parts, rows, list(range(header_rows, len(grid))),
    )  # fmt: skip


def read(document: Any) -> _Reading:
    """Tables, texts and the heading scope of each place of a recognized document."""
    from docling_core.types.doc import (
        FormItem,
        KeyValueItem,
        SectionHeaderItem,
        TableItem,
        TextItem,
        TitleItem,
    )

    out = _Reading()
    for number, page in document.pages.items():
        out.sizes[int(number)] = (float(page.size.width), float(page.size.height))
    stack: dict[int, str] = {}
    seen: set[tuple[int, str]] = set()

    def text_of(item: Any, text: str) -> None:
        provs = list(getattr(item, "prov", None) or [])
        if not provs or not _n(text) or (int(provs[0].page_no), _n(text)) in seen:
            return
        seen.add((int(provs[0].page_no), _n(text)))
        out.texts.append(_Text(int(provs[0].page_no), _top_left(provs[0], out.sizes), text))

    tables = 0
    for item, _ in document.iterate_items():
        heading = isinstance(item, SectionHeaderItem | TitleItem)
        before = [stack[k] for k in sorted(stack)]
        if heading:
            level = int(item.level) if isinstance(item, SectionHeaderItem) else 0
            for k in [k for k in stack if k > level]:
                del stack[k]
            stack[level] = _n(item.text)
        after = [stack[k] for k in sorted(stack)]
        options = [after, before] if heading else [after]
        for prov in getattr(item, "prov", None) or []:
            out.places.setdefault(_key(prov), []).extend(options)
            box = _top_left(prov, out.sizes)
            if box is not None:
                out.boxes[_key(prov)] = box
        if isinstance(item, TableItem):
            out.tables.append(_table(document, item, tables, out))
            tables += 1
            for ref in item.captions:
                caption = ref.resolve(document)
                text_of(caption, caption.text)
        elif isinstance(item, TextItem):
            text_of(item, item.text)
        elif isinstance(item, KeyValueItem | FormItem):
            for cell in item.graph.cells:
                text_of(item, cell.text)
    return out


# --- shared helpers --------------------------------------------------------------------------------------


@dataclass
class _Chunk:
    number: int
    raw: dict[str, Any]
    text: _Index
    embed: _Index
    page: int | None
    box: Box | None  # the union of its boxes on its first page, top left origin


def _chunks(derived: Derived, reading: _Reading) -> list[_Chunk]:
    out: list[_Chunk] = []
    for number, raw in enumerate(derived.chunks):
        boxes = [b for b in raw.get("boxes") or [] if isinstance(b, list) and len(b) == 5]
        page = int(boxes[0][0]) if boxes else raw.get("page_from")
        on_page: list[Box] = []
        for b in boxes:
            if int(b[0]) != page:
                continue
            key = (
                int(b[0]),
                round(float(b[1]), 2),
                round(float(b[2]), 2),
                round(float(b[3]), 2),
                round(float(b[4]), 2),
            )
            on_page.append(reading.boxes.get(key) or (float(b[1]), float(b[2]), float(b[3]), float(b[4])))
        out.append(
            _Chunk(
                number, raw, _Index(str(raw.get("text", ""))), _Index(str(raw.get("embed_text", ""))),
                int(page) if isinstance(page, int) else None, _union(on_page),
            )
        )  # fmt: skip
    return out


def _holding(table: _Table, chunks: list[_Chunk]) -> list[_Chunk]:
    """The chunks that hold a part of ``table``: it is their table, or one of its filled cells is in them."""
    held = []
    for chunk in chunks:
        if chunk.raw.get("table") == table.ref or any(
            chunk.text.cell(table, row[0], col, row[col], any_heading=True)
            for row in table.rows
            for col in range(1, table.ncols)
            if row[col] and row[0]
        ):
            held.append(chunk)
    return held


def _cell_items(table: _Table) -> list[tuple[int, int, str, str]]:
    """``(grid row, column, row label, text)`` of each cell that a derived text must carry."""
    cells = []
    for number, row in zip(table.numbers, table.rows, strict=True):
        if table.ncols == 1:
            cells.append((number, 0, row[0], row[0])) if row[0] else None
            continue
        cells += [(number, col, row[0], row[col]) for col in range(1, min(table.ncols, len(row)))]
    return cells


def _item(reason: str, table: _Table, *numbers: float) -> Item:
    return Item(reason, table.page, table.box, (float(table.index), *numbers))


def _chunk_item(reason: str, chunk: _Chunk, *numbers: float) -> Item:
    return Item(reason, chunk.page, chunk.box, (float(chunk.number), *numbers))


# --- derived_tables --------------------------------------------------------------------------------------


def derived_tables(reading: _Reading, markdown: _Index, chunks: list[_Chunk]) -> Measurement:
    items: list[Item] = []
    usable = [t for t in reading.tables if t.rows and t.ncols]
    in_markdown = sum(1 for p in markdown.pipes if p.header is not None)
    if in_markdown < len(usable):
        items.append(Item("table_missing_in_markdown", None, None, (float(len(usable)), float(in_markdown))))
    for table in usable:
        for row, col, label, text in _cell_items(table):
            place = (float(row), float(col))
            if not markdown.cell(table, label, col, text):
                other = markdown.cell(table, label, col, text, any_heading=True)
                reason = "markdown_cell_other_heading" if other else "markdown_cell_missing"
                items.append(_item(reason, table, *place))
            found = [c for c in chunks if c.text.cell(table, label, col, text)]
            if not found:
                other = any(c.text.cell(table, label, col, text, any_heading=True) for c in chunks)
                reason = "chunk_cell_other_heading" if other else "chunk_cell_missing"
                items.append(_item(reason, table, *place))
            elif not any(c.embed.cell(table, label, col, text) for c in found):
                items.append(_item("embedding_cell_missing", table, *place))
    return finish("derived_tables", VERSION, items)


# --- derived_headings ------------------------------------------------------------------------------------


def _expected_headings(reading: _Reading, chunk: _Chunk) -> list[list[str]] | None:
    boxes = [b for b in chunk.raw.get("boxes") or [] if isinstance(b, list) and len(b) == 5]
    if not boxes:
        return None
    b = boxes[0]
    key = (
        int(b[0]),
        round(float(b[1]), 2),
        round(float(b[2]), 2),
        round(float(b[3]), 2),
        round(float(b[4]), 2),
    )
    return reading.places.get(key)


def derived_headings(reading: _Reading, chunks: list[_Chunk]) -> Measurement:
    items: list[Item] = []
    for chunk in chunks:
        expected = _expected_headings(reading, chunk)
        if expected is None:
            if chunk.raw.get("boxes"):
                items.append(_chunk_item("chunk_place_unknown", chunk))
            continue
        stored = [_n(str(h)) for h in chunk.raw.get("headings") or []]
        if stored not in expected:
            items.append(_chunk_item("headings_differ", chunk, float(len(stored)), float(len(expected[0]))))
            continue
        if stored and not chunk.embed.norm.startswith(_n("\n".join(stored))):
            items.append(_chunk_item("embedding_not_headed", chunk, float(len(stored))))
    return finish("derived_headings", VERSION, items)


# --- derived_unknown_header ------------------------------------------------------------------------------


def _claim(markdown: _Index, table: _Table) -> _Pipe | None:
    """The pipe table of the Markdown that carries the rows of ``table`` (the best fit, headings aside)."""
    best, best_score = None, 0
    for pipe in markdown.pipes:
        if pipe.header is None or len(pipe.header) != table.ncols:
            continue
        rows = {tuple(r) for r in pipe.rows}
        score = sum(1 for r in table.rows if tuple(r) in rows)
        if score > best_score:
            best, best_score = pipe, score
    return best


def derived_unknown_header(reading: _Reading, markdown: _Index, chunks: list[_Chunk]) -> Measurement:
    items: list[Item] = []
    for table in reading.tables:
        if not table.unknown or not table.rows:
            continue
        first = table.rows[0]
        pipe = _claim(markdown, table)
        if pipe is not None:
            if pipe.before != NOTICE:
                items.append(_item("notice_missing_markdown", table))
            if any(pipe.header or []) or pipe.header == first:
                items.append(_item("first_row_as_headings", table, float(table.numbers[0])))
        for chunk in _holding(table, chunks):
            if NOTICE not in chunk.text.norm:
                items.append(_chunk_item("notice_missing_chunk", chunk, float(table.index)))
            if NOTICE not in chunk.embed.norm:
                items.append(_chunk_item("notice_missing_embedding", chunk, float(table.index)))
            as_pipe = any(
                p.header is not None and len(p.header) == table.ncols and any(p.header)
                for p in chunk.text.pipes
            )
            as_triplet = table.ncols > 1 and any(
                value and f", {value} = " in chunk.text.norm for value in first[1:]
            )
            if as_pipe or as_triplet:
                items.append(_chunk_item("first_row_as_headings", chunk, float(table.index)))
    return finish("derived_unknown_header", VERSION, items)


# --- derived_coverage ------------------------------------------------------------------------------------


def derived_coverage(
    reading: _Reading, markdown: _Index, chunks: list[_Chunk], budget: int | None
) -> Measurement:
    items: list[Item] = []
    stored = " ".join(c.embed.loose for c in chunks)  # the embedding text holds the headings and the text
    for text in reading.texts:
        wanted = _loose(text.text)
        if wanted and wanted not in markdown.loose:
            items.append(Item("text_not_in_markdown", text.page, text.box))
        if wanted and wanted not in stored:
            items.append(Item("text_not_in_chunk", text.page, text.box))
    for chunk in chunks:
        if chunk.text.loose not in chunk.embed.loose:
            items.append(_chunk_item("embedding_lacks_text", chunk))
        tokens = chunk.raw.get("tokens")
        if budget is not None and isinstance(tokens, int) and tokens > budget:
            items.append(_chunk_item("embedding_over_budget", chunk, float(tokens), float(budget)))
    if budget is None:
        items.append(Item("budget_unknown"))
    for table in reading.tables:
        if table.ncols < 2 or not table.parts[0] or table.unknown:
            continue
        held = _holding(table, chunks)
        if held and not any(
            p.header is not None
            and len(p.header) == table.ncols
            and _heading_ok(p.header[0], table.parts[0], False)
            for chunk in held
            for p in chunk.text.pipes
        ):
            items.append(_item("first_column_heading_absent", table, float(table.ncols)))
    return finish("derived_coverage", VERSION, items)


# --- derived_doubt ---------------------------------------------------------------------------------------


def _overlaps(a: Box, b: Box) -> bool:
    return not (
        a[2] < b[0] - TOLERANCE
        or b[2] < a[0] - TOLERANCE
        or a[3] < b[1] - TOLERANCE
        or b[3] < a[1] - TOLERANCE
    )


def derived_doubt(
    reading: _Reading, chunks: list[_Chunk], findings: Sequence[Measurement], source: Any | None
) -> Measurement:
    items: list[Item] = []
    on_page: dict[int, list[Box]] = {}
    for chunk in chunks:
        for b in chunk.raw.get("boxes") or []:
            if not (isinstance(b, list) and len(b) == 5):
                continue
            key = (
                int(b[0]),
                round(float(b[1]), 2),
                round(float(b[2]), 2),
                round(float(b[3]), 2),
                round(float(b[4]), 2),
            )
            box = reading.boxes.get(key) or (float(b[1]), float(b[2]), float(b[3]), float(b[4]))
            on_page.setdefault(int(b[0]), []).append(box)
    for number, measurement in enumerate(findings):
        if measurement.check in CHECKS or measurement.status not in ("uncertain", "fail"):
            continue
        for at, item in enumerate(measurement.items):
            if item.page is None or item.box is None:
                continue  # a finding of the whole page or of the document
            box = _to_document(item.box, item.page, reading, source)
            if not any(_overlaps(box, c) for c in on_page.get(item.page, [])):
                items.append(Item("finding_not_on_chunk", item.page, item.box, (float(number), float(at))))
    return finish("derived_doubt", VERSION, items)


def _to_document(box: Box, page: int, reading: _Reading, source: Any | None) -> Box:
    """A box of the original in the coordinates of the recognized document (the page sizes may differ)."""
    size = reading.sizes.get(page)
    try:
        shown = source.page(page) if source is not None else None
    except Exception:  # noqa: BLE001 - a page that cannot be read leaves the box as it is
        shown = None
    if size is None or shown is None or not shown.width or not shown.height:
        return box
    sx, sy = size[0] / shown.width, size[1] / shown.height
    return (box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy)


# --- the module ------------------------------------------------------------------------------------------


def check(
    source: Any, document: Any, derived: Derived | None = None, findings: Sequence[Measurement] = ()
) -> list[Measurement]:
    """The five checks; ``findings`` are the measurements of the checks that ran before (for the last one)."""
    if derived is None:
        from kh_convert.evidence import not_run

        return [not_run(name, VERSION, "derived_parts_missing") for name in CHECKS]
    reading = read(document)
    markdown = _Index(derived.markdown)
    chunks = _chunks(derived, reading)
    return [
        derived_tables(reading, markdown, chunks),
        derived_headings(reading, chunks),
        derived_unknown_header(reading, markdown, chunks),
        derived_coverage(reading, markdown, chunks, derived.budget),
        derived_doubt(reading, chunks, findings, source),
    ]
