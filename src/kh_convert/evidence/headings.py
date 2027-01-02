"""Evidence for headings (plan 163, 3.9): ``heading_scope``, version 1.

A heading is doubtful where it stands in the wrong place or says something other than a heading:

- ``heading_in_table``: the heading's line is inside the box of the words of a recognized table (a row of the
  table read as a heading);
- ``column_labels_as_heading``: the heading is the same text as a header row of a table of the page, or the
  first row of a table that has no header: a column label line that
  became a heading and so the scope of the block after it;
- ``heading_level_jump``: a heading that is more than one level deeper than the heading before it;
- ``heading_in_columns``: the words of the heading's line stand apart by more than twice their height: column
  labels of a table that the reading did not recognize, read as one heading (a heading or a title);
- ``caption_in_heading_type``: the caption of a table is set in the font of the document's headings and not in
  the font of most words of the table's body: a heading line above the table read as its caption, so the
  table lost the scope that the heading gives it.

The tables are located by ``tables.analyse``, which matches the cells to the words of the original; a heading
that cannot be located gets no box. Items hold codes, pages, boxes and numbers; never the heading.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from kh_convert.evidence import Item, Measurement, finish
from kh_convert.evidence.source import Box, Source
from kh_convert.evidence.tables import analyse
from kh_convert.evidence.text import find_line, norm, read, union, words_of
from kh_convert.evidence.text import lines as text_lines

VERSION = 1
KINDS = ("pdf", "raster")
TOLERANCE = 1.0
COLUMN_GAP = 2.0  # word heights: a wider gap between two words of one line separates columns


def _label_rows(grid_cells: list[Any]) -> list[str]:
    """The texts of each header row (of the first row without a header), each joined in column order."""
    rows: dict[int, list[Any]] = {}
    for cell in grid_cells:
        rows.setdefault(cell.row, []).append(cell)
    header = sorted(r for r, cells in rows.items() if any(c.header for c in cells))
    first = [min(rows)] if rows and not header else []  # a table without a header: its first row
    return [
        " ".join(norm(c.text) for c in sorted(rows[r], key=lambda c: c.col) if c.text.strip()).strip()
        for r in [*header, *first]
    ]


def _inside(box: Box, region: Box) -> bool:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return (
        region[0] - TOLERANCE <= cx <= region[2] + TOLERANCE
        and region[1] - TOLERANCE <= cy <= region[3] + TOLERANCE
    )


def _line_words(source: Source, number: int, text: str) -> list[int]:
    """The word indexes of page ``number`` that read ``text`` as a run of words in one line, or none."""
    page = source.page(number)
    wanted = words_of(text)
    if page is None or not page.has_words or not wanted:
        return []
    for line in text_lines(page):
        tokens = [" ".join(words_of(page.words[i].text)) for i in line]
        for start in range(len(tokens) - len(wanted) + 1):
            if tokens[start : start + len(wanted)] == wanted:
                return line[start : start + len(wanted)]
    return []


def _headings(document: Any) -> list[tuple[str, int]]:
    """The text and page of every heading and title of the document."""
    from docling_core.types.doc import SectionHeaderItem, TitleItem

    return [
        (item.text, int(item.prov[0].page_no))
        for item, _ in document.iterate_items()
        if isinstance(item, SectionHeaderItem | TitleItem) and getattr(item, "prov", None)
    ]


def _in_columns(source: Source, number: int, text: str) -> Box | None:
    """The box of a heading line whose words stand in columns, or None."""
    found = _line_words(source, number, text)
    page = source.page(number)
    if len(found) < 2 or page is None:
        return None
    words = [page.words[i] for i in found]
    height = max(w.box[3] - w.box[1] for w in words)
    gaps = [b.box[0] - a.box[2] for a, b in zip(words, words[1:], strict=False)]
    if height > 0 and max(gaps) > COLUMN_GAP * height:
        return union([w.box for w in words])
    return None


def _captions_in_heading_type(source: Source, document: Any, headings: list[tuple[str, int]]) -> list[Item]:
    analysis = analyse(source, document)
    fonts: set[str] = set()
    for text, number in headings:
        page = source.page(number)
        if page is not None:
            fonts.update(page.words[i].font for i in _line_words(source, number, text) if page.words[i].font)
    items: list[Item] = []
    for view in analysis.tables:
        words = view.source.words
        caption = [
            i for (p, i), who in analysis.owner.items() if p == view.page and who == ("caption", view.index)
        ]
        # the type of the body: the font of most of its words (a header row read as data does not change it)
        body = Counter(words[i].font for c in view.cells.values() if not c.header for i in c.words)
        main = {body.most_common(1)[0][0]} if body else set()
        kinds = {words[i].font for i in caption}
        if caption and kinds and kinds <= fonts and not kinds & main:
            box = union([words[i].box for i in caption])
            items.append(Item("caption_in_heading_type", view.page, box, (float(view.index),)))
    return items


def heading_scope(source: Source, document: Any) -> Measurement:
    check = "heading_scope"
    reading = read(document)
    analysis = analyse(source, document)
    regions: dict[int, list[Box]] = {}
    for view in analysis.tables:
        boxes = [c.box for c in view.cells.values() if c.box is not None]
        if boxes:
            regions.setdefault(view.page, []).append(union(boxes))
    labels: dict[int, set[str]] = {}
    for grid in reading.grids:
        labels.setdefault(grid.page, set()).update(t for t in _label_rows(grid.cells) if t)
    items: list[Item] = []
    previous: int | None = None
    for heading in reading.headings:
        page = source.page(heading.page)
        box = find_line(page, heading.text) if page is not None and page.has_words else None
        text = " ".join(norm(heading.text).split())
        if previous is not None and heading.level > previous + 1:
            items.append(
                Item("heading_level_jump", heading.page, box, (float(previous), float(heading.level)))
            )
        previous = heading.level
        if text and text in labels.get(heading.page, set()):
            items.append(Item("column_labels_as_heading", heading.page, box))
        elif box is not None and any(_inside(box, region) for region in regions.get(heading.page, [])):
            items.append(Item("heading_in_table", heading.page, box))
    every = _headings(document)
    for text, number in every:
        spread = _in_columns(source, number, text)
        if spread is not None:
            items.append(Item("heading_in_columns", number, spread))
    items += _captions_in_heading_type(source, document, every)
    return finish(check, VERSION, items)


def check(source: Source, document: Any) -> list[Measurement]:
    return [heading_scope(source, document)]
