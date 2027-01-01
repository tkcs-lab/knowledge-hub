"""Source facts of the further conditions of a policy (plan 163, 3.17): ``source_text_layer`` and
``no_form_controls``, each version 1.

A fact is a statement about the original, measured from the original (and the reading it was made on), with
one of four states: ``confirmed`` (the original itself shows that the condition holds), ``disproven`` (the
original itself shows that it does not), ``unknown`` (the evidence is missing, incomplete or doubtful; the
reason says which) and ``not_applicable`` (the format has no such property). Only ``confirmed`` meets a
condition. A fact adds nothing to a measurement and nothing to a verdict; it is never a finding.

The text of the reading is never evidence of a text layer: a scanned page with recognized text is
``disproven`` (``no_text_layer``), never ``confirmed``. The absence of controls in the reading is never
evidence on its own either: a reading without controls of a page without a text layer gives ``unknown``
(``page_without_text_layer``), because a scan can show a printed box that no vector reveals. The recognized
controls are the check box items of the reading (``text.read``) and the form items of the document; for a
Word, PowerPoint, Excel or HTML file they are those of ``markup_checks`` (the reading of a markup original
has no provenance, which ``text.read`` needs).

``numbers`` are counts, in this order. ``source_text_layer``: pages compared, pages in all.
``no_form_controls``: a PDF gives form fields, widgets, box glyphs, drawn boxes, recognized controls, pages in
all; a picture gives drawn boxes, recognized controls, pages in all; a markup file gives control elements, box
glyphs, recognized controls, embedded pictures. Facts hold codes, pages and counts, never a word.

Codes beyond the two tables of 3.17, for a state that no table row covers: ``page_not_in_reading`` (a page of
the original that the reading does not have), ``page_count_differs`` (every page confirmed, but the reading
has another number of pages), ``pages_truncated`` (more than ``MAX_PAGES`` pages), ``unreadable_characters``
as a reason of an ``unknown`` ``no_form_controls`` page (a character whose glyph cannot be known may be a
check box), ``page_unreadable`` and ``check_error``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from kh_convert.evidence import controls, text
from kh_convert.symbol_fonts import FIRST_CODE, FONTS
from kh_convert.text_repair import symbol, symbol_font

VERSIONS: dict[str, int] = {"source_text_layer": 1, "no_form_controls": 1}
MAX_FACT_AREAS = 200  # OCR areas per document, beyond those of text_agreement
MAX_PAGES = 2000  # pages a fact names; a longer document is unknown unless a page is disproven
BOX_GLYPHS = frozenset("\u2610\u2611\u2612\u25a1" + "".join(chr(c) for c in range(0x2713, 0x2719)))
# what the symbol fonts of ``symbol_fonts.py`` draw as a box: the glyphs above, Wingdings' shadowed boxes,
# its ballot box with a light X and Webdings' white square
SYMBOL_BOX_GLYPHS = BOX_GLYPHS | frozenset("\u2751\u2752\u2bbd\u2b1c")
PRIVATE = range(0xE000, 0xF900)


@dataclass(frozen=True)
class FactPage:
    page: int
    state: str
    reason: str | None = None

    def wire(self) -> dict[str, Any]:
        return {"page": self.page, "state": self.state, "reason": self.reason}


@dataclass(frozen=True)
class Fact:
    fact: str
    version: int
    state: str
    reason: str | None
    pages: tuple[FactPage, ...] = ()
    numbers: tuple[float, ...] = ()

    def wire(self) -> dict[str, Any]:
        return {
            "fact": self.fact,
            "version": self.version,
            "state": self.state,
            "reason": self.reason,
            "pages": [p.wire() for p in self.pages[:MAX_PAGES]],
            "numbers": [round(float(v), 4) for v in self.numbers[:20]],
        }


def _fact(name: str, state: str, reason: str | None, pages: Sequence[FactPage] = (), *counts: int) -> Fact:
    return Fact(name, VERSIONS[name], state, reason, tuple(pages), tuple(float(c) for c in counts))


def _decide(
    name: str, pages: list[FactPage], total: int, counts: Sequence[int], unknown_reason: str | None = None
) -> Fact:
    """The fact of the document from its pages: a disproven page decides (the first), else a document longer
    than ``MAX_PAGES`` is unknown, else the first unknown page, else ``unknown_reason`` when given, else
    confirmed."""
    shown = pages[:MAX_PAGES]
    disproven = [p for p in pages if p.state == "disproven"]
    unknown = [p for p in pages if p.state != "confirmed" and p.state != "disproven"]
    if disproven:
        return _fact(name, "disproven", disproven[0].reason, shown, *counts)
    if total > MAX_PAGES:
        return _fact(name, "unknown", "pages_truncated", shown, *counts)
    if unknown:
        return _fact(name, "unknown", unknown[0].reason, shown, *counts)
    if unknown_reason:
        return _fact(name, "unknown", unknown_reason, shown, *counts)
    return _fact(name, "confirmed", None, shown, *counts)


# --- what a page draws ---


def _glyphs(page: Any) -> tuple[int, bool]:
    """``(box glyphs, an unresolvable character)`` of the words of a page: a box glyph of the text layer, of a
    private-use code of a known symbol font, or of a character code of a symbol font; a private-use,
    replacement or control character whose glyph cannot be known."""
    boxes, unresolved = 0, False
    for word in page.words:
        font = symbol_font(word.font) if word.font else None
        for ch in word.text:
            shown = ch
            if font is not None:
                if ord(ch) in PRIVATE:
                    shown = symbol(ch, font) or ""
                elif FIRST_CODE <= ord(ch) < FIRST_CODE + len(FONTS[font]):
                    shown = FONTS[font][ord(ch) - FIRST_CODE]
            if shown in SYMBOL_BOX_GLYPHS:
                boxes += 1
            elif text.UNREADABLE.search(shown) or (shown == "" and ch):
                unresolved = True
    return boxes, unresolved


def _recognized(document: Any, reading: Any) -> dict[int, int]:
    """Recognized controls by page: the check boxes of the reading and the form items of the document."""
    from docling_core.types.doc import FormItem

    found: dict[int, int] = {n: len(c) for n, c in reading.controls.items() if c}
    for item, _ in document.iterate_items():
        if isinstance(item, FormItem) and getattr(item, "prov", None):
            page = int(item.prov[0].page_no)
            found[page] = found.get(page, 0) + 1
    return found


# --- a PDF ---


def _text_layer(source: Any, document: Any, reading: Any, numbers: range) -> tuple[list[FactPage], int]:
    done = text.line_readings(source, document)
    engine, budget, compared = done.engine, MAX_FACT_AREAS, 0
    pages: list[FactPage] = []
    for n in numbers:
        page = source.page(n)
        if page is None:
            pages.append(FactPage(n, "unknown", "page_unreadable"))
        elif not page.words:
            pages.append(FactPage(n, "disproven", "no_text_layer"))
        elif any(text.UNREADABLE.search(w.text) for w in page.words):
            pages.append(FactPage(n, "disproven", "unreadable_characters"))
        elif n not in reading.strings:
            pages.append(FactPage(n, "unknown", "page_not_in_reading"))
        else:
            lines = done.lines.get(n, [])
            read = [line for line in lines if line.ocr is not None]
            if not read and lines and engine and budget > 0:  # one more area: the longest line of the page
                longest = max(lines, key=lambda line: len(line.text))
                budget -= 1
                try:
                    ocr = text.read_area(source, n, longest.box)
                except text.OcrUnavailable:
                    engine, ocr = False, None
                if ocr is not None:
                    read = [replace(longest, ocr=ocr)]
            compared += bool(read)
            if not read:
                pages.append(FactPage(n, "unknown", "page_not_compared" if engine else "ocr_unavailable"))
            elif any(line.state == "doubted" for line in read):
                pages.append(FactPage(n, "unknown", "text_layer_doubted"))
            elif page.truncated:
                pages.append(FactPage(n, "unknown", "page_truncated"))
            else:
                pages.append(FactPage(n, "confirmed"))
    return pages, compared


def _pdf(source: Any, document: Any) -> list[Fact]:
    reading = text.read(document)
    total = int(source.pages)
    numbers = range(1, min(total, MAX_PAGES) + 1)
    layer, compared = _text_layer(source, document, reading, numbers)
    differs = len(document.pages) != total
    layer_fact = _decide(
        "source_text_layer", layer, total, (compared, total), "page_count_differs" if differs else None
    )

    form = controls.form_pages(source)
    recognized = _recognized(document, reading)
    pages: list[FactPage] = []
    fields = widgets = glyphs = boxes = 0
    for n in numbers:
        page = source.page(n)
        if page is None:
            pages.append(FactPage(n, "unknown", "page_unreadable"))
            continue
        f, w, _hidden = form.get(n, (0, 0, 0)) if form is not None else (0, 0, 0)
        g, unresolved = _glyphs(page)
        b = controls.drawn_boxes(source, n)
        fields, widgets, glyphs, boxes = fields + f, widgets + w, glyphs + g, boxes + b
        if f:
            pages.append(FactPage(n, "disproven", "form_field"))
        elif w:
            pages.append(FactPage(n, "disproven", "widget"))
        elif g:
            pages.append(FactPage(n, "disproven", "box_glyph"))
        elif b:
            pages.append(FactPage(n, "disproven", "drawn_box"))
        elif recognized.get(n):
            pages.append(FactPage(n, "disproven", "recognized_control"))
        elif not page.words:
            pages.append(FactPage(n, "unknown", "page_without_text_layer"))
        elif page.truncated:
            pages.append(FactPage(n, "unknown", "page_truncated"))
        elif form is None:
            pages.append(FactPage(n, "unknown", "form_unreadable"))
        elif unresolved:
            pages.append(FactPage(n, "unknown", "unreadable_characters"))
        else:
            pages.append(FactPage(n, "confirmed"))
    if form is not None:  # a form field or widget beyond the pages that were looked at still disproves
        for n in range(MAX_PAGES + 1, total + 1):
            f, w, _hidden = form.get(n, (0, 0, 0))
            fields, widgets = fields + f, widgets + w
            if f or w:
                pages.append(FactPage(n, "disproven", "form_field" if f else "widget"))
    forms_fact = _decide(
        "no_form_controls", pages, total, (fields, widgets, glyphs, boxes, sum(recognized.values()), total)
    )
    return [layer_fact, forms_fact]


# --- a picture ---


def _raster(source: Any, document: Any) -> list[Fact]:
    reading = text.read(document)
    recognized = _recognized(document, reading)
    total = int(source.pages)
    numbers = range(1, min(total, MAX_PAGES) + 1)
    layer = [FactPage(n, "disproven", "raster_source") for n in numbers]
    pages: list[FactPage] = []
    boxes = 0
    for n in numbers:
        b = controls.drawn_boxes(source, n)
        boxes += b
        if b:
            pages.append(FactPage(n, "disproven", "drawn_box"))
        elif recognized.get(n):
            pages.append(FactPage(n, "disproven", "recognized_control"))
        else:
            pages.append(FactPage(n, "unknown", "raster_source"))
    return [
        _fact("source_text_layer", "disproven", "raster_source", layer[:MAX_PAGES], 0, total),
        _decide("no_form_controls", pages, total, (boxes, sum(recognized.values()), total)),
    ]


# --- a Word, PowerPoint, Excel or HTML file ---


def _markup(source: Any, document: Any) -> list[Fact]:
    from kh_convert.evidence import markup_checks

    layer = _fact("source_text_layer", "not_applicable", "no_pages", (), 0, 0)
    elements = len(source.controls)
    glyphs = sum(1 for unit in source.units for ch in unit.text if ch in SYMBOL_BOX_GLYPHS)
    recognized = len(markup_checks._read(document).boxes)  # noqa: SLF001 - the reading of the markup checks
    pictures = int(source.pictures)
    counts = (elements, glyphs, recognized, pictures)
    if elements:
        state, reason = "disproven", "form_field"
    elif glyphs:
        state, reason = "disproven", "box_glyph"
    elif recognized:
        state, reason = "disproven", "recognized_control"
    elif pictures:
        state, reason = "unknown", "pictures_present"
    else:
        state, reason = "confirmed", None
    return [layer, _fact("no_form_controls", state, reason, (), *counts)]


# --- the entry points ---


def facts(source: Any, document: Any, measurements: Sequence[Any] = ()) -> list[Fact]:
    """The two facts of the original ``source`` (a PDF, a picture or a markup file) and the reading
    ``document``, in the order ``source_text_layer``, ``no_form_controls``. ``measurements`` (the checks
    already made) is not evidence and changes nothing."""
    del measurements
    kind = getattr(source, "kind", "pdf")
    if kind == "raster":
        return _raster(source, document)
    if kind == "markup":
        return _markup(source, document)
    return _pdf(source, document)


def unbuilt(kind: str, code: str) -> list[Fact]:
    """The facts when the source could not be built: both ``unknown`` with ``code``, except that a picture
    has no text layer by its format (``disproven``, ``raster_source``)."""
    layer = (
        _fact("source_text_layer", "disproven", "raster_source", (), 0, 0)
        if kind == "raster" and code not in ("source_mismatch", "source_unknown")
        else _fact("source_text_layer", "unknown", code)
    )
    return [layer, _fact("no_form_controls", "unknown", code)]


def failed(code: str = "check_error") -> list[Fact]:
    """Both facts ``unknown`` after an error of a reader."""
    return [_fact("source_text_layer", "unknown", code), _fact("no_form_controls", "unknown", code)]
