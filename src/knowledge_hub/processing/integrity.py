"""The check for unreadable text in a converter answer (plan 142, 3.1; pure).

Unreadable characters are U+FFFD and private-use characters. The share of them in a text decides, by
scope: the document, a page, a table, a block and a heading. The worst scope decides the verdict. The
figures that come out are counts and page numbers, never text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

GATE = 1  # the version of the check; a change of a limit raises it

Verdict = Literal["ok", "held", "failed"]

# A limit is (minimum count, minimum share in percent); a count alone has percent 0.
DOCUMENT_FAILED = (20, 5)
DOCUMENT_HELD = ((50, 0), (5, 1))
DOCUMENT_HELD_INSIDE = 10
PAGE_FAILED = (20, 10)
PAGE_HELD = ((5, 1),)
PAGE_HELD_INSIDE = 10
TABLE_FAILED = (10, 10)
TABLE_HELD = ((3, 0),)
BLOCK_FAILED = (50, 20)
BLOCK_HELD = ((5, 1),)
HEADING_HELD = 3  # a heading never fails
PAGE_LIST_LIMIT = 20

_UNREADABLE = re.compile("[\ufffd\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")
_BLANK_LINE = re.compile(r"\n[ \t\r\f\v]*\n")
_BULLET_PREFIX = 200  # a bullet or icon sits at the start of its line, not far into it
_BULLET_OK = frozenset("|-*#")


@dataclass(frozen=True)
class Integrity:
    verdict: Verdict
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class _Count:
    replacement: int = 0
    private: int = 0
    inside: int = 0
    nonspace: int = 0

    @property
    def total(self) -> int:
        return self.replacement + self.private

    def share(self) -> float:
        return self.total / self.nonspace if self.nonspace else 0.0


_EMPTY = _Count()


def _bullet(text: str, i: int) -> bool:
    """A lone sign at the start of a line (a bullet or an icon) is not damage."""
    prev = text[i - 1] if i > 0 else " "
    nxt = text[i + 1] if i + 1 < len(text) else " "
    for c in (prev, nxt):
        if not (c.isspace() or c == "|"):
            return False
    # look back only as far as a bullet's prefix can reach: linear on a text of one long line
    newline = text.rfind("\n", max(0, i - _BULLET_PREFIX - 1), i)
    if newline < 0:
        if i > _BULLET_PREFIX:  # no line start within reach
            return False
        start = 0  # the window reached the start of the text: this is the first line
    else:
        start = newline + 1
    return all(c.isspace() or c in _BULLET_OK for c in text[start:i])


def _count(text: str) -> _Count:
    """The unreadable characters of a text; one that is a bullet or an icon is ignored."""
    if not text:
        return _EMPTY
    replacement = private = inside = 0
    n = len(text)
    for m in _UNREADABLE.finditer(text):
        i = m.start()
        if _bullet(text, i):
            continue
        if text[i] == "\ufffd":
            replacement += 1
        else:
            private += 1
        if (i > 0 and text[i - 1].isalnum()) or (i + 1 < n and text[i + 1].isalnum()):
            inside += 1
    return _Count(replacement, private, inside, sum(map(len, text.split())))


def _reaches(c: _Count, limit: tuple[int, int]) -> bool:
    count, percent = limit
    return c.total >= count and c.total * 100 >= percent * c.nonspace


def _verdict(
    c: _Count,
    failed: tuple[int, int] | None,
    held: tuple[tuple[int, int], ...],
    inside: int | None = None,
) -> Verdict:
    if c.total == 0:
        return "ok"
    if failed is not None and _reaches(c, failed):
        return "failed"
    if any(_reaches(c, h) for h in held) or (inside is not None and c.inside >= inside):
        return "held"
    return "ok"


_RANK = {"ok": 0, "held": 1, "failed": 2}


def _worst(*verdicts: Verdict) -> Verdict:
    return max(verdicts, key=_RANK.__getitem__, default="ok")


def _join(counts: list[_Count]) -> _Count:
    return _Count(
        sum(c.replacement for c in counts),
        sum(c.private for c in counts),
        sum(c.inside for c in counts),
        sum(c.nonspace for c in counts),
    )


def _single_page(chunk: dict[str, Any]) -> int | None:
    start, end = chunk.get("page_from"), chunk.get("page_to")
    return start if start is not None and start == end else None


def _pages_of(chunk: dict[str, Any]) -> tuple[int, int] | None:
    """The first and last page of a chunk, or None when the span is missing or not credible."""
    start, end = chunk.get("page_from"), chunk.get("page_to")
    if start is None or end is None or end < start or end - start > 1000:
        return None
    return start, end


def _merge(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Join page spans that overlap or touch: the count of pages stays exact with no page list in memory."""
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _page_list(spans: list[tuple[int, int]]) -> tuple[int, list[int]]:
    """The count of pages of some spans and the first PAGE_LIST_LIMIT of them."""
    merged = _merge(spans)
    page_count = sum(end - start + 1 for start, end in merged)
    listed: list[int] = []
    for start, end in merged:
        listed.extend(range(start, min(end, start + PAGE_LIST_LIMIT - len(listed) - 1) + 1))
        if len(listed) >= PAGE_LIST_LIMIT:
            break
    return page_count, listed


def _figures(count: _Count) -> dict[str, int]:
    return {"replacement_chars": count.replacement, "private_use_chars": count.private}


def _texts(markdown: str, chunks: list[dict[str, Any]]) -> list[str]:
    parts = [markdown]
    for c in chunks:
        parts.extend((c.get("text", ""), c.get("embed_text", ""), *c.get("headings", [])))
    return parts


def measure(markdown: str, chunks: list[dict[str, Any]]) -> Integrity:
    """Judge the normalized Markdown and chunks. An AI chunk is measured as a block only and can only hold."""
    if not any(_UNREADABLE.search(t) for t in _texts(markdown, chunks)):
        # nothing to count: skip the rest at once
        return Integrity("ok", {
            "gate": GATE, "replacement_chars": 0, "private_use_chars": 0, "share": 0.0,
            "affected_chunks": 0, "affected_page_count": 0, "affected_pages": [],
            "by_text": {k: _figures(_EMPTY) for k in ("markdown", "chunks", "embedded")},
            "limits_reached": {"document": 0, "page": 0, "table": 0, "block": 0, "heading": 0},
            "unreadable_page_count": 0, "unreadable_pages": [],
        })
    md = _count(markdown)
    md_verdict = _verdict(md, DOCUMENT_FAILED, DOCUMENT_HELD, DOCUMENT_HELD_INSIDE)
    verdict = md_verdict
    block_limits = 0
    if md.total:
        for block in _BLANK_LINE.split(markdown):
            block_verdict = _verdict(_count(block), BLOCK_FAILED, BLOCK_HELD)
            block_limits += block_verdict != "ok"
            verdict = _worst(verdict, block_verdict)

    native_counts: list[_Count] = []
    embed_counts: list[_Count] = []
    table_limits = heading_limits = 0
    unreadable_spans: list[tuple[int, int]] = []
    pages: dict[int, list[_Count]] = {}
    affected_chunks = 0
    affected_spans: list[tuple[int, int]] = []

    for chunk in chunks:
        ai = bool(chunk.get("ai"))
        text = _count(chunk.get("text", ""))
        embed = _count(chunk.get("embed_text", ""))
        own = _worst(
            _verdict(text, BLOCK_FAILED, BLOCK_HELD),
            _verdict(embed, BLOCK_FAILED, BLOCK_HELD),
        )
        block_limits += own != "ok"
        if ai:
            own = "held" if own != "ok" else "ok"
        else:
            native_counts.append(text)
            embed_counts.append(embed)
            page = _single_page(chunk)
            if page is not None:
                pages.setdefault(page, []).append(text)
            if chunk.get("table"):
                table_verdict = _verdict(text, TABLE_FAILED, TABLE_HELD)
                table_limits += table_verdict != "ok"
                own = _worst(own, table_verdict)
            headings = _count(" ".join(chunk.get("headings", [])))
            if headings.total >= HEADING_HELD:
                heading_limits += 1
                own = _worst(own, "held")
            if text.total + embed.total + headings.total > 0:
                unreadable_span = _pages_of(chunk)
                if unreadable_span is not None:
                    unreadable_spans.append(unreadable_span)
        verdict = _worst(verdict, own)
        if own != "ok":
            affected_chunks += 1
            span = _pages_of(chunk)
            if span is not None:
                affected_spans.append(span)

    chunk_total = _join(native_counts)
    chunk_verdict = _verdict(chunk_total, DOCUMENT_FAILED, DOCUMENT_HELD, DOCUMENT_HELD_INSIDE)
    verdict = _worst(verdict, chunk_verdict)
    page_limits = 0
    for page, counts in pages.items():
        page_verdict = _verdict(_join(counts), PAGE_FAILED, PAGE_HELD, PAGE_HELD_INSIDE)
        if page_verdict != "ok":
            page_limits += 1
            affected_spans.append((page, page))
        verdict = _worst(verdict, page_verdict)

    main = md if md.total >= chunk_total.total else chunk_total
    page_count, listed = _page_list(affected_spans)
    unreadable_count, unreadable_listed = _page_list(unreadable_spans)
    document_limit = md_verdict != "ok" or chunk_verdict != "ok"
    metrics = {
        "gate": GATE,
        "replacement_chars": main.replacement,
        "private_use_chars": main.private,
        "share": round(max(md.share(), chunk_total.share()), 4),
        "affected_chunks": affected_chunks,
        "affected_page_count": page_count,
        "affected_pages": listed,
        "by_text": {
            "markdown": _figures(md),
            "chunks": _figures(chunk_total),
            "embedded": _figures(_join(embed_counts)),
        },
        "limits_reached": {
            "document": int(document_limit),
            "page": page_limits,
            "table": table_limits,
            "block": block_limits,
            "heading": heading_limits,
        },
        "unreadable_page_count": unreadable_count,
        "unreadable_pages": unreadable_listed,
    }
    return Integrity(verdict, metrics)
