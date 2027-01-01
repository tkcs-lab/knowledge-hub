"""The original as the checks see it: words with boxes, ruled lines, filled areas and size (plan 163, 3.9).

Read with the public interfaces of docling-parse (words and drawn lines) and pypdfium2 (page size and filled
paths). Boxes are ``(left, top, right, bottom)`` in points with the origin at the top left of the page. A page
is read when a check asks for it, once; a page that holds no word has no text layer, and the checks that need
words answer ``not_run`` with the reason ``no_text_layer``. The words stay inside this module's objects: a
measurement never holds one.
"""

from __future__ import annotations

import io
import threading
from dataclasses import dataclass, field
from typing import Any

Box = tuple[float, float, float, float]

MAX_WORDS = 50000  # per page
MAX_RULES = 20000
MAX_AREAS = 2000
MIN_RULE = 3.0  # points; a shorter stroke is a dot or a glyph part
FLAT = 0.6  # points; a stroke or a filled bar thinner than this in one direction is a ruled line
MIN_AREA_SIDE = 1.0  # points; smaller filled paths are specks

_LOCK = threading.Lock()


class SourceError(Exception):
    """The original cannot be read; ``code`` is ``not_a_pdf``, ``password``, ``invalid``,
    ``source_unreadable`` or ``source_too_large``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Word:
    text: str
    box: Box
    font: str = ""  # the name of the font the page sets the word in, as docling-parse reads it

    @property
    def centre(self) -> tuple[float, float]:
        return (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2


@dataclass(frozen=True)
class Rule:
    """A horizontal or vertical ruled line from ``(x0, y0)`` to ``(x1, y1)``; the ends are in order."""

    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def horizontal(self) -> bool:
        return self.y1 - self.y0 <= FLAT


@dataclass(frozen=True)
class Area:
    """A filled path that is larger than a dot."""

    box: Box


@dataclass(frozen=True)
class Mark:
    """A drawn box of control size and the share of dark pixels inside it."""

    box: Box
    ink: float


@dataclass
class SourcePage:
    number: int
    width: float
    height: float
    words: list[Word] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    areas: list[Area] = field(default_factory=list)
    truncated: bool = False
    origin: str = "text_layer"  # ``ocr`` for the words of a picture
    marks: list[Mark] = field(default_factory=list)

    @property
    def has_words(self) -> bool:
        return bool(self.words)

    @property
    def has_text_layer(self) -> bool:
        return bool(self.words) and self.origin == "text_layer"


def _top_left(box: Any, height: float) -> Box:
    b = box.to_top_left_origin(height)
    return (float(b.l), float(b.t), float(b.r), float(b.b))


def _segments(points: list[tuple[float, float]]) -> list[Rule]:
    rules: list[Rule] = []
    for (xa, ya), (xb, yb) in zip(points, points[1:], strict=False):
        x0, x1, y0, y1 = min(xa, xb), max(xa, xb), min(ya, yb), max(ya, yb)
        if y1 - y0 <= FLAT and x1 - x0 >= MIN_RULE:
            rules.append(Rule(x0, y0, x1, y0))
        elif x1 - x0 <= FLAT and y1 - y0 >= MIN_RULE:
            rules.append(Rule(x0, y0, x0, y1))
    return rules


class Source:
    """One PDF; ``page(n)`` reads page ``n`` (1-based) once. ``pages`` is the number of pages."""

    kind = "pdf"

    def __init__(self, data: bytes) -> None:
        if not data.lstrip()[:5] == b"%PDF-":
            raise SourceError("not_a_pdf")
        import pypdfium2
        from docling_parse.pdf_parser import DoclingPdfParser

        try:
            self._sizes = pypdfium2.PdfDocument(data)
        except pypdfium2.PdfiumError as exc:
            raise SourceError("password" if "assword" in str(exc) else "invalid") from exc
        try:
            self._words = DoclingPdfParser().load(io.BytesIO(data))
        except Exception as exc:  # noqa: BLE001 - docling-parse raises its own types; the code says enough
            self._sizes.close()
            raise SourceError("invalid") from exc
        self.data = data  # a check that reads the form fields opens its own handle
        self.pages = len(self._sizes)
        self._read: dict[int, SourcePage] = {}
        self.cache: dict[str, Any] = {}  # a check may keep what it derived from this source

    def close(self) -> None:
        self._sizes.close()

    def page(self, number: int) -> SourcePage | None:
        if not 1 <= number <= self.pages:
            return None
        if number not in self._read:
            self._read[number] = self._load(number)
        return self._read[number]

    def _load(self, number: int) -> SourcePage:
        with _LOCK:
            sized = self._sizes[number - 1]
            try:
                width, height = (float(v) for v in sized.get_size())
                areas = self._areas(sized, height) if not sized.get_rotation() else []
            finally:
                sized.close()
            parsed = self._words.get_page(number)
        out = SourcePage(number, width, height, areas=areas)
        extent = float(parsed.dimension.rect.r_y2) or height
        for cell in parsed.word_cells:
            text = cell.text.strip()
            if not text:
                continue
            if len(out.words) >= MAX_WORDS:
                out.truncated = True
                break
            box = _top_left(cell.rect.to_bounding_box(), extent)
            out.words.append(Word(text, box, str(getattr(cell, "font_name", "") or "")))
        for shape in parsed.shapes:
            if len(out.rules) >= MAX_RULES:
                out.truncated = True
                break
            points = [(float(p.x), extent - float(p.y)) for p in shape.points]
            out.rules += _segments(points)
        for area in areas:  # a thin filled bar is a ruled line too
            left, top, right, bottom = area.box
            if bottom - top <= FLAT and right - left >= MIN_RULE:
                out.rules.append(Rule(left, top, right, top))
            elif right - left <= FLAT and bottom - top >= MIN_RULE:
                out.rules.append(Rule(left, top, left, bottom))
        return out

    @staticmethod
    def _areas(page: Any, height: float) -> list[Area]:
        import ctypes

        import pypdfium2.raw as raw

        found: list[Area] = []
        for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH]):
            fill, stroke = ctypes.c_int(), ctypes.c_int()
            if not raw.FPDFPath_GetDrawMode(obj.raw, fill, stroke) or not fill.value:
                continue
            left, bottom, right, top = obj.get_bounds()
            if len(found) >= MAX_AREAS:
                break
            if right - left < MIN_AREA_SIDE and top - bottom < MIN_AREA_SIDE:
                continue
            found.append(Area((float(left), height - float(top), float(right), height - float(bottom))))
        return found
