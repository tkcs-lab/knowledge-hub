"""The snippet of a search hit (plan 154, 3.6): the start of prose, or the matching rows of a table."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

CHARS = 400
TABLE_CHARS = 1200  # the most a table snippet holds
GAP = "…"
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


def snippet(text: str, query: str, *, context: bool = True) -> str:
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
            if shown or not best:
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
    if last < len(rows) - 1 or any(x.strip() for x in lines[end:]):
        out.append(GAP)
    result = "\n".join(out)
    if len(result) <= TABLE_CHARS:
        return result
    return snippet(text, query, context=False) if prose else "\n".join([*notes, TOO_LONG])


# --- doubt beside a passage (plan 163, 3.11) ---------------------------------------------------------------
#
# The findings of an assessment stay in ``kh.assessments``. An answer reads the checks of the newest
# assessment of the chunk's rendition (for the derivation it shows) and reports, before any snippet is cut,
# the findings whose page and box touch the chunk. A finding without a page lies on every passage of its
# rendition (3.18). All values are read from the stored chunk and never from the snippet.

NOTICE = "(table without recognized column headings)"  # what the converter writes in front of such a table
HEADER_UNKNOWN = "header_unknown"
INCOMPLETE = "incomplete_checks"
MAX_REASONS = 5
TOLERANCE = 1.0  # points around a chunk box, as the derived checks use
_DOUBT = ("uncertain", "failed", "unavailable")  # the outcomes of a check that count as a finding
NOT_ASSESSED = "not_assessed"
CONTROLS = "control_state"
# The checks whose findings sit on a heading, which lies above the passages it governs and so touches none
# of their boxes. Their unresolved findings are carried to those passages (``carry_orphans``). A finding of
# another check that no chunk covers stays as it was stored: tests/integration/test_e2e_formats.py asserts
# that limit for a control the reading lacks on a picture (PICTURE_LIMITS).
HEADING_CHECKS = frozenset({"heading_scope", "derived_headings"})


@dataclass(frozen=True)
class Place:
    """Where a passage lies: its pages, the boxes ``[page, l, t, r, b]`` of its chunk and its text."""

    page_from: int | None = None
    page_to: int | None = None
    boxes: tuple[tuple[float, ...], ...] = ()
    text: str = ""
    header_unknown: bool = False
    heading_path: str = ""  # the chunk's heading path, joined with " > "


@dataclass(frozen=True)
class Doubt:
    """The retrieval fields that an assessment adds to a passage (``None``: not converted)."""

    assessment: str | None = None
    reasons: tuple[str, ...] = ()
    recognition: str | None = None
    form_uncertain: bool | None = None

    def fields(self) -> dict[str, Any]:
        return {
            "assessment": self.assessment,
            "assessment_reasons": list(self.reasons) if self.assessment is not None else None,
            "recognition": self.recognition,
            "form_uncertain": self.form_uncertain,
        }


def place_of(
    text: str, locator: Any, page_from: int | None, page_to: int | None, heading_path: str = ""
) -> Place:
    """The place of a stored chunk; the locator is the chunk's ``locator`` column."""
    loc = locator if isinstance(locator, dict) else {}
    boxes = tuple(
        tuple(float(x) for x in b)
        for b in loc.get("boxes") or []
        if isinstance(b, list) and len(b) == 5 and all(isinstance(x, int | float) for x in b)
    )
    return Place(page_from, page_to, boxes, text, loc.get("header_unknown") is True, heading_path or "")


def _overlap(a: list[float], b: tuple[float, ...]) -> bool:
    t = TOLERANCE
    return a[0] <= b[2] + t and b[0] <= a[2] + t and a[1] <= b[3] + t and b[1] <= a[3] + t


def _touches(locator: dict[str, Any], place: Place | None) -> bool:
    """Whether a finding lies on the passage. No place means the whole rendition (a whole read)."""
    page = locator.get("page")
    if place is None or not isinstance(page, int):
        return True  # a finding of the whole document (Word, PowerPoint, Excel, HTML have no page, 3.18)
    carry = locator.get("carry")
    if isinstance(carry, dict):  # a finding that no chunk box touches, carried to its surroundings
        lo, hi = _span(place)
        return (
            lo is not None
            and hi is not None
            and lo <= carry["pages"][1]
            and hi >= carry["pages"][0]
            or _top(place.heading_path) in carry["under"]
        )
    on = [b for b in place.boxes if int(b[0]) == page]
    spans = place.page_from is not None and place.page_to is not None
    if not (on or (spans and place.page_from <= page <= place.page_to) or (not spans and not place.boxes)):
        return False
    box = locator.get("box")
    if not on or not isinstance(box, list) or len(box) != 4:
        return True  # a finding of the page, or a chunk without a box on it
    # A box with the origin at the bottom (top below bottom) cannot be set against the top-left box of a
    # finding without the page size: it counts as touching, so doubt is never lost to a coordinate system.
    return any(b[2] > b[4] or _overlap(box, b[1:]) for b in on)


def _span(place: Place) -> tuple[int | None, int | None]:
    """The first and last page of a passage (from its columns, else from its boxes)."""
    if place.page_from is not None and place.page_to is not None:
        return place.page_from, place.page_to
    pages = [int(b[0]) for b in place.boxes]
    return (min(pages), max(pages)) if pages else (None, None)


def _top(heading_path: str) -> str:
    """The first heading of a heading path ("" for a passage without one)."""
    return heading_path.split(" > ", 1)[0]


def carry_orphans(checks: Any, places: list[Place]) -> Any:
    """Keep every unresolved finding of a heading check on a passage, also one that no chunk box touches.

    A finding with a page and a box that touches no chunk of the rendition (a heading lies above the table
    that follows it) would be lost to every passage although the assessment says uncertain. It is carried to
    the passages at its page and to the next page that holds a passage, and to every passage under the same
    first heading as those; when no passage lies at or after its page, it lies on every passage (the locator
    loses its page). Nothing else changes: outcomes and the other locators stay as stored, so this can add a
    reason to a passage and never takes one away or turns an outcome into clear.
    """
    if not isinstance(checks, list) or not places:
        return checks
    out: list[Any] = []
    for check in checks:
        if not (
            isinstance(check, dict)
            and check.get("check") in HEADING_CHECKS
            and check.get("outcome") in _DOUBT
            and check.get("locators")
        ):
            out.append(check)
            continue
        locators = []
        for loc in check["locators"]:
            if (
                isinstance(loc, dict)
                and not loc.get("resolved")
                and isinstance(loc.get("page"), int)
                and not any(_touches(loc, p) for p in places)
            ):
                loc = _carried(loc, places)
            locators.append(loc)
        out.append({**check, "locators": locators})
    return out


def _carried(loc: dict[str, Any], places: list[Place]) -> dict[str, Any]:
    page = loc["page"]
    spans = [(p, *_span(p)) for p in places]
    later = [(p, lo, hi) for p, lo, hi in spans if lo is not None and hi is not None and hi >= page]
    if not later:
        return {k: v for k, v in loc.items() if k not in ("page", "box")}  # the place cannot be told
    nxt = min((lo for _, lo, _ in later if lo > page), default=page)
    window = [p for p, lo, _ in later if lo <= nxt]
    under = sorted({_top(p.heading_path) for p in window if p.heading_path})
    return {**{k: v for k, v in loc.items() if k != "box"}, "carry": {"pages": [page, nxt], "under": under}}


def _findings(checks: list[dict[str, Any]], place: Place | None) -> tuple[list[str], bool | None]:
    """The reason codes of the findings that touch ``place`` in check order, and the state of the controls."""
    reasons: list[str] = []
    control: bool | None = None
    for check in checks:
        outcome = check.get("outcome")
        name = check.get("check")
        if outcome == "not_run":
            continue
        found = outcome in _DOUBT
        hits = [
            loc
            for loc in (check.get("locators") or [])
            if found and isinstance(loc, dict) and not loc.get("resolved") and _touches(loc, place)
        ]
        if found and not check.get("locators"):
            hits = [{"reason": check.get("reason") or name}]  # a finding with no place lies everywhere
        if name == CONTROLS:
            control = bool(hits)
        for loc in hits:
            code = loc.get("reason")
            if isinstance(code, str) and code == "no_header" and HEADER_UNKNOWN not in reasons:
                reasons.insert(0, HEADER_UNKNOWN)
            if isinstance(code, str) and code not in reasons:
                reasons.append(code)
    return reasons, control


def doubt(
    *,
    converted: bool,
    outcome: str | None,
    checks: Any,
    recognition: str | None,
    place: Place | None,
    notice: bool = False,
) -> Doubt:
    """The fields of one passage (``place``) or, with ``place`` of ``None``, of a whole rendition.

    ``converted`` is false for authored text, records and datasets (every field null); ``outcome`` is the
    outcome of the newest assessment of the shown derivation, or ``None`` when there is none (not assessed).
    ``notice`` says that the text read as a whole holds the notice of a table without headings.
    """
    if not converted:
        return Doubt()
    rec = recognition  # "legacy" for a text made before recognitions were stored (the query says so)
    unknown = notice or (place is not None and (place.header_unknown or NOTICE in place.text))
    if outcome is None or not isinstance(checks, list):
        return Doubt(NOT_ASSESSED, (HEADER_UNKNOWN,) if unknown else (), rec)
    rows = [c for c in checks if isinstance(c, dict)]
    reasons, control = _findings(rows, place)
    if unknown and HEADER_UNKNOWN not in reasons:
        reasons.insert(0, HEADER_UNKNOWN)
    if outcome != "clear" and any(c.get("outcome") == "not_run" for c in rows) and INCOMPLETE not in reasons:
        reasons.append(INCOMPLETE)
    ran = any(c.get("check") == CONTROLS and c.get("outcome") != "not_run" for c in rows)
    return Doubt(outcome, tuple(reasons[:MAX_REASONS]), rec, control if ran else None)


def merge(parts: list[Doubt]) -> Doubt:
    """One answer over several passages (a section): the worst assessment is the one of the rendition,
    reasons are joined in order, a control in doubt anywhere is in doubt."""
    if not parts:
        return Doubt()
    reasons = list(dict.fromkeys(r for p in parts for r in p.reasons))
    known = [p.form_uncertain for p in parts if p.form_uncertain is not None]
    first = parts[0]
    form = any(known) if known else None
    return Doubt(first.assessment, tuple(reasons[:MAX_REASONS]), first.recognition, form)
