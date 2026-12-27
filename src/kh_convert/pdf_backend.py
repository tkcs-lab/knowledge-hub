"""The PDF backend of plans 142 and 144: docling-parse text with single characters repaired, and a second
renderer for broken text layers.

Docling's ``replace_broken_text_layer`` reads a flagged page by OCR from the page picture. docling-parse
draws that picture from the same damaged font map, so a page whose font is not embedded would be read from
question-mark signs. A page whose text layer is broken is therefore drawn by pypdfium2, which draws from the
font itself. Other pages are drawn as before. Their text is repaired by ``text_repair``: the font of each
private-use glyph decides its character, and a lost or soft hyphen comes back when pypdfium2 draws a hyphen
at its place.

Imported only inside ``worker.convert``, so the server and the unit tests do not need Docling.
"""

from __future__ import annotations

import logging
import threading
from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO
from typing import Any

import pypdfium2 as pdfium
from docling.backend.docling_parse_backend import (
    ThreadedDoclingParseDocumentBackend,
    ThreadedDoclingParsePageBackend,
    _visible_text_cells,
)
from docling.backend.pypdfium2_backend import PyPdfiumPageBackend
from docling.utils.locks import pypdfium2_lock
from docling.utils.text_quality import is_broken_text_layer
from docling_core.types.doc import BoundingBox, CoordOrigin
from docling_core.types.doc.page import SegmentedPdfPage
from PIL.Image import Image

from kh_convert import text_repair

MAX_GLYPHS = 2000  # damaged glyphs of one page; a page with more is left as it is
MAX_CELLS = 1000  # damaged cells (lines and words) of one page; a page with more is left as it is
MAX_SHAPES = 200  # glyphs of one document whose shape is looked at
SHAPE_SCALE = 8.0  # pixels for a point of a glyph picture
MAX_BOX = 72.0  # points; a larger glyph box is not looked at
DARK = 128

log = logging.getLogger(__name__)


@dataclass
class Glyph:
    text: str
    font: str | None
    left: float
    top: float
    right: float
    bottom: float
    shaped: bool | None = None  # None: not looked at yet


@dataclass
class Decision:
    cell: Any
    text: str
    counts: dict[str, int]
    resolved: dict[str, tuple[str, str]]  # symbol codes this cell resolves: font and character
    approved: set[int]  # ids of the damaged glyphs that come back as hyphens
    glyphs: set[int]  # ids of the glyphs inside the cell


class GlyphIndex:
    """The damaged glyphs of a page, ordered by the middle of their box, so the glyphs of a cell are found
    by bisection and not by a scan of the page."""

    def __init__(self, glyphs: list[Glyph]) -> None:
        self.glyphs = sorted(glyphs, key=lambda g: (g.left + g.right) / 2)
        self._centres = [(g.left + g.right) / 2 for g in self.glyphs]

    def __len__(self) -> int:
        return len(self.glyphs)

    def inside(self, box: BoundingBox) -> list[Glyph]:
        low, high = bisect_left(self._centres, box.l), bisect_right(self._centres, box.r)
        return [g for g in self.glyphs[low:high] if _within(box, g.left, g.top, g.right, g.bottom)]


def _within(box: BoundingBox, left: float, top: float, right: float, bottom: float) -> bool:
    """The middle of the given box lies inside ``box``."""
    return box.l <= (left + right) / 2 <= box.r and box.t <= (top + bottom) / 2 <= box.b


class PageBackend(ThreadedDoclingParsePageBackend):
    """docling-parse text, repaired; a page with a broken text layer is drawn by pypdfium2."""

    def __init__(self, result: Any, rendered: bool, owner: PdfBackend) -> None:
        super().__init__(result, rendered)
        self._owner = owner
        self._repaired = False
        # None: not decided; False: docling-parse draws; else the pypdfium2 page
        self._drawn: PyPdfiumPageBackend | bool | None = None

    def unload(self) -> None:
        if self._drawn:
            self._drawn.unload()
            self._drawn = None

    def get_segmented_page(self) -> SegmentedPdfPage | None:
        """Called first by Docling's single preprocess thread; the repair runs once."""
        page = super().get_segmented_page()
        if page is None or self._repaired or not self._owner.repair:
            return page
        try:
            self._repair(page)
        except Exception as exc:  # a repair never fails a page
            self._owner.count("failures", 1, None)
            log.warning("a page was not repaired: %s", type(exc).__name__)  # never its text
        self._repaired = True
        return page

    def _glyphs(self, height: float) -> list[Glyph]:
        found = []
        # the native cells: a line cell names only its first font
        for c in self._result._require_page_decoder().get_char_cells():
            if not (text_repair.PRIVATE_USE.search(c.text) or c.text in (text_repair.LOST, text_repair.SOFT)):
                continue
            if not c.left_to_right or abs(c.r_y0 - c.r_y1) > 0.5:  # turned text is left as it is
                continue
            xs, ys = (c.r_x0, c.r_x1, c.r_x2, c.r_x3), (c.r_y0, c.r_y1, c.r_y2, c.r_y3)
            found.append(Glyph(
                c.text, text_repair.symbol_font(c.font_name),
                min(xs), height - max(ys), max(xs), height - min(ys),
            ))  # fmt: skip
        return sorted(found, key=lambda g: g.left)

    def _decide(
        self,
        cell: Any,
        glyphs: GlyphIndex,
        drawn: list[PyPdfiumPageBackend | None],
        line: Decision | None = None,
    ) -> Decision:
        """The new text of one cell. A word follows the decision of its line: it resolves nothing itself, so
        it never changes a character that its line keeps."""
        box = cell.rect.to_bounding_box()
        inside = glyphs.inside(box)
        if line is not None:  # a word box that reaches past its line holds no glyph the line does not
            inside = [g for g in inside if id(g) in line.glyphs]
        fonts: dict[str, set[str | None]] = {}
        for g in inside:
            for ch in g.text:
                fonts.setdefault(ch, set()).add(g.font)
        resolved = line.resolved if line else text_repair.resolve_symbols(cell.text, fonts)
        text, symbols = text_repair.apply_symbols(cell.text, resolved, fonts)
        damaged = [g for g in inside if g.text in (text_repair.LOST, text_repair.SOFT)]
        approved: set[int] = set()
        lost = soft = 0
        if damaged and len(damaged) == len(text_repair.DAMAGED.findall(text)):
            if line is None:
                for g in damaged:
                    if g.shaped is None:
                        if not self._owner.shapes_left():  # no page is opened for a spent budget
                            g.shaped = False
                            self._owner.count("skipped", 1, None)
                            continue
                        if drawn[0] is None:
                            drawn[0] = self._owner.pdfium_page(self.page_no)
                        g.shaped = self._owner.hyphen_shaped(drawn[0], g)
                shaped = [bool(g.shaped) for g in damaged]
            else:
                shaped = [id(g) in line.approved for g in damaged]
            keep = text_repair.approved_hyphens(text, shaped)
            approved = {id(g) for g, ok in zip(damaged, keep, strict=True) if ok}
            text, lost, soft = text_repair.restore_hyphens(text, shaped)
        counts = {"symbols": symbols, "hyphens": lost, "soft_hyphens": soft}
        return Decision(cell, text, counts, resolved, approved, {id(g) for g in inside})

    def _repair(self, page: SegmentedPdfPage) -> None:
        """Build the new texts first and assign them last, so a failure leaves the page as it was.

        Each line is decided on its own glyphs and the words inside it take that decision, so a table that
        reads word cells gets the text of the line cells. A word outside every line is decided alone.
        """
        if not any(
            text_repair.PRIVATE_USE.search(c.text) or text_repair.DAMAGED.search(c.text)
            for c in (*page.textline_cells, *page.word_cells)
        ):
            return
        damaged = sum(
            1
            for c in (*page.textline_cells, *page.word_cells)
            if text_repair.PRIVATE_USE.search(c.text) or text_repair.DAMAGED.search(c.text)
        )
        if damaged > MAX_CELLS:  # turned and right-to-left cells count too: the cap is on the work
            self._owner.count("skipped", damaged, None)
            return
        glyphs = GlyphIndex(self._glyphs(page.dimension.height))
        if len(glyphs) > MAX_GLYPHS:
            self._owner.count("skipped", len(glyphs), None)
            return
        lines = list(page.textline_cells)
        words: dict[int, list[Any]] = {i: [] for i in range(len(lines))}
        alone = []
        for w in page.word_cells:
            if not (text_repair.PRIVATE_USE.search(w.text) or text_repair.DAMAGED.search(w.text)):
                continue
            box = w.rect.to_bounding_box()
            centre = ((box.l + box.r) / 2, (box.t + box.b) / 2)
            home = next(
                (i for i, c in enumerate(lines) if _within(c.rect.to_bounding_box(), *centre, *centre)), None
            )
            if home is None:
                alone.append(w)
            else:
                words[home].append(w)
        counts = {"symbols": 0, "hyphens": 0, "soft_hyphens": 0}
        new: list[tuple[Any, str]] = []
        drawn: list[PyPdfiumPageBackend | None] = [None]
        try:
            groups = [(c, words[i]) for i, c in enumerate(lines)] + [(w, []) for w in alone]
            for cell, inner in groups:
                if not (
                    inner
                    or text_repair.PRIVATE_USE.search(cell.text)
                    or text_repair.DAMAGED.search(cell.text)
                ):
                    continue
                head = self._decide(cell, glyphs, drawn)
                found = [self._decide(w, glyphs, drawn, head) for w in inner]
                for d in (head, *found):
                    if d.text != d.cell.text:
                        new.append((d.cell, d.text))
                # a line and its words show the same characters: count them once, and count a change that
                # only a word has, so no changed text goes without a count and a page number
                for kind in counts:
                    counts[kind] += max(head.counts[kind], sum(d.counts[kind] for d in found))
        finally:
            if drawn[0] is not None:
                drawn[0].unload()
        for cell, text in new:
            cell.text = text
        # a page that is still broken is read by OCR as a whole: nothing repaired here is used
        if is_broken_text_layer("\n".join(c.text for c in _visible_text_cells(page.textline_cells))):
            return
        for kind, number in counts.items():
            if number:
                self._owner.count(kind, number, self.page_no)

    def get_page_image(self, scale: float = 1, cropbox: BoundingBox | None = None) -> Image:
        if self._drawn is None:
            cells = self.get_visible_text_cells() or []
            broken = is_broken_text_layer("\n".join(c.text for c in cells))
            if broken:
                count = sum(len(w) for c in cells for w in c.text.split())
                self._owner.broken_chars[self.page_no] = count
            self._drawn = self._owner.pdfium_page(self.page_no) if broken else False
        if self._drawn:
            return self._drawn.get_page_image(scale, cropbox).convert("RGB")
        return super().get_page_image(scale, cropbox)


class PdfBackend(ThreadedDoclingParseDocumentBackend):
    repair = True
    _pdfium: pdfium.PdfDocument | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.broken_chars: dict[int, int] = {}  # page number -> characters of the dropped text layer
        self.repairs = {"symbols": 0, "hyphens": 0, "soft_hyphens": 0, "skipped": 0, "failures": 0}
        self.repaired_pages: set[int] = set()
        self._shapes = 0
        self._lock = threading.Lock()

    def unload(self) -> None:
        with pypdfium2_lock:
            if self._pdfium is not None:
                self._pdfium.close()
                self._pdfium = None
        super().unload()

    def iter_pages(self) -> Iterator[PageBackend]:
        for page in super().iter_pages():
            yield PageBackend(page._result, page._rendered, self)

    def pdfium_page(self, page_no: int) -> PyPdfiumPageBackend:
        with pypdfium2_lock:
            if self._pdfium is None:
                source = self.path_or_stream
                self._pdfium = pdfium.PdfDocument(
                    source.getvalue() if isinstance(source, BytesIO) else source
                )
            return PyPdfiumPageBackend(self._pdfium, self.document_hash, page_no - 1)

    def count(self, kind: str, number: int, page_no: int | None) -> None:
        with self._lock:
            self.repairs[kind] += number
            if page_no is not None:
                self.repaired_pages.add(page_no)

    def shapes_left(self) -> bool:
        """Whether the document's budget of glyph shapes is not spent."""
        with self._lock:
            return self._shapes < MAX_SHAPES

    def hyphen_shaped(self, page: PyPdfiumPageBackend, glyph: Glyph) -> bool:
        """Draw the box of one glyph from the font itself and judge its ink."""
        width, height = glyph.right - glyph.left, glyph.bottom - glyph.top
        if not (0 < width <= MAX_BOX and 0 < height <= MAX_BOX):
            return False
        with self._lock:
            if self._shapes >= MAX_SHAPES:
                self.repairs["skipped"] += 1
                return False
            self._shapes += 1
        box = BoundingBox(
            l=glyph.left, t=glyph.top, r=glyph.right, b=glyph.bottom, coord_origin=CoordOrigin.TOPLEFT
        )
        picture = page.get_page_image(SHAPE_SCALE, box).convert("L")
        return text_repair.is_hyphen_shaped(measure_ink(picture))


def measure_ink(picture: Image) -> text_repair.Ink | None:
    """The dark pixels of a glyph picture on a light page."""
    mask = picture.point(lambda value: 255 if value < DARK else 0)
    found = mask.getbbox()
    if found is None:
        return None
    left, top, right, bottom = found
    height = picture.height
    return text_repair.Ink(
        width=(right - left) / height,
        height=(bottom - top) / height,
        middle=(height - (top + bottom) / 2) / height,
        fill=mask.crop(found).histogram()[255] / ((right - left) * (bottom - top)),
        clear=left > 0 and right < picture.width,
    )


def configured(repair: bool = True) -> type[PdfBackend]:
    """The backend class for one conversion: Docling takes a class, not an instance."""
    return type("ConfiguredPdfBackend", (PdfBackend,), {"repair": repair})
