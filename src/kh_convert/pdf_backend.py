"""The PDF backend of plan 142, 3.3: docling-parse text, and a second renderer for broken text layers.

Docling's ``replace_broken_text_layer`` reads a flagged page by OCR from the page picture. docling-parse
draws that picture from the same damaged font map, so a page whose font is not embedded would be read from
question-mark signs. A page whose text layer is broken is therefore drawn by pypdfium2, which draws from the
font itself. Other pages are drawn and read as before.

Imported only inside ``worker.convert``, so the server and the unit tests do not need Docling.
"""

from __future__ import annotations

from collections.abc import Iterator
from io import BytesIO
from typing import Any

import pypdfium2 as pdfium
from docling.backend.docling_parse_backend import (
    ThreadedDoclingParseDocumentBackend,
    ThreadedDoclingParsePageBackend,
)
from docling.backend.pypdfium2_backend import PyPdfiumPageBackend
from docling.utils.locks import pypdfium2_lock
from docling.utils.text_quality import is_broken_text_layer
from docling_core.types.doc import BoundingBox
from PIL.Image import Image


class PageBackend(ThreadedDoclingParsePageBackend):
    """docling-parse text; a page with a broken text layer is drawn by pypdfium2."""

    def __init__(self, result: Any, rendered: bool, owner: PdfBackend) -> None:
        super().__init__(result, rendered)
        self._owner = owner
        # None: not decided; False: docling-parse draws; else the pypdfium2 page
        self._drawn: PyPdfiumPageBackend | bool | None = None

    def unload(self) -> None:
        if self._drawn:
            self._drawn.unload()
            self._drawn = None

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
    _pdfium: pdfium.PdfDocument | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.broken_chars: dict[int, int] = {}  # page number -> characters of the dropped text layer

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
