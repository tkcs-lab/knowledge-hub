# Plan #154: table values keep their row and column headings through to a search answer

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** Upgrade the hub, then the converter, then run `kh reprocess` as for any converter update. A search hit in a table then shows the column headings and the rows that match, and an empty cell stays empty. The Review page and the Processing tab name the pages whose tables are doubtful. `kh bench-processing` prints the same figures.

**Scope:** Search chunks of tables, tables that go on over a page, checkboxes drawn in PDF cells, the snippet of a hit, one new mark and its figures. Most stored Markdown stays byte for byte the same. No migration, setting, dependency, model or cloud call is added, and no component changes, so there is no architecture-model change. Not covered: a unit that stands only in prose, tables the converter does not find, drawn boxes in Office files and images. Every document is converted again.

**Security:** The converter draws pages of an untrusted PDF that hold tables and looks for box shapes. Pages, cells, shapes and time are capped, and a failure never fails the conversion. Figures hold counts and page numbers, never text.

**Performance:** Table chunks get shorter and fewer (figures in section 2). Reading boxes takes about 0.1 seconds for a page with a table. A table snippet can hold 1,200 characters instead of 400.

**Review focus:**
- Headings are taken over from the page before when position, columns and data agree, without a human look (section 3.2).
- A doubtful table only marks the extraction and does not hold it for review (section 3.5).
- A drawn box replaces the signs OCR read in its place (section 3.4).
- The chunker replaces private methods of the pinned Docling release (section 3.3).

## Goal

A person or a model that gets one table row from search can read it alone: which row, which heading, which unit and date in the headings, what is blank, what is selected. Where the file does not prove the headings, the text says so and nothing is invented. Issue: https://github.com/tkcs-lab/knowledge-hub/issues/154 (follow-up of #142, #144 and #145).

## Current state

Measured with the released converter image of 0.13.0 on synthetic PDFs, as text and as a scan (2026-12-28). The confidential originals of the issue were not seen; the owner checks them after the upgrade (section 4).

| Stage | Finding |
|---|---|
| Docling structure and stored Markdown | Right for prior and new amounts, annual and monthly fields, dates, merged headings (`Prior - Annual`), blanks, group rows, side groups, two lists, repeated headings; text and scan alike, apart from small OCR errors |
| Search chunks: **the main loss** | `src/kh_convert/chunks.py:22` uses Docling's default table text, `row, column = value` in one line. A blank becomes `Tax, Prior amount = .`, a row without a first cell `, Code = A11`, a group row `Group A, Class = `. The heading of the first column is lost and a long table is cut inside a value. The spec scenario "Table chunk keeps its header" is not met today |
| Continued table without headings | The first data row is taken as headings, in the Markdown and the chunks: `1210 = 1217` |
| Drawn checkbox | OCR invents `4`, `L]`, `&` or `Xx` |
| Hub normalisation | `src/knowledge_hub/processing/normalize.py:13` strips `<LOQ ... >` as a tag, over cells and rows: `\| Lead \| <LOQ \| 5 \|` above `\| Zinc \| 7 \| >10 \|` becomes `\| Lead \| 10 \|` |
| Search hit | `src/knowledge_hub/tools/search.py:119` shows the first 400 characters of the chunk, so a row far down is never shown |

The loss is therefore in this system, not only in the reasoning of a downstream model.

Before and after on the 15-page file of section 3.7, one run each on a 4-core container, released converter 0.3.0 against the code of section 3 (2026-12-28):

| | Text PDF: before | after | Scan: before | after |
|---|---|---|---|---|
| Seconds | 130 | 112 | 122 | 117 |
| Peak memory (MB) | 1,888 | 2,017 | 2,096 | 2,193 |
| Chunks | 20 | 20 | 21 | 20 |
| Characters in all chunks | 14,873 | 9,362 | 14,864 | 9,348 |
| Largest chunk (characters) | 1,428 | 1,131 | 1,439 | 1,131 |
| Stored Markdown (characters) | 13,208 | 12,662 | 13,252 | 12,706 |

This comparison was run before the last review fixes, on the file without the introduction of page 9; section 3.7 has the figures of the final code. The times differ by less than runs do, so only the sizes are a claim. No page is read by OCR that was not before. The self-test prints the "after" figures on every build.

`src/kh_convert/describe.py:392` exports the Markdown a second time when pictures are described, so any change of the export must reach it too. The contract is strict (`src/knowledge_hub/processing/contract.py:19`): the hub must know a field before the converter sends it.

Found and left alone: `worker._page_numbers` counts a page that holds only a table as a page without text, because a table item has no `text`. A PDF with more than 20% of such pages is held as degraded today. That is a separate defect.

## Design

The code below ran against the real models in the converter image; copy it, do not rewrite it. All of it passes the repository's ruff rules.

### 3.1 The pure table module

New `src/kh_convert/tables.py`, standard library only. A `View` is what a table shows: headings, body rows, group rows, state and marks. Several heading rows are joined with ` - `. A group row is one Docling labels as a row section or one cell over all columns; it is never guessed from blanks, because an unselected option looks the same.

```python
"""Tables of a converted document: which headings hold, and chunks of whole rows (plan 154; pure)."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

SEPARATOR = re.compile(r"^\|(?:\s*:?-+:?\s*\|)+$")
CONTEXT_CHARS = 200
NOTE_CARRIED = "[Table continued from page {page}; column headings repeated from there]"
NOTE_UNCLEAR = "[The first row of this table may be data, not column headings]"
_TAG_OPEN = re.compile(r"<(?=/?[A-Za-z])")
_DATE = re.compile(r"^(?:\d{4}[-./]\s?\d{1,2}[-./]\s?\d{1,2}\.?|\d{1,2}[-./]\d{1,2}[-./]\d{2,4})$")
_NUMBER = re.compile(r"^[-+(]?\s?(?:[$€£]\s?)?\d[\d\s.,']*\)?\s?(?:%|[A-Za-z]{2,3}|[$€£])?$")
_YEAR = re.compile(r"^(?:19|20)\d{2}\.?$")
_UNIT = re.compile(r"^[$€£]|(?:[A-Za-z]{2,3}|[%$€£])$")


def escape_tags(text: str) -> str:
    """A tag opener written as ``&lt;``, or the hub would strip it with all that follows up to a ``>``."""
    return _TAG_OPEN.sub("&lt;", text)


def escape(cell: str) -> str:
    """A cell as Markdown table text; a tag opener is escaped, or the hub would strip it with what follows."""
    return escape_tags(" ".join(cell.split("\n")).replace("|", "&#124;"))


def kind(cell: str) -> str:
    text = " ".join(cell.split())
    if not text:
        return "blank"
    if _YEAR.match(text):
        return "year"
    if _DATE.match(text):
        return "date"
    return "number" if _NUMBER.match(text) else "text"


def column_kinds(rows: list[list[str]]) -> list[str]:
    """Per column the kind that at least 4 of 5 filled cells share (2 filled cells or more), else ''."""
    out = []
    for column in zip(*rows, strict=True):
        kinds = [k for k in map(kind, column) if k != "blank"]
        best = max(sorted(set(kinds)), key=kinds.count) if len(kinds) >= 2 else ""
        out.append(best if best and kinds.count(best) * 5 >= len(kinds) * 4 else "")
    return out


def looks_like_data(first: list[str], body: list[list[str]]) -> bool:
    """Whether a heading row has the numbers and dates of the columns below it."""
    if [c.strip().rstrip(".") for c in first] == [str(i) for i in range(1, len(first) + 1)]:
        return False  # a row of column numbers
    same = 0
    for cell, column, below in zip(first, column_kinds(body), zip(*body, strict=True), strict=True):
        if column in ("number", "date"):
            own = kind(cell)
            if own == column:
                unit = _unit(cell)
                if unit and unit not in map(_unit, below):
                    return False  # "10 kV" over plain numbers is a heading
                same += 1
            elif own != "blank":
                return False
    return same > 0


def _unit(cell: str) -> str:
    found = _UNIT.search(cell.strip())
    return found.group().casefold() if found else ""


def compatible(above: list[list[str]], below: list[list[str]]) -> bool:
    if not above:
        return True
    return all(
        a == b or not a or not b for a, b in zip(column_kinds(above), column_kinds(below), strict=True)
    )


@dataclass
class View:
    """What a table shows. ``rows`` are the body rows and ``sections`` the indexes of its group rows."""

    ref: str
    page: int | None
    headings: list[str]
    rows: list[list[str]]
    sections: set[int] = field(default_factory=set)
    first_row: int = 1  # the grid row of rows[0]
    state: str = "marked"  # marked | carried | unclear | empty
    carried_from: int | None = None
    group: list[str] | None = None  # the group row still open on the page before
    marks: dict[tuple[int, int], str] = field(default_factory=dict)  # grid (row, column) to its text

    @property
    def note(self) -> str:
        if self.state == "carried":
            return NOTE_CARRIED.format(page=self.carried_from)
        return NOTE_UNCLEAR if self.state == "unclear" else ""


def _same(a: list[str], b: list[str]) -> bool:
    return [c.casefold().split() for c in a] == [c.casefold().split() for c in b]


def continued(view: View, before: View) -> View:
    """``view`` as the continuation of ``before``, whose place and columns it shares (plan 154, 3.2)."""
    if _same(view.headings, before.headings):
        if before.state != "unclear":
            view.group = _open_group(before)
        return view
    if view.first_row > 1:
        return view  # several heading rows: a table of its own
    if view.first_row == 0 or not view.rows or before.state == "unclear":
        view.state = "unclear"
        return view
    rows = [view.headings, *view.rows]
    if not (looks_like_data(view.headings, view.rows) and compatible(before.rows, rows)):
        view.state = "unclear"
        return view
    sections = {s + 1 for s in view.sections}
    out = View(view.ref, view.page, before.headings, rows, sections, 0, "carried", before.page)
    out.group = _open_group(before)
    return out


def _open_group(view: View) -> list[str] | None:
    return view.rows[max(view.sections)] if view.sections else view.group


def line(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def render(headings: list[str], rows: list[list[str]]) -> str:
    return "\n".join([line(headings), line(["-"] * len(headings)), *map(line, rows)])


def parse(text: str) -> tuple[str, list[str], list[list[str]], str] | None:
    """(text before, headings, rows, text after) of the first Markdown table; None without one."""
    lines = text.split("\n")
    at = next(
        (
            i
            for i in range(1, len(lines))
            if SEPARATOR.match(lines[i].strip()) and lines[i - 1].startswith("|")
        ),
        None,
    )
    if at is None:
        return None
    end = at + 1
    while end < len(lines) and lines[end].startswith("|"):
        end += 1

    def cells(row: str) -> list[str]:
        return [c.strip() for c in row.strip()[1:-1].split("|")]

    table = [cells(lines[at - 1]), *map(cells, lines[at + 1 : end])]
    return "\n".join(lines[: at - 1]).strip(), table[0], table[1:], "\n".join(lines[end:]).strip()


def rewritten(text: str, view: View) -> str:
    """The Markdown of one table with the view's headings, marks and note; the same when none applies."""
    found = parse(text)
    if found is None:
        return text
    before, headings, rows, after = found
    if view.state == "carried":
        rows, headings = [headings, *rows], view.headings
    for (row, column), mark in view.marks.items():
        if 0 <= row - view.first_row < len(rows) and column < len(headings):
            rows[row - view.first_row][column] = mark
    safe = [[escape_tags(c) for c in r] for r in [headings, *rows]]
    if not view.note and not view.marks and safe == [headings, *rows]:
        return text
    return "\n\n".join(t for t in (before, view.note, render(safe[0], safe[1:]), after) if t)


def _short(text: str) -> str:
    return text if len(text) <= CONTEXT_CHARS else text[:CONTEXT_CHARS].rstrip() + "…"


def _words(text: str) -> list[str]:
    return [w[i : i + CONTEXT_CHARS] for w in text.split() for i in range(0, len(w), CONTEXT_CHARS)]


def _plain(text: str, count: Callable[[str], int], budget: int) -> list[str]:
    """A text as pieces within the budget, no word lost."""
    pieces: list[str] = []
    part: list[str] = []
    for word in _words(text):
        if part and count(" ".join([*part, word])) > budget:
            pieces.append(" ".join(part))
            part = []
        part.append(word)
    return [*pieces, " ".join(part)] if part else pieces


def _fitted(cells: list[str], count: Callable[[str], int], room: int) -> tuple[list[str], int]:
    """The cells cut to the longest length (8 to CONTEXT_CHARS) at which their line fits ``room``."""
    cap = CONTEXT_CHARS
    while True:
        short = [c if len(c) <= cap else c[:cap].rstrip() + "…" for c in cells]
        if cap <= 8 or count(line(short)) <= room:
            return short, cap
        cap //= 2


def pack(view: View, before: str, count: Callable[[str], int], budget: int) -> list[str]:
    """Chunk texts of whole rows. Each starts with the context, the note and the headings, and repeats the
    group row (and, for a row without a first cell, the row that names it) of its first row."""
    width = len(view.headings)
    lead = "\n\n".join(t for t in (_short(before), view.note) if t)
    lost: list[str] = []  # text a head shows cut, written out once in pieces of its own
    if len(before) > CONTEXT_CHARS:
        lost.extend(_plain(before, count, budget))

    def head(columns: list[int]) -> str:
        headings, _ = _fitted([view.headings[c] for c in columns], count, budget // 2)
        return (lead + "\n\n" if lead else "") + render(headings, []) + "\n"

    def fits(columns: list[int]) -> bool:
        base = count(head(columns))
        costs = sorted(count(line([r[c] for c in columns])) for r in view.rows) or [0]
        return base * 2 <= budget and base + costs[(len(costs) - 1) * 4 // 5] <= budget

    every = list(range(width))
    parts = [every]
    if width > 2 and not fits(every):
        parts, column = [], 1
        while column < width:
            columns = [0, column]
            column += 1
            while column < width and fits([*columns, column]):
                columns.append(column)
                column += 1
            parts.append(columns)
    cut: list[str] = []
    for columns in parts:
        shown, _ = _fitted([view.headings[c] for c in columns], count, budget // 2)
        cut.extend(
            view.headings[c] for c, text in zip(columns, shown, strict=True) if text != view.headings[c]
        )
    if cut:
        lost.extend(_plain(" | ".join(dict.fromkeys(cut)), count, budget))
    rows = [text for columns in parts for text in _pieces(view, columns, head(columns), count, budget)]
    return [*lost, *rows]


def _context(view: View, i: int) -> list[list[str]]:
    if i in view.sections:
        return []
    group = max((s for s in view.sections if s < i), default=-1)
    out = [view.rows[group]] if group >= 0 else [view.group] if view.group else []
    if not view.rows[i][0]:
        named = next((k for k in range(i - 1, group, -1) if view.rows[k][0]), None)
        if named is not None:
            out.append(view.rows[named])
    return out


def _pieces(view: View, columns: list[int], head: str, count: Callable[[str], int], budget: int) -> list[str]:
    texts = [line([r[c] for c in columns]) for r in view.rows]
    costs = [count(t + "\n") for t in texts]
    base = count(head)
    if not texts:
        return [head.rstrip()]
    pieces: list[str] = []
    current: list[str] = []
    used = base
    i = 0
    while i < len(texts):
        end = (
            i + 1
        )  # rows that stay together: a group row with the next row, a named row with its nameless ones
        while end < len(texts) and (
            end - 1 in view.sections or (not view.rows[end][0] and end not in view.sections)
        ):
            end += 1
        if current and used + sum(costs[i:end]) > budget:
            pieces.append(head + "\n".join(current))
            current, used = [], base
        for k in range(i, end):
            if current and used + costs[k] > budget:
                pieces.append(head + "\n".join(current))
                current, used = [], base
            if not current:
                for row in _context(view, k):
                    text = line([_short(row[c]) for c in columns])
                    if used + count(text + "\n") + costs[k] <= budget:
                        current.append(text)
                        used += count(text + "\n")
            if used + costs[k] > budget:
                room = max(budget - used, budget // 4)
                for part in _split([view.rows[k][c] for c in columns], count, room):
                    pieces.append(head + "\n".join([*current, line(part)]))
                current, used = [], base
            else:
                current.append(texts[k])
                used += costs[k]
        i = end
    if current:
        pieces.append(head + "\n".join(current))
    return pieces


def _split(cells: list[str], count: Callable[[str], int], room: int) -> list[list[str]]:
    """One row that is too long as several: each cut cell goes on in turn, no word is lost."""
    short, cap = _fitted(cells, count, room * 3 // 4)
    long = [i for i, c in enumerate(cells) if len(c) > cap]
    long = long or [max(range(len(cells)), key=lambda i: len(cells[i]))]
    out: list[list[str]] = []
    for i in long:

        def row(part: list[str], at: int = i) -> list[str]:
            return [*short[:at], " ".join(part), *short[at + 1 :]]

        part: list[str] = []
        for word in _words(cells[i]):
            if part and count(line(row([*part, word])) + "\n") > room:
                out.append(row(part))
                part = []
            part.append(word)
        out.append(row(part))
    return out
```

- `pack` puts whole rows into chunks. A table is cut by columns only when its headings take more than half of the room or the row at the 80th percentile does not fit; each part repeats the first column. One long row goes on in the next chunk and loses no word.
- A heading row may take half of the chunk; longer headings, and text before a table over 200 characters, are cut in each chunk and written out once in pieces of their own, so no word is lost; a chunk can be over a small budget by the headings it must carry.
- `escape` writes a tag opener as `&lt;`, so the hub's normalisation leaves `<LOQ` alone. Docling does not escape the text of a chunk, so `map_chunk` does it for the whole chunk (3.3): an introduction with `<LOQ` above a `>10` cell would otherwise lose everything between them. The hub's rule is not changed: it is a security rule for all text.
- Rejected: Docling's Markdown table text through its public option (no group rows, a row cut by columns loses its name, false headings stay); a sentence for each row (longer, and blanks have to be put in words).

### 3.2 Continued tables

`tables.continued` runs only when `_follows` (3.3) holds, also for a lower table of one row: the table before is the last item of page p, this one is the first of page p+1, both have the same number of columns, and their left and right edges differ by at most 3% of the page width. Headers and footers of the page are not items of the body.

| First row of the lower table | Result |
|---|---|
| Equal to the headings above | `marked`; an open group row above stays in force unless the table above is doubtful |
| Several heading rows | unchanged: a table of its own |
| No heading row, a lower table of one row only, or a doubtful table above | `unclear`, so doubt goes on from page to page |
| Numbers or dates where the columns below hold them, and column kinds that fit the table above | `carried`: headings from above, the row becomes data, note `[Table continued from page 12; column headings repeated from there]` |
| Anything else | `unclear`: the text stays, note `[The first row of this table may be data, not column headings]` |

A table above that has headings and no rows does not speak against the column kinds. A table that does not follow another one but whose first row looks like data is `unclear` too. The rules run for PDF and image files only; Office files and HTML have no pages to continue on. A number with a unit that the column below never has is not evidence, so headings such as `10 kV` stay. Headings that are plain numbers (`18`, `65`) can get the note on a single page, or be read as data right under a page break (section 4).

Rejected: blanking doubtful headings (it would destroy real headings such as `10 kV`), and guessing continuation from equal words.

### 3.3 The Docling side

New `src/kh_convert/table_chunks.py`. The Docling document is read and never changed, so the stored `document.json.gz` stays Docling's raw result with every cell's row and column, for diagnosis; the chunk's `table` field names the table in it. The chunk gets no row range: nothing would read it.

```python
"""The Docling side of plan 154: table views of a document, its Markdown and a chunker that keeps rows whole.

docling_core is imported only inside functions. The document is read, never changed.
"""

from __future__ import annotations

from typing import Any

from kh_convert import tables
from kh_convert.tables import View

PAGED = frozenset({"application/pdf", "image/png", "image/jpeg", "image/tiff"})
EDGE = 0.03  # of the page width
# The private methods of docling-core 2.110.0 the chunker replaces or calls; the self-test checks them.
HOOKS = (
    "_split_by_doc_items",
    "_split_using_plain_text",
    "_merge_chunks_with_matching_metadata",
    "_doc_chunk_length",
)


def _view(item: Any, header_rows: int) -> View:
    page = int(item.prov[0].page_no) if item.prov else None
    grid = item.data.grid
    if not grid or not grid[0]:
        return View(item.self_ref, page, [], [], state="empty")
    width = len(grid[0])
    first = header_rows
    headings = []
    for column in range(width):
        parts = [
            tables.escape(grid[r][column].text or "")
            for r in range(first)
            if grid[r][column].start_row_offset_idx == r
        ]
        headings.append(" - ".join(p for p in parts if p))
    sections = {
        c.start_row_offset_idx - first
        for c in item.data.table_cells
        if c.start_row_offset_idx >= first and (c.row_section or (c.col_span == width > 1))
    }
    rows = [[tables.escape(c.text or "") for c in row] for row in grid[first:]]
    return View(item.self_ref, page, headings, rows, sections, first)


def _follows(above: Any, below: Any, on_page: dict[int, list[str]], document: Any) -> bool:
    """Whether ``below`` opens the page after the one ``above`` closes, with the same columns and edges."""
    if not above.prov or not below.prov:
        return False
    page, after = above.prov[-1].page_no, below.prov[0].page_no
    if after != page + 1 or above.data.num_cols != below.data.num_cols:
        return False
    if on_page[page][-1] != above.self_ref or on_page[after][0] != below.self_ref:
        return False
    a, b, room = above.prov[-1].bbox, below.prov[0].bbox, EDGE * document.pages[after].size.width
    return abs(a.l - b.l) <= room and abs(a.r - b.r) <= room


def build_views(document: Any, content_type: str) -> dict[str, View]:
    from docling_core.transforms.serializer.markdown import _count_header_rows
    from docling_core.types.doc import TableItem

    on_page: dict[int, list[str]] = {}
    found = []
    for item, _level in document.iterate_items():
        for number in dict.fromkeys(p.page_no for p in getattr(item, "prov", None) or []):
            on_page.setdefault(number, []).append(item.self_ref)
        if isinstance(item, TableItem):
            found.append(item)
    views: dict[str, View] = {}
    above = None
    for item in found:
        view = _view(item, _count_header_rows(item) if item.data.grid else 0)
        if content_type in PAGED and view.state == "marked":
            if above is not None and _follows(above, item, on_page, document):
                view = tables.continued(view, views[above.self_ref])
            elif (
                view.first_row == 1
                and len(view.rows) >= 2
                and tables.looks_like_data(view.headings, view.rows)
            ):
                view.state = "unclear"
        views[item.self_ref] = view
        above = item if view.state != "empty" else None
    return views


def _table_serializer(views: dict[str, View]) -> Any:
    from docling_core.transforms.serializer.common import create_ser_result
    from docling_core.transforms.serializer.markdown import MarkdownTableSerializer

    class Tables(MarkdownTableSerializer):
        def serialize(self, *, item: Any, doc_serializer: Any, doc: Any, **kwargs: Any) -> Any:
            done = super().serialize(item=item, doc_serializer=doc_serializer, doc=doc, **kwargs)
            view = views.get(item.self_ref)
            if view is None or view.state == "empty" or kwargs.get("_nested_in_table"):
                return done
            text = tables.rewritten(done.text, view)
            return done if text == done.text else create_ser_result(text=text, span_source=[done])

    return Tables()


def export_markdown(document: Any, views: dict[str, View]) -> str:
    """``document.export_to_markdown()`` with the tables of ``views``; the same bytes when none changes."""
    from docling_core.transforms.serializer.markdown import MarkdownDocSerializer, MarkdownParams
    from docling_core.types.doc.document import DEFAULT_CONTENT_LAYERS, DOCUMENT_TOKENS_EXPORT_LABELS

    params = MarkdownParams(labels=DOCUMENT_TOKENS_EXPORT_LABELS, layers=DEFAULT_CONTENT_LAYERS)
    return (
        MarkdownDocSerializer(doc=document, table_serializer=_table_serializer(views), params=params)
        .serialize()
        .text
    )


def _table_ref(chunk: Any) -> str | None:
    for item in chunk.meta.doc_items:
        if str(getattr(item.label, "value", item.label)) == "table":
            return str(item.self_ref)
    return None


def make_chunker(tokenizer: Any, views: dict[str, View]) -> Any:
    from docling_core.transforms.chunker.doc_chunk import DocChunk
    from docling_core.transforms.chunker.hierarchical_chunker import (
        ChunkingDocSerializer,
        ChunkingSerializerProvider,
    )
    from docling_core.transforms.chunker.hybrid_chunker import HybridChunker

    class Provider(ChunkingSerializerProvider):
        def get_serializer(self, doc: Any) -> Any:
            return ChunkingDocSerializer(doc=doc, table_serializer=_table_serializer(views))

    class RowChunker(HybridChunker):
        def _split_by_doc_items(self, doc_chunk: Any, doc_serializer: Any) -> list[Any]:
            view = views.get(_table_ref(doc_chunk) or "")
            found = tables.parse(doc_chunk.text) if view and view.state != "empty" else None
            if view is None or found is None:
                return super()._split_by_doc_items(doc_chunk, doc_serializer=doc_serializer)
            before, headings, rows, after = found
            if view.note:
                before = before.replace(view.note, "").strip()
            shown = View(
                view.ref,
                view.page,
                headings,
                rows,
                view.sections,
                view.first_row,
                view.state,
                view.carried_from,
                view.group,
            )
            room = max(self.max_tokens - self._doc_chunk_length(doc_chunk).other_len, 64)
            texts = tables.pack(shown, before, self.tokenizer.count_tokens, room)
            texts += [after] if after else []
            return [DocChunk(text=t, meta=doc_chunk.meta) for t in texts]

        def _split_using_plain_text(self, doc_chunk: Any, doc_serializer: Any) -> list[Any]:
            if _table_ref(doc_chunk) in views and tables.parse(doc_chunk.text):
                return [doc_chunk]
            return super()._split_using_plain_text(doc_chunk, doc_serializer=doc_serializer)

        def _merge_chunks_with_matching_metadata(self, chunks: list[Any]) -> list[Any]:
            """Merge as Docling does, with at most one table piece per chunk, its introduction beside it."""
            runs: list[list[Any]] = []
            has_table, headings = False, None
            for chunk in chunks:
                table = _table_ref(chunk) is not None
                if not runs or chunk.meta.headings != headings:
                    runs.append([])
                    has_table, headings = False, chunk.meta.headings
                elif table and has_table:
                    intro = [runs[-1].pop()] if _table_ref(runs[-1][-1]) is None else []
                    runs.append(intro)
                    has_table = False
                runs[-1].append(chunk)
                has_table = has_table or table
            merge = super()._merge_chunks_with_matching_metadata
            return [merged for run in runs for merged in merge(run)]

    return RowChunker(
        tokenizer=tokenizer, merge_peers=True, repeat_table_header=True, serializer_provider=Provider()
    )


def figures(views: dict[str, View], marks: dict[str, int]) -> dict[str, Any] | None:
    """The ``tables`` object of the contract: counts and page numbers only; None when nothing is counted."""
    carried = [v for v in views.values() if v.state == "carried"]
    unclear = [
        v
        for v in views.values()
        if v.state in ("unclear", "empty") or any("unclear" in m for m in v.marks.values())
    ]
    counts = {
        "carried": len(carried),
        "unclear": len(unclear),
        "marks": 0,
        "unclear_marks": 0,
        "skipped": 0,
        "failures": 0,
        **marks,
    }
    if not any(counts.values()):
        return None
    return {
        **counts,
        "carried_pages": sorted({v.page for v in carried if v.page}),
        "unclear_pages": sorted({v.page for v in unclear if v.page}),
    }
```

Changes in existing files:

- `chunks.py`: import `from kh_convert import table_chunks` and `from kh_convert.tables import View`. `make_chunker(artifacts_path, max_tokens, views: dict[str, View] | None = None)` ends with `return table_chunks.make_chunker(tokenizer, views or {})` and no longer imports `HybridChunker`. `chunk_document(document, artifacts_path, max_tokens, views: dict[str, View] | None = None)` passes `views` on. `map_chunk` passes `text`, `embed_text` and every heading through `tables.escape_tags`; `chunks.py` imports `tables` too.
- `worker.py`, in `convert`: replace `markdown = document.export_to_markdown()` by `views = table_chunks.build_views(document, content_type)` and `markdown = table_chunks.export_markdown(document, views)`; pass `views` to `chunk_document` and to `_described` (new last parameter `views: dict[str, Any]`). After the `text_repair` lines: `figures = table_chunks.figures(views, marks)` and, when it is not None, `answer["tables"] = figures`. `marks` is `{}` until 3.4 sets it.
- `describe.py`: `describe_document` gets the last keyword `export: Callable[[Any], str] = lambda document: document.export_to_markdown()` and uses `export(document)` where it exports today. `_described` passes `export=lambda d: table_chunks.export_markdown(d, views)`. `_ai_chunk` passes its `embed_text` and headings through `tables.escape_tags` too, so a section holds native and picture chunks alike.
- `__init__.py`: version `0.4.0`.

The heading rows of a table are the ones Docling's Markdown uses (`_count_header_rows`), which can be none; marks and group rows then land in the right row. `HOOKS` and that function are the private Docling names in use. docling-core is pinned; the self-test fails when one is gone, and its row checks fail when one is no longer called.

### 3.4 Drawn checkboxes

New `src/kh_convert/table_marks.py`. numpy, scipy and pypdfium2 are already pinned in the converter image (`convert/requirements.txt`).

```python
"""Drawn checkboxes in the table cells of a PDF, read from the page picture (plan 154, 3.4)."""

from __future__ import annotations

import logging
import time
from typing import Any

from kh_convert.tables import View, escape

log = logging.getLogger(__name__)

SCALE = 3.0  # pixels per point
MARGIN = 4.0  # points around a cell
MAX_PAGES = 100
MAX_SECONDS = 30.0
MAX_CELLS = 5000
MAX_SHAPES = 200
MAX_SIDE = 2000  # points of a page
SELECTED, EMPTY, UNCLEAR = "[x]", "[ ]", "[unclear mark]"


def frame(ink: Any) -> str | None:
    """The mark in a black-and-white cell picture: the text of the one closed square, None without a square.

    Shapes that touch the edge of the picture are rules of the table or a neighbour's text.
    """
    import numpy as np
    from scipy import ndimage

    labels, shapes = ndimage.label(ink, structure=np.ones((3, 3)))
    if shapes > MAX_SHAPES:
        return None
    found = []
    for rows, columns in ndimage.find_objects(labels):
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
        found.append(SELECTED if filled >= 0.08 else EMPTY if filled <= 0.01 else UNCLEAR)
    if not found:
        return None
    return found[0] if len(found) == 1 else UNCLEAR


def settle(mark: str, text: str, has_layer: bool) -> str:
    """The cell's text for a drawn box: OCR signs give way to the mark, unless the box may hold a number."""
    text = " ".join(text.split())
    if any(ch.isdigit() for ch in text) and not has_layer:
        mark = UNCLEAR
    words = sum(ch.isalpha() and ch.casefold() != "x" for ch in text) >= 2  # "Yes" stays beside its box
    return f"{escape(text)} {mark}" if text and (words or mark == UNCLEAR) else mark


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


def _table(item: Any, view: View, page: Any, budget: list[int]) -> None:
    import numpy as np

    height = page.get_height()
    cells = [
        c.model_copy(update={"bbox": c.bbox.to_top_left_origin(height) if c.bbox else None})
        for c in item.data.table_cells
    ]
    columns = _spans(cells, item.data.num_cols, "col")
    rows = _spans(cells, item.data.num_rows, "row")
    by_place = {(c.start_row_offset_idx, c.start_col_offset_idx): c for c in cells}
    text_page = page.get_textpage()
    area = item.prov[0].bbox.to_top_left_origin(height)
    has_layer = bool(
        text_page.get_text_bounded(
            left=area.l, bottom=height - area.b, right=area.r, top=height - area.t
        ).strip()
    )
    ink = None
    for row in range(view.first_row, item.data.num_rows):
        for column in range(item.data.num_cols):
            cell = by_place.get((row, column))
            text = "".join((cell.text or "").split()) if cell else ""
            across, down = columns[column], rows[row]
            covered = cell is None and item.data.grid[row][column].text
            if covered or len(text) > 3 or across is None or down is None or budget[0] <= 0:
                continue
            budget[0] -= 1
            left, right, top, bottom = *across, *down
            if cell is not None and cell.bbox is not None:
                left, right, top, bottom = cell.bbox.l, cell.bbox.r, cell.bbox.t, cell.bbox.b
            typed = (
                has_layer
                and text_page.get_text_bounded(
                    left=left, bottom=height - bottom, right=right, top=height - top
                ).strip()
            )
            if typed:
                continue  # the file itself says what the cell holds
            if ink is None:
                ink = np.asarray(page.render(scale=SCALE).to_pil().convert("L")) < 128
            window = ink[
                max(0, int((top - MARGIN) * SCALE)) : int((bottom + MARGIN) * SCALE),
                max(0, int((left - MARGIN) * SCALE)) : int((right + MARGIN) * SCALE),
            ]
            mark = frame(window) if window.size else None
            if mark is None:
                continue
            view.marks[(row, column)] = settle(mark, cell.text if cell else "", has_layer)


def read_marks(data: bytes, document: Any, views: dict[str, View]) -> dict[str, int]:
    """Fill ``View.marks`` from the pages of a PDF; a failure or a limit never fails the conversion."""
    import pypdfium2
    from docling_core.types.doc import TableItem

    counts = {"marks": 0, "unclear_marks": 0, "skipped": 0, "failures": 0}
    items = [i for i, _ in document.iterate_items() if isinstance(i, TableItem) and views[i.self_ref].rows]
    if not items:
        return counts
    try:
        pdf = pypdfium2.PdfDocument(data)
    except Exception as exc:
        log.warning("table marks were not read: %s", type(exc).__name__)
        return {**counts, "failures": 1}
    started, pages, budget = time.monotonic(), set(), [MAX_CELLS]
    try:
        for item in items:
            numbers = {p.page_no for p in item.prov}
            if (
                len(numbers) != 1
                or len(pages | numbers) > MAX_PAGES
                or time.monotonic() - started > MAX_SECONDS
                or budget[0] <= 0
            ):
                counts["skipped"] += 1
                continue
            pages |= numbers
            page = None
            try:
                page = pdf[numbers.pop() - 1]
                if page.get_rotation() or max(page.get_size()) > MAX_SIDE:
                    counts["skipped"] += 1
                else:
                    _table(item, views[item.self_ref], page, budget)
            except Exception as exc:
                views[item.self_ref].marks.clear()
                counts["failures"] += 1
                log.warning("a table's marks were not read: %s", type(exc).__name__)  # never its text
            finally:
                if page is not None:
                    page.close()
    finally:
        pdf.close()
    for view in views.values():
        for mark in view.marks.values():
            counts["unclear_marks" if UNCLEAR in mark else "marks"] += 1
    return counts
```

In `worker.convert`, between `build_views` and `export_markdown`: `marks = table_marks.read_marks(data, document, views) if content_type == "application/pdf" else {}`.

A shape counts only when it is closed on four sides, 5 to 20 points wide and nearly square. Text the file itself holds in the cell wins. A word of two letters or more other than x stays beside the mark (`Yes [x]`). Whether the file has a text layer is asked for the table's own area, so a typed stamp elsewhere on a scan does not count. On a scan a digit next to a box is kept and marked `[unclear mark]`, because the box may be a field for a number. In 8 of 8 cells of the synthetic pages (text and scan) the result was right. Rejected: reading the signs of the OCR (`4` can be a real value), and a mark for tick shapes without a box.

### 3.5 Contract, mark and figures

`processing/contract.py`, all optional, and `ConvertResponse` gets `tables: TableFigures | None = None`:

```python
class TableFigures(_Strict):
    """What the converter found in the tables (plan 154); counts and page numbers only."""

    carried: int = Field(default=0, ge=0)
    unclear: int = Field(default=0, ge=0)
    marks: int = Field(default=0, ge=0)
    unclear_marks: int = Field(default=0, ge=0)
    skipped: int = Field(default=0, ge=0)
    failures: int = Field(default=0, ge=0)
    carried_pages: list[Annotated[int, Field(ge=1, le=MAX_PAGE)]] = Field(default=[], max_length=MAX_REPLACED_PAGES)
    unclear_pages: list[Annotated[int, Field(ge=1, le=MAX_PAGE)]] = Field(default=[], max_length=MAX_REPLACED_PAGES)
```

`unclear` counts tables that are doubtful, have no cells or hold an unclear box. `quality.assess` stores the object as `metrics["table_structure"]`: the six counts, the first 20 of each page list, and `carried_page_count` and `unclear_page_count`. When `unclear + unclear_marks + failures > 0` it adds the reason `table_unclear`, after `text_repaired` and before `ai_descriptions`. Like those it does not change the state. Holding the extraction was rejected: a degraded reprocessing never replaces the active text, so the worse text would stay live.

`review/service.py` `_FIGURE_KEYS` and the `figures` keys of `admin/bench_cmd.py` gain `table_structure`.

Shown texts: `reasons.ts`: `table_unclear: "some tables may have wrong column headings or unclear checkboxes; compare them with the original"`. `TextFigures.tsx`, when any count is above 0, one line each and only when it applies: `Tables that took their headings from the page before: 1 (pages 13)`, `Doubtful tables: 1 (pages 15)`, `Checkboxes read from the page: 4, unclear: 0`, `Tables whose checkboxes were not read: 1` (`skipped` plus `failures`). More than 20 pages end with ` and N more`, as the existing line does.

### 3.6 The snippet

New `src/knowledge_hub/search/snippet.py`. The hub has its own small parser: the converter is another image and shares no code.

```python
"""The snippet of a search hit (plan 154, 3.6): the start of prose, or the matching rows of a table."""

from __future__ import annotations

import re

CHARS = 400
TABLE_CHARS = 1200
GAP = "…"
_SEPARATOR = re.compile(r"^\|(?:\s*:?-+:?\s*\|)+$")
_WORD = re.compile(r"\w+")


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.casefold()) if len(w) > 1}


def _matches(word: str, words: set[str]) -> bool:
    """The same word, or one that starts with the other (4 characters or more), for plurals and endings."""
    return word in words or any(
        min(len(word), len(w)) >= 4 and (w.startswith(word) or word.startswith(w)) for w in words
    )


def _filled(row: str) -> list[bool]:
    return [bool(c.strip()) for c in row.strip().strip("|").split("|")]


def snippet(text: str, query: str) -> str:
    lines = text.split("\n")
    at = next(
        (
            i
            for i in range(1, len(lines))
            if _SEPARATOR.match(lines[i].strip()) and lines[i - 1].startswith("|")
        ),
        None,
    )
    if at is None:
        return text[:CHARS]
    end = at + 1
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    rows = lines[at + 1 : end]
    before = "\n".join(lines[: at - 1])[:CHARS].rstrip()
    head = (before + "\n\n" if before else "") + lines[at - 1] + "\n" + lines[at]
    if len(head) > TABLE_CHARS or not rows:
        return text[:CHARS]
    asked = _words(query)
    row_words = [_words(r) for r in rows]
    scores = [sum(_matches(w, found) for w in asked) for found in row_words]
    best = max(scores)
    order = [i for i in sorted(range(len(rows)), key=lambda i: (-scores[i], i)) if scores[i]]
    limit = (TABLE_CHARS if best else CHARS) - 2  # room for the last sign
    used, shown = len(head), set()
    for i in order or range(len(rows)):
        wanted = {i} | (_named_by(rows, i) if best else set())
        cost = sum(len(rows[k]) + 3 for k in wanted - shown)
        if used + cost > limit:
            if shown or not best:
                break
            return head + "\n" + _around(rows[i], asked, limit - len(head) - 1)  # one long row
        shown |= wanted
        used += cost
    out, last = [head], -1
    for i in sorted(shown):
        if i != last + 1:
            out.append(GAP)
        out.append(rows[i])
        last = i
    if last < len(rows) - 1 or any(x.strip() for x in lines[end:]):
        out.append(GAP)
    return "\n".join(out)


def _named_by(rows: list[str], i: int) -> set[int]:
    """The nearest group row above, and the row naming one without a first cell.

    A group row fills only its first cell, or holds one text in every cell (a merged row).
    """
    if len(_filled(rows[i])) < 2:
        return set()
    out: set[int] = set()
    if not _filled(rows[i])[0]:
        named = next((k for k in range(i - 1, -1, -1) if _filled(rows[k])[0]), None)
        out |= {named} if named is not None else set()
    group = next((k for k in range(i - 1, -1, -1) if _is_group(rows[k])), None)
    return out | ({group} if group is not None else set())


def _is_group(row: str) -> bool:
    cells = [c.strip() for c in row.strip().strip("|").split("|")]
    return bool(cells[0]) and (not any(cells[1:]) or len(set(cells)) == 1)


def _around(row: str, asked: set[str], limit: int) -> str:
    """One row that is too long, cut around its first matching word."""
    if len(row) <= limit:
        return row
    found = next((m.start() for m in _WORD.finditer(row) if _matches(m.group().casefold(), asked)), 0)
    start = max(0, min(found - limit // 3, len(row) - limit))
    return ("…" if start else "") + row[start : start + limit - 2] + "…"
```

`tools/search.py`: `_hit` gets the parameter `query: str` and sets `"snippet": snippet(row["text"], query)`; `SNIPPET_CHARS` goes. The search statement, the fields of a hit and the REST model stay. A row with only its first cell filled reads as a group row in the snippet, which adds a row and relabels nothing. A value such as `<LOQ` is stored and sent as `&lt;LOQ`: decoding it in the hub would put a tag opener back into text a client gets. The web hit view alone decodes `&lt;` and `&#124;`, where React escapes the result. An old triplet chunk has no Markdown table and keeps its first 400 characters, so hub and converter can differ in version during the upgrade. Tables in records and authored Markdown get the same snippet. `Search.tsx` shows the snippet with `style={{ whiteSpace: "pre-wrap" }}` so rows stay on their own lines, and replaces `&lt;` by `<` and `&#124;` by `|` in it.

### 3.7 The self-test

New `scripts/make_tables_pdf.py` writes `src/kh_convert/selftest-tables.pdf`, 15 pages; its sha256 is `78665d9808af09dc0661b0f98ffdfcba9e607e7dedaffd30310aa1488b3014b7`. The scan of the same pages is made at run time, so no renderer output is committed.

```python
"""Write the table self-test PDF (plan 154, 3.7): 15 sound pages with the table layouts of issue 154.

Standard library only and deterministic: the committed ``src/kh_convert/selftest-tables.pdf`` must equal a
fresh run (tests/unit/test_selftest_pdf.py). Usage: ``python scripts/make_tables_pdf.py [output.pdf]``.
The text is invented. Page numbers matter: ``kh_convert.selftest.check_tables`` names them.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import make_selftest_pdf as base  # noqa: E402

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "src" / "kh_convert" / "selftest-tables.pdf"
LEFT, ROW = 60, 22

FEE_HEAD = ["Code", "Procedure", "Annual fee", "Monthly fee"]
FEE_WIDTHS = [60, 200, 100, 100]
FEES = [
    [f"C{i:03d}", f"Procedure number {i}", str(1000 + i * 7), "" if i % 5 == 0 else str(80 + i)]
    for i in range(1, 61)
]
WORDS = ["Knee", "Hip", "Wrist", "Ankle", "Elbow", "Shoulder", "Finger", "Heel", "Neck", "Back"]
KINDS = ["repair", "scan", "brace"]
LIST = [[f"{w} {k}", f"{w} group"] for k in KINDS for w in WORDS] * 2


def rules(x: float, y: float, widths: list[int], rows: int) -> bytes:
    ops = bytearray(b"0.5 w\n")
    for i in range(rows + 1):
        ops += b"%g %g m %g %g l S\n" % (x, y - i * ROW, x + sum(widths), y - i * ROW)
    edge = x
    for width in [0, *widths]:
        edge += width
        ops += b"%g %g m %g %g l S\n" % (edge, y, edge, y - rows * ROW)
    return bytes(ops)


def cells(x: float, y: float, widths: list[int], rows: list[list[str]], bold: int) -> bytes:
    ops = bytearray()
    for r, row in enumerate(rows):
        left = x
        for c, text in enumerate(row):
            if text:
                ops += base.text_op(left + 5, y - r * ROW - ROW + 7, 10, text, bold=r < bold)
            left += widths[c]
    return bytes(ops)


def table(rows: list[list[str]], widths: list[int], y: float = 700, x: float = LEFT, bold: int = 1) -> bytes:
    return rules(x, y, widths, len(rows)) + cells(x, y, widths, rows, bold)


def title(text: str) -> bytes:
    return base.text_op(LEFT, 770, 16, text, bold=True)


def amounts() -> bytes:
    rows = [
        ["Item", "Prior amount (EUR)", "New amount (EUR)", "Effective"],
        ["Base fee", "1 200", "1 350", "2026-01-01"],
        ["Service fee", "", "85", "2026-02-01"],
        ["Discount", "40", "", ""],
        ["Total", "1 160", "1 435", "2026-02-01"],
    ]
    intro = base.text_op(LEFT, 740, 11, "The amounts below change as shown.")
    return title("Adjustment notice") + intro + table(rows, [110, 120, 120, 100])


def premiums() -> bytes:
    rows = [
        ["Policy", "Annual premium", "Monthly instalment", "Start date", "First due"],
        ["Alpha", "2 400", "200", "2026-03-01", "2026-03-15"],
        ["Beta", "3 600", "300", "2026-04-01", "2026-04-15"],
        ["Gamma", "1 800", "150", "2026-05-01", "2026-05-15"],
    ]
    return title("Premium schedule") + table(rows, [80, 95, 110, 90, 90])


def merged() -> bytes:
    widths, y = [100, 90, 90, 90, 90], 700
    rows = [["Alpha", "2 400", "200", "2 520", "210"], ["Beta", "3 600", "300", "3 780", "315"]]
    ops = bytearray(title("Merged headings") + rules(LEFT, y - 2 * ROW, widths, 2))
    ops += b"%g %g m %g %g l S\n" % (LEFT, y, LEFT + 460, y)
    ops += b"%g %g m %g %g l S\n" % (LEFT + 100, y - ROW, LEFT + 460, y - ROW)
    for edge in (0, 100, 280, 460):
        ops += b"%g %g m %g %g l S\n" % (LEFT + edge, y, LEFT + edge, y - 2 * ROW)
    for edge in (190, 370):
        ops += b"%g %g m %g %g l S\n" % (LEFT + edge, y - ROW, LEFT + edge, y - 2 * ROW)
    ops += base.text_op(LEFT + 5, y - 29, 10, "Policy", bold=True)
    ops += base.text_op(LEFT + 170, y - 15, 10, "Prior", bold=True)
    ops += base.text_op(LEFT + 355, y - 15, 10, "New", bold=True)
    for x, text in ((105, "Annual"), (195, "Monthly"), (285, "Annual"), (375, "Monthly")):
        ops += base.text_op(LEFT + x, y - 37, 10, text, bold=True)
    return bytes(ops) + cells(LEFT, y - 2 * ROW, widths, rows, 0)


def benefits(drawn: bool) -> bytes:
    rows = [
        ["Option", "Selected", "Sum insured", "Premium"],
        ["Dental basic", "[X]", "500 000", "12"],
        ["Dental plus", "[ ]", "", ""],
        ["Travel", "[ ]", "900 000", "20"],
        ["Accident", "[X]", "750 000", "15"],
    ]
    if not drawn:
        return title("Selectable benefits") + table(rows, [130, 80, 110, 100])
    blank = [rows[0], *([r[0], "", *r[2:]] for r in rows[1:])]
    ops = bytearray(title("Drawn boxes") + table(blank, [130, 80, 110, 100]))
    for r, row in enumerate(rows[1:], start=1):
        x, y = 220, 700 - r * ROW - 17
        ops += b"%g %g 11 11 re S\n" % (x, y)
        if row[1] == "[X]":
            ops += b"1.2 w %g %g m %g %g l S " % (x, y, x + 11, y + 11)
            ops += b"%g %g m %g %g l S 0.5 w\n" % (x, y + 11, x + 11, y)
    return bytes(ops)


def groups() -> bytes:
    rows = [
        ["Code", "Procedure", "Class"],
        ["Group A: surgery", "", ""],
        ["A10", "Knee repair", "3"],
        ["A11", "Hip repair", "4"],
        ["Group B: dental", "", ""],
        ["B20", "Crown", "2"],
        ["B21", "Bridge", "2"],
    ]
    return title("Classification list") + table(rows, [90, 220, 80])


def side_groups() -> bytes:
    rows = [
        ["Group", "Code", "Procedure"],
        ["Surgery", "A10", "Knee repair"],
        ["", "A11", "Hip repair"],
        ["Dental", "B20", "Crown"],
        ["", "B21", "Bridge"],
    ]
    return title("Side groups") + table(rows, [100, 80, 220])


def two_lists() -> bytes:
    first = [["Code", "Procedure"], ["A10", "Knee repair"], ["A11", "Hip repair"], ["A12", "Wrist repair"]]
    second = [["Code", "Procedure"], ["B20", "Crown"], ["B21", "Bridge"], ["B22", "Implant"]]
    heads = base.text_op(60, 735, 12, "Surgery", bold=True) + base.text_op(320, 735, 12, "Dental", bold=True)
    lists = table(first, [60, 150], y=725) + table(second, [60, 150], y=725, x=320)
    return title("Two lists side by side") + heads + lists


def limits() -> bytes:
    rows = [
        ["Substance", "Measured", "Limit"],
        ["Lead", "<LOQ", "5"],
        ["Zinc", "7", ">10"],
        ["Iron", "12", "40"],
    ]
    intro = base.text_op(LEFT, 740, 11, "Values <LOQ are left blank.")
    return title("Laboratory limits") + intro + table(rows, [120, 100, 100])


def fees(first: bool, repeat: bool) -> bytes:
    if first:
        return title("Fee list") + table([FEE_HEAD, *FEES[:29]], FEE_WIDTHS, y=740)
    if repeat:
        return table([FEE_HEAD, *FEES[29:]], FEE_WIDTHS, y=780)
    return table(FEES[29:], FEE_WIDTHS, y=780, bold=0)


def words(first: bool) -> bytes:
    if first:
        rows = [["Procedure", "Class"], *LIST[:29]]
        return title("Procedure classes") + table(rows, [220, 200], y=740)
    return table(LIST[29:59], [220, 200], y=780, bold=0)


def pages() -> list[bytes]:
    return [
        amounts(), premiums(), merged(), benefits(False), benefits(True),
        groups(), side_groups(), two_lists(), limits(),
        fees(True, True), fees(False, True), fees(True, False), fees(False, False),
        words(True), words(False),
    ]  # fmt: skip


def build() -> bytes:
    content = pages()
    count = len(content)
    kids = b" ".join(b"%d 0 R" % (5 + i) for i in range(count))
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, count),
        3: font % b"Helvetica",
        4: font % b"Helvetica-Bold",
    }
    for i, ops in enumerate(content):
        objects[5 + i] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents %d 0 R "
            b"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>" % (5 + count + i)
        )
        objects[5 + count + i] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(ops), ops)
    return base.assemble(objects)


def main(argv: list[str]) -> int:
    output = Path(argv[0]) if argv else DEFAULT_OUTPUT
    output.write_bytes(build())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
```

`selftest.py` imports `table_chunks` and `tables`, and gets this block before `check_repair_failure`; `run()` calls `check_tables` before `check_repair_failure` and fails with `tables: <problem>`. `run()` also calls `clean_markdown_problem(result)` on the answer for `selftest.pdf`, after its check for replaced pages, and fails with its text:

```python
TABLES_PDF = Path(__file__).with_name("selftest-tables.pdf")
SCANNED_DPI_SCALE = 200 / 72


def _scanned(data: bytes) -> bytes:
    """The pages of a PDF as pictures without a text layer, made at run time so none is stored."""
    import pypdfium2

    source = pypdfium2.PdfDocument(data)
    images = [page.render(scale=SCANNED_DPI_SCALE).to_pil().convert("L") for page in source]
    out = io.BytesIO()
    images[0].save(out, format="PDF", save_all=True, append_images=images[1:], resolution=200)
    return out.getvalue()


def _rows(text: str) -> list[dict[str, str]]:
    """The rows of the first Markdown table of a text, each as heading to value without blanks."""
    found = tables.parse(text)
    if found is None:
        return []
    return [{_squeezed(h): _squeezed(v) for h, v in zip(found[1], r, strict=True)} for r in found[2]]


# page, a cell that names the row, and the other headings with their values; blanks must stay blank
EXPECTED: list[tuple[int, str, dict[str, str]]] = [
    (1, "Servicefee", {"Prioramount(EUR)": "", "Newamount(EUR)": "85", "Effective": "2026-02-01"}),
    (1, "Discount", {"Prioramount(EUR)": "40", "Newamount(EUR)": "", "Effective": ""}),
    (2, "Beta", {"Monthlyinstalment": "300", "Startdate": "2026-04-01", "Firstdue": "2026-04-15"}),
    (3, "Beta", {"Prior-Annual": "3600", "Prior-Monthly": "300"}),
    (3, "Beta", {"New-Annual": "3780", "New-Monthly": "315"}),
    (4, "Dentalplus", {"Suminsured": "", "Premium": ""}),
    (5, "Dentalbasic", {"Selected": "[x]", "Suminsured": "500000", "Premium": "12"}),
    (5, "Dentalplus", {"Selected": "[]", "Suminsured": "", "Premium": ""}),
    (5, "Travel", {"Selected": "[]", "Suminsured": "900000", "Premium": "20"}),
    (5, "Accident", {"Selected": "[x]", "Suminsured": "750000", "Premium": "15"}),
    (6, "B21", {"Procedure": "Bridge", "Class": "2"}),
    (7, "A11", {"Procedure": "Hiprepair"}),
    (8, "B22", {"Procedure": "Implant"}),
    (11, "C058", {"Procedure": "Procedurenumber58", "Annualfee": "1406", "Monthlyfee": "138"}),
    (13, "C030", {"Procedure": "Procedurenumber30", "Annualfee": "1210", "Monthlyfee": ""}),
    (13, "C058", {"Procedure": "Procedurenumber58", "Annualfee": "1406", "Monthlyfee": "138"}),
]


def tables_problem(result: dict[str, Any], scanned: bool) -> str | None:
    """Plan 154, 3.7: what is wrong with the answer for the table file, or None."""
    if result.get("status") != "success":
        return f"status {result.get('status')!r}: {result.get('errors')}"
    chunks = [c for c in result["chunks"] if c.get("table")]
    for page, name, values in EXPECTED:
        rows = [
            r
            for c in chunks
            if c["page_from"] <= page <= c["page_to"]
            for r in _rows(c["text"])
            if name in r.values()
        ]
        if not rows:
            return f"no table chunk of page {page} has the row {name}"
        for row in rows:
            wrong = {h: row.get(h) for h, v in values.items() if row.get(h) != v}
            if wrong:
                return f"page {page}, row {name}: {wrong}, expected {values}"
    for chunk in result["chunks"]:
        for text in (chunk["text"], chunk["embed_text"]):
            if tables.escape_tags(text) != text:
                return f"a chunk of page {chunk['page_from']} holds a tag opener the hub would strip"
    for chunk in chunks:
        if tables.parse(chunk["text"]) is None:
            return f"a chunk of {chunk['table']} on page {chunk['page_from']} has no headings"
    written = sum(len(c["text"]) for c in result["chunks"])
    if written > 2 * len(result["markdown"]):
        return f"the chunks hold {written} characters for {len(result['markdown'])} of Markdown"
    late = [c["text"] for c in chunks if c["page_from"] == 13]
    note = tables.NOTE_CARRIED.format(page=12)
    if not late or any(note not in t for t in late) or note not in result["markdown"]:
        return "the continuation on page 13 lacks its note"
    figures = result.get("tables") or {}
    if figures.get("carried_pages") != [13] or figures.get("marks") != 4 or figures.get("failures"):
        return f"the table figures are {figures}"
    if figures.get("unclear_pages") != [15]:
        return f"the unclear pages are {figures.get('unclear_pages')}, expected [15]"
    if not scanned and "&lt;LOQ" not in result["markdown"]:
        return "the value <LOQ is missing from the markdown"
    return None


def clean_markdown_problem(result: dict[str, Any]) -> str | None:
    """Plan 154, 3.3: a document with clear tables keeps the Markdown of Docling's own export."""
    from docling_core.types.doc import DoclingDocument

    raw = gzip.decompress(base64.b64decode(result["document_gz_b64"]))
    plain = DoclingDocument.model_validate(json.loads(raw)).export_to_markdown()
    return None if plain == result["markdown"] else "the markdown of clear tables differs from Docling's"


def check_tables(artifacts: Path) -> str | None:
    """Plan 154: every value keeps its row and headings, in the text layer and by OCR."""
    from docling_core.transforms.chunker.hybrid_chunker import HybridChunker

    from docling_core.transforms.serializer import markdown as serializer

    missing = [name for name in table_chunks.HOOKS if not hasattr(HybridChunker, name)]
    if not hasattr(serializer, "_count_header_rows"):
        missing.append("_count_header_rows")
    if missing:
        return f"docling-core no longer has {missing}"
    data = TABLES_PDF.read_bytes()
    for name, file, scanned in (("text", data, False), ("scan", _scanned(data), True)):
        options = {**OPTIONS, "max_pages": 20}
        result = server.run_child(
            worker.convert, (file, "application/pdf", options, str(artifacts)), MEMORY_BYTES, 630
        )
        problem = tables_problem(result, scanned)
        if problem:
            return f"{name}: {problem}"
        stats, chunks = result["stats"], result["chunks"]
        figures = {
            "tables": name,
            "seconds": stats["seconds"],
            "peak_rss_bytes": stats["peak_rss_bytes"],
            "chunks": len(chunks),
            "chunk_chars": sum(len(c["text"]) for c in chunks),
            "largest_chunk_chars": max(len(c["text"]) for c in chunks),
        }
        print(json.dumps(figures, sort_keys=True))
    return None
```

CI job `convert-image` already runs the self-test on both architectures for every pull request, so no workflow changes.

Run in the released converter image on the code of this section (2026-12-28): `selftest: ok`, every other check of the self-test included. The table file printed 20 chunks of 9,393 characters as text and 9,379 as a scan, with peaks of 2,001 and 2,087 MB and 77 and 80 seconds. The one line for picture chunks in 3.3 is not part of this run.

### 3.8 Specs

The change `openspec/changes/table-structure/` modifies "Chunks of processed documents carry source locations" and adds four requirements: continued headings, drawn checkboxes and doubtful tables in document-indexing, snippets of table hits in mcp-search-and-read.

## Manual steps

### Before implementation

None.

### After implementation

**ma1-private-documents: check the affected confidential documents (about 20 minutes)**

The originals must not leave their host, so only the owner can do this, after the release is installed.

Do this on a test installation built from the feature branch (`converter.image`), before the pull request is merged, or after the release and then report in issue 154.

1. Upgrade as the [upgrade order](https://github.com/tkcs-lab/knowledge-hub/blob/claude/sweet-galileo-ju5zvl/docs/guides/document-processing.md#reprocessing-and-upgrades) says, hub first.
2. Run `kh reprocess --doc doc:<uuid>` for each document named in your own notes for issue 154. It prints `queued 1`, or `queued 0` when the new converter already converted it.
3. Run `kh renditions list --doc doc:<uuid>` until the newest row is no longer `queued` or `running`.
4. Open the document, then the tab "Stored text", next to the original. Compare one table of each kind: prior and new amounts, annual and monthly fields, selectable options, the classification list.
5. Search for one row far down in a long table. The hit shows the headings and that row.
6. Report in the pull request: pass or fail for each kind of table, and the counts of `table_structure`. Report no text and no file name.

## Risks and open questions

- **A new table right under the page break.** A second table with the same columns and edges and headings that look like numbers would be read as a continuation. The note in the text shows it. Seen as: `carried` for a table that has its own headings.
- **Private Docling methods.** A Docling update can rename them. The self-test then fails with `docling-core no longer has [...]`; the worker of that update stops and reports.
- **The converter code cannot run in the test environment.** Docling, numpy and scipy are not installed there. Phases p4 to p6 are proven only by the job `convert-image` of the pull request, which implement drives to green; its log line `selftest: FAILED: tables: ...` names page and row. A worker never loosens `EXPECTED` to get it green: it stops with `status=blocked`.
- **Ranking.** Search keeps the best chunk of a document. Shorter chunks with repeated headings can change which chunk wins. The integration test of p2 covers a late row; `kh eval-search` before and after the upgrade shows the effect on a real corpus.
- **More than 5,000 chunks.** The hub rejects such an answer today and still does. A sheet of 100 columns and 1,000 rows gives 1,125 chunks with the new code.
- **Automatic policies.** A reprocessed text with the mark `table_unclear` publishes without a new approval, as with `text_repaired`.
- **Version skew.** A hub without the new field rejects the new converter's answer; `kh reprocess --all --retry-failed` repairs it. The documents already say hub first.

## Implementation manifest

```yaml
plan_slug: table-structure
manifest_version: 2
feature_branch: claude/sweet-galileo-ju5zvl
tracking_issue: 154
spec_change: table-structure
max_parallel: 2
manual_before: []
manual_after:
  - id: ma1-private-documents
    title: Check the affected confidential documents after the upgrade
    why: The originals must not leave their host, so no test can read them
verify_after_merge:
  - .venv/bin/python -m pytest -q -m unit
final_checks:
  - "`tld plan deviations check --file docs/plans/154/deviations.md --plan docs/plans/154/plan.md --all` exits 0"
  - "CHANGELOG.md has entries for plan 154 under ## [Unreleased] and no new version heading"
  - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
  - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `openspec/changes/table-structure` does not exist"
phases:
  - id: p1-hub-figures
    title: The hub accepts the table figures and marks doubtful tables
    depends_on: []
    complexity: S
    touches:
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/admin/bench_cmd.py
      - tests/support/fake_converter.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_quality.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_bench_cmd.py
      - tests/integration/test_rest_reviews.py
    edit:
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/admin/bench_cmd.py
      - tests/support/fake_converter.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_quality.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_bench_cmd.py
      - tests/integration/test_rest_reviews.py
    read: []
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/plans/154/plan.md (section 3.5), docs/guides/document-processing.md
      1. contract.py: add TableFigures and ConvertResponse.tables exactly as section 3.5.
      2. quality.py, assess: next to the text_repair block, build metrics["table_structure"] from resp.tables (read with getattr and a None default) with the six counts, carried_pages and unclear_pages cut to 20, carried_page_count and unclear_page_count. Add the reason table_unclear between text_repaired and ai_descriptions when unclear + unclear_marks + failures > 0, with the comment the other marks have. Leave the key out when resp.tables is None.
      3. review/service.py: add "table_structure" to _FIGURE_KEYS. bench_cmd.py: add it to the figures keys in _processed.
      4. fake_converter.py: a mode "tables" that answers with tables = {"carried": 1, "unclear": 1, "marks": 4, "carried_pages": [2], "unclear_pages": [3]}; name it in the docstring.
      5. test_processing_contract.py: the field is optional, strict (an unknown key fails) and refuses negative counts and page 0, as test_text_repair_is_optional_and_strict does.
      6. test_processing_quality.py: carried alone gives metrics and no reason; unclear, unclear_marks or failures alone give table_unclear with state passed; a degraded result stays degraded; the order text_repaired, table_unclear, ai_descriptions; 30 pages are cut to 20 with the count 30; a failed result has no table_unclear.
      7. test_process_revision.py: a copy of test_a_repaired_text_is_recorded_and_publishes_with_the_mark for the mode "tables". test_bench_cmd.py and test_rest_reviews.py: the figure comes through, as their text_repair cases show.
    acceptance:
      - "The quality tests of step 6 exist and pass; with step 7 they prove the spec scenarios Rendition with a doubtful table and Rendition without a doubtful table"
      - "grep -n table_structure src/knowledge_hub/review/service.py src/knowledge_hub/admin/bench_cmd.py prints a line for each file"
  - id: p2-snippet
    title: A search hit in a table shows the headings and the matching rows
    depends_on: []
    complexity: S
    touches:
      - src/knowledge_hub/search/snippet.py
      - src/knowledge_hub/tools/search.py
      - tests/unit/test_search_snippet.py
      - tests/integration/test_search_ranking.py
    edit:
      - src/knowledge_hub/search/snippet.py
      - src/knowledge_hub/tools/search.py
      - tests/unit/test_search_snippet.py
      - tests/integration/test_search_ranking.py
    read: []
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/plans/154/plan.md (section 3.6), docs/architecture/ai-consumption.md
      1. Write search/snippet.py exactly as section 3.6.
      2. tools/search.py: import it, give _hit the parameter query: str, set the snippet as section 3.6 says, pass the query of search at the one call, delete SNIPPET_CHARS.
      3. tests/unit/test_search_snippet.py (pytestmark unit). Build a chunk of an introduction, the headings Option and Sum, a group row "Group A" and 120 rows "opt000" to "opt119". Cases: the query "opt100 sum" gives the introduction, both heading lines, Group A, the row opt100 and "…", and at most 1200 characters; a query without a match gives whole first rows and at most 402 characters; prose of 900 characters gives its first 400; a triplet text gives its first 400; a row with an empty first cell brings the row that names it; one row of 3000 characters gives at most 1200; an empty query and an empty text do not fail; headings longer than 1200 characters give the first 400 characters.
      4. tests/integration/test_search_ranking.py: a document whose table chunk has the row "quokka" after more than 400 characters; the hit's snippet holds the headings and that row. test_hit_fields_and_snippet stays as it is.
    acceptance:
      - "The unit cases prove the spec scenarios No row matches and Prose hit"
      - "The new integration test proves the spec scenario Row far down in a chunk"
      - "grep -rn SNIPPET_CHARS src prints nothing"
  - id: p3-table-core
    title: The pure table module that keeps rows, headings and group rows together
    depends_on: []
    complexity: M
    touches:
      - src/kh_convert/tables.py
      - tests/unit/test_kh_convert_tables.py
    edit:
      - src/kh_convert/tables.py
      - tests/unit/test_kh_convert_tables.py
    read: []
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/154/plan.md (sections 3.1 and 3.2)
      1. Write src/kh_convert/tables.py exactly as section 3.1.
      2. Write tests/unit/test_kh_convert_tables.py (pytestmark unit) with count = lambda text: (len(text) + 2) // 3 as the token counter. A helper reads every piece back with parse and compares each value with the source by row and heading. Cases:
         a. pack: 200 rows of 3 columns and 200 rows of 40 columns, each at budgets 128 and 512: every value is found under its own heading and row, and no piece is over the budget.
         b. pack: a row with cells of 600 and 300 different words among short rows: every word is in a piece, no piece is over 128, and the short rows stay in one piece of all columns.
         c. pack: blanks stay blank; a piece that starts inside a group repeats the group row; a row with an empty first cell gets the row that names it; the note and the context come before the headings; a context over 200 characters is cut with "…"; a table without rows gives its headings.
         d. looks_like_data: False for Item, 2024, 2025 and for 1, 2, 3 and for Item, Prior, New over number columns; True for C030, 1210 over number columns, for a date over dates and for "5 Ft" over values in Ft; False for Type, 10 kV, 20 kV over plain numbers.
         e. continued: numbers give carried with the headings and page of the table above and the old headings as first row; equal headings (another case of letters too) stay marked and take the open group row; words over words give unclear; two heading rows change nothing; a table above that is unclear makes it unclear; a lower table without body rows is unclear unless its headings repeat; a table above without body rows and numbers below give carried.
         h. pack at budget 512 with a heading of 400 words, a cell of 400 words, ten cells of 300 words and a text before the table of 300 words: every word is in a piece and no piece counts more than 512.
         f. rewritten: the same string object's text when nothing applies; a carried view, a mark at its grid cell, and "<LOQ" next to ">10" written as "&lt;LOQ"; the text after the table stays.
         g. After knowledge_hub.processing.normalize.normalize_extracted the text of "<LOQ" and the cells after it are still there.
      3. When a case fails because section 3.1 is wrong, stop with status=blocked and give the input and the output.
    acceptance:
      - "Cases a and c prove at module level the spec scenarios Value keeps its row and headings, Empty cells stay empty and Group row is repeated"
      - "Case g proves the spec scenario Value with a less-than sign"
      - "grep -n '^import\\|^from' src/kh_convert/tables.py shows the standard library only"
  - id: p4-docling-side
    title: The converter builds its chunks and Markdown from the table views
    depends_on: [p1-hub-figures, p3-table-core]
    complexity: M
    touches:
      - src/kh_convert/table_chunks.py
      - src/kh_convert/chunks.py
      - src/kh_convert/worker.py
      - src/kh_convert/describe.py
      - src/kh_convert/__init__.py
      - tests/unit/test_kh_convert_table_chunks.py
      - tests/unit/test_kh_convert_describe.py
      - tests/unit/test_kh_convert_chunks.py
    edit:
      - src/kh_convert/table_chunks.py
      - src/kh_convert/chunks.py
      - src/kh_convert/worker.py
      - src/kh_convert/describe.py
      - src/kh_convert/__init__.py
      - tests/unit/test_kh_convert_table_chunks.py
      - tests/unit/test_kh_convert_describe.py
      - tests/unit/test_kh_convert_chunks.py
    read:
      - src/kh_convert/tables.py
      - src/knowledge_hub/processing/normalize.py
      - src/knowledge_hub/processing/contract.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/154/plan.md (sections 3.2 and 3.3)
      1. Write src/kh_convert/table_chunks.py exactly as section 3.3.
      2. Change chunks.py, worker.py, describe.py and __init__.py as the list in section 3.3 says. In worker.py set marks: dict[str, int] = {} right after views. Do not import docling, docling_core or table_chunks' inner classes at module level.
      3. tests/unit/test_kh_convert_table_chunks.py (pytestmark unit, no Docling): with SimpleNamespace items as test_kh_convert_chunks.py makes them, test _view (header_rows is passed in: two heading rows joined with " - ", zero heading rows give empty headings, a merged heading cell taken once, a row_section cell and a full-width cell as group rows, an empty grid) and _follows (true for matching tables; false for another page distance, column count, an item after the table above, an item before the one below, an edge 4% of the page width apart, no prov). Test figures: None for clean views; counts and sorted pages for carried, unclear and empty views and for a view with an unclear mark; ConvertResponse accepts the result.
      4. test_kh_convert_describe.py: describe_document uses the given export for the Markdown when a picture was described, and does not call it otherwise. An AI chunk under a heading "<LOQ values" has the heading "&lt;LOQ values" in headings and embed_text.
      5. test_kh_convert_chunks.py: map_chunk of a chunk whose text is an introduction "Values <LOQ are left blank." above a table with a ">10" cell, with a heading "<LOQ": after normalize_extracted the text, embed_text and heading still hold every word and every cell.
    acceptance:
      - "The cases of steps 3 and 4 pass"
      - "grep -n '0.4.0' src/kh_convert/__init__.py prints one line"
      - "grep -rn 'export_to_markdown()' src/kh_convert/worker.py prints nothing"
  - id: p5-drawn-boxes
    title: Checkboxes drawn in PDF table cells become selected, empty or unclear
    depends_on: [p4-docling-side]
    complexity: M
    touches:
      - src/kh_convert/table_marks.py
      - src/kh_convert/worker.py
      - tests/unit/test_kh_convert_table_marks.py
    edit:
      - src/kh_convert/table_marks.py
      - src/kh_convert/worker.py
      - tests/unit/test_kh_convert_table_marks.py
    read:
      - src/kh_convert/tables.py
      - convert/requirements.txt
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/154/plan.md (section 3.4)
      1. Write src/kh_convert/table_marks.py exactly as section 3.4.
      2. worker.py: import table_marks inside convert next to table_chunks and replace the empty marks by the line of section 3.4.
      3. tests/unit/test_kh_convert_table_marks.py (pytestmark unit, no numpy): settle gives the mark for OCR signs such as "L]" and "Xx"; "Yes [x]" for a word beside its box; "4 [unclear mark]" for a digit on a scan; the mark for a digit OCR invented on a page that has a text layer; "abc [unclear mark]" for an unclear box with text; "[unclear mark]" without text. _spans takes the extent of single cells and ignores spanning cells and cells without a box.
    acceptance:
      - "The settle cases, with 'Yes' kept beside its box, prove the spec scenario Box that cannot be judged"
      - ".venv/bin/python -c 'import kh_convert.table_marks' works in .venv, which has no numpy"
  - id: p6-selftest
    title: The self-test proves every table layout in the text layer and by OCR
    depends_on: [p5-drawn-boxes]
    complexity: M
    touches:
      - scripts/make_tables_pdf.py
      - src/kh_convert/selftest-tables.pdf
      - src/kh_convert/selftest.py
      - tests/unit/test_selftest_pdf.py
      - tests/unit/test_selftest_tables.py
    edit:
      - scripts/make_tables_pdf.py
      - src/kh_convert/selftest-tables.pdf
      - src/kh_convert/selftest.py
      - tests/unit/test_selftest_pdf.py
      - tests/unit/test_selftest_tables.py
    read:
      - scripts/make_selftest_pdf.py
      - src/kh_convert/tables.py
      - Dockerfile.convert
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/154/plan.md (section 3.7)
      1. Write scripts/make_tables_pdf.py exactly as section 3.7 and run .venv/bin/python scripts/make_tables_pdf.py. The sha256 of src/kh_convert/selftest-tables.pdf must be the one in section 3.7; otherwise stop with status=blocked.
      2. Add the block of section 3.7 to selftest.py, the imports, and the call in run().
      3. test_selftest_pdf.py: the committed file equals a fresh run, and it has 15 pages, as the symbols file's two tests do.
      4. tests/unit/test_selftest_tables.py (pytestmark unit): build a good answer for tables_problem from EXPECTED with kh_convert.tables.render (one chunk per page, the notes, the figures and "&lt;LOQ" in the Markdown) and assert None. Then one wrong thing at a time gives a message: a value under another heading, a value in a blank cell, a missing row, a chunk without headings, a tag opener in a chunk, page 13 without its note, other figures, a failed status, and table text that is more than twice the Markdown.
      5. Dockerfile.convert copies src/kh_convert as a whole; when it lists files instead, stop with status=blocked.
    acceptance:
      - "The unit tests of steps 3 and 4 pass"
      - "EXPECTED, tables_problem and clean_markdown_problem check the spec scenarios Table chunk keeps its header, Continuation without headings, Doubtful first row, Drawn boxes and Clean table and prose, and those of p3 at the stored text; the CI job convert-image runs them on the pull request"
  - id: p7-web
    title: The Review page and the Processing tab name doubtful tables, and hits keep their rows
    depends_on: [p1-hub-figures, p2-snippet]
    complexity: S
    touches:
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - web/src/reader/components/TextFigures.tsx
      - web/src/reader/components/TextFigures.test.tsx
      - web/src/reader/pages/Search.tsx
      - web/src/reader/pages/Search.test.tsx
    edit:
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - web/src/reader/components/TextFigures.tsx
      - web/src/reader/components/TextFigures.test.tsx
      - web/src/reader/pages/Search.tsx
      - web/src/reader/pages/Search.test.tsx
    read:
      - web/src/reader/components/ProcessingTab.tsx
    verify:
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/154/plan.md (sections 3.5 and 3.6)
      1. reasons.ts: add table_unclear with the string of section 3.5, and its row to reasons.test.ts.
      2. TextFigures.tsx: read metrics.table_structure with the guards the file has and show the three lines of section 3.5, each only when its first count is above 0 (the third also when only unclear_marks is). The component still returns null when nothing applies. Show "Tables whose checkboxes were not read: N" when skipped plus failures is above 0. A page list is left out when it is empty; ending " and N more" when the page count is larger than the list.
      3. TextFigures.test.tsx: each line, the " and N more" ending, no line for zero counts and for a malformed table_structure.
      4. Search.tsx, HitView: add style={{ whiteSpace: "pre-wrap" }} to the Highlight of the snippet, and pass it hit.snippet.replaceAll("&lt;", "<").replaceAll("&#124;", "|"). Search.test.tsx: a snippet with two lines keeps the line break in the text content, and "&lt;LOQ" shows as "<LOQ".
      5. npm --prefix web ci, then npm --prefix web run verify must exit 0. It is not a verify entry because the profile does not trust it; CI runs it.
    acceptance:
      - "npm --prefix web run verify exits 0"
      - "The cases of steps 1, 3 and 4 exist"
  - id: p8-docs-retire
    title: Documentation, changelog and the spec archive
    depends_on: [p6-selftest, p7-web]
    complexity: S
    touches:
      - docs/guides/document-processing.md
      - docs/guides/governance.md
      - docs/guides/runbook.md
      - docs/architecture/design.md
      - docs/architecture/ai-consumption.md
      - docs/reference/configuration.md
      - docs/README.md
      - CHANGELOG.md
      - openspec/**
    edit:
      - docs/guides/document-processing.md
      - docs/guides/governance.md
      - docs/guides/runbook.md
      - docs/architecture/design.md
      - docs/architecture/ai-consumption.md
      - docs/reference/configuration.md
      - docs/README.md
      - CHANGELOG.md
    read: []
    verify:
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/README.md, docs/guides/document-processing.md, docs/plans/154/plan.md (sections 2 and 3)
      1. document-processing.md: add the section "Tables" after "Repaired characters": rows and headings in every chunk, group rows, continued tables and the two notes, drawn boxes and [unclear mark], the mark table_unclear and the figures of section 3.5, the measured before and after of section 2, and what is not covered (units only in prose, tables the converter does not find, boxes in Office files and images, tick marks without a box, a named row continued over a page). Name the mark in the quality paragraph next to text_repaired. In the upgrade order add tables to the fields an older hub rejects and say that converter 0.4.0 changes every configuration hash.
      2. governance.md, "Unreadable text" under What an approver sees: one sentence on table_unclear. runbook.md: table_structure in the row on renditions and one sentence for converter 0.4.0 in the upgrade note; the file stays at most 400 lines.
      3. design.md: the bullet "Chunks and search" (HybridChunker with whole table rows under their headings) and one sentence on table views in the converter bullet. ai-consumption.md: the snippet rule of section 3.6 in the part on hits. configuration.md: table_structure in the kh bench-processing row.
      4. CHANGELOG.md under ## [Unreleased]: Fixed (table chunks, continued tables, drawn boxes, values such as <LOQ), Added (table_unclear, table_structure), Changed (snippets of table hits; converter 0.4.0, every document is converted again, hub before converter). Name plan 154 and issue #154.
      5. docs/README.md: the row of the document processing guide also names tables. No new row.
      6. Spec archive, in this order: (1) reconcile openspec/changes/table-structure/ with docs/plans/154/deviations.md, so the deltas describe what was built; (2) git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs must exit 0, otherwise stop with status=blocked; (3) tld ops spec archive --profile .tld/toolkit.yaml table-structure; (4) tld ops spec validate --profile .tld/toolkit.yaml must exit 0; (5) grep -rn "TBD" openspec/specs must print nothing; (6) commit the moved change and the updated specs.
      7. tld ops docs-index check --profile .tld/toolkit.yaml until it exits 0.
    acceptance:
      - "tld ops docs-index check and tld ops spec validate exit 0"
      - "openspec/changes/table-structure does not exist and grep -rn TBD openspec/specs prints nothing"
      - "wc -l docs/guides/runbook.md is at most 400"
```
