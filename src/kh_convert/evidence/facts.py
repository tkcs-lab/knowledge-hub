"""Source facts of the further conditions of a policy (plan 163, 3.17): ``source_text_layer`` and
``no_form_controls``: ``source_text_layer`` version 1, ``no_form_controls`` version 2.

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

Version 2 of ``no_form_controls`` confirms less: a form that was not read in full (the form environment cannot
be made, an annotation cannot be opened or counted, the page counts differ) is ``form_unreadable``, an XFA
form is ``xfa_form`` and an AcroForm without any widget is ``form_without_widgets`` (a field may exist that no
widget shows), each ``unknown`` on every page that nothing disproves.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from kh_convert.evidence import controls, text
from kh_convert.symbol_fonts import FIRST_CODE, FONTS
from kh_convert.text_repair import symbol, symbol_font

# no_form_controls 2: an XFA form, an AcroForm without widgets and a form read in part are unknown (IR06)
VERSIONS: dict[str, int] = {"source_text_layer": 1, "no_form_controls": 2}
MAX_FACT_AREAS = 200  # OCR areas per document, beyond those of text_agreement
MAX_PAGES = 2000  # pages a fact names; a longer document is unknown unless a page is disproven
BOX_GLYPHS = frozenset("\u2610\u2611\u2612\u25a1" + "".join(chr(c) for c in range(0x2713, 0x2719)))
# what the symbol fonts of ``symbol_fonts.py`` draw as a box: the glyphs above, Wingdings' shadowed boxes,
# its ballot box with a light X and Webdings' white square
SYMBOL_BOX_GLYPHS = BOX_GLYPHS | frozenset(
    "\u2751\u2752\u2bbd\u2b1c\U0001f78e\U0001f78f\U0001f5f5\U0001f5f6\U0001f5f7\U0001f5f8\U0001f5f9"
)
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


def _shown(ch: str, font: str | None) -> str:
    """The character a glyph draws: a private-use code or a character code of a known symbol font is looked
    up; an unknown code of a symbol font is ``""``."""
    if font is not None:
        if ord(ch) in PRIVATE:
            return symbol(ch, font) or ""
        if FIRST_CODE <= ord(ch) < FIRST_CODE + len(FONTS[font]):
            return FONTS[font][ord(ch) - FIRST_CODE]
    return ch


def _judge(text_: str, font: str | None) -> tuple[int, bool]:
    """``(box glyphs, an unresolvable character)`` of a text set in ``font`` (a key of ``FONTS`` or None)."""
    boxes, unresolved = 0, False
    for ch in text_:
        shown = _shown(ch, font)
        if shown in SYMBOL_BOX_GLYPHS:
            boxes += 1
        elif text.UNREADABLE.search(shown) or (shown == "" and ch):
            unresolved = True
    return boxes, unresolved


def _glyphs(page: Any) -> tuple[int, bool]:
    """``(box glyphs, an unresolvable character)`` of the words of a page: a box glyph of the text layer, of a
    private-use code of a known symbol font, or of a character code of a symbol font; a private-use,
    replacement or control character whose glyph cannot be known."""
    boxes, unresolved = 0, False
    for word in page.words:
        b, u = _judge(word.text, symbol_font(word.font) if word.font else None)
        boxes, unresolved = boxes + b, unresolved or u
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
    doubt = controls.form_doubt(source)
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
        elif doubt is not None:
            # an XFA form or an AcroForm without widgets: a field may exist that no widget shows (IR06)
            pages.append(FactPage(n, "unknown", doubt))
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


CONTROL_TAGS = frozenset({"checkBox", "checkbox", "ffData", "control", "ctrlProp", "ocx", "ocxPr"})
SDT_CONTROLS = frozenset({"checkbox", "dropDownList", "comboBox", "text", "date"})
FIELD_CODES = ("FORMCHECKBOX", "FORMTEXT", "FORMDROPDOWN")
VML_SHAPES = frozenset({"rect", "roundrect", "oval", "shape", "line", "polyline", "curve", "group", "arc"})
HTML_PICTURES = frozenset({"img", "picture", "image"})
ROLES = frozenset({"checkbox", "radio", "textbox", "combobox", "switch", "searchbox", "listbox", "slider"})
SKIPPED_PARTS = ("[content_types]", "/theme/", "styles", "numbering", "settings", "fonttable", "websettings")
EMU_PER_POINT = 12700
# a picture anywhere in a file may show a control the reading cannot prove absent: a media part, or an element
# that refers to one (a blip of a drawing or fill, VML image data, a picture shape), in any part
PICTURE_ELEMENTS = frozenset({"blip", "imagedata", "pic"})
PICTURE_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".jpe", ".gif", ".bmp", ".tif", ".tiff",
    ".emf", ".wmf", ".svg", ".webp", ".wdp", ".jxr",
)


def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _boxlike(width: float | None, height: float | None) -> bool:
    """Whether a shape of this size (points) could be a drawn check box; an unknown size could."""
    if width is None or height is None:
        return True
    low, high = controls.SQUARE
    return (
        low <= width <= high
        and low <= height <= high
        and max(width, height) <= controls.SQUARE_ASPECT * min(width, height)
    )


def _extent(shape: Any) -> tuple[float | None, float | None]:
    for el in shape.iter():
        if _local(el.tag) == "ext" and el.get("cx") is not None and el.get("cy") is not None:
            try:
                return int(el.get("cx")) / EMU_PER_POINT, int(el.get("cy")) / EMU_PER_POINT
            except ValueError:
                return None, None
    return None, None


def _points(style: str, key: str) -> float | None:
    import re

    hit = re.search(rf"(?:^|;)\s*{key}\s*:\s*([0-9.]+)\s*(pt|px|in|cm|mm)?", style)
    if not hit:
        return None
    unit = {"pt": 1.0, "px": 0.75, "in": 72.0, "cm": 28.35, "mm": 2.835, None: 1.0}[hit.group(2)]
    return float(hit.group(1)) * unit


def _xml_part(root: Any, found: dict[str, Any]) -> None:
    """What one XML part of a Word, PowerPoint or Excel file holds that can be or draw a control."""
    done: set[int] = set()
    for el in root.iter():
        name = _local(el.tag)
        ns = el.tag.rsplit("}", 1)[0] if "}" in el.tag else ""
        if name in PICTURE_ELEMENTS:
            found["picture_" + name] += 1
        elif name == "fill" and any(_local(k) in ("id", "relid") and ("relationships" in k or "office" in k)
                                    for k in el.attrib):
            found["picture_imagedata"] += 1  # a VML fill with a picture part: the same as image data
        if name in CONTROL_TAGS and "smartTag" not in ns:
            found["controls"] += 1
        elif name == "sdt":
            kinds = {_local(c.tag) for pr in el if _local(pr.tag) == "sdtPr" for c in pr}
            found["controls"] += bool(kinds & SDT_CONTROLS)
        elif name in ("instrText", "fldSimple"):
            code = (el.text or "") + str(
                el.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}instr") or ""
            )
            found["controls"] += any(word in code.upper() for word in FIELD_CODES)
        elif name == "sym" and el.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}char"):
            w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            font = symbol_font(str(el.get(w + "font") or ""))
            try:
                ch = chr(int(str(el.get(w + "char")), 16))
            except ValueError:
                found["unsure"] = "unreadable_characters"
                continue
            boxes, unresolved = _judge(ch, font) if font else (0, True)
            found["boxes"] += boxes
            if unresolved:
                found["unsure"] = "unreadable_characters"
        elif name == "r":
            fonts = [
                str(c.get(k) or "")
                for pr in el
                if _local(pr.tag) == "rPr"
                for c in pr
                if _local(c.tag) in ("rFonts", "latin", "sym", "rFont")
                for k in (
                    "ascii",
                    "hAnsi",
                    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}ascii",
                    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}hAnsi",
                    "typeface",
                    "val",
                )
            ]
            key = next((k for k in map(symbol_font, fonts) if k), None)
            for t in el:
                if _local(t.tag) == "t":
                    boxes, unresolved = _judge(t.text or "", key)
                    found["boxes"] += boxes
                    if unresolved:
                        found["unsure"] = "unreadable_characters"
                    done.add(id(t))
        elif name == "t" and id(el) not in done:
            boxes, unresolved = _judge(el.text or "", None)
            found["boxes"] += boxes
            if unresolved:
                found["unsure"] = "unreadable_characters"
        elif name in ("wsp", "wpg", "wpc") or (name in VML_SHAPES and "vml" in ns):
            if name == "wsp" and not _boxlike(*_extent(el)):
                continue
            if "vml" in ns:
                style = str(el.get("style") or "")
                if not _boxlike(_points(style, "width"), _points(style, "height")):
                    continue
            found["unsure"] = found["unsure"] or "drawn_shapes"
        elif name == "sp" and ("presentationml" in ns or "spreadsheetDrawing" in ns):
            plain = any(_local(x.tag) == "ph" for x in el.iter()) or any(
                _local(x.tag) == "cNvSpPr" and x.get("txBox") == "1" for x in el.iter()
            )
            if not plain and _boxlike(*_extent(el)):
                found["unsure"] = found["unsure"] or "drawn_shapes"


def _image_parts(zf: Any) -> set[str]:
    """The parts (lower case, no leading slash) that the package declares as pictures: by an image content
    type in ``[Content_Types].xml`` (a default by suffix or an override by name) or as the target of an image
    relationship, wherever they are stored and whatever their suffix."""
    import posixpath

    from defusedxml import ElementTree

    names = {i.filename.lower(): i.filename for i in zf.infolist() if not i.is_dir()}
    found: set[str] = set()
    if "[content_types].xml" in names:
        defaults: set[str] = set()
        for el in ElementTree.fromstring(zf.read(names["[content_types].xml"])):
            kind = str(el.get("ContentType") or "").lower()
            if not kind.startswith("image/"):
                continue
            if _local(el.tag) == "Default" and el.get("Extension"):
                defaults.add("." + str(el.get("Extension")).lower())
            elif _local(el.tag) == "Override" and el.get("PartName"):
                found.add(str(el.get("PartName")).lower().lstrip("/"))
        found |= {n for n in names if n.endswith(tuple(defaults))} if defaults else set()
    for name, original in names.items():
        if not name.endswith(".rels"):
            continue
        base = posixpath.dirname(posixpath.dirname(name))  # the folder of the part the rels file belongs to
        for el in ElementTree.fromstring(zf.read(original)):
            if not str(el.get("Type") or "").lower().endswith("/image") or el.get("TargetMode") == "External":
                continue
            target = str(el.get("Target") or "").lower()
            found.add(target.lstrip("/") if target.startswith("/") else posixpath.normpath(
                posixpath.join(base, target)))
    return found


def _scan_zip(data: bytes, found: dict[str, Any]) -> None:
    import io
    import zipfile

    from defusedxml import ElementTree

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        images = _image_parts(zf)
        for info in zf.infolist():
            name = info.filename.lower()
            shown = not name.startswith("docprops/")  # the package thumbnail is a preview, not shown
            if shown and not info.is_dir() and (
                "/media/" in name or name.endswith(PICTURE_SUFFIXES) or name in images
            ):
                found["picture_media"] += 1  # before the skipped parts: "styles.png" is a picture
                continue
            if info.is_dir() or name.endswith(".rels") or any(k in name for k in SKIPPED_PARTS):
                continue
            if "/activex/" in name or "ctrlprops/" in name:
                found["controls"] += 1
            elif "/embeddings/" in name or "oleobject" in name:
                found["unsure"] = found["unsure"] or "embedded_objects"
            elif name.endswith((".xml", ".vml")):
                try:
                    _xml_part(ElementTree.fromstring(zf.read(info)), found)
                except Exception:  # noqa: BLE001 - a part that cannot be parsed was not inspected
                    found["unsure"] = found["unsure"] or "source_unreadable"


def _scan_html(data: bytes, found: dict[str, Any]) -> None:
    import re

    from bs4 import BeautifulSoup

    try:
        raw = data.decode("utf-8")
    except UnicodeDecodeError:
        raw = data.decode("latin-1")
    soup = BeautifulSoup(raw, "html.parser")
    boxes, unresolved = _judge(raw, None)
    found["boxes"] += boxes
    if unresolved:
        found["unsure"] = "unreadable_characters"
    for string in soup.find_all(string=True):  # entities are decoded here
        boxes, unresolved = _judge(str(string), None)
        found["boxes"] += boxes
        if unresolved:
            found["unsure"] = "unreadable_characters"
    for el in soup.find_all(True):
        name = str(el.name).lower()
        if name in HTML_PICTURES or (name == "input" and str(el.get("type") or "").lower() == "image"):
            found["pictures"] += 1  # a hidden, inert or nested picture too: this scan sees every element
        elif name == "video" and el.has_attr("poster"):
            found["pictures"] += 1
        if el.has_attr("background") or el.has_attr("lowsrc") or el.has_attr("dynsrc"):
            found["pictures"] += 1  # old picture attributes: a background, a preview
        styled = str(el.get("style") or "") + (el.get_text() if name == "style" else "")
        if re.search(r"url\(|image-set\(", styled, re.IGNORECASE):
            found["pictures"] += 1  # a picture from a style
        if str(el.get("role") or "").lower() in ROLES or el.has_attr("contenteditable"):
            found["controls"] += str(el.get("contenteditable", "true")).lower() != "false"
        style = str(el.get("style") or "") + " " + str(el.get("face") or "")
        if re.search(r"wingdings|webdings|symbol", style, re.IGNORECASE):
            key = next((k for k in map(symbol_font, re.split(r"[;:,\s'\"]+", style)) if k), None)
            boxes, unresolved = _judge(el.get_text(), key)
            found["boxes"] += boxes
            if unresolved:
                found["unsure"] = "unreadable_characters"
        if name in ("input", "select", "textarea"):  # anywhere, a hidden element and a template included
            found["controls"] += 1
        if name in ("iframe", "frame", "object", "embed", "canvas", "svg", "math"):
            found["unsure"] = found["unsure"] or "unread_content"  # what they show is not in this file's text
        elif name == "script" and str(el.get("type") or "").lower() not in (
            "application/json",
            "application/ld+json",
        ):
            found["unsure"] = found["unsure"] or "unread_content"


def _scan(source: Any) -> dict[str, Any]:
    """What the original itself holds of controls, box glyphs and what the reader did not inspect: the raw
    parts of the file are read here, not only what ``MarkupSource`` keeps."""
    found: dict[str, Any] = {"controls": 0, "boxes": 0, "pictures": 0, "unsure": None}
    for key in ("media", *PICTURE_ELEMENTS):
        found["picture_" + key] = 0
    try:
        if source.format == "html":
            _scan_html(source.data, found)
        else:
            _scan_zip(source.data, found)
            # one picture is a media part, a ``pic`` shape and a ``blip``: the largest count, not the sum
            fills = found["picture_blip"] + found["picture_imagedata"]
            found["pictures"] = max(found["picture_media"], found["picture_pic"], fills)
    except Exception:  # noqa: BLE001 - what cannot be read was not inspected
        found["unsure"] = found["unsure"] or "source_unreadable"
    return found


def _markup(source: Any, document: Any) -> list[Fact]:
    from kh_convert.evidence import markup_checks

    layer = _fact("source_text_layer", "not_applicable", "no_pages", (), 0, 0)
    scanned = _scan(source)
    elements = max(len(source.controls), scanned["controls"])
    glyphs = sum(1 for unit in source.units for ch in unit.text if ch in SYMBOL_BOX_GLYPHS) + scanned["boxes"]
    recognized = len(markup_checks._read(document).boxes)  # noqa: SLF001 - the reading of the markup checks
    pictures = max(int(source.pictures), scanned["pictures"])  # the reading's count or what the raw parts
    counts = (elements, glyphs, recognized, pictures)
    if elements:
        state, reason = "disproven", "form_field"
    elif glyphs:
        state, reason = "disproven", "box_glyph"
    elif recognized:
        state, reason = "disproven", "recognized_control"
    elif pictures:
        state, reason = "unknown", "pictures_present"
    elif scanned["unsure"]:  # something that can show a control was not, or could not be, inspected
        state, reason = "unknown", scanned["unsure"]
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
