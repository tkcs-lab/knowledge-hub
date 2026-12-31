"""Evidence for headings (plan 163, 3.9): ``heading_scope``, version 1.

A heading is doubtful where it stands in the wrong place or says something other than a heading:

- ``heading_in_table``: the heading's line is inside the box of the words of a recognized table (a row of the
  table read as a heading);
- ``column_labels_as_heading``: the heading is the same text as a header row of a table of the page, or the
  first row of a table that has no header: a column label line that
  became a heading and so the scope of the block after it;
- ``heading_level_jump``: a heading that is more than one level deeper than the heading before it.

The tables are located by ``tables.analyse``, which matches the cells to the words of the original; a heading
that cannot be located gets no box. Items hold codes, pages, boxes and numbers; never the heading.
"""

from __future__ import annotations

from typing import Any

from kh_convert.evidence import Item, Measurement, finish
from kh_convert.evidence.source import Box, Source
from kh_convert.evidence.tables import analyse
from kh_convert.evidence.text import find_line, norm, read, union

VERSION = 1
TOLERANCE = 1.0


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
        box = find_line(page, heading.text) if page is not None and page.has_text_layer else None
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
    return finish(check, VERSION, items)


def check(source: Source, document: Any) -> list[Measurement]:
    return [heading_scope(source, document)]
