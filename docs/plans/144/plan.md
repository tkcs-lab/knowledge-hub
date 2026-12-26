# Plan #144: symbol-font glyphs and lost hyphens of a PDF are repaired on evidence

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** Upgrade the hub, then the converter, then run `kh reprocess` as for any converter update. Arrows and other signs of known symbol fonts, and hyphens the page plainly shows, come out right. `kh renditions show`, the Review page (for a held file) and the Processing tab (for a published one) say which text still holds unreadable characters, on which pages, and what was repaired. `kh bench-processing` prints the same counts.

**Scope:** PDF text layers in the converter, and the figures the hub records and shows. A code of an unknown font, a sign that is not clearly a hyphen and a hyphen place next to a digit stay as they are. The fail and hold limits do not change. No OCR is added, no migration and no setting. No component changes, so no architecture-model change. Every document is converted again.

**Security:** The converter now rewrites characters of untrusted PDF text. Each rewrite needs the glyph's font or the glyph's drawn shape, and is capped per page and document. A restored hyphen never stands next to a digit; a known symbol font can draw digits and a minus sign. The CI workflow gains one benchmark step.

**Performance:** About 10 ms for a page with damaged characters; other pages only scan for them. The benchmark in CI bounds a 48-page run at 1.25 times the unrepaired run plus 30 seconds.

**Review focus:**
- A font name plus its symbol code counts as proof of the character, digits and minus included (section 3.2).
- A hyphen is restored from the shape of its glyph, without OCR (section 3.3).
- A repaired text can publish under an automatic policy with only a mark (section 3.9).
- The repair reads private parts of Docling's backend (see Risks).

## Goal

A sound PDF is no longer held only because its symbol font left private-use codes in a table, or because a hyphen came out as a replacement character the page plainly shows. Whatever cannot be proven stays visible and is judged by the unchanged check, and the reader can see where it is. Issue: https://github.com/tkcs-lab/knowledge-hub/issues/144 (follow-up of #142).

## Current state

- The converter reads PDF text with docling-parse and repairs nothing. `src/kh_convert/pdf_backend.py:30-77` only draws pages with a broken text layer by pypdfium2; `src/kh_convert/worker.py:254` uses that class.
- The hub judges Markdown and chunks by scope (`src/knowledge_hub/processing/integrity.py:166-236`). The stored counts are those of the larger of the two (`:220`), pages are listed only when a limit is reached (`:204-216`), and nobody counts the Docling document. `quality.py:95-155` turns the verdict into reasons.
- The contract is strict (`processing/contract.py:13`, `extra="forbid"`): the hub must know a field before the converter sends it.

Found by experiment with the pinned docling-parse 7.28.0 and synthetic files (2026-12-26):

| Cause | Result |
|---|---|
| A symbol font maps its glyphs to 0xF000 + code (Microsoft's convention). The code 0xD2 is a different sign in Symbol, Wingdings, Wingdings 2, Wingdings 3 and Webdings | U+F0D2 in the text; only the glyph's font says which sign |
| Symbol's 0xD2 also arrives as Adobe's private code U+F6DA | a second private code for one sign |
| A line or word cell names only its first font | the font must be read per glyph (`get_char_cells()`) |
| A hyphen mapped to U+FFFD, or an unknown glyph name | U+FFFD inside the word |
| Docling joins split lines on `-` only, not on U+00AD | a word split by a soft hyphen stays split |
| A hyphen mapped to U+0000 | a blank, silently lost; not covered here |
| A symbol font without a character map | U+FFFD with no reliable code; stays held |
| Docling calls a page broken at 3% unreadable characters, private-use included | a healthy page with many arrows is read by OCR as a whole; the symbol repair runs before that test |

The figures of the reported file: 180 private-use characters and 2 replacement characters in 4 chunks and 2 pages. Its fonts are not known to us, so whether each of them can be repaired is checked by the owner after the upgrade (section Manual steps).

## Design

### 3.1 The symbol table

`scripts/make_symbol_fonts.py` writes `src/kh_convert/symbol_fonts.py` from the table of `mammoth==1.13.1` (dingbat-to-unicode, BSD-2; the licence notice is in the generated header). mammoth is not a dependency: it is installed in a scratch environment to run the script once. The generated file has the sha256 `4cf587a84354e09d863e9adc9f3b34e650d6f76679b8f68f542b8f25dc54ac1f`. The script, in full:

```python
"""Write ``src/kh_convert/symbol_fonts.py`` from the symbol font table of mammoth 1.13.1 (plan 144, 3.1).

Usage: ``python scripts/make_symbol_fonts.py [output.py]``, with ``mammoth==1.13.1``
installed. mammoth is needed only here; neither the hub nor the converter image installs it.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "src" / "kh_convert" / "symbol_fonts.py"
FONTS = ("Symbol", "Webdings", "Wingdings", "Wingdings 2", "Wingdings 3")
NONE = "\ufffd"

# A single plain arrow of any weight becomes the basic arrow: fonts, the tokenizer and search know that one.
ARROWS = {
    "LEFTWARDS": "\u2190",
    "UPWARDS": "\u2191",
    "RIGHTWARDS": "\u2192",
    "DOWNWARDS": "\u2193",
    "NORTH WEST": "\u2196",
    "NORTH EAST": "\u2197",
    "SOUTH EAST": "\u2198",
    "SOUTH WEST": "\u2199",
}
PLAIN_ARROW = re.compile(
    r"(?:WIDE-HEADED |SANS-SERIF )?(LEFTWARDS|UPWARDS|RIGHTWARDS|DOWNWARDS|(?:NORTH|SOUTH) (?:WEST|EAST)) "
    r"(?:(?:VERY )?(?:LIGHT|MEDIUM|HEAVY) BARB )?ARROW"
)

HEADER = '''"""Characters of the symbol fonts that PDF files carry as private-use codes (plan 144, 3.1).

Written by scripts/make_symbol_fonts.py; do not edit. A string holds the characters of the codes 0x20 to 0xFF
of one font; U+FFFD stands for a code without a known character.

The table comes from dingbat-to-unicode, as shipped in mammoth 1.13.1 (BSD-2-Clause), Copyright (c)
Michael Williamson. Redistribution and use in source and binary forms, with or without modification, are
permitted provided that the following conditions are met: 1. Redistributions of source code must retain
the above copyright notice, this list of conditions and the following disclaimer. 2. Redistributions in
binary form must reproduce the above copyright notice, this list of conditions and the following
disclaimer in the documentation and/or other materials provided with the distribution. THIS SOFTWARE IS
PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES,
INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR
PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT,
INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO,
PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING
NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
"""

from __future__ import annotations

FIRST_CODE = 0x20
'''


def plain(ch: str) -> str:
    """The basic arrow for a single plain arrow, else the character itself."""
    match = PLAIN_ARROW.fullmatch(unicodedata.name(ch, ""))
    return ARROWS[match.group(1)] if match else ch


def usable(ch: str) -> bool:
    return ch.isprintable() and unicodedata.category(ch) not in ("Co", "Cn", "Cs", "Mn")


def escaped(ch: str) -> str:
    return f"\\U{ord(ch):08x}" if ord(ch) > 0xFFFF else f"\\u{ord(ch):04x}"


def source() -> str:
    from mammoth.docx.dingbats import dingbats

    parts = [HEADER, "FONTS: dict[str, str] = {\n"]
    for font in FONTS:
        chars = [plain(chr(dingbats.get((font, code), 0xFFFD))) for code in range(0x20, 0x100)]
        chars = [ch if usable(ch) else NONE for ch in chars]
        parts.append(f'    "{font.replace(" ", "").lower()}": (\n')
        for start in range(0, len(chars), 8):
            row = "".join(escaped(ch) for ch in chars[start : start + 8])
            parts.append(f'        "{row}"\n')
        parts.append("    ),\n")
    parts.append("}\n")
    return "".join(parts)


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else DEFAULT_OUTPUT
    target.write_text(source(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
```

### 3.2 Symbol repair (phase p3; the pure module in p2)

`src/kh_convert/text_repair.py`, in full as of phase p2:

```python
"""Repair of single characters in the text layer of a PDF page (plan 144, 3.2; pure).

A private-use code of a known symbol font gets the character that font draws: the font of the glyph is the
evidence. Everything else stays as it is, for the hub to judge.
"""

from __future__ import annotations

import re

from kh_convert.symbol_fonts import FIRST_CODE, FONTS

LOST = "\ufffd"
PRIVATE_USE = re.compile("[\ue000-\uf8ff]")

_SUBSET = re.compile(r"^[A-Z]{6}\+")
_STYLE = re.compile(r"(?:regular|bold|italic|oblique|psmt|mt)+$")

# docling-parse names the glyphs of Symbol by Adobe's list, which gives some of them private codes.
_ADOBE_SYMBOL = {
    "\uf6d9": "\u00a9", "\uf6da": "\u00ae", "\uf6db": "\u2122", "\uf8e8": "\u00ae", "\uf8e9": "\u00a9",
    "\uf8ea": "\u2122", "\uf8e6": "\u23d0", "\uf8e7": "\u23af", "\uf8eb": "\u239b", "\uf8ec": "\u239c",
    "\uf8ed": "\u239d", "\uf8ee": "\u23a1", "\uf8ef": "\u23a2", "\uf8f0": "\u23a3", "\uf8f1": "\u23a7",
    "\uf8f2": "\u23a8", "\uf8f3": "\u23a9", "\uf8f4": "\u23aa", "\uf8f5": "\u23ae", "\uf8f6": "\u239e",
    "\uf8f7": "\u239f", "\uf8f8": "\u23a0", "\uf8f9": "\u23a4", "\uf8fa": "\u23a5", "\uf8fb": "\u23a6",
    "\uf8fc": "\u23ab", "\uf8fd": "\u23ac", "\uf8fe": "\u23ad",
}  # fmt: skip


def symbol_font(font_name: str) -> str | None:
    """The key in ``FONTS`` of a PDF font name such as ``/ABCDEE+Wingdings 3``; None for any other font."""
    name = _SUBSET.sub("", font_name.lstrip("/"))
    name = re.sub(r"[^a-z0-9]", "", name.lower())
    name = _STYLE.sub("", name)
    return name if name in FONTS else None


def symbol(ch: str, font: str) -> str | None:
    """The character a known symbol font draws for a private-use code; None when it is not known."""
    if font == "symbol" and ch in _ADOBE_SYMBOL:
        return _ADOBE_SYMBOL[ch]
    index = ord(ch) - 0xF000 - FIRST_CODE
    if not 0 <= index < len(FONTS[font]):
        return None
    known = FONTS[font][index]
    return None if known == LOST else known


def map_symbols(text: str, fonts: dict[str, set[str | None]]) -> tuple[str, int]:
    """Replace the private-use codes whose glyphs all come from one known symbol font.

    ``fonts`` holds, for each private-use character of the text, the ``symbol_font`` of every glyph with that
    code inside the cell. An unknown font or two different fonts leave the code as it is.
    """
    count = 0

    def known(match: re.Match[str]) -> str:
        nonlocal count
        ch = match.group()
        used = fonts.get(ch) or {None}
        font = next(iter(used)) if len(used) == 1 else None
        found = symbol(ch, font) if font is not None else None
        if found is None:
            return ch
        count += 1
        return found

    return PRIVATE_USE.sub(known, text), count
```

`src/kh_convert/pdf_backend.py`, in full as of phase p3:

```python
"""The PDF backend of plans 142 and 144: docling-parse text with single characters repaired, and a second
renderer for broken text layers.

Docling's ``replace_broken_text_layer`` reads a flagged page by OCR from the page picture. docling-parse
draws that picture from the same damaged font map, so a page whose font is not embedded would be read from
question-mark signs. A page whose text layer is broken is therefore drawn by pypdfium2, which draws from the
font itself. Other pages are drawn as before. Their text is repaired by ``text_repair``: the font of each
private-use glyph decides its character.

Imported only inside ``worker.convert``, so the server and the unit tests do not need Docling.
"""

from __future__ import annotations

import logging
import threading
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
from docling_core.types.doc import BoundingBox
from docling_core.types.doc.page import SegmentedPdfPage
from PIL.Image import Image

from kh_convert import text_repair

MAX_GLYPHS = 2000  # damaged glyphs of one page; a page with more is left as it is

log = logging.getLogger(__name__)


@dataclass
class Glyph:
    text: str
    font: str | None
    left: float
    top: float
    right: float
    bottom: float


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
            if not text_repair.PRIVATE_USE.search(c.text):
                continue
            if not c.left_to_right or abs(c.r_y0 - c.r_y1) > 0.5:  # turned text is left as it is
                continue
            xs, ys = (c.r_x0, c.r_x1, c.r_x2, c.r_x3), (c.r_y0, c.r_y1, c.r_y2, c.r_y3)
            found.append(Glyph(
                c.text, text_repair.symbol_font(c.font_name),
                min(xs), height - max(ys), max(xs), height - min(ys),
            ))  # fmt: skip
        return sorted(found, key=lambda g: g.left)

    def _repair(self, page: SegmentedPdfPage) -> None:
        """Build the new texts first and assign them last, so a failure leaves the page as it was."""
        cells = [
            c for c in (*page.textline_cells, *page.word_cells) if text_repair.PRIVATE_USE.search(c.text)
        ]
        if not cells:
            return
        glyphs = self._glyphs(page.dimension.height)
        if len(glyphs) > MAX_GLYPHS:
            self._owner.count("skipped", len(glyphs), None)
            return
        lines = {id(c) for c in page.textline_cells}
        symbols = 0
        new: list[tuple[Any, str]] = []
        for cell in cells:
            box = cell.rect.to_bounding_box()
            fonts: dict[str, set[str | None]] = {}
            for g in glyphs:
                x, y = (g.left + g.right) / 2, (g.top + g.bottom) / 2
                if box.l <= x <= box.r and box.t <= y <= box.b:
                    for ch in g.text:
                        fonts.setdefault(ch, set()).add(g.font)
            text, count = text_repair.map_symbols(cell.text, fonts)
            if count:
                new.append((cell, text))
                if id(cell) in lines:
                    symbols += count
        for cell, text in new:
            cell.text = text
        # a page that is still broken is read by OCR as a whole: nothing repaired here is used
        if is_broken_text_layer("\n".join(c.text for c in _visible_text_cells(page.textline_cells))):
            return
        if symbols:
            self._owner.count("symbols", symbols, self.page_no)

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


def configured(repair: bool = True) -> type[PdfBackend]:
    """The backend class for one conversion: Docling takes a class, not an instance."""
    return type("ConfiguredPdfBackend", (PdfBackend,), {"repair": repair})
```

In `src/kh_convert/worker.py`:

- `from kh_convert.pdf_backend import configured`, and `backend=configured(bool(options.get("repair", True)))` in `PdfFormatOption`. The server builds `options` itself and never sets `repair`; only the benchmark does.
- Two functions, which import no Docling:

```python
_UNREADABLE = re.compile("[\ufffd\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")


def _text_repair(result: Any) -> dict[str, Any] | None:
    """The repairs of a PDF backend; None when it counted nothing."""
    backend = getattr(getattr(result, "input", None), "_backend", None)
    counts = dict(getattr(backend, "repairs", None) or {})
    if not any(counts.values()):
        return None
    return {**counts, "pages": sorted(backend.repaired_pages)[:10000]}


def _document_chars(document: Any) -> dict[str, int]:
    """Unreadable characters of the Docling document's texts and table cells; only counts that are not zero."""
    replacement = private = 0
    for item, _level in document.iterate_items():
        cells = getattr(getattr(item, "data", None), "table_cells", None) or []
        for text in [getattr(item, "text", None), *(c.text for c in cells)]:
            for ch in _UNREADABLE.findall(text or ""):
                if ch == "\ufffd":
                    replacement += 1
                else:
                    private += 1
    found = {"document_replacement_chars": replacement, "document_private_use_chars": private}
    return {key: value for key, value in found.items() if value}
```

- In `convert`: after the answer dict is built, `answer["stats"].update(_document_chars(document))`, and `answer["text_repair"] = repair` only when `_text_repair(result)` returns a value. A conversion with nothing to report sends exactly the keys it sends today.
- `src/kh_convert/__init__.py`: `__version__ = "0.3.0"`.

### 3.3 Hyphen repair (phase p4)

A lost or soft hyphen comes back only when all hold: the glyph at its place is one solid bar of hyphen size at mid height that touches neither side of its box (so a line struck through a blank is not a hyphen), drawn by pypdfium2 from the font; a letter stands before it; a letter, a space or the end of the cell stands after it. A digit is therefore never a neighbour. The limits were measured over 56 installed font files: no slash, dot, tilde, equals sign, underscore, em dash or 15 other signs pass; short en dashes and minus signs of a few fonts do, which between letters mean the same. Wide hyphens of monospace and some italic fonts do not pass and stay as they are, and so does a hyphen with no side space (3 of 56 fonts, all oblique, and Helvetica Bold at 6 points in a test). The change to the two modules, as a diff from phase p3:

```diff
--- a/src/kh_convert/text_repair.py
+++ b/src/kh_convert/text_repair.py
@@ -1,17 +1,30 @@
-"""Repair of single characters in the text layer of a PDF page (plan 144, 3.2; pure).
+"""Repair of single characters in the text layer of a PDF page (plan 144, 3.2 and 3.3; pure).
 
-A private-use code of a known symbol font gets the character that font draws: the font of the glyph is the
-evidence. Everything else stays as it is, for the hub to judge.
+Two repairs, each only on evidence from the file: a private-use code of a known symbol font gets the character
+that font draws, and a lost or soft hyphen after a letter comes back when the glyph at its place is drawn as
+a hyphen. A digit is never a neighbour of a repaired hyphen. Everything else stays as it is, for the hub to
+judge.
 """
 
 from __future__ import annotations
 
 import re
+from dataclasses import dataclass
 
 from kh_convert.symbol_fonts import FIRST_CODE, FONTS
 
 LOST = "\ufffd"
+SOFT = "\u00ad"
 PRIVATE_USE = re.compile("[\ue000-\uf8ff]")
+DAMAGED = re.compile("[\ufffd\u00ad]")
+
+# The shape of a hyphen, as shares of the height of the glyph box (plan 144, 3.3).
+MIN_WIDTH = 0.15
+MAX_WIDTH = 0.45
+MAX_HEIGHT = 0.18
+MIN_FILL = 0.80
+MIN_ASPECT = 1.6
+CENTRE = (0.30, 0.75)  # the ink's middle, from the bottom of the box
 
 _SUBSET = re.compile(r"^[A-Z]{6}\+")
 _STYLE = re.compile(r"(?:regular|bold|italic|oblique|psmt|mt)+$")
@@ -66,3 +79,58 @@
         return found
 
     return PRIVATE_USE.sub(known, text), count
+
+
+@dataclass(frozen=True)
+class Ink:
+    """The ink inside a glyph box: width, height and middle as shares of the box height, and how full."""
+
+    width: float
+    height: float
+    middle: float
+    fill: float
+    clear: bool  # no ink at the left or right edge of the box, so nothing runs through it
+
+
+def is_hyphen_shaped(ink: Ink | None) -> bool:
+    """One solid horizontal bar of hyphen size in the middle of the line, with space on both sides."""
+    if ink is None:
+        return False
+    return (
+        ink.clear
+        and MIN_WIDTH <= ink.width <= MAX_WIDTH
+        and ink.height <= MAX_HEIGHT
+        and ink.fill >= MIN_FILL
+        and ink.width >= MIN_ASPECT * ink.height
+        and CENTRE[0] <= ink.middle <= CENTRE[1]
+    )
+
+
+def may_be_hyphen(text: str, i: int) -> bool:
+    """After a letter, and before a letter, a space or the end: a digit is never a neighbour."""
+    if i == 0 or not text[i - 1].isalpha():
+        return False
+    return i + 1 == len(text) or text[i + 1].isalpha() or text[i + 1].isspace()
+
+
+def restore_hyphens(text: str, shaped: list[bool]) -> tuple[str, int, int]:
+    """Put back the lost and soft hyphens of a cell that the page draws as hyphens.
+
+    ``shaped`` says for each U+FFFD and soft hyphen of the text, in reading order, whether the glyph at its
+    place is hyphen shaped. A list of another length changes nothing. Returns the text, the number of lost
+    hyphens and the number of soft hyphens that came back.
+    """
+    places = [m.start() for m in DAMAGED.finditer(text)]
+    if len(places) != len(shaped):
+        return text, 0, 0
+    out = list(text)
+    lost = soft = 0
+    for i, ok in zip(places, shaped, strict=True):
+        if not ok or not may_be_hyphen(text, i):
+            continue
+        out[i] = "-"
+        if text[i] == LOST:
+            lost += 1
+        else:
+            soft += 1
+    return "".join(out), lost, soft
```

```diff
--- a/src/kh_convert/pdf_backend.py
+++ b/src/kh_convert/pdf_backend.py
@@ -5,7 +5,8 @@
 draws that picture from the same damaged font map, so a page whose font is not embedded would be read from
 question-mark signs. A page whose text layer is broken is therefore drawn by pypdfium2, which draws from the
 font itself. Other pages are drawn as before. Their text is repaired by ``text_repair``: the font of each
-private-use glyph decides its character.
+private-use glyph decides its character, and a lost or soft hyphen comes back when pypdfium2 draws a hyphen
+at its place.
 
 Imported only inside ``worker.convert``, so the server and the unit tests do not need Docling.
 """
@@ -28,13 +29,17 @@
 from docling.backend.pypdfium2_backend import PyPdfiumPageBackend
 from docling.utils.locks import pypdfium2_lock
 from docling.utils.text_quality import is_broken_text_layer
-from docling_core.types.doc import BoundingBox
+from docling_core.types.doc import BoundingBox, CoordOrigin
 from docling_core.types.doc.page import SegmentedPdfPage
 from PIL.Image import Image
 
 from kh_convert import text_repair
 
 MAX_GLYPHS = 2000  # damaged glyphs of one page; a page with more is left as it is
+MAX_SHAPES = 200  # glyphs of one document whose shape is looked at
+SHAPE_SCALE = 8.0  # pixels for a point of a glyph picture
+MAX_BOX = 72.0  # points; a larger glyph box is not looked at
+DARK = 128
 
 log = logging.getLogger(__name__)
 
@@ -47,6 +52,7 @@
     top: float
     right: float
     bottom: float
+    shaped: bool | None = None  # None: not looked at yet
 
 
 class PageBackend(ThreadedDoclingParsePageBackend):
@@ -81,7 +87,7 @@
         found = []
         # the native cells: a line cell names only its first font
         for c in self._result._require_page_decoder().get_char_cells():
-            if not text_repair.PRIVATE_USE.search(c.text):
+            if not (text_repair.PRIVATE_USE.search(c.text) or c.text in (text_repair.LOST, text_repair.SOFT)):
                 continue
             if not c.left_to_right or abs(c.r_y0 - c.r_y1) > 0.5:  # turned text is left as it is
                 continue
@@ -95,7 +101,9 @@
     def _repair(self, page: SegmentedPdfPage) -> None:
         """Build the new texts first and assign them last, so a failure leaves the page as it was."""
         cells = [
-            c for c in (*page.textline_cells, *page.word_cells) if text_repair.PRIVATE_USE.search(c.text)
+            c
+            for c in (*page.textline_cells, *page.word_cells)
+            if text_repair.PRIVATE_USE.search(c.text) or text_repair.DAMAGED.search(c.text)
         ]
         if not cells:
             return
@@ -104,28 +112,48 @@
             self._owner.count("skipped", len(glyphs), None)
             return
         lines = {id(c) for c in page.textline_cells}
-        symbols = 0
+        counts = {"symbols": 0, "hyphens": 0, "soft_hyphens": 0}
         new: list[tuple[Any, str]] = []
-        for cell in cells:
-            box = cell.rect.to_bounding_box()
-            fonts: dict[str, set[str | None]] = {}
-            for g in glyphs:
-                x, y = (g.left + g.right) / 2, (g.top + g.bottom) / 2
-                if box.l <= x <= box.r and box.t <= y <= box.b:
+        drawn = None
+        try:
+            for cell in cells:
+                box = cell.rect.to_bounding_box()
+                inside = [
+                    g
+                    for g in glyphs
+                    if box.l <= (g.left + g.right) / 2 <= box.r and box.t <= (g.top + g.bottom) / 2 <= box.b
+                ]
+                fonts: dict[str, set[str | None]] = {}
+                for g in inside:
                     for ch in g.text:
                         fonts.setdefault(ch, set()).add(g.font)
-            text, count = text_repair.map_symbols(cell.text, fonts)
-            if count:
-                new.append((cell, text))
-                if id(cell) in lines:
-                    symbols += count
+                text, symbols = text_repair.map_symbols(cell.text, fonts)
+                damaged = [g for g in inside if g.text in (text_repair.LOST, text_repair.SOFT)]
+                lost = soft = 0
+                if damaged and len(damaged) == len(text_repair.DAMAGED.findall(text)):
+                    for g in damaged:
+                        if g.shaped is None:
+                            if drawn is None:
+                                drawn = self._owner.pdfium_page(self.page_no)
+                            g.shaped = self._owner.hyphen_shaped(drawn, g)
+                    text, lost, soft = text_repair.restore_hyphens(text, [bool(g.shaped) for g in damaged])
+                if text != cell.text:
+                    new.append((cell, text))
+                    if id(cell) in lines:
+                        counts["symbols"] += symbols
+                        counts["hyphens"] += lost
+                        counts["soft_hyphens"] += soft
+        finally:
+            if drawn is not None:
+                drawn.unload()
         for cell, text in new:
             cell.text = text
         # a page that is still broken is read by OCR as a whole: nothing repaired here is used
         if is_broken_text_layer("\n".join(c.text for c in _visible_text_cells(page.textline_cells))):
             return
-        if symbols:
-            self._owner.count("symbols", symbols, self.page_no)
+        for kind, number in counts.items():
+            if number:
+                self._owner.count(kind, number, self.page_no)
 
     def get_page_image(self, scale: float = 1, cropbox: BoundingBox | None = None) -> Image:
         if self._drawn is None:
@@ -149,6 +177,7 @@
         self.broken_chars: dict[int, int] = {}  # page number -> characters of the dropped text layer
         self.repairs = {"symbols": 0, "hyphens": 0, "soft_hyphens": 0, "skipped": 0, "failures": 0}
         self.repaired_pages: set[int] = set()
+        self._shapes = 0
         self._lock = threading.Lock()
 
     def unload(self) -> None:
@@ -177,6 +206,39 @@
             if page_no is not None:
                 self.repaired_pages.add(page_no)
 
+    def hyphen_shaped(self, page: PyPdfiumPageBackend, glyph: Glyph) -> bool:
+        """Draw the box of one glyph from the font itself and judge its ink."""
+        width, height = glyph.right - glyph.left, glyph.bottom - glyph.top
+        if not (0 < width <= MAX_BOX and 0 < height <= MAX_BOX):
+            return False
+        with self._lock:
+            if self._shapes >= MAX_SHAPES:
+                self.repairs["skipped"] += 1
+                return False
+            self._shapes += 1
+        box = BoundingBox(
+            l=glyph.left, t=glyph.top, r=glyph.right, b=glyph.bottom, coord_origin=CoordOrigin.TOPLEFT
+        )
+        picture = page.get_page_image(SHAPE_SCALE, box).convert("L")
+        return text_repair.is_hyphen_shaped(measure_ink(picture))
+
+
+def measure_ink(picture: Image) -> text_repair.Ink | None:
+    """The dark pixels of a glyph picture on a light page."""
+    mask = picture.point(lambda value: 255 if value < DARK else 0)
+    found = mask.getbbox()
+    if found is None:
+        return None
+    left, top, right, bottom = found
+    height = picture.height
+    return text_repair.Ink(
+        width=(right - left) / height,
+        height=(bottom - top) / height,
+        middle=(height - (top + bottom) / 2) / height,
+        fill=mask.crop(found).histogram()[255] / ((right - left) * (bottom - top)),
+        clear=left > 0 and right < picture.width,
+    )
+
 
 def configured(repair: bool = True) -> type[PdfBackend]:
     """The backend class for one conversion: Docling takes a class, not an instance."""
```

Docling removes a hyphen at the end of a line when it joins the lines, also for a compound such as `ügyfél-` / `azonosító`. Ordinary hyphens behave the same today; a repaired one is no different.

### 3.4 The converter answer (hub first, phase p1)

In `processing/contract.py` (`Annotated` from `typing`):

```python
class TextRepair(_Strict):
    """The characters the converter repaired in the text layer (plan 144); counts and page numbers only."""

    symbols: int = Field(default=0, ge=0)
    hyphens: int = Field(default=0, ge=0)
    soft_hyphens: int = Field(default=0, ge=0)
    skipped: int = Field(default=0, ge=0)
    failures: int = Field(default=0, ge=0)
    pages: list[Annotated[int, Field(ge=1, le=MAX_PAGE)]] = Field(default=[], max_length=MAX_REPLACED_PAGES)
```

`ConvertResponse` gains `text_repair: TextRepair | None = None`. `ConvertStats` gains `document_replacement_chars: int | None = Field(default=None, ge=0)` and `document_private_use_chars: int | None = Field(default=None, ge=0)`. These are reported by the converter, which the hub does not trust: they are shown and never decide a verdict.

### 3.5 Fixture and self-test

`scripts/make_symbols_pdf.py` writes the committed `src/kh_convert/selftest-symbols.pdf`. In full as of phase p3:

```python
"""Write the symbol self-test PDF (plan 144, 3.5): sound pages with a few symbol-font characters.

Standard library only and deterministic: the committed ``src/kh_convert/selftest-symbols.pdf`` must equal a
fresh run (tests/unit/test_selftest_pdf.py). Usage: ``python scripts/make_symbols_pdf.py [output.pdf]``.

Page 1: a table whose percentages stand around the arrow of Wingdings 3 (U+F0D2 in the map). Page 2: the same
code in Symbol (a registered sign) and in an unknown font (not to be guessed). The fonts are not embedded.
The text is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import make_selftest_pdf as base  # noqa: E402

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "src" / "kh_convert" / "selftest-symbols.pdf"

ROWS = [
    ["Szolgáltatás", "Díj változása", "Határidö"],
    ["Karbantartás", "12,5% > 14,0%", "30 nap"],
    ["Takarítás", "8,0% > 9,5%", "15 nap"],
    ["Örzés", "20,0% > 18,0%", "60 nap"],
]
FILLER = [
    "A felek megállapodnak abban, hogy a szolgáltatás díja évente egyszer változik.",
    "A megrendelö a számlát a kézhezvételtöl számított harminc napon belül fizeti ki.",
    "A vállalkozó a munkát a saját eszközeivel és a saját költségén végzi el.",
    "Az értesítéseket a felek írásban küldik meg egymásnak a megadott címekre.",
]
SYMBOL_CODE = "\\322"  # 0xD2, octal


def line(x: float, y: float, text: str, font: str = "F1", size: int = 11) -> bytes:
    return b"BT /%s %d Tf %g %g Td (%s) Tj ET\n" % (
        font.encode(), size, x, y, base.escape(text.encode("cp1252")),
    )  # fmt: skip


def mixed(x: float, y: float, before: str, font: str, after: str) -> bytes:
    """One line with a symbol in the middle, the glyph set in another font."""
    return b"BT /F1 11 Tf %g %g Td (%s ) Tj /%s 11 Tf (%s) Tj /F1 11 Tf ( %s) Tj ET\n" % (
        x, y, before.encode("cp1252"), font.encode(), SYMBOL_CODE.encode(), after.encode("cp1252"),
    )  # fmt: skip


def filler(y: float) -> bytes:
    return b"".join(line(72, y - 16 * i, text) for i, text in enumerate(FILLER * 3))


def page_one() -> bytes:
    empty = [[cell if ">" not in cell else "" for cell in row] for row in ROWS]
    ops = bytearray(line(72, 770, "Díjak", "F2", 18))
    ops += base.table_ops(72, 740, [130, 150, 120], 24, empty)
    for r, row in enumerate(ROWS):
        if ">" in row[1]:
            before, after = row[1].split(" > ")
            ops += mixed(72 + 130 + 6, 740 - r * 24 - 24 + 8, before, "F3", after)
    return bytes(ops + filler(600))


def page_two() -> bytes:
    ops = bytearray(line(72, 770, "Jelek", "F2", 18))
    ops += mixed(72, 740, "A Minta", "F4", "név védjegy.")
    ops += mixed(72, 720, "Ismeretlen jel", "F5", "marad a szövegben.")
    return bytes(ops + filler(680))


def cmap(entries: list[tuple[int, int]]) -> bytes:
    """A ToUnicode map in blocks of at most 100 entries."""
    lines = [
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap",
        "/CMapName /Adobe-Identity-UCS def /CMapType 2 def",
        "1 begincodespacerange <00> <FF> endcodespacerange",
    ]
    for start in range(0, len(entries), 100):
        block = entries[start : start + 100]
        lines += [f"{len(block)} beginbfchar", *(f"<{c:02X}> <{u:04X}>" for c, u in block), "endbfchar"]
    lines.append("endcmap CMapName currentdict /CMap defineresource pop end end")
    return ("\n".join(lines) + "\n").encode("ascii")


def build() -> bytes:
    def stream(data: bytes) -> bytes:
        return b"<< /Length %d >>\nstream\n%s\nendstream" % (len(data), data)

    helvetica = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica%s /Encoding /WinAnsiEncoding >>"
    symbol = (
        b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEE+%s /FirstChar 210 /LastChar 210 /Widths [900] "
        b"/ToUnicode 12 0 R >>"
    )
    fonts = b" ".join(b"/F%d %d 0 R" % (n, 6 + n) for n in range(1, 6))
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
        7: helvetica % b"",
        8: helvetica % b"-Bold",
        9: symbol % b"Wingdings3",
        10: symbol % b"Symbol",
        11: symbol % b"CompanyIcons",
        12: stream(cmap([(0xD2, 0xF0D2)])),
    }
    for index, content in enumerate((page_one(), page_two())):
        objects[3 + index] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
            b"/Resources << /Font << %s >> >> >>" % (base.PAGE_W, base.PAGE_H, 5 + index, fonts)
        )
        objects[5 + index] = stream(content)
    return base.assemble(objects)


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else DEFAULT_OUTPUT
    target.write_bytes(build())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
```

Phase p4 adds two pages (lost hyphens, a slash, a number; a soft hyphen at a line end, clean text):

```diff
--- a/scripts/make_symbols_pdf.py
+++ b/scripts/make_symbols_pdf.py
@@ -1,11 +1,12 @@
-"""Write the symbol self-test PDF (plan 144, 3.5): sound pages with a few symbol-font characters.
+"""Write the symbol self-test PDF (plan 144, 3.5): four sound pages with a few damaged characters.
 
 Standard library only and deterministic: the committed ``src/kh_convert/selftest-symbols.pdf`` must equal a
 fresh run (tests/unit/test_selftest_pdf.py). Usage: ``python scripts/make_symbols_pdf.py [output.pdf]``.
 
 Page 1: a table whose percentages stand around the arrow of Wingdings 3 (U+F0D2 in the map). Page 2: the same
-code in Symbol (a registered sign) and in an unknown font (not to be guessed). The fonts are not embedded.
-The text is invented.
+code in Symbol (a registered sign) and in an unknown font (not to be guessed). Page 3: lost hyphens inside
+words and between numbers. Page 4: a word split by a soft hyphen, a lost slash, and a blank struck
+through. The fonts are not embedded. The text is invented.
 """
 
 from __future__ import annotations
@@ -69,6 +70,24 @@
     return bytes(ops + filler(680))
 
 
+def page_three() -> bytes:
+    ops = bytearray(line(72, 770, "Kötöjelek", "F2", 18))
+    ops += line(72, 740, "Az ügyfél-azonosító és a díj-fizetés módja a mellékletben van.", "F6")
+    ops += line(72, 720, "A 2024-2025 évi díjat a melléklet tartalmazza.", "F6")
+    ops += line(72, 680, "A havi díj 12 500 Ft marad.", "F9")
+    return bytes(ops + filler(650))
+
+
+def page_four() -> bytes:
+    ops = bytearray(line(72, 770, "Tiszta oldal", "F2", 18))
+    ops += line(72, 740, "A megrendelö a teljesítést követöen átvételi jegyzököny-", "F7")
+    ops += line(72, 726, "vet állít ki, amelyet mindkét fél aláír.", "F7")
+    ops += line(72, 700, "A melléklet és/vagy a szerzödés irányadó.", "F8")
+    ops += line(72, 670, "nem kotelezo", "F9")
+    ops += b"0.7 w 72 673.5 m 140 673.5 l S\n"  # struck out: a line is not a hyphen
+    return bytes(ops + filler(640))
+
+
 def cmap(entries: list[tuple[int, int]]) -> bytes:
     """A ToUnicode map in blocks of at most 100 entries."""
     lines = [
@@ -83,32 +102,46 @@
     return ("\n".join(lines) + "\n").encode("ascii")
 
 
+def remapped(source: str, target: int) -> bytes:
+    """Helvetica's map with only one character sent to ``target``."""
+    codes = [*range(32, 127), *range(192, 256)]
+    return cmap([(c, target if c == ord(source) else c) for c in codes])
+
+
 def build() -> bytes:
     def stream(data: bytes) -> bytes:
         return b"<< /Length %d >>\nstream\n%s\nendstream" % (len(data), data)
 
-    helvetica = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica%s /Encoding /WinAnsiEncoding >>"
+    helvetica = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica%s /Encoding /WinAnsiEncoding%s >>"
     symbol = (
         b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEE+%s /FirstChar 210 /LastChar 210 /Widths [900] "
-        b"/ToUnicode 12 0 R >>"
+        b"/ToUnicode 18 0 R >>"
     )
-    fonts = b" ".join(b"/F%d %d 0 R" % (n, 6 + n) for n in range(1, 6))
+    fonts = b" ".join(b"/F%d %d 0 R" % (n, 10 + n) for n in range(1, 8)) + b" /F8 23 0 R /F9 24 0 R"
     objects: dict[int, bytes] = {
         1: b"<< /Type /Catalog /Pages 2 0 R >>",
-        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
-        7: helvetica % b"",
-        8: helvetica % b"-Bold",
-        9: symbol % b"Wingdings3",
-        10: symbol % b"Symbol",
-        11: symbol % b"CompanyIcons",
-        12: stream(cmap([(0xD2, 0xF0D2)])),
+        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R 6 0 R] /Count 4 >>",
+        11: helvetica % (b"", b""),
+        12: helvetica % (b"-Bold", b""),
+        13: symbol % b"Wingdings3",
+        14: symbol % b"Symbol",
+        15: symbol % b"CompanyIcons",
+        16: helvetica % (b"", b" /ToUnicode 19 0 R"),
+        17: helvetica % (b"", b" /ToUnicode 20 0 R"),
+        23: helvetica % (b"", b" /ToUnicode 21 0 R"),
+        24: helvetica % (b"", b" /ToUnicode 22 0 R"),
+        18: stream(cmap([(0xD2, 0xF0D2)])),
+        19: stream(remapped("-", 0xFFFD)),
+        20: stream(remapped("-", 0x00AD)),
+        21: stream(remapped("/", 0xFFFD)),
+        22: stream(remapped(" ", 0x00AD)),
     }
-    for index, content in enumerate((page_one(), page_two())):
+    for index, content in enumerate((page_one(), page_two(), page_three(), page_four())):
         objects[3 + index] = (
             b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
-            b"/Resources << /Font << %s >> >> >>" % (base.PAGE_W, base.PAGE_H, 5 + index, fonts)
+            b"/Resources << /Font << %s >> >> >>" % (base.PAGE_W, base.PAGE_H, 7 + index, fonts)
         )
-        objects[5 + index] = stream(content)
+        objects[7 + index] = stream(content)
     return base.assemble(objects)
 
 
```

In `src/kh_convert/selftest.py`: `SYMBOLS_PDF = Path(__file__).with_name("selftest-symbols.pdf")`, and `check_symbols(artifacts: Path) -> str | None`, called in `run()` after `check_broken_font`, failing as `symbols: <problem>`. It converts the file through `_convert(..., "application/pdf", artifacts, None)` and returns a message unless all of these hold. The phase p3 checks:

1. `status` is `success` and `pages.ocr_replaced` is empty.
2. `markdown` holds `Díj változása`, and for each of `12,5% → 14,0%`, `8,0% → 9,5%`, `20,0% → 18,0%` one Markdown line holds it (whitespace squeezed with `_squeezed` on both sides).
3. The text of the chunks, joined and squeezed, holds each of the numbers `12,5%`, `14,0%`, `8,0%`, `9,5%`, `20,0%`, `18,0%` and at least three `→`.
4. `markdown` holds `A Minta ® név` and exactly one U+F0D2.
5. `text_repair.symbols == 4`, `text_repair.failures == 0`.
6. `stats.document_private_use_chars == 1`.

Phase p4 adds:

7. `text_repair.hyphens == 2` and `text_repair.soft_hyphens == 1`.
8. `markdown` holds `ügyfél-azonosító`, `díj-fizetés` and `jegyzökönyvet`.
9. `markdown` holds `2024\ufffd2025` and `és\ufffdvagy`, holds `nem\u00adkotelezo` (the struck-through blank stays a soft hyphen) and does not hold `12-500`.
10. The same file converted with `server.run_child(worker.convert, (data, "application/pdf", {**OPTIONS, "repair": False}, str(artifacts)), MEMORY_BYTES, OPTIONS["timeout"] + 30)` has an empty `pages.ocr_replaced` (the fixture keeps at most two lost characters on a page, so no page counts as broken).

Phase p3 also adds to `run()`: the answer for `selftest.pdf` has no `text_repair` key (a healthy document), next to the existing check that it has no replaced pages. And it adds `check_repair_failure`, called after `check_symbols` and failing as `repair failure: <problem>`:

```python
def check_repair_failure() -> str | None:
    """Plan 144: a repair that raises leaves the page's text as it was and is counted (no models needed)."""
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.document import InputDocument

    from kh_convert import text_repair
    from kh_convert.pdf_backend import PdfBackend

    def broken(*args: Any) -> Any:
        raise RuntimeError("injected")

    original = text_repair.map_symbols
    text_repair.map_symbols = broken
    try:
        document = InputDocument(
            path_or_stream=io.BytesIO(SYMBOLS_PDF.read_bytes()),
            format=InputFormat.PDF,
            backend=PdfBackend,
            filename="selftest.pdf",
        )
        backend = document._backend
        pages = list(backend.iter_pages())
        text = " ".join(c.text for p in pages for c in p.get_segmented_page().textline_cells)
        failures = backend.repairs["failures"]
        for page in pages:
            page.unload()
        backend.unload()
    finally:
        text_repair.map_symbols = original
    if failures < 1:
        return "the injected failure was not counted"
    if "\uf0d2" not in text:
        return "the text of a page whose repair failed has changed"
    return None
```

### 3.6 Benchmark (phase p5)

In `src/kh_convert/selftest.py`, run by `python -m kh_convert.selftest --benchmark`:

- `_repeated(data: bytes, times: int) -> bytes`: a new `pypdfium2.PdfDocument`, `import_pages` of the source `times` times, saved to a `BytesIO`.
- `benchmark_problem(off: dict, on: dict) -> str | None`, pure. Messages in this order: a run whose `status` is not `success`; a run with `ocr_pages` or `replaced_pages` above 0; `on["seconds"] > off["seconds"] * 1.25 + 30`; `on["peak_rss_bytes"] > off["peak_rss_bytes"] + 512 * 1024 * 1024`; `on["private_use_chars"] >= off["private_use_chars"]`; `on["replacement_chars"] >= off["replacement_chars"]`; otherwise None.
- `benchmark(artifacts: Path) -> int`: converts `_repeated(SYMBOLS_PDF.read_bytes(), 12)` twice through `server.run_child(worker.convert, (data, "application/pdf", options, str(artifacts)), MEMORY_BYTES, 930)`, where `options` is `{**OPTIONS, "max_pages": 100, "timeout": 900}` and `"repair": False`, then `True`. For each run it prints one JSON line with exactly these keys: `repair`, `status`, `pages`, `seconds`, `peak_rss_bytes`, `ocr_pages` (`len(pages.ocr)`), `replaced_pages` (`len(pages.ocr_replaced)`), `replacement_chars` and `private_use_chars` (counted in `markdown`), `text_repair`. No text of the document. It prints `benchmark: ok` and returns 0, or fails as `fail` does.
- `run()` is unchanged; `__main__` calls `benchmark` when `sys.argv[1:] == ["--benchmark"]`, else `run`.
- `.github/workflows/ci.yml`, job `convert-image`, after the self-test step:

```yaml
      - name: Repair benchmark (no network)
        if: matrix.arch == 'amd64'
        run: |
          set -euo pipefail
          docker run --rm --network none --entrypoint python kh-convert:ci -m kh_convert.selftest --benchmark
```

The before and after figures of the issue are the two JSON lines in the CI log.

### 3.7 Hub figures (phase p1)

`integrity.measure` adds four keys to `metrics`, in the clean early return too (zeros and `[]`). `GATE`, every limit, `verdict` and the existing keys do not change.

| Key | Value |
|---|---|
| `by_text` | `{"markdown": c, "chunks": c, "embedded": c}` with `c = {"replacement_chars": n, "private_use_chars": n}`: the Markdown count, `chunk_total`, and the join of `_count(embed_text)` over the chunks that are not AI |
| `limits_reached` | `{"document": 0 or 1, "page": n, "table": n, "block": n, "heading": n}`: `document` is 1 when the Markdown or `chunk_total` reaches a document limit; `page` the pages that reach a page limit; `table` the non-AI table chunks that reach a table limit; `block` the Markdown blocks plus the chunks (AI included) that reach a block limit; `heading` the non-AI chunks with at least `HEADING_HELD` in their headings |
| `unreadable_page_count`, `unreadable_pages` | the pages of every non-AI chunk whose text, embed text or headings count at least one character, from `_pages_of`, merged with `_merge`, the first `PAGE_LIST_LIMIT` listed |

The listing code of `affected_pages` moves into `_page_list(spans) -> tuple[int, list[int]]` and both use it.

`quality.assess` (read the new fields so that an answer object without them works: `getattr(resp, "text_repair", None)` and `_get(stats, "document_…", None)`; the unit tests' fake answers have neither):

- `metrics["converter_document_chars"] = {"replacement_chars": a, "private_use_chars": b}` when either stats field is not None (a missing one is 0).
- When `resp.text_repair` is not None: `metrics["text_repair"] = {"symbols", "hyphens", "soft_hyphens", "skipped", "failures", "pages": first 20, "page_count"}`.
- The reason `text_repaired` when `symbols + hyphens + soft_hyphens > 0`, appended after `text_recovered` and before `ai_descriptions`. Like `text_recovered` it does not change the state. It is not added to a failed rendition or to the `ai_only` return.

The review detail shows the same figures: `review/service.Extraction` gains `figures: dict[str, Any] | None = None`, filled from `quality.metrics` with those of the keys `text_integrity`, `text_repair` and `converter_document_chars` that are present (None when none is); `api/models.ExtractionState` gains `figures: dict[str, Any] | None = None`; `web/reviews._detail` adds `figures` to its `extraction` object. The list rows do not change. No migration: the proposal view already carries `quality`.

`admin/bench_cmd._processed` adds `text_integrity` (the whole figures: counts and page numbers), `text_repair` and `converter_document_chars` (each only when present) to its record.

### 3.8 Review page and Processing tab (phase p6)

- `reasons.ts`: `text_repaired: "some symbols or hyphens were restored from the font or the drawn page; compare amounts and names with the original"`.
- `components/TextFigures.tsx`, `TextFigures({ metrics }: { metrics: unknown })`: when `metrics.text_integrity.by_text` has a count above 0, a `Table` with `aria-label="Unreadable characters"`, columns `Text`, `Replacement characters`, `Private-use characters`, rows `Markdown`, `Search chunks`, `Indexed text`, and `Converter document` when `converter_document_chars` is present; under it `Pages with unreadable characters: 3, 12` (followed by ` and N more` when the count is larger than the list) when the list is not empty. When `metrics.text_repair` has a repair count above 0, the line `Repaired: N symbols, M hyphens` (hyphens plus soft hyphens). `metrics` is of any shape: read it with type guards, and show nothing for a missing or malformed part.
- `ProcessingTab.tsx` renders `<TextFigures metrics={rendition.quality?.metrics} />` under the reasons; `pages/Review.tsx` renders `<TextFigures metrics={r.extraction.figures} />` under the reason texts.

### 3.9 Upgrade and trust

- The hub is deployed before the converter: an older hub refuses an answer with the new fields and stores a failed rendition, which needs `kh reprocess --retry-failed`.
- The new converter version changes every configuration hash, so `kh reprocess --all` converts the corpus again, also Office files.
- A rendition that passes after a repair is treated like any passed rendition: under an automatic policy it publishes, and a reprocessed one replaces the published text with no new approval. It carries the mark `text_repaired`. This is the same as for the OCR mark of #142.

### 3.10 Rejected

- Replacing private-use codes by a fixed sign, or dropping them: the same code is a different sign in each font.
- OCR of the line to restore a hyphen: OCR read a middle dot, a tilde, an equals sign and an en dash as a hyphen in tests, and a count over the line let an existing hyphen vouch for another character. It also added a subprocess, time budgets and language handling.
- Every soft hyphen becomes a hyphen: a blank soft hyphen turned `12 500 Ft` into `12-500-Ft` in a test.
- pdfium as a second text source: it guesses a hyphen for an unknown glyph from the code, which is no evidence.
- Repairing fonts without a character map, and restoring letters or ligatures.

### 3.11 Spec change

`openspec/changes/pdf-symbol-repair/`: two requirements added to `document-indexing`.

## ADRs

None: this repository has no ADR directory.

## Manual steps

### Before implementation

None.

### After implementation

**ma1-private-original** (about 30 minutes, on the host that holds the original). The release does not exist yet at this point, so this uses a test installation with images built from the branch.

1. Follow "Check a private file on its own host", steps 1 to 3, with the hub and converter images built from `claude/awesome-cori-vnzls4`: https://github.com/tkcs-lab/knowledge-hub/blob/claude/awesome-cori-vnzls4/docs/guides/document-processing.md#check-a-private-file-on-its-own-host . The newest rendition ends as `passed`, `degraded` or `failed`.
2. Show the rendition. It prints JSON with `quality`.

```bash
kh renditions show <rendition>
```

3. When it is held, open the Review page next to the original; when it passed, read the published document. Compare three table rows with arrows and one repaired word.

Report back: pass or fail, the state, the reasons, and the numbers of `text_repair` and `text_integrity`. No text of the document and no file name.

## Risks and open questions

- The reported file's fonts are unknown. If they are not one of the five symbol fonts, or have no character map, its counts do not fall and it stays held, which is correct.
- The font name is the evidence. A font that only carries a known name, or a subset that was re-encoded, would give a wrong sign. The table is mammoth's; the fixtures check Wingdings 3 and Symbol only.
- A lost hyphen in a wide or slanted font stays held. If the fixture's Helvetica hyphens do not pass in the image, p4 stops.
- The Symbol font table also holds digits and a minus sign (U+F02D, U+F030 to U+F039). They are written as the font draws them, so a wrong font name would change an amount.
- The backend uses `_result._require_page_decoder().get_char_cells()`, a private part of docling 2.156.0. A Docling update can break it; the self-test fails then, and a failing repair leaves the text unchanged.
- The full pipeline (layout and table models) was not run while planning: the models are not reachable. The self-test runs it in CI. If a table pair or a joined word is missing there, the phase that added the check stops and reports the Markdown of the synthetic file.
- A hyphen mapped to U+0000 is lost without a trace, before and after this change.

## Implementation manifest

```yaml
plan_slug: pdf-symbol-repair
manifest_version: 2
feature_branch: claude/awesome-cori-vnzls4
tracking_issue: 144
spec_change: pdf-symbol-repair
max_parallel: 2
manual_before: []
manual_after:
  - id: ma1-private-original
    title: Reprocess the private original on its host and report counts and reasons only
    why: Its fonts are not in the repository, so only this shows whether its characters are repaired
    done_when: The owner reported pass or fail with the state, the reasons and the figures
verify_after_merge:
  - .venv/bin/python -m pytest -q -m unit
final_checks:
  - "`tld plan deviations check --file docs/plans/144/deviations.md --plan docs/plans/144/plan.md --all` exits 0"
  - "the changelog has entries under ## [Unreleased] and no new version heading"
  - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
  - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `openspec/changes/pdf-symbol-repair` does not exist"
phases:
  - id: p1-hub-figures
    title: The hub accepts repair figures and records where unreadable text is
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/integrity.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/admin/bench_cmd.py
      - tests/support/fake_converter.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_integrity.py
      - tests/unit/test_processing_quality.py
      - tests/integration/test_bench_cmd.py
      - tests/integration/test_process_revision.py
    edit:
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/integrity.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/admin/bench_cmd.py
      - tests/support/fake_converter.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_integrity.py
      - tests/unit/test_processing_quality.py
      - tests/integration/test_bench_cmd.py
      - tests/integration/test_process_revision.py
    read:
      - src/knowledge_hub/processing/normalize.py
      - src/knowledge_hub/indexer/process_revision.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/document-processing.md, docs/plans/144/plan.md (sections 3.4 and 3.7)
      1. processing/contract.py: add TextRepair and the three optional fields exactly as section 3.4.
      2. processing/integrity.py: add the four metric keys of section 3.7 and the helper _page_list. Keep GATE, every limit, the verdict logic and the existing keys.
      3. processing/quality.py: add converter_document_chars, text_repair and the reason text_repaired exactly as section 3.7, reading the fields as it says so that an answer object without them works.
      4. admin/bench_cmd.py: add the three figures to the record of _processed as section 3.7 says.
      5. tests/support/fake_converter.py: add a case that answers with text_repair {symbols: 3, pages: [1]} and a clean text, named repaired, in the style of the recovered case.
      6. Tests: test_processing_contract.py (accepts an answer with and without the new fields, refuses an unknown key inside text_repair and a negative count); test_processing_integrity.py (update the expected keys; by_text differs between Markdown and chunks; a repeated table header counts in chunks only; unreadable_pages of a passed document with two U+FFFD; limits_reached per scope; many private-use characters are still held); test_processing_quality.py (text_repaired leaves passed as passed and degraded as degraded; skipped or failures alone give no reason; converter_document_chars never changes the state); test_bench_cmd.py (the record has the figures and no text); test_process_revision.py (the repaired case stores state passed, the reason and the figures).
      Stop with status=blocked when an existing assertion on a verdict, a reason or GATE would have to change.
    acceptance:
      - "pytest tests/unit/test_processing_integrity.py tests/unit/test_processing_quality.py tests/unit/test_processing_contract.py passes, with the new cases"
      - "Spec scenarios Repaired document and Document that stays degraded are each proven by a named test"
      - "git diff shows GATE and the limit constants of integrity.py unchanged"
  - id: p2-symbol-map
    title: The symbol font table and the pure symbol repair
    depends_on: []
    complexity: M
    touches:
      - scripts/make_symbol_fonts.py
      - src/kh_convert/symbol_fonts.py
      - src/kh_convert/text_repair.py
      - tests/unit/test_text_repair.py
    edit:
      - scripts/make_symbol_fonts.py
      - src/kh_convert/symbol_fonts.py
      - src/kh_convert/text_repair.py
      - tests/unit/test_text_repair.py
    read: []
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/144/plan.md (sections 3.1 and 3.2)
      1. Write scripts/make_symbol_fonts.py exactly as section 3.1.
      2. In a new environment outside the repository (python -m venv /tmp/mm; /tmp/mm/bin/pip install mammoth==1.13.1) run it to write src/kh_convert/symbol_fonts.py. Do not add mammoth to any requirements file. sha256sum must print 4cf587a84354e09d863e9adc9f3b34e650d6f76679b8f68f542b8f25dc54ac1f; otherwise stop with status=blocked.
      3. Write src/kh_convert/text_repair.py exactly as the first block of section 3.2.
      4. tests/unit/test_text_repair.py (mark unit): symbol_font for "/ABCDEE+Wingdings 3", "/SymbolMT", "/Wingdings3", "/ArialMT" and "/CompanyIcons"; U+F0D2 gives U+2192 in wingdings3 and U+00AE in symbol; U+F6DA gives U+00AE in symbol only; a code outside the table and an unknown table entry give None; map_symbols keeps a code with no font, an unknown font or two fonts, counts the rest, and changes no other character of a text with numbers; symbol_fonts has five tables of 224 characters.
    acceptance:
      - "pytest tests/unit/test_text_repair.py tests/unit/test_kh_convert_requirements.py passes"
      - "sha256sum src/kh_convert/symbol_fonts.py prints the value of section 3.1"
      - "Spec scenario Unknown or mixed symbol font is proven at unit level by a named test"
  - id: p3-symbol-backend
    title: The converter maps symbol-font codes and reports it, with a fixture in the image self-test
    depends_on: [p1-hub-figures, p2-symbol-map]
    complexity: M
    touches:
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/worker.py
      - src/kh_convert/__init__.py
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest-symbols.pdf
      - scripts/make_symbols_pdf.py
      - tests/unit/test_kh_convert_requirements.py
      - tests/unit/test_kh_convert_pages.py
      - tests/unit/test_selftest_pdf.py
    edit:
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/worker.py
      - src/kh_convert/__init__.py
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest-symbols.pdf
      - scripts/make_symbols_pdf.py
      - tests/unit/test_kh_convert_requirements.py
      - tests/unit/test_kh_convert_pages.py
      - tests/unit/test_selftest_pdf.py
    read:
      - src/kh_convert/text_repair.py
      - scripts/make_selftest_pdf.py
      - src/kh_convert/server.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, docs/plans/144/plan.md (sections 3.2 and 3.5)
      1. Replace src/kh_convert/pdf_backend.py by the block of section 3.2.
      2. worker.py: make the changes of the list after it, including _text_repair and _document_chars. Set __version__ = "0.3.0".
      3. Write scripts/make_symbols_pdf.py as section 3.5 and run it to create src/kh_convert/selftest-symbols.pdf.
      4. selftest.py: add SYMBOLS_PDF, check_symbols with checks 1 to 6, check_repair_failure and the healthy-document assertion, all as section 3.5.
      5. Tests: test_kh_convert_requirements.py asserts "backend=configured(" instead of "backend=PdfBackend"; test_kh_convert_pages.py covers _text_repair (None for no backend and for all-zero counts, sorted pages) and _document_chars (texts and table cells, zero keys left out) with fake objects; test_selftest_pdf.py asserts that the committed symbols PDF equals a fresh run and has 2 pages.
      Stop with status=blocked when a pinned module of section 3.2 does not exist in the version of convert/requirements.txt. The image self-test runs in CI, not here; report that it was not run.
    acceptance:
      - "pytest tests/unit/test_selftest_pdf.py tests/unit/test_kh_convert_pages.py tests/unit/test_kh_convert_requirements.py passes"
      - "check_symbols holds checks 1 to 6 of section 3.5, which prove the spec scenario Known symbol font in a numeric table in the image self-test of CI"
      - "check_repair_failure is called by run() and proves the spec scenario Repair fails"
      - "run() fails when the answer for selftest.pdf has a text_repair key, which proves the spec scenario Healthy document"
  - id: p4-hyphen-repair
    title: Lost and soft hyphens come back when the page draws a hyphen
    depends_on: [p3-symbol-backend]
    complexity: M
    touches:
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/text_repair.py
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest-symbols.pdf
      - scripts/make_symbols_pdf.py
      - tests/unit/test_text_repair.py
      - tests/unit/test_selftest_pdf.py
    edit:
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/text_repair.py
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest-symbols.pdf
      - scripts/make_symbols_pdf.py
      - tests/unit/test_text_repair.py
      - tests/unit/test_selftest_pdf.py
    read: []
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/144/plan.md (sections 3.3 and 3.5)
      1. Apply the two diffs of section 3.3 to text_repair.py and pdf_backend.py.
      2. Apply the diff of section 3.5 to scripts/make_symbols_pdf.py and run it to rewrite selftest-symbols.pdf.
      3. selftest.py: add checks 7 to 10 of section 3.5 to check_symbols.
      4. tests/unit/test_text_repair.py: is_hyphen_shaped for a hyphen (width 0.27, height 0.08, middle 0.53, fill 1.0, clear True) and False for one value out of each limit, for clear False and for None; may_be_hyphen for "ab-cd", "ab- cd", "ab-", "12-5", "ab-5", "5-ab", " - "; restore_hyphens for U+FFFD and U+00AD, a list of the wrong length, a False entry, and that the digits of a text never change. test_selftest_pdf.py: the symbols PDF has 4 pages.
      5. The image self-test runs in CI, not here; report that it was not run.
      Stop with status=blocked when a diff does not apply.
    acceptance:
      - "pytest tests/unit/test_text_repair.py tests/unit/test_selftest_pdf.py passes"
      - "check_symbols holds checks 7 to 10, which prove the spec scenarios Lost hyphen that the page shows, Another sign lost between letters, Lost character next to a number and Word split by a soft hyphen"
      - "The unit test of may_be_hyphen proves the digit cases of Lost character next to a number"
      - "The unit test of is_hyphen_shaped refuses the shapes of a middle dot (width 0.13, height 0.13) and an em dash (width 0.9), which with check 9 proves Another sign lost between letters"
  - id: p5-benchmark
    title: A 48-page benchmark of the repair runs in CI
    depends_on: [p4-hyphen-repair]
    complexity: S
    touches:
      - src/kh_convert/selftest.py
      - .github/workflows/ci.yml
      - tests/unit/test_selftest_benchmark.py
    edit:
      - src/kh_convert/selftest.py
      - .github/workflows/ci.yml
      - tests/unit/test_selftest_benchmark.py
    read:
      - src/kh_convert/server.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/144/plan.md (section 3.6)
      1. selftest.py: add _repeated, benchmark_problem, benchmark and the --benchmark switch exactly as section 3.6. Import pypdfium2 inside _repeated.
      2. ci.yml: add the step of section 3.6. The pull request names .github/workflows/ci.yml under Security. Change no other workflow.
      3. tests/unit/test_selftest_benchmark.py (mark unit): benchmark_problem returns None for a good pair and a message for each failing condition of section 3.6.
      Stop with status=blocked when importing kh_convert.selftest in a unit test needs Docling.
    acceptance:
      - "pytest tests/unit/test_selftest_benchmark.py passes"
      - "grep -n -- '--benchmark' .github/workflows/ci.yml prints the new step"
  - id: p6-figures-ui
    title: The Review page and the Processing tab show where unreadable characters are and what was repaired
    depends_on: [p1-hub-figures]
    complexity: M
    touches:
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/web/reviews.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
      - web/src/reader/components/TextFigures.tsx
      - web/src/reader/components/TextFigures.test.tsx
      - web/src/reader/components/ProcessingTab.tsx
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - web/src/reader/pages/Review.tsx
      - web/src/reader/pages/Review.test.tsx
      - tests/integration/test_rest_reviews.py
    edit:
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/web/reviews.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
      - web/src/reader/components/TextFigures.tsx
      - web/src/reader/components/TextFigures.test.tsx
      - web/src/reader/components/ProcessingTab.tsx
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - web/src/reader/pages/Review.tsx
      - web/src/reader/pages/Review.test.tsx
      - tests/integration/test_rest_reviews.py
    read:
      - web/src/reader/pages/Document.tsx
      - tests/unit/test_api_contract.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/plans/144/plan.md (sections 3.7 and 3.8)
      1. review/service.py, api/models.py, web/reviews.py: add figures to the review detail exactly as section 3.7.
      2. Regenerate the API files: .venv/bin/kh api openapi --which hub --out web/openapi.json, then npm --prefix web ci and npm --prefix web run gen:api. Revert web/src/shared/api/admin-schema.d.ts if it changed and report it.
      3. tests/integration/test_rest_reviews.py: the exact assertion on the detail's extraction object gains figures; add a case whose rendition has text_integrity and text_repair figures and check that only the three keys come through.
      4. reasons.ts: add text_repaired with the string of section 3.8; add its row to reasons.test.ts.
      5. Write components/TextFigures.tsx as section 3.8 and use it in ProcessingTab.tsx and pages/Review.tsx.
      6. TextFigures.test.tsx: counts show the table and the pages; repairs show the Repaired line; clean, missing and malformed metrics show nothing. Review.test.tsx: a held review with figures shows the table.
      7. npm --prefix web run verify must exit 0. It is not a verify entry because the profile does not trust it; CI runs it.
    acceptance:
      - "npm --prefix web run verify exits 0"
      - "pytest tests/unit/test_api_contract.py tests/integration/test_rest_reviews.py passes"
      - "TextFigures.test.tsx and Review.test.tsx cover the cases of step 6, which with p1 proves the spec scenario Document that stays degraded"
  - id: p7-docs-retire
    title: Documentation, changelog and the spec archive
    depends_on: [p4-hyphen-repair, p5-benchmark, p6-figures-ui]
    complexity: S
    touches:
      - docs/guides/document-processing.md
      - docs/guides/runbook.md
      - docs/guides/governance.md
      - docs/architecture/design.md
      - docs/reference/configuration.md
      - docs/README.md
      - CHANGELOG.md
      - openspec/**
    edit:
      - docs/guides/document-processing.md
      - docs/guides/runbook.md
      - docs/guides/governance.md
      - docs/architecture/design.md
      - docs/reference/configuration.md
      - docs/README.md
      - CHANGELOG.md
    read: []
    verify:
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/README.md, docs/guides/document-processing.md, docs/plans/144/plan.md (section 3)
      1. document-processing.md: also name the new figures in the Quality rules part, in the upgrade order (hub first) and in the kh bench-processing bullet, and add a section "Repaired characters" after "Unreadable text and OCR recovery": the five symbol fonts, the hyphen conditions, what is never repaired, the figures of section 3.7 and how the stored counts (the larger of Markdown and chunks) differ from by_text, the mark text_repaired, and the benchmark command.
      2. runbook.md: text_repaired and the new figures in the row on renditions and in the upgrade note (hub first, every document converted again). Edit in place; the file stays at most 400 lines.
      3. governance.md: add text_repaired to "Unreadable text" under What an approver sees. design.md: one sentence in the converter bullet on the two repairs and their evidence. configuration.md: the new figures in the kh bench-processing row.
      4. CHANGELOG.md under ## [Unreleased]: Fixed (symbol codes and lost hyphens), Added (text_repaired and the figures), Changed (converter 0.3.0, every document is converted again, hub before converter).
      5. docs/README.md: the row of the document processing guide also names repaired characters. No new row.
      6. Spec archive, in this order: (1) reconcile openspec/changes/pdf-symbol-repair/ with docs/plans/144/deviations.md, so the deltas describe what was built; (2) git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs must exit 0, otherwise stop with status=blocked; (3) tld ops spec archive --profile .tld/toolkit.yaml pdf-symbol-repair; (4) tld ops spec validate --profile .tld/toolkit.yaml must exit 0; (5) grep -rn "TBD" openspec/specs must print nothing; (6) commit the moved change and the updated specs.
      7. tld ops docs-index check --profile .tld/toolkit.yaml until it exits 0.
    acceptance:
      - "tld ops docs-index check and tld ops spec validate exit 0"
      - "openspec/changes/pdf-symbol-repair does not exist and grep -rn TBD openspec/specs prints nothing"
      - "wc -l docs/guides/runbook.md is at most 400"
      - "The spec scenarios Healthy document and Repair fails are part of openspec/specs/document-indexing/spec.md"
```
