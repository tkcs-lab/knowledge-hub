"""The snippet of a search hit (plan 154, 3.6): the start of prose, or the matching rows of a table."""

from __future__ import annotations

import re

CHARS = 400
TABLE_CHARS = 1200  # the most a table snippet holds
GAP = "…"
WINDOW = 240  # characters of text after a table shown around a match
QUERY_CHARS = 1000  # the part of a query that is read
QUERY_WORDS = 32  # the most distinct query words matched, so the cost per hit does not grow with the query
# the lines the converter writes about a table (kh_convert.tables); they qualify its rows
NOTES = (
    "[Column headings",
    "[Some checkboxes",
    "[This table",
    "[Split by columns",
    "[Table on page",
    "[Table;",
)
TOO_WIDE = "[This table is too wide to show here; read the section]"
TOO_LONG = "[The matching rows are too long to show here; read the section]"
_SEPARATOR = re.compile(r"^\|(?:\s*:?-+:?\s*\|)+$")
_WORD = re.compile(r"\w+")
GROUP_ROW = "| [group] "  # the converter writes it for a row that one cell spans


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.casefold()) if len(w) > 1}


def _asked(query: str) -> set[str]:
    """The first ``QUERY_WORDS`` distinct words of the first ``QUERY_CHARS`` characters of the query."""
    words = dict.fromkeys(w for w in _WORD.findall(query[:QUERY_CHARS].casefold()) if len(w) > 1)
    return set(list(words)[:QUERY_WORDS])


def _matches(word: str, words: set[str]) -> bool:
    """The same word, or one that starts with the other (4 characters or more), for plurals and endings."""
    return word in words or any(
        min(len(word), len(w)) >= 4 and (w.startswith(word) or word.startswith(w)) for w in words
    )


def _cells(row: str) -> list[str]:
    return [c.strip() for c in row.strip()[1:-1].split("|")]


def _line(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _cut(row: str, asked: set[str], limit: int) -> str:
    """A row within ``limit`` with every column kept: long cells are cut around their first matching word."""
    cells = _cells(row)
    cap = max(len(c) for c in cells)
    while len(row) > limit and cap > 8:
        cap //= 2
        short = []
        for cell in cells:
            prefix = "[group] " if cell.startswith("[group] ") else ""
            cell = cell[len(prefix) :]
            if len(cell) > cap:
                found = next(
                    (m.start() for m in _WORD.finditer(cell) if _matches(m.group().casefold(), asked)), 0
                )
                start = max(0, min(found - cap // 3, len(cell) - cap))
                cell = (GAP if start else "") + cell[start : start + cap] + GAP
            short.append(prefix + cell)
        row = _line(short)
    return row


def _window(text: str, asked: set[str]) -> str:
    """Some text around the first matching word of ``text``; empty when no word matches."""
    hit = next((m.start() for m in _WORD.finditer(text) if _matches(m.group().casefold(), asked)), None)
    if hit is None:
        return ""
    start = max(0, min(hit - WINDOW // 3, len(text) - WINDOW))
    return (
        (GAP if start else "")
        + text[start : start + WINDOW].strip()
        + (GAP if start + WINDOW < len(text) else "")
    )


def snippet(text: str, query: str, *, context: bool = True) -> str:
    """The snippet, never longer than ``TABLE_CHARS``: a last cut holds it, whatever the notes add."""
    return _snippet(text, query, context=context)[:TABLE_CHARS]


def _snippet(text: str, query: str, *, context: bool = True) -> str:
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
    before = lines[: at - 1]
    notes = [x for x in before if x.startswith(NOTES) and x.endswith("]") and len(x) <= 300]
    prose = "\n".join(x for x in before if x not in notes).strip()[:CHARS] if context else ""
    notes = list(dict.fromkeys(notes))[:4]
    asked = _asked(query)
    heading = _cut(lines[at - 1], asked, TABLE_CHARS // 2)
    top = "\n".join([*notes, prose]).strip()
    if len(heading) > TABLE_CHARS // 2:
        return "\n".join([*notes, TOO_WIDE])
    head = (top + "\n\n" if top else "") + heading + "\n" + lines[at]
    if not rows:
        return head if len(head) <= TABLE_CHARS else "\n".join([*notes, TOO_WIDE])
    row_words = [_words(r) for r in rows]  # once per row
    scores = [sum(_matches(w, found) for w in asked) for found in row_words]
    best = max(scores)
    order = [i for i in sorted(range(len(rows)), key=lambda i: (-scores[i], i)) if scores[i]]
    limit = max((TABLE_CHARS if best else CHARS) - 2, len(head) + 100)
    used, shown = len(head), {}
    for i in order or range(len(rows)):
        group = next((k for k in range(i, -1, -1) if rows[k].startswith(GROUP_ROW)), None)
        wanted = [k for k in dict.fromkeys([group, i] if best else [i]) if k is not None and k not in shown]
        cost = sum(len(rows[k]) + 3 for k in wanted)
        if used + cost > limit:
            if shown:
                break
            share = (limit - used) // len(wanted) - 3  # one long row, with its group row
            for k in wanted:
                shown[k] = _cut(rows[k], asked, share)
            break
        shown.update({k: rows[k] for k in wanted})
        used += cost
    out, last = [head], -1
    for i in sorted(shown):
        if i != last + 1:
            out.append(GAP)
        out.append(shown[i])
        last = i
    after = "\n".join(lines[end:]).strip()
    if last < len(rows) - 1 or after:
        out.append(GAP)
    if after and not best and (found := _window(after, asked)):
        out.append(found)  # no row matches but the text after the table does
    result = "\n".join(out)
    if len(result) <= TABLE_CHARS:
        return result
    return _snippet(text, query, context=False) if prose else "\n".join([*notes, TOO_LONG])
