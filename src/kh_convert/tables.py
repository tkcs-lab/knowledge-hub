"""Tables of a converted document: which headings hold, and chunks of whole rows (plan 154; pure)."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

SEPARATOR = re.compile(r"^\|(?:\s*:?-+:?\s*\|)+$")
CONTEXT_CHARS = 200
NOTE_UNCLEAR = "[Column headings of this table are not confirmed; its first row may be data]"
NOTE_WHOLE = (
    "[This table was not split by rows within the limits; a part may lack its headings or row labels]"
)
NOTE_NO_HEADINGS = "[Column headings of this table are not confirmed; none were detected]"
NOTE_COLUMNS = "[Split by columns: the repeated first column may not identify these values]"
NOTE_CONTINUES = "[Column headings of this table are not confirmed; it may continue the table on page {page}]"
NOTE_UNREAD = "[Some checkboxes of this table may not have been read]"
GROUP = "[group] "
MAX_PIECES = 5000  # chunks of one document from its tables
MAX_TABLE_CELLS = 50000
_TAG_OPEN = re.compile(r"<(?=/?[A-Za-z])")
_HEADING_WORD = re.compile(r"\w+")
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


class CannotSplit(Exception):
    """A table that cannot be split by rows within the limits: cells, chunks or the token budget."""


@dataclass
class View:
    """What a table shows. ``rows`` are the body rows and ``sections`` the rows one cell spans entirely."""

    ref: str
    page: int | None
    headings: list[str]
    rows: list[list[str]]
    sections: set[int] = field(default_factory=set)
    first_row: int = 1  # the grid row of rows[0]
    state: str = "marked"  # marked | unclear | empty
    continues: int | None = None  # the page of the table this one may continue
    demoted: bool = False  # its heading row was put back among the rows
    headless: bool = False  # no column heading was detected
    split_columns: bool = False  # cut into column parts that may not share an identifier
    unread: bool = False  # its checkboxes were not read to the end
    whole: bool = False  # not split by rows: it is over the limits
    marks: dict[tuple[int, int], str] = field(default_factory=dict)  # grid (row, column) to its text

    @property
    def note(self) -> str:
        notes = []
        if self.state == "unclear":
            page = self.continues
            plain = NOTE_NO_HEADINGS if self.headless else NOTE_UNCLEAR
            notes.append(NOTE_CONTINUES.format(page=page) if page else plain)
        if self.unread:
            notes.append(NOTE_UNREAD)
        if self.whole:
            notes.append(NOTE_WHOLE)
        return "\n".join(notes)

    @property
    def uncertain(self) -> bool:
        return (
            self.state != "marked"
            or self.unread
            or self.whole
            or self.split_columns
            or any("unclear" in m for m in self.marks.values())
        )


def _same(a: list[str], b: list[str]) -> bool:
    return any(a) and [c.casefold().split() for c in a] == [c.casefold().split() for c in b]


def fits_columns(first: list[str], above: list[list[str]]) -> bool:
    """Whether a row could be one more row of the table above: it breaks none of its column kinds."""
    if not above:
        return True
    return all(k == "" or kind(c) in (k, "blank") for c, k in zip(first, column_kinds(above), strict=True))


def continued(view: View, before: View, adjacent: bool) -> View:
    """``view``, the first table of the page after ``before`` with the same columns and edges (plan 154,
    3.2). Only headings the page itself repeats are confirmed; nothing is taken over from ``before``.

    ``adjacent`` says that nothing stands between the two: then no row is bound as headings. With text
    between them the rows stay where they are and the table says that it may be a continuation, unless its
    heading row breaks a column of numbers or dates, which a row of the table above would not.
    """
    if _same(view.headings, before.headings):
        return view
    body = [r for i, r in enumerate(before.rows) if i not in before.sections]  # group rows have no kinds
    if not adjacent and view.first_row > 0 and not fits_columns(view.headings, body):
        return view
    if adjacent and view.first_row == 1:
        view.rows = [view.headings, *view.rows]
        view.sections = {s + 1 for s in view.sections}
        view.headings = [""] * len(view.headings)
        view.first_row, view.demoted = 0, True
    view.state, view.continues = "unclear", before.page
    return view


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
    if view.demoted:
        rows, headings = [headings, *rows], [""] * len(headings)
    for (row, column), mark in view.marks.items():
        if 0 <= row - view.first_row < len(rows) and column < len(headings):
            rows[row - view.first_row][column] = mark
    for i in view.sections:
        if i < len(rows) and len(headings) > 1:  # the spanned text once, marked as the group it is
            rows[i] = [GROUP + rows[i][0], *[""] * (len(headings) - 1)]
    safe = [[escape_tags(c) for c in r] for r in [headings, *rows]]
    plain = not view.note and not view.marks and not view.sections
    if plain and safe == [headings, *rows]:
        return text
    return "\n\n".join(t for t in (before, view.note, render(safe[0], safe[1:]), after) if t)


def _short(text: str) -> str:
    return text if len(text) <= CONTEXT_CHARS else text[:CONTEXT_CHARS].rstrip() + "…"


def _words(text: str) -> list[str]:
    return [w[i : i + CONTEXT_CHARS] for w in text.split() for i in range(0, len(w), CONTEXT_CHARS)]


def _plain(text: str, count: Callable[[str], int], budget: int, limit: int = MAX_PIECES) -> list[str]:
    """A text as pieces within the budget, no word lost."""
    pieces: list[str] = []
    part: list[str] = []
    for word in _words(text):
        if part and count(" ".join([*part, word])) > budget:
            pieces.append(" ".join(part))
            part = []
            if len(pieces) >= limit:
                raise CannotSplit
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


def _span(numbers: list[int]) -> str:
    """1, 4, 5, 6 as "1, 4-6"."""
    runs: list[list[int]] = []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def blocks(headings: list[str]) -> list[list[int]]:
    """The column ranges of lists set side by side: the first column's own heading comes back, and every
    range has the same headings. Empty when the headings do not show it."""
    # words only: OCR reads a piece of a ruling line into some headings
    leaves = [
        " ".join(_HEADING_WORD.findall(h.rsplit(" - ", 1)[-1].replace("&#124;", " ").casefold()))
        for h in headings
    ]
    if not leaves or not leaves[0] or leaves[0] not in leaves[1:]:
        return []
    size = leaves.index(leaves[0], 1)
    starts = range(0, len(leaves), size)
    if size < 2 or len(leaves) % size or any(leaves[i : i + size] != leaves[:size] for i in starts):
        return []
    return [list(range(i, i + size)) for i in starts]


def _within(word: str, count: Callable[[str], int], budget: int) -> list[str]:
    if len(word) <= 1 or count(word) <= budget:
        return [word]
    half = len(word) // 2
    return [*_within(word[:half], count, budget), *_within(word[half:], count, budget)]


def by_lines(text: str, count: Callable[[str], int], budget: int) -> list[str]:
    """A text as pieces within the budget, cut at line ends and, in a line that is too long, at blanks."""
    units: list[tuple[str, str]] = []
    for row in text.split("\n"):
        if count(row) <= budget:
            units.append(("\n", row))
            continue
        bits = [b for w in row.split() for b in _within(w, count, budget)]
        units.extend(("\n" if i == 0 else " ", b) for i, b in enumerate(bits))
    pieces: list[str] = []
    part = ""
    for joint, unit in units:
        longer = f"{part}{joint}{unit}" if part else unit
        if part and count(longer) > budget:
            pieces.append(part)
            part = unit
        else:
            part = longer
    return [p for p in [*pieces, part] if p.strip()]


def _shown(view: View, row: int, columns: list[int]) -> list[str]:
    """The cells of one row in a column part; a group row keeps its text in a part without column 0."""
    if row in view.sections and columns[0] != 0:
        return [view.rows[row][0], *[""] * (len(columns) - 1)]
    return [view.rows[row][c] for c in columns]


@dataclass
class _Rows:
    """The rows of one piece: the data rows it holds (0-based, context not counted) and their lines."""

    first: int
    last: int
    lines: list[str]
    part: str = ""


def pack(
    view: View, before: str, count: Callable[[str], int], budget: int, limit: int = MAX_PIECES
) -> list[str]:
    """Chunk texts of whole rows, each with the context, the note and the headings, none over ``budget``. A
    table that needs more than one says in each which rows and columns it holds; a row under a group row
    repeats that row. Lists set side by side are cut between the lists; other column parts repeat the first
    column and are marked. ``CannotSplit`` when the limits do not allow that."""
    width, height = len(view.headings), len(view.rows)
    if width * height > MAX_TABLE_CELLS:
        raise CannotSplit
    costs = [[count(c) + 1 for c in r] for r in view.rows]
    lead = [t for t in (_short(before), view.note) if t]
    table = f"Table on page {view.page}" if view.page else "Table"

    def reserve(columns: list[int]) -> int:
        said = _span([c + 1 for c in columns])
        return count(f"[{table}; rows 9999-9999 of 9999; columns {said} of {width}; part 99 of 99]") + 1

    def head(columns: list[int]) -> str:
        headings, _ = _fitted([view.headings[c] for c in columns], count, budget // 2)
        return "\n\n".join([*lead, render(headings, [])]) + "\n"

    def fits(columns: list[int]) -> bool:
        base = count(head(columns)) + reserve(columns)
        rows = sorted(sum(r[c] for c in columns) for r in costs) or [0]
        return base * 2 <= budget and base + rows[(len(rows) - 1) * 4 // 5] <= budget

    every = list(range(width))
    parts = [every]
    if width > 2 and count("\n".join([head(every), *map(line, view.rows)])) > budget and not fits(every):
        lists = blocks(view.headings)
        if not lists or any(len(g) > 2 and not fits(g) for g in lists):  # or a list cut by columns
            view.split_columns = True
            lead.append(NOTE_COLUMNS)
        parts = []
        for group in lists or [every]:
            if lists and fits(group):
                parts.append(group)
                continue
            column = 1
            while column < len(group):
                columns = [group[0], group[column]]
                column += 1
                while column < len(group) and fits([*columns, group[column]]):
                    columns.append(group[column])
                    column += 1
                parts.append(columns)

    found: list[tuple[list[int], _Rows]] = []
    for columns in parts:
        room = budget - reserve(columns)
        for rows in _pieces(view, columns, head(columns), count, room, limit - len(found)):
            found.append((columns, rows))

    out: list[str] = []
    if len(before) > CONTEXT_CHARS:
        out.extend(_plain(before, count, budget))
    cut = sorted(
        {
            c
            for columns in parts
            for c, text in zip(
                columns, _fitted([view.headings[c] for c in columns], count, budget // 2)[0], strict=True
            )
            if text != view.headings[c]
        }
    )
    for c in cut:  # a heading too long for the header row is written out once, under its column number
        label = f"[{table}; full heading of column {c + 1} of {width}]"
        room = budget - count(label) - 1
        out.extend(f"{label}\n{p}" for p in _plain(view.headings[c], count, room))
    split = len(found) > 1
    for columns, rows in found:
        text = head(columns) + "\n".join(rows.lines)
        if split:
            said = [table]
            if height:
                said.append(f"rows {_span(list(range(rows.first + 1, rows.last + 2)))} of {height}")
            if len(columns) < width:
                said.append(f"columns {_span([c + 1 for c in columns])} of {width}")
            if rows.part:
                said.append(rows.part)
            text = f"[{'; '.join(said)}]\n{text}"
        out.append(text.rstrip())
    if len(out) > limit or any(count(t) > budget for t in out):
        raise CannotSplit
    return out


def _pieces(
    view: View, columns: list[int], head: str, count: Callable[[str], int], budget: int, limit: int
) -> list[_Rows]:
    texts = [line(_shown(view, k, columns)) for k in range(len(view.rows))]
    costs = [count(t + "\n") for t in texts]
    base = count(head)
    if not texts:
        return [_Rows(0, -1, [])]
    pieces: list[_Rows] = []
    current: list[str] = []
    used, first = base, 0

    def add(rows: _Rows) -> None:
        pieces.append(rows)
        if len(pieces) > limit:
            raise CannotSplit

    for k, text in enumerate(texts):
        if current and used + costs[k] > budget:
            add(_Rows(first, k - 1, current))
            current, used = [], base
        if not current:
            first = k
            group = max((s for s in view.sections if s < k), default=None)
            if group is not None and k not in view.sections:  # never left out: cut short instead
                cells = _shown(view, group, columns)
                context = line(_fitted(cells, count, budget // 4)[0])
                current.append(context)
                used += count(context + "\n")
        if used + costs[k] > budget:
            room = max(budget - used, budget // 4)
            split = _split(_shown(view, k, columns), count, room, limit - len(pieces))
            for n, cells in enumerate(split, 1):
                add(_Rows(k, k, [*current, line(cells)], f"part {n} of {len(split)} of this row"))
            current, used = [], base
        else:
            current.append(text)
            used += costs[k]
    if current:
        add(_Rows(first, len(texts) - 1, current))
    return pieces


def _split(cells: list[str], count: Callable[[str], int], room: int, limit: int) -> list[list[str]]:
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
                if len(out) >= limit:
                    raise CannotSplit
            part.append(word)
        out.append(row(part))
    return out
