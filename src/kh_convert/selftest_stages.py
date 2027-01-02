"""Self-test of the stages in the image (plan 163, p14): recognize, derive and evidence on documents whose
truth is known, with ``native-standard`` and ``native-quality``.

Run by ``python -m kh_convert.selftest --stages`` after the v1 self-test, in the image with
``--network none``.
The stages run in this process, the real ones, with the models of the image: nothing is faked and nothing is
downloaded. What is checked:

1. The model inventory of the image (``models.json`` next to the models) matches its files, the layout, table
   and OCR engines that the two presets name are registered in Docling, and the OCR command is there.
2. The committed synthetic PDFs and a DOCX, a PPTX and a PNG made here are recognized, derived and measured.
   Documents with a truth (the layout corpus, the form corpus, the table file, the made files) are read back
   into the shape of the truth and compared: **a fact may be right or marked by a check of the evidence stage,
   never wrong and unmarked.** A fact is marked when a check that watches its kind found doubt (status
   ``uncertain`` or ``fail``) on its page. Known misses of the real models are listed in ``EXPECTED_DOUBT`` by
   document, page and check; they are never counted as passed.
3. The format fixtures (plan 163, p22f): Word, PowerPoint, Excel and HTML files built here (simple pipeline)
   and a PNG, a JPEG and a TIFF drawn here (the real layout models and Tesseract), each through recognize,
   derive and evidence with the manifest keys ``content_type`` and ``reading``. Every check that
   ``APPLICABLE_V2`` lists as applicable for the format must have run, except the ones of
   ``EXPECTED_NOT_RUN``; a wrong fact needs an item as in 2; the source facts have the states that 3.17 gives
   for each fixture. The limits found (checks that did not run and why, facts that are unknown and why) are
   printed by format, check and reason.
4. A DOCX, a PPTX, an HTML file and a PDF that name a remote image or an external relation run through the
   real recognition with ``socket.connect`` and ``socket.getaddrinfo`` replaced by a recorder that raises: the
   record must stay empty.

The output is one JSON line per page with numbers and names of checks, never a word of a document. The
truth below the code is data: ``tests/unit/test_selftest_stages.py`` compares it with the scripts that make
the corpus files (``scripts/make_layout_pdf.py`` and ``scripts/make_form_pdf.py``), which the image lacks.
"""

from __future__ import annotations

import contextlib
import copy
import functools
import io
import json
import os
import re
import shutil
import socket
import sys
import time
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest import mock

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
HTML = "text/html"
PNG = "image/png"

PROFILES = ("native-standard", "native-quality")
REFERENCE = "reference-kh16-native"  # the native reference profile, run on the layout corpus
TOKEN_BUDGET = 512
HERE = Path(__file__).parent
REMOTE = "http://203.0.113.7/remote.png"  # TEST-NET-3: never routed, and nothing may try it

# What a check of the evidence stage watches, by the kind of a fact. A fact that is wrong must have doubt on
# its page from one of these checks (or, with an entry in EXPECTED_DOUBT, from one that is listed there).
_TABLE_CHECKS = frozenset(
    {
        "table_text_coverage",
        "table_header",
        "table_groups",
        "table_boundary",
        "table_alignment",
        "derived_tables",
        "derived_unknown_header",
        "derived_coverage",
        "derived_doubt",
        "text_agreement",
        "cross_recognition",
    }
)
_CONTROL_CHECKS = frozenset(
    {"control_state", "label_value", "text_agreement", "cross_recognition", "derived_doubt"}
)
_HEADING_CHECKS = frozenset({"heading_scope", "derived_headings", "cross_recognition", "derived_doubt"})
_TEXT_CHECKS = frozenset({"text_agreement", "derived_coverage", "cross_recognition", "derived_doubt"})
KIND_CHECKS: Mapping[str, frozenset[str]] = {
    "heading": _HEADING_CHECKS,
    "not_heading": _HEADING_CHECKS,
    "scope": _HEADING_CHECKS,
    "cell": _TABLE_CHECKS,
    "span": _TABLE_CHECKS,
    "group": _TABLE_CHECKS,
    "unit": _TABLE_CHECKS,
    "control": _CONTROL_CHECKS,
    "pair": _CONTROL_CHECKS,
    "field": _CONTROL_CHECKS,
    "hidden": _CONTROL_CHECKS,
    "sentence": _TEXT_CHECKS,
}

# Known misses of the real models: (document, page) -> the checks that mark them. The first run of the image
# lists here what the models get wrong, so a miss is seen as one and never counted as a passed cell.
# A page that is listed must be marked by one of its checks; a page that is listed and has no miss is said in
# the summary (``expected_unused``).
# Empty: every miss of the real models that checkpoint 2 found is marked by a check that watches its kind
# (the column labels of a lost table read as a heading: heading_scope, heading_in_columns; a continued table
# whose first data row became its header: table_header, continued_header_differs; a scope line read as a
# caption: heading_scope, caption_in_heading_type).
EXPECTED_DOUBT: Mapping[tuple[str, int], frozenset[str]] = {}


# --- the documents ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Document:
    """One document of the self-test: its bytes, its content type and the kind of truth it has."""

    name: str
    content_type: str
    data: bytes
    truth: str | None = None  # layout, form, tables or made
    profiles: tuple[str, ...] = PROFILES


# the committed PDFs; the first three have a truth, the others are run for their numbers
PDF_FILES: tuple[tuple[str, str | None, tuple[str, ...]], ...] = (
    ("selftest-layout.pdf", "layout", (*PROFILES, REFERENCE)),
    ("selftest-form.pdf", "form", PROFILES),
    ("selftest-tables.pdf", "tables", PROFILES),
    ("selftest.pdf", None, PROFILES[:1]),
    ("selftest-mixed.pdf", None, PROFILES[:1]),
    ("selftest-broken.pdf", None, PROFILES[:1]),
    ("selftest-symbols.pdf", None, PROFILES[:1]),
    ("selftest-wide.pdf", None, PROFILES[:1]),
)

MADE_HEADING = "Quarterly plan"
MADE_LINE = "The values are in EUR."
MADE_CELLS = [["Item", "Prior", "New"], ["Fee", "1200", "1350"], ["Total", "1160", "1435"]]
MADE_TRUTH: dict[int, dict[str, Any]] = {
    1: {
        "headings": [MADE_HEADING],
        "not_headings": [MADE_LINE],
        "tables": [
            {
                "head": [MADE_CELLS[0]],
                "rows": MADE_CELLS[1:],
                "spans": [],
                "groups": [],
                "scope": "",
                "unit": "",
            }
        ],
        "controls": [],
        "pairs": [],
    }
}
PNG_WORDS = ("Invoice", "4711")


def make_docx() -> bytes:
    from docx import Document as Word

    word = Word()
    word.add_heading(MADE_HEADING, 1)
    word.add_paragraph(MADE_LINE)
    table = word.add_table(rows=len(MADE_CELLS), cols=3)
    for r, row in enumerate(MADE_CELLS):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
    out = io.BytesIO()
    word.save(out)
    return out.getvalue()


def make_pptx() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = MADE_HEADING
    box = slide.shapes.add_textbox(Inches(0.5), Inches(1.2), Inches(8), Inches(0.5))
    box.text_frame.text = MADE_LINE
    table = slide.shapes.add_table(len(MADE_CELLS), 3, Inches(0.5), Inches(2), Inches(8), Inches(2)).table
    for r, row in enumerate(MADE_CELLS):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
    out = io.BytesIO()
    presentation.save(out)
    return out.getvalue()


def make_png() -> bytes:
    """A clean large line of text for OCR: ``Invoice 4711``."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("L", (900, 220), 255)
    ImageDraw.Draw(image).text((40, 50), " ".join(PNG_WORDS), fill=0, font=ImageFont.load_default(size=96))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


_DRAWING = (
    '<w:p><w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="914400" '
    'cy="914400"/><wp:docPr id="99" name="remote"/><a:graphic '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:graphicData '
    'uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic '
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:nvPicPr><pic:cNvPr id="99" '
    'name="remote.png"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:link="rIdRemote"/><a:stretch>'
    '<a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="914400" '
    'cy="914400"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
    "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>"
)
_IMAGE_REL = (
    '<Relationship Id="rIdRemote" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
    f'image" Target="{REMOTE}" TargetMode="External"/>'
)


def remote_docx() -> bytes:
    """A DOCX whose body has a picture that lives at an address (``r:link``, an external relation)."""
    source = zipfile.ZipFile(io.BytesIO(make_docx()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "word/document.xml":
                text = data.decode("utf-8")
                at = text.rindex("<w:sectPr")
                data = (text[:at] + _DRAWING + text[at:]).encode("utf-8")
            elif item.filename == "word/_rels/document.xml.rels":
                data = (
                    data.decode("utf-8").replace("</Relationships>", _IMAGE_REL + "</Relationships>").encode()
                )
            target.writestr(item, data)
    return out.getvalue()


def remote_pptx() -> bytes:
    """A PPTX whose slide has a picture that lives at an address and a link to another one."""
    from lxml import etree
    from pptx import Presentation
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT

    presentation = Presentation(io.BytesIO(make_pptx()))
    slide = presentation.slides[0]
    rid = slide.part.relate_to(REMOTE, RT.IMAGE, is_external=True)
    slide.part.relate_to("http://203.0.113.7/page", RT.HYPERLINK, is_external=True)
    ns = (
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    )
    picture = etree.fromstring(
        f'<p:pic {ns}><p:nvPicPr><p:cNvPr id="99" name="remote"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
        f'<p:blipFill><a:blip r:link="{rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
    )
    slide.shapes._spTree.append(picture)  # noqa: SLF001 - python-pptx has no call for a linked picture
    out = io.BytesIO()
    presentation.save(out)
    return out.getvalue()


def remote_html() -> bytes:
    page = (
        f'<html><body><h1>{MADE_HEADING}</h1><p>{MADE_LINE}</p><img src="{REMOTE}" alt="remote">'
        '<a href="http://203.0.113.7/page">a link</a></body></html>'
    )
    return page.encode("utf-8")


def remote_pdf() -> bytes:
    """A one page PDF with text, a link annotation to an address and an image whose data is at an address."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Annots [5 0 R] "
        b"/Resources << /Font << /F1 6 0 R >> /XObject << /Im1 7 0 R >> >> >>",
        b"<< /Length 66 >>\nstream\nBT /F1 14 Tf 72 700 Td (The values are in EUR.) Tj ET\n"
        b"q 100 0 0 100 72 500 cm /Im1 Do Q\nendstream",
        b"<< /Type /Annot /Subtype /Link /Rect [72 690 250 715] /Border [0 0 0] "
        b"/A << /S /URI /URI (http://203.0.113.7/page) >> >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8 "
        b"/F << /Type /Filespec /FS /URL /F (" + REMOTE.encode() + b") >> /Length 0 >>\nstream\nendstream",
    ]
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    return bytes(out)


def remote_documents() -> list[Document]:
    return [
        Document("remote.docx", DOCX, remote_docx()),
        Document("remote.pptx", PPTX, remote_pptx()),
        Document("remote.html", HTML, remote_html()),
        Document("remote.pdf", PDF, remote_pdf()),
    ]


def documents(folder: Path = HERE) -> list[Document]:
    found = [
        Document(name, PDF, (folder / name).read_bytes(), truth, profiles)
        for name, truth, profiles in PDF_FILES
    ]
    found.append(Document("made.docx", DOCX, make_docx(), "made"))
    found.append(Document("made.pptx", PPTX, make_pptx(), "made"))
    found.append(Document("made.png", PNG, make_png(), "png"))
    return found


# --- reading a recognized document back into the shape of the truth ---------------------------------


def _page_of(item: Any) -> int:
    prov = getattr(item, "prov", None)
    return int(prov[0].page_no) if prov else 1  # a Word or HTML document has no pages: one


def _empty() -> dict[str, Any]:
    return {"headings": [], "not_headings": [], "tables": [], "controls": [], "pairs": []}


def _graph(item: Any) -> dict[Any, str]:
    return {cell.label: cell.text for cell in item.graph.cells}


def _read_table(doc: Any, item: Any, previous: Any, subheading: bool) -> dict[str, Any]:
    from docling_core.types.doc import SectionHeaderItem

    data = item.data
    grid = [[""] * data.num_cols for _ in range(data.num_rows)]
    header_rows: set[int] = set()
    spans: list[dict[str, Any]] = []
    sections: dict[int, str] = {}
    for cell in data.table_cells:
        r, c = cell.start_row_offset_idx, cell.start_col_offset_idx
        if cell.column_header:
            header_rows.add(r)
        grid[r][c] = cell.text
        if cell.row_span > 1 or cell.col_span > 1:
            spans.append({"label": cell.text, "row": r, "col": c, "rows": cell.row_span})
        if cell.row_section:
            sections[r] = cell.text
    count = len(header_rows)
    spans = [{**s, "row": s["row"] - count} for s in spans]
    caption = "".join(ref.resolve(doc).text for ref in item.captions)
    scope = previous.text if isinstance(previous, SectionHeaderItem) and subheading else ""
    return {
        "head": [grid[r] for r in sorted(header_rows)],
        "rows": grid[count:],
        "spans": spans,
        "groups": [{"label": label, "row": r - count} for r, label in sorted(sections.items())],
        "scope": scope,
        "unit": caption,
    }


def read_layout(doc: Any) -> dict[int, dict[str, Any]]:
    """A document in the shape of ``LAYOUT_TRUTH[page]``: headings, tables, controls, pairs, plain lines."""
    from docling_core.types.doc import (
        DocItemLabel,
        KeyValueItem,
        SectionHeaderItem,
        TableItem,
        TextItem,
        TitleItem,
    )
    from docling_core.types.doc.items.key_value import GraphCellLabel

    pages: dict[int, dict[str, Any]] = {}
    previous: Any = None
    for item, _ in doc.iterate_items():
        page = pages.setdefault(_page_of(item), _empty())
        if isinstance(item, SectionHeaderItem | TitleItem):
            page["headings"].append(item.text)
        elif isinstance(item, TableItem):
            # Docling gives a PDF's section headers one level; a heading that follows another on the page is a
            # subheading (the scope of the table below it), as is any header of level 2 or more
            sub = isinstance(previous, SectionHeaderItem) and (
                previous.level >= 2 or len(page["headings"]) >= 2
            )
            page["tables"].append(_read_table(doc, item, previous, sub))
        elif isinstance(item, KeyValueItem):
            cells = _graph(item)
            label, value = cells.get(GraphCellLabel.KEY, ""), cells.get(GraphCellLabel.VALUE, "")
            page["pairs"].append(
                {"label": label, "period": cells.get(GraphCellLabel.UNSPECIFIED, ""), "value": value}
            )
        elif isinstance(item, TextItem):
            if item.label in (DocItemLabel.CHECKBOX_SELECTED, DocItemLabel.CHECKBOX_UNSELECTED):
                state = "selected" if item.label == DocItemLabel.CHECKBOX_SELECTED else "unselected"
                page["controls"].append({"label": item.text, "state": state})
            elif item.label == DocItemLabel.TEXT:
                page["not_headings"].append(item.text)
        previous = item
    return pages


def read_form(doc: Any) -> dict[int, dict[str, Any]]:
    """A document in the shape of ``FORM_TRUTH``: ``{page: {fields, sentences, text}}``."""
    from docling_core.types.doc import DocItemLabel, KeyValueItem, TextItem
    from docling_core.types.doc.items.key_value import GraphCellLabel

    pages: dict[int, dict[str, Any]] = {}
    for item, _ in doc.iterate_items():
        page = pages.setdefault(_page_of(item), {"fields": [], "sentences": [], "text": []})
        if isinstance(item, KeyValueItem):
            cells = _graph(item)
            label = cells.get(GraphCellLabel.KEY, "")
            if GraphCellLabel.CHECKBOX in cells:
                state, value = cells[GraphCellLabel.CHECKBOX], ""
            else:
                state, value = "filled", cells.get(GraphCellLabel.VALUE, "")
            page["fields"].append({"label": label, "value": value, "state": state, "visible": True})
        elif isinstance(item, TextItem) and item.label == DocItemLabel.TEXT:
            page["sentences"].append(item.text)
    return pages


# --- comparing with the truth: findings are a page and a kind, never a text ------------------------------


@dataclass(frozen=True)
class Finding:
    """A fact that is wrong or absent: its page and its kind (a key of ``KIND_CHECKS``). No text."""

    page: int
    kind: str
    detail: str = field(default="", compare=False)  # what was expected and found; printed only on request


@dataclass
class Report:
    """What a reading says against its truth: the facts per page, the wrong ones and the absent ones."""

    facts: Counter[int] = field(default_factory=Counter)
    wrong: list[Finding] = field(default_factory=list)
    unresolved: list[Finding] = field(default_factory=list)


def _facts(page: Mapping[str, Any]) -> dict[tuple[Any, ...], Any]:
    """Every checkable fact of a page under a key that says where it is."""
    facts: dict[tuple[Any, ...], Any] = {}
    for heading in page.get("headings", []):
        facts[("heading", heading)] = True
    for line in page.get("not_headings", []):
        facts[("not_heading", line)] = True
    for t, table in enumerate(page.get("tables", [])):
        facts[("scope", t)] = table.get("scope", "")
        facts[("unit", t)] = table.get("unit", "")
        for part in ("head", "rows"):
            for r, row in enumerate(table.get(part, [])):
                for c, cell in enumerate(row):
                    facts[("cell", t, part, r, c)] = cell
        for span in table.get("spans", []):
            facts[("span", t, span["row"], span["col"], span["label"])] = span["rows"]
        for group in table.get("groups", []):
            facts[("group", t, group["row"])] = group["label"]
    for control in page.get("controls", []):
        facts[("control", control["label"])] = control["state"]
    for pair in page.get("pairs", []):
        facts[("pair", pair["label"], pair["period"])] = pair["value"]
    return facts


def layout_report(
    document: Mapping[int, Mapping[str, Any]], truth: Mapping[int, Mapping[str, Any]]
) -> Report:
    """Facts that differ from ``truth`` or are not in it (``wrong``) and truth facts that are absent
    (``unresolved``), by page and kind."""
    report = Report()
    for number, expected_page in truth.items():
        expected = _facts(expected_page)
        found = _facts(document.get(number, {}))
        report.facts[number] += len(expected)
        for key, value in expected.items():
            if key not in found:
                if key[0] in ("scope", "unit") and not value:
                    continue
                report.unresolved.append(Finding(number, key[0]))
            elif found[key] != value:
                report.wrong.append(
                    Finding(number, key[0], f"{key!r}: expected {value!r}, found {found[key]!r}")
                )
        for key, value in found.items():
            if key[0] == "not_heading":
                continue  # the truth names the lines that must not be headings; other text makes no claim
            if key not in expected and not (key[0] in ("scope", "unit") and not value):
                report.wrong.append(Finding(number, key[0], f"{key!r}: not in the truth, found {value!r}"))
    return report


def form_report(
    document: Mapping[int, Mapping[str, Any]],
    truth: Mapping[int, Mapping[str, Any]],
    hidden: list[str],
) -> Report:
    """A form reading against its truth: a field with another value or state, or one that is not in the truth,
    and a hidden value that the document shows (``wrong``); a control or sentence that is absent, or that the
    reader gave up on (``unresolved``)."""
    report = Report()
    for number, expected in truth.items():
        page = document.get(number, {})
        found = {f.get("label"): f for f in page.get("fields", [])}
        report.facts[number] += len(expected["fields"]) + len(expected["sentences"])
        for field_ in expected["fields"]:
            label = field_["label"]
            if not field_["visible"]:
                if label in found:
                    report.wrong.append(Finding(number, "hidden"))
                continue
            if label not in found:
                report.unresolved.append(Finding(number, "field"))
                continue
            got = found[label]
            if got.get("state") in ("unresolved", "unknown"):
                report.unresolved.append(Finding(number, "field"))
            elif got.get("state") != field_["state"] or (
                field_["state"] == "filled" and got.get("value") != field_["value"]
            ):
                report.wrong.append(Finding(number, "field"))
        known = {f["label"] for f in expected["fields"]}
        report.wrong += [Finding(number, "field") for label in found if label not in known]
        for sentence in expected["sentences"]:
            if sentence not in page.get("sentences", []):
                report.unresolved.append(Finding(number, "sentence"))
        strings = [*page.get("sentences", []), *page.get("text", [])]
        for f in page.get("fields", []):
            strings += [str(f.get("label", "")), str(f.get("value", ""))]
        report.wrong += [Finding(number, "hidden") for value in hidden if any(value in s for s in strings)]
    return report


def table_report(markdown: str, expected: list[tuple[int, list[Any], list[list[Any]], bool]]) -> Report:
    """The Markdown tables of a derivation against ``selftest_expected.TABLES`` (the text layer reading): a
    table that is not there, a heading or a cell that differs is a wrong ``cell`` on the page of the table."""
    from kh_convert import tables

    report = Report()
    written: list[tuple[list[str], list[list[str]]]] = []
    rest = markdown
    while (found := tables.parse(rest)) is not None:
        written.append(([_squeezed(h) for h in found[1]], [[_squeezed(c) for c in r] for r in found[2]]))
        rest = found[3]
    for number, (page, headings, rows, _uncertain) in enumerate(expected):
        report.facts[page] += sum(len(r) for r in rows) + len(headings)
        if number >= len(written):
            report.unresolved.append(Finding(page, "cell"))
            continue
        got_head, got_rows = written[number]
        want_rows = _cells(rows, got_rows, False)
        want_head = _cells([headings], [got_head], False)[0]
        if got_head != want_head:
            report.wrong.append(
                Finding(page, "cell", f"table {number} head: expected {want_head!r}, found {got_head!r}")
            )
        for r, want in enumerate(want_rows):
            got = got_rows[r] if r < len(got_rows) else None
            if got is None:
                report.unresolved.append(Finding(page, "cell"))
            elif got != want:
                report.wrong.append(
                    Finding(page, "cell", f"table {number} row {r}: expected {want!r}, found {got!r}")
                )
        report.wrong += [Finding(page, "cell") for _ in got_rows[len(want_rows) :]]
    if len(written) > len(expected):
        report.wrong.append(Finding(expected[-1][0], "cell"))
    return report


def words_report(document: Any, words: tuple[str, ...]) -> Report:
    """A picture of text: every word that the recognition lacks is a wrong ``sentence`` on page 1."""
    text = " ".join(str(getattr(item, "text", "") or "") for item, _ in document.iterate_items())
    report = Report()
    report.facts[1] += len(words)
    report.wrong += [Finding(1, "sentence") for word in words if word not in text]
    return report


def _squeezed(text: str) -> str:
    return "".join(text.split())


def _cells(rows: list[list[Any]], got: list[list[str]], scanned: bool) -> list[list[Any]]:
    """The expected cells of one mode; a pattern takes the cell it matches (as ``selftest._cells``)."""
    out = [[c[scanned] if isinstance(c, tuple) else c for c in r] for r in rows]
    for i, row in enumerate(out):
        for j, want in enumerate(row):
            if isinstance(want, re.Pattern):
                read = got[i][j] if i < len(got) and j < len(got[i]) else ""
                row[j] = read if want.fullmatch(read) else want.pattern
    return out


# --- marks: where the evidence stage found doubt ---------------------------------------------------------


def marks(measurements: list[dict[str, Any]]) -> dict[str, Counter[int]]:
    """``{check: {page: number of items}}`` for the measurements that found doubt (uncertain or fail)."""
    found: dict[str, Counter[int]] = {}
    for m in measurements:
        if m.get("status") not in ("uncertain", "fail"):
            continue
        for item in m.get("items", []):
            page = item.get("page")
            if isinstance(page, int):
                found.setdefault(str(m["check"]), Counter())[page] += 1
    return found


@dataclass
class PageVerdict:
    page: int
    facts: int
    wrong: int
    wrong_marked: int
    wrong_unmarked: int
    unresolved: int
    marks: dict[str, int]

    def line(self, document: str, profile: str) -> dict[str, Any]:
        return {
            "stage": "page",
            "document": document,
            "profile": profile,
            "page": self.page,
            "facts": self.facts,
            "wrong": self.wrong,
            "wrong_marked": self.wrong_marked,
            "wrong_unmarked": self.wrong_unmarked,
            "unresolved": self.unresolved,
            "marks": dict(sorted(self.marks.items())),
        }


@dataclass
class Judgement:
    pages: list[PageVerdict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    expected_unused: list[tuple[str, int]] = field(default_factory=list)


def judge(
    document: str,
    report: Report,
    found: Mapping[str, Counter[int]],
    expected_doubt: Mapping[tuple[str, int], frozenset[str]] | None = None,
) -> Judgement:
    """A wrong fact passes only when a check that watches its kind has doubt on its page. A page in
    ``expected_doubt`` is marked by one of the checks listed there, not by any other. The problems name the
    page, the kind and a count; a word of the document never."""
    expected_doubt = EXPECTED_DOUBT if expected_doubt is None else expected_doubt
    out = Judgement()
    for page in sorted(report.facts):
        wrong = Counter(f.kind for f in report.wrong if f.page == page)
        listed = expected_doubt.get((document, page))
        marked = unmarked = 0
        for kind, count in sorted(wrong.items()):
            allowed = listed if listed else KIND_CHECKS.get(kind, frozenset())
            if any(found.get(check, Counter()).get(page) for check in allowed):
                marked += count
            else:
                unmarked += count
                out.problems.append(f"{document} page {page}: {count} wrong {kind} without a mark")
        if listed and not wrong:
            out.expected_unused.append((document, page))
        seen = {check: n[page] for check, n in found.items() if n.get(page)}
        out.pages.append(
            PageVerdict(
                page,
                report.facts[page],
                sum(wrong.values()),
                marked,
                unmarked,
                sum(1 for f in report.unresolved if f.page == page),
                seen,
            )
        )
    return out


# --- running the stages -----------------------------------------------------------------------------------


@dataclass
class Run:
    """What the three stages gave for one document and one profile."""

    manifest: dict[str, Any]
    document: Any
    native: bytes  # gzip
    markdown: str
    chunks: int
    measurements: list[dict[str, Any]]
    seconds: float
    stage_seconds: Mapping[str, float] = field(default_factory=dict)  # recognize, derive, evidence
    peak_rss_bytes: int = 0  # of this process so far
    stage_peak_rss_bytes: Mapping[str, int] = field(default_factory=dict)  # the peak during each stage
    peak_reset: bool = False  # the kernel reset the peak before each stage; else each is the peak so far
    facts: list[dict[str, Any]] = field(default_factory=list)  # the source facts of the evidence answer


def stage_settings(artifacts: Path) -> Any:
    from kh_convert.settings import DEFAULT_OCR_DATA_PATH, DEFAULT_TESSDATA_PATH
    from kh_convert.stages import StageSettings

    return StageSettings(
        artifacts_path=str(artifacts),
        tesseract_cmd=os.environ.get("KHC_TESSERACT_CMD") or "tesseract",
        ocr_lang=os.environ.get("KHC_OCR_LANG") or "eng+hun",
        tessdata_path=os.environ.get("KHC_TESSDATA_PATH") or DEFAULT_TESSDATA_PATH,
        ocr_data_path=os.environ.get("KHC_OCR_DATA_PATH") or DEFAULT_OCR_DATA_PATH,
    )


def peak_rss_bytes() -> int:
    """The peak resident memory of this process since it started, or since the last ``reset_peak``."""
    with contextlib.suppress(OSError, ValueError):
        for line in Path("/proc/self/status").read_text(encoding="ascii").splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) * 1024  # kB
    import resource

    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024  # KiB on Linux


def reset_peak() -> bool:
    """Set the peak resident memory of this process back to the present one (Linux: ``clear_refs`` 5)."""
    try:
        Path("/proc/self/clear_refs").write_text("5", encoding="ascii")
    except OSError:
        return False
    return True


def reading_of(recognized: Mapping[str, Any]) -> dict[str, Any]:
    """How a recognition was made, as the hub writes it into the manifest of the evidence stage: the pipeline
    and the kind of the OCR engine of its effective configuration (None when it has none)."""
    effective = recognized.get("effective") or {}
    options = ((effective.get("recognition") or {}).get("options")) or {}
    engine = (options.get("ocr_options") or {}).get("kind")
    return {"pipeline": effective.get("pipeline"), "ocr_engine": engine if isinstance(engine, str) else None}


def run_stages(doc: Document, profile: str, settings: Any, other: bytes | None = None) -> Run:
    """recognize, derive and evidence in this process, with the real stage modules."""
    from docling_core.types.doc import DoclingDocument

    from kh_convert import derive, evidence, frames, recognize

    started = time.monotonic()
    job = {"job_id": "selftest"}
    peaks: dict[str, int] = {}
    reset = reset_peak()
    manifest, parts = recognize.run(
        {**job, "profile": profile, "content_type": doc.content_type}, {"original": doc.data}, settings
    )
    native = parts[0].data
    recognized = time.monotonic()
    peaks["recognize"] = peak_rss_bytes()
    reset = reset_peak() and reset
    derived_manifest, derived_parts = derive.run(
        {**job, "profile": profile, "token_budget": TOKEN_BUDGET}, {"native": native}, settings
    )
    out = {p.name: p.data for p in derived_parts}
    derived = time.monotonic()
    peaks["derive"] = peak_rss_bytes()
    reset = reset_peak() and reset
    given = {"original": doc.data, "markdown": out["markdown"], "chunks": out["chunks"], "native0": native}
    if other is not None:
        given["native1"] = other
    manifest_of_evidence = {
        **job,
        "token_budget": TOKEN_BUDGET,
        "content_type": doc.content_type,
        "reading": reading_of(manifest),
    }
    answer, _ = evidence.run(manifest_of_evidence, given, settings)
    finished = time.monotonic()
    peaks["evidence"] = peak_rss_bytes()
    document = DoclingDocument.model_validate_json(frames.gunzip(native, 1 << 30))
    return Run(
        manifest,
        document,
        native,
        out["markdown"].decode("utf-8"),
        int(derived_manifest["chunk_count"]),
        answer["measurements"],
        time.monotonic() - started,
        {
            "recognize": round(recognized - started, 1),
            "derive": round(derived - recognized, 1),
            "evidence": round(finished - derived, 1),
        },
        max(peaks.values()),
        peaks,
        reset,
        list(answer.get("facts") or []),
    )


def report_of(doc: Document, run: Run) -> Report | None:
    """The reading of ``run`` against the truth of ``doc``; None for a document without one."""
    from kh_convert.selftest_expected import TABLES

    if doc.truth == "layout":
        return layout_report(read_layout(run.document), LAYOUT_TRUTH)
    if doc.truth == "form":
        return form_report(read_form(run.document), FORM_TRUTH, HIDDEN_VALUES)
    if doc.truth == "tables":
        return table_report(run.markdown, TABLES)
    if doc.truth == "made":
        return layout_report(read_layout(run.document), MADE_TRUTH)
    if doc.truth == "png":
        return words_report(run.document, PNG_WORDS)
    return None


def numbers_line(doc: Document, profile: str, run: Run) -> dict[str, Any]:
    """The numbers of one run: pages and their outcomes, chunks, doubt by check. No text."""
    outcomes = Counter(p["outcome"] for p in run.manifest.get("pages", []))
    doubt = {check: sum(n.values()) for check, n in sorted(marks(run.measurements).items())}
    statuses = Counter(m["status"] for m in run.measurements)
    line = {
        "stage": "document",
        "document": doc.name,
        "format": FORMAT_NAMES.get(doc.content_type.split(";")[0], "other"),
        "profile": profile,
        "state": run.manifest.get("state"),
        "pages": len(run.manifest.get("pages", [])),
        "outcomes": dict(sorted(outcomes.items())),
        "chunks": run.chunks,
        "markdown_chars": len(run.markdown),
        "checks": dict(sorted(statuses.items())),
        "doubt": doubt,
        "seconds": round(run.seconds, 1),
        "stage_seconds": dict(run.stage_seconds),
        "peak_rss_bytes": run.peak_rss_bytes,
        "stage_peak_rss_bytes": dict(run.stage_peak_rss_bytes),
        "peak_reset": run.peak_reset,
    }
    if run.facts:  # the source facts (3.17): states and codes, and the pages that are not confirmed
        line["facts"] = facts_line(run.facts)
    return line


def stages_problems(docs: list[Document], settings: Any, say: Callable[[dict[str, Any]], None]) -> list[str]:
    problems: list[str] = []
    for doc in docs:
        runs: dict[str, Run] = {}
        for profile in doc.profiles:
            other = runs["native-standard"].native if profile == "native-quality" and runs else None
            try:
                run = run_stages(doc, profile, settings, other)
            except Exception as exc:  # noqa: BLE001 - a failing stage is the finding; its text may hold content
                code = getattr(exc, "code", type(exc).__name__)
                problems.append(f"{doc.name} {profile}: the stages failed with {code}")
                say({"stage": "document", "document": doc.name, "profile": profile, "failed": str(code)})
                continue
            runs[profile] = run
            say(numbers_line(doc, profile, run))
            report = report_of(doc, run)
            if report is None:
                continue
            verdict = judge(doc.name, report, marks(run.measurements))
            for page in verdict.pages:
                say(page.line(doc.name, profile))
            problems += [f"{profile}: {p}" for p in verdict.problems]
            if os.environ.get("KH_SELFTEST_DETAIL"):  # the corpus is synthetic: its words may be printed
                for f in report.wrong:
                    say(
                        {
                            "stage": "fault",
                            "document": doc.name,
                            "profile": profile,
                            "page": f.page,
                            "kind": f.kind,
                            "detail": f.detail,
                        }
                    )
            if verdict.expected_unused:
                say(
                    {
                        "stage": "note",
                        "document": doc.name,
                        "profile": profile,
                        "expected_unused": [page for _, page in verdict.expected_unused],
                    }
                )
    return problems


# --- the engines, the inventory and the OCR command ------------------------------------------------------


def engines_problem(settings: Any) -> str | None:
    """The layout, table and OCR engines that the presets name must be registered in Docling, and the OCR
    command of the settings must exist (real OCR needs it)."""
    from docling.models.factories import get_layout_factory, get_ocr_factory, get_table_structure_factory

    from kh_convert.profiles.resolve import resolve
    from kh_convert.recognize import _inventory, _policy

    registered = {
        "layout_options": set(get_layout_factory().registered_kind),
        "table_structure_options": set(get_table_structure_factory().registered_kind),
        "ocr_options": set(get_ocr_factory().registered_kind),
    }
    missing: list[str] = []
    for profile in PROFILES:
        resolved = resolve(profile, PDF, None, policy=_policy(settings), inventory=_inventory(settings))
        options = resolved.options.pipeline
        for name, kinds in registered.items():
            kind = getattr(getattr(options, name, None), "kind", None)
            if kind is not None and kind not in kinds:
                missing.append(f"{profile} {name} {kind}")
    if missing:
        return f"engines are not registered: {', '.join(missing)}"
    if shutil.which(settings.tesseract_cmd) is None:
        return f"the OCR command {settings.tesseract_cmd!r} is not in the image"
    return tessdata_problem(settings)


def tessdata_problem(settings: Any) -> str | None:
    """The OCR of a native profile must read the folder whose data the recognition fingerprint names: the
    options that recognize builds carry the recognition data folder as ``ocr_options.path``, its files match
    the pinned hashes of ``profiles.ocr_data``, and the best data folder of the evidence OCR holds every
    language the profiles name."""
    from kh_convert.profiles import ocr_data
    from kh_convert.profiles.resolve import resolve
    from kh_convert.recognize import _inventory, _policy, pipeline_options

    best = getattr(settings, "tessdata_path", None)
    if not best or not Path(best).is_dir():
        return f"the Tesseract best data folder {best!r} is not in the image"
    folder = getattr(settings, "ocr_data_path", None)
    if problems := ocr_data.verify(folder):
        return f"the recognition OCR data {folder!r}: {problems[0].path}: {problems[0].message}"
    for profile in (*PROFILES, REFERENCE):
        resolved = resolve(profile, PDF, None, policy=_policy(settings), inventory=_inventory(settings))
        ocr = getattr(pipeline_options(resolved, _policy(settings), settings, None), "ocr_options", None)
        if getattr(ocr, "kind", None) != "tesseract":
            continue
        if getattr(ocr, "path", None) != str(folder):
            return f"{profile}: OCR does not read the recognition data folder (ocr_options.path={ocr.path!r})"
        if resolved.recognition_input["ocr"]["source"] != ocr_data.SOURCE:
            return f"{profile}: the recognition fingerprint does not name the recognition OCR data"
        for language in ocr.lang:
            if not (Path(best) / f"{language}.traineddata").is_file():
                return f"{profile}: the best data folder has no {language}.traineddata"
    return None


def inventory_problem(artifacts: Path, tessdata: Path) -> str | None:
    """The image keeps ``models.json`` where the converter reads it (``<artifacts>/models.json``), and every
    file of the models and of the Tesseract data matches it (the check of the service at start)."""
    from kh_convert.profiles.inventory import MANIFEST_NAME, load_inventory
    from kh_convert.profiles.model import ProfileError

    manifest = artifacts / MANIFEST_NAME
    if not manifest.is_file():
        return "the image does not keep models.json in the artifacts folder"
    try:
        load_inventory(manifest, artifacts, tessdata)
    except ProfileError as exc:
        codes = sorted({p.code for p in exc.problems})
        return f"the models do not match their manifest: {len(exc.problems)} problems {codes}"
    return None


# --- no network ------------------------------------------------------------------------------------------


@contextlib.contextmanager
def no_network() -> Iterator[list[str]]:
    """``socket.connect`` and ``socket.getaddrinfo`` record the attempt (its name, never an address) and
    raise. The list stays empty when nothing tried to leave the process."""
    record: list[str] = []

    def refuse(name: str) -> Callable[..., Any]:
        def raiser(*_args: Any, **_kwargs: Any) -> Any:
            record.append(name)
            raise OSError(f"{name}: the network is off in the self-test")

        return raiser

    with (
        mock.patch.object(socket.socket, "connect", refuse("connect")),
        mock.patch.object(socket.socket, "connect_ex", refuse("connect_ex")),
        mock.patch.object(socket, "getaddrinfo", refuse("getaddrinfo")),
    ):
        yield record


def no_network_problems(
    docs: list[Document],
    settings: Any,
    say: Callable[[dict[str, Any]], None],
    recognize: Callable[..., Any] | None = None,
) -> list[str]:
    """Each document that names a remote image or an external relation is recognized for real with
    ``native-standard`` while ``no_network`` is on; it must convert and the record must stay empty."""
    if recognize is None:
        from kh_convert import recognize as module

        recognize = module.run
    problems: list[str] = []
    for doc in docs:
        state: str | None = None
        with no_network() as record:
            try:
                manifest, _ = recognize(
                    {"job_id": "selftest", "profile": PROFILES[0], "content_type": doc.content_type},
                    {"original": doc.data},
                    settings,
                )
                state = manifest.get("state")
            except Exception as exc:  # noqa: BLE001 - the code is the finding
                problems.append(
                    f"{doc.name}: recognition failed with {getattr(exc, 'code', type(exc).__name__)}"
                )
        if record:
            problems.append(f"{doc.name}: {len(record)} network attempts ({', '.join(sorted(set(record)))})")
        say({"stage": "no_network", "document": doc.name, "attempts": len(record), "state": state})
    return problems


# --- the v1 result of legacy-v1 as a comparison ----------------------------------------------------------


def legacy_comparison(result: Mapping[str, Any]) -> dict[str, Any]:
    """The v1 conversion of the table file (``legacy-v1``, text layer) next to the numbers of
    ``selftest_expected``: the tables, the pages with an unclear table, the chunks that name a table."""
    from kh_convert import tables
    from kh_convert.selftest_expected import TABLES

    count, rest = 0, str(result.get("markdown", ""))
    while (found := tables.parse(rest)) is not None:
        count, rest = count + 1, found[3]
    figures = result.get("tables") or {}
    expected_pages = sorted({page for page, _h, _r, uncertain in TABLES if uncertain})
    chunks = result.get("chunks") or []
    return {
        "stage": "legacy-v1",
        "tables": {"found": count, "expected": len(TABLES), "match": count == len(TABLES)},
        "unclear_pages": {
            "found": sorted(figures.get("unclear_pages") or []),
            "expected": expected_pages,
            "match": sorted(figures.get("unclear_pages") or []) == expected_pages,
        },
        "chunks_with_table": sum(1 for c in chunks if c.get("table")),
        "chunks": len(chunks),
    }


# --- the fixtures of the format checkpoint (plan 163, p22f) ------------------------------------------------
# Pictures (pic_*) and Word, PowerPoint, Excel and HTML files (mk_*): synthetic, with a known truth. The
# modules tests/support/raster_docs.py and markup_docs.py import them from here, so the image and the
# unit tests build the same bytes.

PIC_DPI = 150
PIC_WIDTH, PIC_HEIGHT = 1275, 1650  # pixels
PIC_POINT = 72 / PIC_DPI
PIC_NAMES = ("png", "jpeg", "tiff")
PIC_BOX = 25  # pixels: a check box of 12 points
PIC_ROW = 60
PIC_COLUMNS_A = (100, 500, 800, 1100)
PIC_COLUMNS_B = (100, 500, 1100)
PIC_TOP_A, PIC_TOP_B = 200, 600
PIC_DIGITS = "Ref 2024 4711 0815"

PicBox = tuple[float, float, float, float]


def _pic_font(size: int) -> Any:
    from PIL import ImageFont

    return ImageFont.load_default(size=size)


def pic_truth() -> dict[str, Any]:
    """What the pic_original shows, in pixels: texts with their boxes and the facts the reading must hold."""
    from PIL import Image, ImageDraw

    draw = ImageDraw.Draw(Image.new("L", (PIC_WIDTH, PIC_HEIGHT), 255))
    # text, box, font size, origin of the drawing
    words: list[tuple[str, PicBox, int, tuple[float, int]]] = []

    def put(text: str, x: int, y: int, size: int) -> PicBox:
        font = _pic_font(size)
        x0 = float(x)
        boxes: list[PicBox] = []
        for word in text.split():
            boxes.append(draw.textbbox((x0, y), word, font=font))
            words.append((word, boxes[-1], size, (x0, y)))
            x0 += draw.textlength(word + " ", font=font)
        return (boxes[0][0], min(b[1] for b in boxes), boxes[-1][2], max(b[3] for b in boxes))

    heading = {"text": "Quarterly Report", "box": put("Quarterly Report", 100, 90, 44)}

    def table(
        columns: tuple[int, ...], top: int, head: list[str], rows: list[list[str]], group: int | None
    ) -> Any:
        cells: list[list[dict[str, Any]]] = []
        for r, row in enumerate([head, *rows]):
            line = []
            for c, text in enumerate(row):
                spanned = group == r - 1 and c == 0
                right = columns[-1] if spanned else columns[c + 1]
                y0, y1 = top + r * PIC_ROW, top + (r + 1) * PIC_ROW
                box = (float(columns[c]), float(y0), float(right), float(y1))
                if text:
                    put(text, columns[c] + 12, top + r * PIC_ROW + 14, 30)
                line.append({"text": text, "box": box, "span": len(columns) - 1 if spanned else 1})
                if spanned:
                    break
            cells.append(line)
        end = top + (len(rows) + 1) * PIC_ROW
        return {"columns": columns, "top": top, "bottom": end, "cells": cells, "group": group}

    a = table(
        PIC_COLUMNS_A,
        PIC_TOP_A,
        ["Item", "Quantity", "Price"],
        [["Hardware"], ["Cable", "12", "3.50"], ["Adapter", "7", "9.20"], ["Subtotal", "", "12.70"]],
        0,
    )
    b = table(PIC_COLUMNS_B, PIC_TOP_B, ["Code", "Remark"], [["A17", "Checked on site"]], None)
    controls = []
    for i, (label, state) in enumerate((("Accepted", "selected"), ("Declined", "unselected"))):
        y = 830 + i * 60
        text = put(label, 145, y - 2, 30)
        controls.append(
            {
                "label": label,
                "state": state,
                "square": (100.0, float(y), 100.0 + PIC_BOX, float(y + PIC_BOX)),
                "text": text,
            }
        )
    digits = {"text": PIC_DIGITS, "box": put(PIC_DIGITS, 100, 1000, 30)}
    return {"heading": heading, "tables": [a, b], "controls": controls, "digits": digits, "words": words}


def _pic_image() -> Any:
    from PIL import Image, ImageDraw

    t = pic_truth()
    image = Image.new("L", (PIC_WIDTH, PIC_HEIGHT), 255)
    draw = ImageDraw.Draw(image)
    for table in t["tables"]:
        columns, top = table["columns"], table["top"]
        for r in range(len(table["cells"]) + 1):
            draw.line([(columns[0], top + r * PIC_ROW), (columns[-1], top + r * PIC_ROW)], fill=0, width=2)
        for r, line in enumerate(table["cells"]):
            for x in columns if len(line) == len(columns) - 1 else (columns[0], columns[-1]):
                draw.line([(x, top + r * PIC_ROW), (x, top + (r + 1) * PIC_ROW)], fill=0, width=2)
    for text, _box, size, origin in t["words"]:
        draw.text(origin, text, font=_pic_font(size), fill=0)
    for control in t["controls"]:
        x0, y0, x1, y1 = (int(v) for v in control["square"])
        draw.rectangle([x0, y0, x1, y1], outline=0, width=2)
        if control["state"] == "selected":
            draw.line([(x0 + 5, y0 + 5), (x1 - 5, y1 - 5)], fill=0, width=3)
            draw.line([(x0 + 5, y1 - 5), (x1 - 5, y0 + 5)], fill=0, width=3)
    return image


def pic_original(name: str) -> bytes:
    """The pic_original as PNG, JPEG or a TIFF of two frames."""
    if name not in PIC_NAMES:
        raise ValueError(name)
    image = _pic_image()
    out = io.BytesIO()
    if name == "png":
        image.save(out, format="PNG", dpi=(PIC_DPI, PIC_DPI))
    elif name == "jpeg":
        image.save(out, format="JPEG", quality=95, dpi=(PIC_DPI, PIC_DPI))
    else:
        image.save(
            out,
            format="TIFF",
            save_all=True,
            append_images=[image.copy()],
            dpi=(PIC_DPI, PIC_DPI),
            compression="tiff_lzw",
        )
    return out.getvalue()


def pic_pages(name: str) -> int:
    return 2 if name == "tiff" else 1


MK_NAMES = (
    "docx_table",
    "docx_form",
    "docx_picture",
    "pptx_table",
    "xlsx_table",
    "xlsx_form",
    "html_table",
    "html_form",
)
MK_CONTENT_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "html": "text/html",
}
MK_SECRET = "MK_SECRET-TOKEN-4711"  # the value of the hidden input of html_form: it must be in no measurement

MK_PARAGRAPH = "Revenue grew 12 percent to 3450 units in 2024."
MK_HEAD = ["Region", "Q1", "Q2", "Total"]
MK_GROUP = ["North region", "", "", ""]
MK_BODY = [["Alpha", "10", "20", "30"], ["Beta", "15", "25", "40"], ["Subtotal", "25", "45", "70"]]
MK_MAIN_CELLS = [MK_HEAD, MK_GROUP, *MK_BODY]
MK_MAIN_MERGES = [(1, 0, 1, 4)]
MK_SECOND_CELLS = [["Item", "Count"], ["Widgets", "7"], ["", "8"]]
MK_SECOND_MERGES = [(1, 0, 2, 1)]
MK_NOTE = "Figures are in thousands."


def mk_format_of(name: str) -> str:
    return name.split("_")[0]


def mk_content_type(name: str) -> str:
    return MK_CONTENT_TYPES[mk_format_of(name)]


@dataclass
class MarkupTruth:
    """What the builder wrote, in reading order; ``rows`` repeat a spanned text at each position it covers."""

    format: str
    tables: list[dict[str, Any]] = field(default_factory=list)
    headings: list[tuple[str, int]] = field(default_factory=list)
    units: list[tuple[str, str]] = field(default_factory=list)
    controls: list[tuple[str, str, bool]] = field(default_factory=list)
    glyphs: int = 0
    pictures: int = 0

    def heading(self, text: str, level: int, kind: str = "paragraph") -> None:
        self.headings.append((text, level))
        self.units.append((text, kind))

    def unit(self, text: str, kind: str = "paragraph") -> None:
        self.units.append((text, kind))

    def table(
        self,
        cells: list[list[str]],
        merges: list[tuple[int, int, int, int]],
        header: tuple[int, ...] | None,
        sheet: str | None = None,
        unit_kind: str = "cell",
    ) -> None:
        rows = [list(row) for row in cells]
        for r, c, rs, cs in merges:
            for rr in range(r, r + rs):
                for cc in range(c, c + cs):
                    rows[rr][cc] = cells[r][c]
        self.tables.append({"rows": rows, "header_rows": header, "spans": list(merges), "sheet": sheet})
        covered = {
            (rr, cc)
            for r, c, rs, cs in merges
            for rr in range(r, r + rs)
            for cc in range(c, c + cs)
            if (rr, cc) != (r, c)
        }
        for r, row in enumerate(cells):
            for c, text in enumerate(row):
                if text and (r, c) not in covered:
                    self.unit(text, unit_kind)

    def control(self, kind: str, state: str, hidden: bool = False) -> None:
        self.controls.append((kind, state, hidden))

    def finish(self) -> MarkupTruth:
        self.glyphs = sum(1 for text, _ in self.units for ch in text if ch in "\u2610\u2611\u2612\u25a1")
        return self


# -- the builders ------------------------------------------------------------------------------------------


def _mk_png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 30, 30)).save(out, "PNG")
    return out.getvalue()


def _mk_docx_table(
    doc: Any, cells: list[list[str]], merges: list[tuple[int, int, int, int]], header: bool
) -> None:
    from docx.oxml import OxmlElement

    table = doc.add_table(rows=len(cells), cols=len(cells[0]))
    for r, row in enumerate(cells):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
    for r, c, rs, cs in merges:
        table.cell(r, c).merge(table.cell(r + rs - 1, c + cs - 1))
    if header:
        table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))


_mk_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_mk_W14 = 'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"'


def _mk_docx_xml(xml: str) -> Any:
    from docx.oxml import parse_xml

    return parse_xml(xml)


def _mk_docx_checkbox_control(paragraph: Any, checked: bool, label: str) -> None:
    glyph = "\u2612" if checked else "\u2610"
    paragraph._p.append(
        _mk_docx_xml(
            f'<w:sdt {_mk_W} {_mk_W14}><w:sdtPr><w14:checkbox><w14:checked w14:val="{int(checked)}"/>'
            "</w14:checkbox></w:sdtPr><w:sdtContent><w:r><w:t>"
            f"{glyph}</w:t></w:r></w:sdtContent></w:sdt>"
        )
    )
    paragraph.add_run(f" {label}")


def _mk_docx_legacy(paragraph: Any, inner: str, instr: str) -> None:
    paragraph._p.append(
        _mk_docx_xml(
            f'<w:r {_mk_W}><w:fldChar w:fldCharType="begin"><w:ffData>{inner}</w:ffData></w:fldChar></w:r>'
        )
    )
    paragraph._p.append(_mk_docx_xml(f"<w:r {_mk_W}><w:instrText> {instr} </w:instrText></w:r>"))
    paragraph._p.append(_mk_docx_xml(f'<w:r {_mk_W}><w:fldChar w:fldCharType="end"/></w:r>'))


def _mk_docx(name: str) -> tuple[bytes, MarkupTruth]:
    from docx import Document

    t = MarkupTruth("docx")
    doc = Document()
    doc.add_heading("Quarterly summary", level=1)
    t.heading("Quarterly summary", 1)
    doc.add_paragraph(MK_PARAGRAPH)
    t.unit(MK_PARAGRAPH)
    doc.add_heading("Regional detail", level=2)
    t.heading("Regional detail", 2)
    _mk_docx_table(doc, MK_MAIN_CELLS, MK_MAIN_MERGES, True)
    t.table(MK_MAIN_CELLS, MK_MAIN_MERGES, (0,))
    if name == "docx_table":
        doc.add_paragraph(MK_NOTE)
        t.unit(MK_NOTE)
        _mk_docx_table(doc, MK_SECOND_CELLS, MK_SECOND_MERGES, True)
        t.table(MK_SECOND_CELLS, MK_SECOND_MERGES, (0,))
    elif name == "docx_form":
        p = doc.add_paragraph()
        _mk_docx_checkbox_control(p, True, "Approved by the manager")
        t.unit("\u2612 Approved by the manager")
        t.control("checkbox", "selected")
        p = doc.add_paragraph("Reviewed")
        _mk_docx_legacy(p, '<w:checkBox><w:sizeAuto/><w:default w:val="0"/></w:checkBox>', "FORMCHECKBOX")
        t.unit("Reviewed")
        t.control("checkbox", "unselected")
        p = doc.add_paragraph("Comment")
        _mk_docx_legacy(p, "<w:textInput/>", "FORMTEXT")
        t.unit("Comment")
        t.control("text", "unanswered")
    else:  # docx_picture
        doc.add_paragraph("The picture shows the site.")
        t.unit("The picture shows the site.")
        doc.add_picture(io.BytesIO(_mk_png()))
        t.pictures = 1
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue(), t.finish()


def _mk_pptx_table(slide: Any, cells: list[list[str]], merges: list[tuple[int, int, int, int]]) -> None:
    from pptx.util import Inches

    shape = slide.shapes.add_table(len(cells), len(cells[0]), Inches(0.5), Inches(1.6), Inches(8), Inches(2))
    table = shape.table
    for r, row in enumerate(cells):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
    for r, c, rs, cs in merges:
        table.cell(r, c).merge(table.cell(r + rs - 1, c + cs - 1))


def _mk_pptx() -> tuple[bytes, MarkupTruth]:
    from pptx import Presentation
    from pptx.util import Inches

    t = MarkupTruth("pptx")
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])  # title only
    slide.shapes.title.text = "Sales overview"
    t.heading("Sales overview", 1, "slide_text")
    _mk_pptx_table(slide, MK_MAIN_CELLS, MK_MAIN_MERGES)
    t.table(MK_MAIN_CELLS, MK_MAIN_MERGES, (0,))
    box = slide.shapes.add_textbox(Inches(0.5), Inches(5), Inches(8), Inches(1))
    box.text_frame.text = "Units shipped 4200 in 2024"
    t.unit("Units shipped 4200 in 2024", "slide_text")
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "Outlook"
    t.heading("Outlook", 1, "slide_text")
    box = slide.shapes.add_textbox(Inches(0.5), Inches(2), Inches(8), Inches(1))
    box.text_frame.text = MK_NOTE
    t.unit(MK_NOTE, "slide_text")
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue(), t.finish()


def _mk_xlsx(form: bool) -> tuple[bytes, MarkupTruth]:
    from openpyxl import Workbook
    from openpyxl.worksheet.table import Table

    t = MarkupTruth("xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "Sales"
    for r, row in enumerate(MK_MAIN_CELLS, start=1):
        for c, text in enumerate(row, start=1):
            value: Any = int(text) if text.isdigit() else text
            if text:
                ws.cell(row=r, column=c, value=value)
    ws.merge_cells("A2:D2")
    ws.add_table(Table(displayName="Regional", ref="A1:D5"))
    t.headings.append(("Sales", 1))
    t.table(MK_MAIN_CELLS, MK_MAIN_MERGES, (0,), "Sales", "sheet_cell")
    notes = wb.create_sheet("Notes")
    for r, row in enumerate(MK_SECOND_CELLS, start=1):
        for c, text in enumerate(row, start=1):
            if text:
                notes.cell(row=r, column=c, value=int(text) if text.isdigit() else text)
    notes.merge_cells("A2:A3")
    t.headings.append(("Notes", 1))
    t.table(MK_SECOND_CELLS, MK_SECOND_MERGES, None, "Notes", "sheet_cell")
    hidden = wb.create_sheet("Hidden")
    hidden.cell(row=1, column=1, value="Not read")
    hidden.sheet_state = "hidden"
    out = io.BytesIO()
    wb.save(out)
    data = out.getvalue()
    if form:
        data = _mk_xlsx_controls(data)
        t.control("checkbox", "selected")
        t.control("checkbox", "unselected")
        t.control("other", "unknown")
    return data, t.finish()


_mk_SPREADSHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_mk_CTRL = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
_mk_CONTROLS_XML = (
    '<controls xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
    '<mc:AlternateContent><mc:Choice Requires="x14"><control shapeId="1027" r:id="rId91" name="Control 3"/>'
    '</mc:Choice><mc:Fallback><control shapeId="1027" r:id="rId91" name="Control 3"/></mc:Fallback>'
    "</mc:AlternateContent></controls>"
)


def _mk_xlsx_controls(data: bytes) -> bytes:
    """The workbook with two ``xl/ctrlProps`` members and one ``<control>`` element, by rewriting the zip."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            blob = src.read(info)
            if info.filename == "xl/worksheets/sheet1.xml":
                blob = blob.replace(b"</worksheet>", _mk_CONTROLS_XML.encode() + b"</worksheet>")
            dst.writestr(info.filename, blob)
        dst.writestr(
            "xl/ctrlProps/ctrlProp1.xml",
            f'<formControlPr xmlns="{_mk_CTRL}" objectType="CheckBox" checked="Checked"/>',
        )
        dst.writestr(
            "xl/ctrlProps/ctrlProp2.xml", f'<formControlPr xmlns="{_mk_CTRL}" objectType="CheckBox"/>'
        )
    return out.getvalue()


MK_HTML_TABLE = """<!DOCTYPE html>
<html><head><title>Summary page</title><style>p { color: red; }</style>
<script>var zebra = "Hidden script text";</script></head>
<body>
<h1>Quarterly summary</h1>
<p>Revenue grew 12 percent to 3450 units in 2024.</p>
<h2>Regional detail</h2>
<table>
<thead><tr><th>Region</th><th>Q1</th><th>Q2</th><th>Total</th></tr></thead>
<tbody>
<tr><td colspan="4">North region</td></tr>
<tr><td>Alpha</td><td>10</td><td>20</td><td>30</td></tr>
<tr><td>Beta</td><td>15</td><td>25</td><td>40</td></tr>
<tr><td>Subtotal</td><td>25</td><td>45</td><td>70</td></tr>
</tbody>
</table>
<div hidden>Text of a hidden element</div>
<p>Figures are in thousands.</p>
<table>
<tr><th>Item</th><th>Count</th></tr>
<tr><td rowspan="2">Widgets</td><td>7</td></tr>
<tr><td>8</td></tr>
</table>
<template><p>Text of a template</p></template>
<noscript>Text for no script</noscript>
</body></html>
"""
MK_HTML_FORM = f"""<!DOCTYPE html>
<html><head><title>Request form</title></head>
<body>
<h1>Request form</h1>
<p>Please answer all questions.</p>
<form action="/never-followed">
<p><label>Approved <input type="checkbox" name="a" checked></label></p>
<p><label>Reviewed <input type="checkbox" name="b"></label></p>
<p><label>Option <input type="radio" name="o" value="1"></label></p>
<p>Name <input type="text" name="n" value="Alice Example"></p>
<p>Comment <textarea name="c"></textarea></p>
<p>Colour <select name="s"><option>Red</option><option selected>Blue</option></select></p>
<input type="hidden" name="token" value="{MK_SECRET}">
<div hidden><input type="text" name="h" value="kept in a hidden element"></div>
<p><input type="submit" value="Send"></p>
</form>
<p><img src="site.png" alt=""></p>
<svg width="10" height="10"></svg>
</body></html>
"""


def _mk_html(name: str) -> tuple[bytes, MarkupTruth]:
    t = MarkupTruth("html")
    if name == "html_table":
        t.heading("Quarterly summary", 1, "html_block")
        t.unit(MK_PARAGRAPH, "html_block")
        t.heading("Regional detail", 2, "html_block")
        t.table(MK_MAIN_CELLS, MK_MAIN_MERGES, (0,))
        t.unit(MK_NOTE, "html_block")
        second = [["Item", "Count"], ["Widgets", "7"], ["", "8"]]
        t.table(second, MK_SECOND_MERGES, (0,))
        return MK_HTML_TABLE.encode(), t.finish()
    t.heading("Request form", 1, "html_block")
    t.unit("Please answer all questions.", "html_block")
    for label in ("Approved", "Reviewed", "Option", "Name", "Comment", "Colour"):
        t.unit(label, "html_block")
    for control in (
        ("checkbox", "selected", False),
        ("checkbox", "unselected", False),
        ("radio", "unselected", False),
        ("text", "selected", False),
        ("text", "unanswered", False),
        ("choice", "selected", False),
        ("other", "unknown", True),
        ("text", "selected", True),
        ("other", "unknown", False),
    ):
        t.control(*control)
    t.pictures = 2
    return MK_HTML_FORM.encode(), t.finish()


@functools.cache
def _mk_build(name: str) -> tuple[bytes, MarkupTruth]:
    if name not in MK_NAMES:
        raise KeyError(name)
    fmt = mk_format_of(name)
    if fmt == "docx":
        return _mk_docx(name)
    if fmt == "pptx":
        return _mk_pptx()
    if fmt == "xlsx":
        return _mk_xlsx(name == "xlsx_form")
    return _mk_html(name)


def mk_original(name: str) -> bytes:
    return _mk_build(name)[0]


def mk_truth(name: str) -> MarkupTruth:
    return copy.deepcopy(_mk_build(name)[1])


# --- what applies to which format (3.18, quality version 2) -----------------------------------------------

CHECKS_BASE = (
    "table_text_coverage",
    "table_header",
    "table_groups",
    "table_boundary",
    "table_alignment",
    "control_state",
    "label_value",
    "text_agreement",
    "heading_scope",
)
CHECKS_DERIVED = (
    "derived_tables",
    "derived_headings",
    "derived_unknown_header",
    "derived_coverage",
    "derived_doubt",
)
KNOWN_CHECKS = (*CHECKS_BASE, "cross_recognition", *CHECKS_DERIVED)
MARKUP = "markup/*"  # the DOCX, PPTX, XLSX and HTML content types of ``kh.required_checks``
PICTURE = "image/*"  # PNG, JPEG and TIFF


@dataclass(frozen=True)
class Applicability:
    """A row of the table of 3.18: the checks that apply, and those that do not with the property of the
    format that they need and it lacks. Every known check is in exactly one of the two."""

    applicable: frozenset[str]
    not_applicable: Mapping[str, str]


def _row(not_applicable: Mapping[str, str]) -> Applicability:
    return Applicability(frozenset(KNOWN_CHECKS) - frozenset(not_applicable), dict(not_applicable))


# (content type family, pipeline) -> applicability. Fixed per quality version: nothing that happens at run
# time
# makes a check not applicable; an applicable check that gives no answer is *not run* with a reason.
APPLICABLE_V2: Mapping[tuple[str, str], Applicability] = {
    (PDF, "standard"): _row({"cross_recognition": "no_second_reading"}),
    (PDF, "vlm"): _row({}),
    (PICTURE, "standard"): _row({"cross_recognition": "no_second_reading"}),
    (PICTURE, "vlm"): _row({}),
    (MARKUP, "simple"): _row(
        {"table_alignment": "grid_from_source", "cross_recognition": "no_second_reading"}
    ),
}

# Applicable checks that the image is known not to run, by (family, pipeline, check) -> the reason. A picture
# under a standard profile is read by Tesseract, so the Tesseract witness of ``text_agreement`` is not an
# independent reference for its characters (3.18). Nothing else is listed, and a correction never adds to it.
EXPECTED_NOT_RUN: Mapping[tuple[str, str, str], str] = {
    (PICTURE, "standard", "text_agreement"): "ocr_not_independent",
}

FORMAT_NAMES: Mapping[str, str] = {
    PDF: "pdf",
    "image/png": "png",
    "image/jpeg": "jpeg",
    "image/tiff": "tiff",
    **{v: k for k, v in MK_CONTENT_TYPES.items()},
}


def family_of(content_type: str) -> str:
    base = content_type.split(";")[0].strip().lower()
    if base == PDF:
        return PDF
    return PICTURE if base.startswith("image/") else MARKUP


def not_run_reasons(measurements: list[dict[str, Any]]) -> dict[str, str]:
    """``{check: reason}`` of the measurements that did not run (the wire writes them ``not_applicable``
    with one item that holds the reason)."""
    found: dict[str, str] = {}
    for m in measurements:
        if m.get("status") == "not_applicable":
            items = m.get("items") or [{}]
            found[str(m["check"])] = str(items[0].get("reason"))
    return found


def applicability_problems(
    document: str, content_type: str, pipeline: str | None, measurements: list[dict[str, Any]]
) -> list[str]:
    """Every applicable check of APPLICABLE_V2 ran (its wire status is not ``not_applicable``), except those
    of EXPECTED_NOT_RUN, which must be not run for exactly their reason. A check that is not in the table of
    the format is a problem as well."""
    family = family_of(content_type)
    row = APPLICABLE_V2.get((family, str(pipeline)))
    if row is None:
        return [f"{document}: no applicability row for {family} with the pipeline {pipeline}"]
    problems: list[str] = []
    answered = {str(m["check"]) for m in measurements}
    idle = not_run_reasons(measurements)
    for check in KNOWN_CHECKS:
        if check not in row.applicable:
            continue
        expected = EXPECTED_NOT_RUN.get((family, str(pipeline), check))
        if check not in answered:
            problems.append(f"{document}: applicable check {check} is missing from the answer")
        elif check in idle and idle[check] != expected:
            problems.append(f"{document}: applicable check {check} did not run ({idle[check]})")
        elif check not in idle and expected is not None:
            problems.append(f"{document}: {check} ran although {expected} is expected")
    problems += [
        f"{document}: {check} is not a known check" for check in sorted(answered - set(KNOWN_CHECKS))
    ]
    return problems


# --- the facts that 3.17 gives for each fixture ---------------------------------------------------------

_BOXES = frozenset({"drawn_box", "recognized_control"})
# fixture -> fact -> (state, the reasons that are accepted). A picture has no text layer and cannot prove no
# control is drawn; its fixture draws two boxes, so the controls are disproven by what is found in the image.
EXPECTED_FACTS: Mapping[str, Mapping[str, tuple[str, frozenset[str | None]]]] = {
    "docx_table": {
        "source_text_layer": ("not_applicable", frozenset({"no_pages"})),
        "no_form_controls": ("confirmed", frozenset({None})),
    },
    "docx_form": {
        "source_text_layer": ("not_applicable", frozenset({"no_pages"})),
        "no_form_controls": ("disproven", frozenset({"form_field", "box_glyph", "recognized_control"})),
    },
    "docx_picture": {
        "source_text_layer": ("not_applicable", frozenset({"no_pages"})),
        "no_form_controls": ("unknown", frozenset({"pictures_present"})),
    },
    "pptx_table": {
        "source_text_layer": ("not_applicable", frozenset({"no_pages"})),
        "no_form_controls": ("confirmed", frozenset({None})),
    },
    "xlsx_table": {
        "source_text_layer": ("not_applicable", frozenset({"no_pages"})),
        "no_form_controls": ("confirmed", frozenset({None})),
    },
    "xlsx_form": {
        "source_text_layer": ("not_applicable", frozenset({"no_pages"})),
        "no_form_controls": ("disproven", frozenset({"form_field", "recognized_control"})),
    },
    # the page holds a script, which the raw scan cannot inspect (p28d)
    "html_table": {
        "source_text_layer": ("not_applicable", frozenset({"no_pages"})),
        "no_form_controls": ("unknown", frozenset({"drawn_shapes", "unread_content"})),
    },
    "html_form": {
        "source_text_layer": ("not_applicable", frozenset({"no_pages"})),
        "no_form_controls": ("disproven", frozenset({"form_field", "recognized_control"})),
    },
    **{
        f"picture_{name}": {
            "source_text_layer": ("disproven", frozenset({"raster_source"})),
            "no_form_controls": ("disproven", _BOXES),
        }
        for name in PIC_NAMES
    },
}


def facts_problems(document: str, facts: list[dict[str, Any]]) -> list[str]:
    """The facts of the answer against ``EXPECTED_FACTS``; codes and states only."""
    expected = EXPECTED_FACTS.get(document)
    if expected is None:
        return []
    by_name = {str(f["fact"]): f for f in facts}
    problems: list[str] = []
    for name, (state, reasons) in expected.items():
        got = by_name.get(name)
        if got is None:
            problems.append(f"{document}: the fact {name} is missing")
        elif got["state"] != state or got["reason"] not in reasons:
            problems.append(f"{document}: {name} is {got['state']} ({got['reason']}), expected {state}")
    return problems


def facts_line(facts: list[dict[str, Any]]) -> dict[str, Any]:
    """The facts as numbers and codes: state and reason, and the pages that are not confirmed, by reason."""
    out: dict[str, Any] = {}
    for f in facts:
        pages: dict[str, list[int]] = {}
        for page in f.get("pages") or []:
            if page["state"] != "confirmed":
                pages.setdefault(f"{page['state']}:{page['reason']}", []).append(int(page["page"]))
        out[str(f["fact"])] = {
            "state": f["state"],
            "reason": f["reason"],
            "pages_not_confirmed": pages,
            "numbers": list(f.get("numbers") or []),
        }
    return out


# --- the truth of the fixtures, in the shape of LAYOUT_TRUTH --------------------------------------------

PIC_CONTENT_TYPES = {"png": PNG, "jpeg": "image/jpeg", "tiff": "image/tiff"}


def pic_layout_truth(name: str) -> dict[int, dict[str, Any]]:
    """What a picture shows: the heading, the cells of both tables (the group row spans three columns), the
    two check boxes with their states. Every frame of a TIFF shows the same page."""
    t = pic_truth()
    tables = []
    for table in t["tables"]:
        width = len(table["columns"]) - 1
        grid: list[list[str]] = []
        spans: list[dict[str, Any]] = []
        groups: list[dict[str, Any]] = []
        for r, line in enumerate(table["cells"]):
            row = [""] * width
            for c, cell in enumerate(line):
                row[c] = cell["text"]
                if cell["span"] > 1:
                    spans.append({"label": cell["text"], "row": r - 1, "col": c, "rows": 1})
                    groups.append({"label": cell["text"], "row": r - 1})
            grid.append(row)
        tables.append(
            {"head": grid[:1], "rows": grid[1:], "spans": spans, "groups": groups, "scope": "", "unit": ""}
        )
    page = {
        "headings": [t["heading"]["text"]],
        "not_headings": [],
        "tables": tables,
        "controls": [{"label": c["label"], "state": c["state"]} for c in t["controls"]],
        "pairs": [],
    }
    return {n: copy.deepcopy(page) for n in range(1, pic_pages(name) + 1)}


def mk_layout_truth(name: str) -> dict[int, dict[str, Any]]:
    """What a Word, PowerPoint, Excel or HTML file holds: its headings and the cells of its tables, a spanned
    cell once at its first position. The file has no pages: everything is page 1."""
    t = mk_truth(name)
    tables = []
    for table in t.tables:
        rows = [list(r) for r in table["rows"]]
        for r, c, rs, cs in table["spans"]:
            for rr in range(r, r + rs):
                for cc in range(c, c + cs):
                    if (rr, cc) != (r, c):
                        rows[rr][cc] = ""
        count = len(table["header_rows"] or ())
        spans = [
            {"label": rows[r][c], "row": r - count, "col": c, "rows": rs}
            for r, c, rs, cs in table["spans"]
            if r >= count
        ]
        tables.append(
            {
                "head": rows[:count],
                "rows": rows[count:],
                "spans": spans,
                "groups": [],
                "scope": "",
                "unit": "",
            }
        )
    page = {
        "headings": [h for h, _ in t.headings],
        "not_headings": [],
        "tables": tables,
        "controls": _control_states(c[1] for c in t.controls if c[0] in ("checkbox", "radio") and not c[2]),
        "pairs": [],
    }
    return {1: page}


def _control_states(states: Iterable[str]) -> list[dict[str, str]]:
    """Check boxes and radio buttons as the truth of a file knows them: a state, not a label. They are named
    by their state and their number, so that a reading with more or other states than the file has is wrong,
    and one that lacks a control (a check box that Docling does not read) is absent."""
    seen: Counter[str] = Counter()
    found = []
    for state in states:
        seen[state] += 1
        found.append({"label": f"{state}-{seen[state]}", "state": state})
    return found


def _plain(text: str) -> str:
    return " ".join(text.split())


def read_markup(document: Any, truth: Mapping[int, Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
    """A Docling reading of a file without pages in the shape of ``mk_layout_truth``: all its items are page
    1, texts have their whitespace collapsed, a table whose source marks no header is compared without the
    header flags of the reading, and the groups of the reading (a label, not a fact of the file) are left
    out."""
    merged = _empty()
    for page in read_layout(document).values():
        for key in merged:
            merged[key] += page[key]
    merged["headings"] = [_plain(h) for h in merged["headings"]]
    merged["controls"] = _control_states(c["state"] for c in merged["controls"])
    wanted = list(truth[1]["tables"])
    for i, table in enumerate(merged["tables"]):
        table["groups"] = []
        table["scope"] = ""  # the heading above a table is a convention of the reader, not a fact of the file
        table["head"] = [[_plain(c) for c in row] for row in table["head"]]
        table["rows"] = [[_plain(c) for c in row] for row in table["rows"]]
        for span in table["spans"]:
            span["label"] = _plain(span["label"])
        if i < len(wanted) and not wanted[i]["head"]:
            count = len(table["head"])
            table["rows"] = table["head"] + table["rows"]
            table["head"] = []
            for span in table["spans"]:
                span["row"] += count
    return {1: merged}


def _digits_of(text: str) -> list[str]:
    return re.findall(r"\d+", text)


def _reading_text(document: Any, page: int | None) -> str:
    """The strings of the items of a page (every page when None), with the cells of the tables."""
    from docling_core.types.doc import TableItem

    strings: list[str] = []
    for item, _ in document.iterate_items():
        if page is not None and _page_of(item) != page:
            continue
        strings.append(str(getattr(item, "text", "") or ""))
        if isinstance(item, TableItem):
            strings += [cell.text for cell in item.data.table_cells]
    return " ".join(strings)


def numbers_report(document: Any, expected: Mapping[int, list[str]], paged: bool) -> Report:
    """Every run of digits that a page shows must be in the reading of that page (of the file, when it has no
    pages): a missing one is a wrong ``sentence``, so a reading that changed a number is never silent."""
    report = Report()
    for page, tokens in expected.items():
        held = Counter(_digits_of(_reading_text(document, page if paged else None)))
        report.facts[page] += len(tokens)
        for token in tokens:
            if held[token] > 0:
                held[token] -= 1
            else:
                report.wrong.append(Finding(page, "sentence", f"the digits {token} are not in the reading"))
    return report


def format_report(doc: Document, run: Run) -> Report | None:
    """A picture or a markup file against its truth; None for another document."""
    kind, _, name = (doc.truth or "").partition(":")
    if kind == "picture":
        truth = pic_layout_truth(name)
        report = layout_report(read_layout(run.document), truth)
        tokens = _digits_of(pic_truth()["digits"]["text"])
        digits = numbers_report(run.document, {n: tokens for n in truth}, True)
        report.facts.update(digits.facts)
        report.wrong += digits.wrong
        return report
    if kind == "markup":
        truth = mk_layout_truth(name)
        report = layout_report(read_markup(run.document, truth), truth)
        held = mk_truth(name)
        tokens = [d for unit, _ in held.units for d in _digits_of(unit)]
        extra = numbers_report(run.document, {1: tokens}, False)
        report.facts[1] += extra.facts[1]
        report.wrong += extra.wrong
        return report
    return None


def collapsed_marks(measurements: list[dict[str, Any]]) -> dict[str, Counter[int]]:
    """``marks`` for a file without pages (Word, Excel, HTML, and a PowerPoint whose slides are not pages of
    the source): a finding on any page, or on none, marks the only page that the comparison has."""
    found: dict[str, Counter[int]] = {}
    for m in measurements:
        if m.get("status") in ("uncertain", "fail"):
            found.setdefault(str(m["check"]), Counter())[1] += len(m.get("items") or [])
    return found


def format_documents() -> list[Document]:
    """The Word, PowerPoint, Excel and HTML fixtures and the three pictures, recognized with
    ``native-standard`` (the simple pipeline for markup, the layout models and Tesseract for pictures)."""
    found = [
        Document(name, mk_content_type(name), mk_original(name), f"markup:{name}", PROFILES[:1])
        for name in MK_NAMES
    ]
    found += [
        Document(
            f"picture_{name}", PIC_CONTENT_TYPES[name], pic_original(name), f"picture:{name}", PROFILES[:1]
        )
        for name in PIC_NAMES
    ]
    return found


def doubt_reasons(measurements: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """``{check: {reason: items}}`` of the measurements that found doubt: what each limit of a format is, by
    check and reason code. Codes and counts only."""
    found: dict[str, dict[str, int]] = {}
    for m in measurements:
        if m.get("status") not in ("uncertain", "fail"):
            continue
        counts = found.setdefault(str(m["check"]), {})
        for item in m.get("items") or []:
            counts[str(item["reason"])] = counts.get(str(item["reason"]), 0) + 1
    return {check: dict(sorted(counts.items())) for check, counts in sorted(found.items())}


def format_line(doc: Document, run: Run, problems: list[str]) -> dict[str, Any]:
    """Numbers and codes of one format run: what ran, what did not and why, the facts, the time and memory."""
    reading = reading_of(run.manifest)
    idle = not_run_reasons(run.measurements)
    family = family_of(doc.content_type)
    row = APPLICABLE_V2.get((family, str(reading.get("pipeline"))))
    return {
        "stage": "format",
        "document": doc.name,
        "format": FORMAT_NAMES.get(doc.content_type, "other"),
        "profile": PROFILES[0],
        "pipeline": reading.get("pipeline"),
        "ocr_engine": reading.get("ocr_engine"),
        "ran": sorted(str(m["check"]) for m in run.measurements if str(m["check"]) not in idle),
        "not_run": dict(sorted(idle.items())),
        "not_applicable": sorted(row.not_applicable) if row else None,
        "doubt_reasons": doubt_reasons(run.measurements),
        "facts": facts_line(run.facts),
        "problems": len(problems),
    }


def formats_problems(docs: list[Document], settings: Any, say: Callable[[dict[str, Any]], None]) -> list[str]:
    """Run each format fixture through the three stages and check it: every applicable check ran (or is in
    EXPECTED_NOT_RUN), a wrong fact has an item of a check that watches its kind, and the facts have the
    states
    of ``EXPECTED_FACTS``. Prints numbers and codes."""
    problems: list[str] = []
    for doc in docs:
        try:
            run = run_stages(doc, PROFILES[0], settings)
        except Exception as exc:  # noqa: BLE001 - a failing stage is the finding; its text may hold content
            code = getattr(exc, "code", type(exc).__name__)
            problems.append(f"{doc.name}: the stages failed with {code}")
            say({"stage": "format", "document": doc.name, "failed": str(code)})
            continue
        reading = reading_of(run.manifest)
        mine = applicability_problems(doc.name, doc.content_type, reading.get("pipeline"), run.measurements)
        mine += facts_problems(doc.name, run.facts)
        report = format_report(doc, run)
        if report is not None:
            found = (
                marks(run.measurements)
                if family_of(doc.content_type) == PICTURE
                else collapsed_marks(run.measurements)
            )
            verdict = judge(doc.name, report, found)
            for page in verdict.pages:
                say(page.line(doc.name, PROFILES[0]))
            mine += verdict.problems
            if os.environ.get("KH_SELFTEST_DETAIL"):  # the fixtures are synthetic: their words may be printed
                for f in report.wrong:
                    say(
                        {
                            "stage": "fault",
                            "document": doc.name,
                            "page": f.page,
                            "kind": f.kind,
                            "detail": f.detail,
                        }
                    )
        say(numbers_line(doc, PROFILES[0], run))
        say(format_line(doc, run, mine))
        problems += mine
    return problems


# --- the self-test ---------------------------------------------------------------------------------------


def _say(line: dict[str, Any]) -> None:
    print(json.dumps(line, sort_keys=True, ensure_ascii=False), flush=True)


def run(
    artifacts: Path,
    legacy: Mapping[str, Any] | None = None,
    folder: Path = HERE,
    say: Callable[[dict[str, Any]], None] = _say,
) -> int:
    """The self-test of the stages; 0 when every check passed, else 1 after printing every problem."""
    from kh_convert.settings import DEFAULT_TESSDATA_PATH

    settings = stage_settings(artifacts)
    tessdata = Path(os.environ.get("KHC_TESSDATA_PATH") or DEFAULT_TESSDATA_PATH)
    problems: list[str] = []
    for problem in (inventory_problem(artifacts, tessdata), engines_problem(settings)):
        if problem:
            problems.append(problem)
    say(
        {
            "stage": "environment",
            "ocr": shutil.which(settings.tesseract_cmd) is not None,
            "inventory": not problems,
        }
    )
    if legacy is not None:
        say(legacy_comparison(legacy))
    if not problems:  # without the models every run would fail for the same reason
        problems += stages_problems(documents(folder), settings, say)
        problems += formats_problems(format_documents(), settings, say)
        problems += no_network_problems(remote_documents(), settings, say)
    for problem in problems:
        print(f"selftest-stages: FAILED: {problem}", file=sys.stderr)
    if problems:
        return 1
    print("selftest-stages: ok")
    return 0


if __name__ == "__main__":
    from kh_convert.settings import DEFAULT_ARTIFACTS_PATH

    raise SystemExit(run(Path(os.environ.get("KHC_ARTIFACTS_PATH") or DEFAULT_ARTIFACTS_PATH)))


# --- the truth, as data (generated from the corpus scripts; a test compares it with them) -----------------

# fmt: off
LAYOUT_TRUTH: dict[int, dict[str, Any]] = {1: {'headings': ['Indexation table'],
     'not_headings': [],
     'tables': [{'head': [['Year', 'Index', 'Factor']],
                 'rows': [['2020', '103.1', '1.100'], ['2021', '105.2', '1.101'],
                          ['2022', '107.3', '1.102'], ['2023', '109.4', '1.103'],
                          ['2024', '111.5', '1.104']],
                 'spans': [],
                 'groups': [],
                 'scope': '',
                 'unit': ''}],
     'controls': [],
     'pairs': []},
 2: {'headings': ['Indexation table'],
     'not_headings': [],
     'tables': [{'head': [['Year', 'Index', 'Factor']],
                 'rows': [['2020', '106.2', '1.200'], ['2021', '108.3', '1.201'],
                          ['2022', '110.4', '1.202'], ['2023', '112.5', '1.203'],
                          ['2024', '114.6', '1.204']],
                 'spans': [],
                 'groups': [],
                 'scope': '',
                 'unit': ''}],
     'controls': [],
     'pairs': []},
 3: {'headings': ['Indexation table'],
     'not_headings': [],
     'tables': [{'head': [['Year', 'Index', 'Factor']],
                 'rows': [['2020', '109.3', '1.300'], ['2021', '111.4', '1.301'],
                          ['2022', '113.5', '1.302'], ['2023', '115.6', '1.303'],
                          ['2024', '117.7', '1.304']],
                 'spans': [],
                 'groups': [],
                 'scope': '',
                 'unit': ''}],
     'controls': [],
     'pairs': []},
 4: {'headings': ['Adjacent tables'],
     'not_headings': [],
     'tables': [{'head': [['Code', 'Name', 'Class']],
                 'rows': [['A1', 'Knee', '3'], ['A2', 'Hip', '4']],
                 'spans': [],
                 'groups': [],
                 'scope': '',
                 'unit': ''},
                {'head': [['Region', 'Rate', 'Cap', 'Note']],
                 'rows': [['North', '7', '90', 'none'],
                          ['South', '9', '80', 'none']],
                 'spans': [],
                 'groups': [],
                 'scope': '',
                 'unit': ''}],
     'controls': [],
     'pairs': []},
 5: {'headings': ['Tables side by side'],
     'not_headings': [],
     'tables': [{'head': [['Code', 'Name']],
                 'rows': [['A1', 'Knee'], ['A2', 'Hip']],
                 'spans': [],
                 'groups': [],
                 'scope': '',
                 'unit': ''},
                {'head': [['Region', 'Rate', 'Cap']],
                 'rows': [['North', '7', '90'], ['South', '9', '80']],
                 'spans': [],
                 'groups': [],
                 'scope': '',
                 'unit': ''}],
     'controls': [],
     'pairs': []},
 6: {'headings': ['Options on a pattern'],
     'not_headings': [],
     'tables': [{'head': [['Option', 'Included', 'Note']],
                 'rows': [['Basic', '', 'standard'], ['Plus', 'Yes', 'extra'],
                          ['Max', '', '']],
                 'spans': [],
                 'groups': [],
                 'scope': '',
                 'unit': ''}],
     'controls': [],
     'pairs': []},
 7: {'headings': ['Offer'],
     'not_headings': [],
     'tables': [{'head': [['Item', 'Quantity', 'Price']],
                 'rows': [['Chair', '4', '400'], ['Table', '1', '200'],
                          ['Option: delivery', '', ''], ['Subtotal', '', '600']],
                 'spans': [],
                 'groups': [],
                 'scope': '',
                 'unit': ''}],
     'controls': [],
     'pairs': []},
 8: {'headings': ['Offer, unruled'],
     'not_headings': [],
     'tables': [{'head': [['Item', 'Quantity', 'Price']],
                 'rows': [['Chair', '4', '400'], ['Table', '1', '200'],
                          ['Option: delivery', '', ''], ['Subtotal', '', '600']],
                 'spans': [],
                 'groups': [],
                 'scope': '',
                 'unit': ''}],
     'controls': [],
     'pairs': []},
 9: {'headings': ['Vertical group labels'],
     'not_headings': [],
     'tables': [{'head': [['Group', 'Code', 'Procedure', 'Class']],
                 'rows': [['Surgery', 'A10', 'Knee repair', '3'],
                          ['', 'A11', 'Hip repair', '4'],
                          ['', 'A12', 'Wrist repair', '3'],
                          ['Dental', 'B20', 'Crown', '2'],
                          ['', 'B21', 'Bridge', '2'],
                          ['', 'B22', 'Implant', '5']],
                 'spans': [{'label': 'Surgery', 'row': 0, 'col': 0, 'rows': 3},
                           {'label': 'Dental', 'row': 3, 'col': 0, 'rows': 3}],
                 'groups': [],
                 'scope': '',
                 'unit': ''}],
     'controls': [],
     'pairs': []},
 10: {'headings': ['Monthly payments'],
      'not_headings': [],
      'tables': [{'head': [['Month', 'Due', 'Paid']],
                  'rows': [['Jan', '250', '250'], ['Feb', '250', '250'],
                           ['Mar', '250', '250'], ['Apr', '250', '250'],
                           ['May', '250', '250'], ['Jun', '250', '250'],
                           ['Jul', '250', '250'], ['Aug', '250', ''],
                           ['Sep', '250', '250'], ['Oct', '250', '250'],
                           ['Nov', '250', '250'], ['Dec', '250', '250']],
                  'spans': [],
                  'groups': [],
                  'scope': '',
                  'unit': ''}],
      'controls': [],
      'pairs': []},
 11: {'headings': ['Drawn check boxes'],
      'not_headings': [],
      'tables': [{'head': [['Option', 'Selected', 'Sum insured']],
                  'rows': [['Dental basic', '', '500 000'],
                           ['Dental plus', '', ''], ['Travel', '', '900 000'],
                           ['Accident', '', '750 000']],
                  'spans': [],
                  'groups': [],
                  'scope': '',
                  'unit': ''}],
      'controls': [{'label': 'Dental basic', 'state': 'selected'},
                   {'label': 'Dental plus', 'state': 'unselected'},
                   {'label': 'Travel', 'state': 'selected'},
                   {'label': 'Accident', 'state': 'unselected'}],
      'pairs': []},
 12: {'headings': ['Typed signs'],
      'not_headings': [],
      'tables': [{'head': [['Option', 'Selected', 'Sum insured']],
                  'rows': [['Dental basic', '[x]', '500 000'],
                           ['Dental plus', '[ ]', ''],
                           ['Travel', '(x)', '900 000'],
                           ['Accident', '( )', '750 000']],
                  'spans': [],
                  'groups': [],
                  'scope': '',
                  'unit': ''}],
      'controls': [{'label': 'Dental basic', 'state': 'selected'},
                   {'label': 'Dental plus', 'state': 'unselected'},
                   {'label': 'Travel', 'state': 'selected'},
                   {'label': 'Accident', 'state': 'unselected'}],
      'pairs': []},
 13: {'headings': ['Charges'],
      'not_headings': [],
      'tables': [],
      'controls': [],
      'pairs': [{'label': 'Monthly fee', 'period': 'per month', 'value': '45.00'},
                {'label': 'Annual fee', 'period': 'per year', 'value': '480.00'},
                {'label': 'Set-up fee', 'period': 'once', 'value': '120.00'},
                {'label': 'Late fee', 'period': 'per reminder', 'value': '15.00'},
                {'label': 'Card fee', 'period': 'per month', 'value': '3.50'},
                {'label': 'Transfer fee',
                 'period': 'per transfer',
                 'value': '0.30'}]},
 14: {'headings': ['Item list'],
      'not_headings': [],
      'tables': [{'head': [['Code', 'Item', 'Amount']],
                  'rows': [['K01', 'Item number 1', '111'],
                           ['K02', 'Item number 2', '122'],
                           ['K03', 'Item number 3', '133'],
                           ['K04', 'Item number 4', '144'],
                           ['K05', 'Item number 5', '155'],
                           ['K06', 'Item number 6', '166'],
                           ['K07', 'Item number 7', '177'],
                           ['K08', 'Item number 8', '188'],
                           ['K09', 'Item number 9', '199'],
                           ['K10', 'Item number 10', '210'],
                           ['K11', 'Item number 11', '221'],
                           ['K12', 'Item number 12', '232'],
                           ['K13', 'Item number 13', '243'],
                           ['K14', 'Item number 14', '254'],
                           ['K15', 'Item number 15', '265'],
                           ['K16', 'Item number 16', '276'],
                           ['K17', 'Item number 17', '287']],
                  'spans': [],
                  'groups': [],
                  'scope': '',
                  'unit': ''}],
      'controls': [],
      'pairs': []},
 15: {'headings': [],
      'not_headings': [],
      'tables': [{'head': [['Code', 'Item', 'Amount']],
                  'rows': [['K18', 'Item number 18', '298'],
                           ['K19', 'Item number 19', '309'],
                           ['K20', 'Item number 20', '320'],
                           ['K21', 'Item number 21', '331'],
                           ['K22', 'Item number 22', '342'],
                           ['K23', 'Item number 23', '353']],
                  'spans': [],
                  'groups': [],
                  'scope': '',
                  'unit': ''},
                 {'head': [['Region', 'Rate']],
                  'rows': [['North', '7'], ['South', '9']],
                  'spans': [],
                  'groups': [],
                  'scope': '',
                  'unit': ''}],
      'controls': [],
      'pairs': []},
 16: {'headings': ['Progressive rates'],
      'not_headings': [],
      'tables': [{'head': [['Band', 'Rate', 'Band', 'Rate', 'Band', 'Rate',
                            'Band', 'Rate', 'Band', 'Rate']],
                  'rows': [['Band 01', '8.1%', 'Band 02', '15.2%', 'Band 03',
                            '22.3%', 'Band 04', '29.4%', 'Band 05', '5.5%'],
                           ['Band 06', '12.6%', 'Band 07', '19.7%', 'Band 08',
                            '26.8%', 'Band 09', '2.9%', 'Band 10', '9.0%'],
                           ['Band 11', '16.1%', 'Band 12', '23.2%', 'Band 13',
                            '30.3%', 'Band 14', '6.4%', 'Band 15', '13.5%'],
                           ['Band 16', '20.6%', 'Band 17', '27.7%', 'Band 18',
                            '3.8%', 'Band 19', '10.9%', 'Band 20', '17.0%'],
                           ['Band 21', '24.1%', 'Band 22', '31.2%', 'Band 23',
                            '7.3%', 'Band 24', '14.4%', 'Band 25', '21.5%'],
                           ['Band 26', '28.6%', 'Band 27', '4.7%', 'Band 28',
                            '11.8%', 'Band 29', '18.9%', 'Band 30', '25.0%'],
                           ['Band 31', '1.1%', 'Band 32', '8.2%', 'Band 33',
                            '15.3%', 'Band 34', '22.4%', 'Band 35', '29.5%'],
                           ['Band 36', '5.6%', 'Band 37', '12.7%', 'Band 38',
                            '19.8%', 'Band 39', '26.9%', 'Band 40', '2.0%'],
                           ['Band 41', '9.1%', 'Band 42', '16.2%', 'Band 43',
                            '23.3%', 'Band 44', '30.4%', 'Band 45', '6.5%'],
                           ['Band 46', '13.6%', 'Band 47', '20.7%', 'Band 48',
                            '27.8%', 'Band 49', '3.9%', 'Band 50', '10.0%'],
                           ['Band 51', '17.1%', 'Band 52', '24.2%', 'Band 53',
                            '31.3%', 'Band 54', '7.4%', 'Band 55', '14.5%'],
                           ['Band 56', '21.6%', 'Band 57', '28.7%', 'Band 58',
                            '4.8%', 'Band 59', '11.9%', 'Band 60', '18.0%'],
                           ['Band 61', '25.1%', 'Band 62', '1.2%', 'Band 63',
                            '8.3%', 'Band 64', '15.4%', 'Band 65', '22.5%'],
                           ['Band 66', '29.6%', 'Band 67', '5.7%', 'Band 68',
                            '12.8%', 'Band 69', '19.9%', 'Band 70', '26.0%'],
                           ['Band 71', '2.1%', 'Band 72', '9.2%', 'Band 73',
                            '16.3%', 'Band 74', '23.4%', 'Band 75', '30.5%']],
                  'spans': [],
                  'groups': [],
                  'scope': '',
                  'unit': ''}],
      'controls': [],
      'pairs': [{'label': 'Band 01',
                 'period': '',
                 'value': '8.1%',
                 'row': 0,
                 'col': 1},
                {'label': 'Band 02',
                 'period': '',
                 'value': '15.2%',
                 'row': 0,
                 'col': 3},
                {'label': 'Band 03',
                 'period': '',
                 'value': '22.3%',
                 'row': 0,
                 'col': 5},
                {'label': 'Band 04',
                 'period': '',
                 'value': '29.4%',
                 'row': 0,
                 'col': 7},
                {'label': 'Band 05',
                 'period': '',
                 'value': '5.5%',
                 'row': 0,
                 'col': 9},
                {'label': 'Band 06',
                 'period': '',
                 'value': '12.6%',
                 'row': 1,
                 'col': 1},
                {'label': 'Band 07',
                 'period': '',
                 'value': '19.7%',
                 'row': 1,
                 'col': 3},
                {'label': 'Band 08',
                 'period': '',
                 'value': '26.8%',
                 'row': 1,
                 'col': 5},
                {'label': 'Band 09',
                 'period': '',
                 'value': '2.9%',
                 'row': 1,
                 'col': 7},
                {'label': 'Band 10',
                 'period': '',
                 'value': '9.0%',
                 'row': 1,
                 'col': 9},
                {'label': 'Band 11',
                 'period': '',
                 'value': '16.1%',
                 'row': 2,
                 'col': 1},
                {'label': 'Band 12',
                 'period': '',
                 'value': '23.2%',
                 'row': 2,
                 'col': 3},
                {'label': 'Band 13',
                 'period': '',
                 'value': '30.3%',
                 'row': 2,
                 'col': 5},
                {'label': 'Band 14',
                 'period': '',
                 'value': '6.4%',
                 'row': 2,
                 'col': 7},
                {'label': 'Band 15',
                 'period': '',
                 'value': '13.5%',
                 'row': 2,
                 'col': 9},
                {'label': 'Band 16',
                 'period': '',
                 'value': '20.6%',
                 'row': 3,
                 'col': 1},
                {'label': 'Band 17',
                 'period': '',
                 'value': '27.7%',
                 'row': 3,
                 'col': 3},
                {'label': 'Band 18',
                 'period': '',
                 'value': '3.8%',
                 'row': 3,
                 'col': 5},
                {'label': 'Band 19',
                 'period': '',
                 'value': '10.9%',
                 'row': 3,
                 'col': 7},
                {'label': 'Band 20',
                 'period': '',
                 'value': '17.0%',
                 'row': 3,
                 'col': 9},
                {'label': 'Band 21',
                 'period': '',
                 'value': '24.1%',
                 'row': 4,
                 'col': 1},
                {'label': 'Band 22',
                 'period': '',
                 'value': '31.2%',
                 'row': 4,
                 'col': 3},
                {'label': 'Band 23',
                 'period': '',
                 'value': '7.3%',
                 'row': 4,
                 'col': 5},
                {'label': 'Band 24',
                 'period': '',
                 'value': '14.4%',
                 'row': 4,
                 'col': 7},
                {'label': 'Band 25',
                 'period': '',
                 'value': '21.5%',
                 'row': 4,
                 'col': 9},
                {'label': 'Band 26',
                 'period': '',
                 'value': '28.6%',
                 'row': 5,
                 'col': 1},
                {'label': 'Band 27',
                 'period': '',
                 'value': '4.7%',
                 'row': 5,
                 'col': 3},
                {'label': 'Band 28',
                 'period': '',
                 'value': '11.8%',
                 'row': 5,
                 'col': 5},
                {'label': 'Band 29',
                 'period': '',
                 'value': '18.9%',
                 'row': 5,
                 'col': 7},
                {'label': 'Band 30',
                 'period': '',
                 'value': '25.0%',
                 'row': 5,
                 'col': 9},
                {'label': 'Band 31',
                 'period': '',
                 'value': '1.1%',
                 'row': 6,
                 'col': 1},
                {'label': 'Band 32',
                 'period': '',
                 'value': '8.2%',
                 'row': 6,
                 'col': 3},
                {'label': 'Band 33',
                 'period': '',
                 'value': '15.3%',
                 'row': 6,
                 'col': 5},
                {'label': 'Band 34',
                 'period': '',
                 'value': '22.4%',
                 'row': 6,
                 'col': 7},
                {'label': 'Band 35',
                 'period': '',
                 'value': '29.5%',
                 'row': 6,
                 'col': 9},
                {'label': 'Band 36',
                 'period': '',
                 'value': '5.6%',
                 'row': 7,
                 'col': 1},
                {'label': 'Band 37',
                 'period': '',
                 'value': '12.7%',
                 'row': 7,
                 'col': 3},
                {'label': 'Band 38',
                 'period': '',
                 'value': '19.8%',
                 'row': 7,
                 'col': 5},
                {'label': 'Band 39',
                 'period': '',
                 'value': '26.9%',
                 'row': 7,
                 'col': 7},
                {'label': 'Band 40',
                 'period': '',
                 'value': '2.0%',
                 'row': 7,
                 'col': 9},
                {'label': 'Band 41',
                 'period': '',
                 'value': '9.1%',
                 'row': 8,
                 'col': 1},
                {'label': 'Band 42',
                 'period': '',
                 'value': '16.2%',
                 'row': 8,
                 'col': 3},
                {'label': 'Band 43',
                 'period': '',
                 'value': '23.3%',
                 'row': 8,
                 'col': 5},
                {'label': 'Band 44',
                 'period': '',
                 'value': '30.4%',
                 'row': 8,
                 'col': 7},
                {'label': 'Band 45',
                 'period': '',
                 'value': '6.5%',
                 'row': 8,
                 'col': 9},
                {'label': 'Band 46',
                 'period': '',
                 'value': '13.6%',
                 'row': 9,
                 'col': 1},
                {'label': 'Band 47',
                 'period': '',
                 'value': '20.7%',
                 'row': 9,
                 'col': 3},
                {'label': 'Band 48',
                 'period': '',
                 'value': '27.8%',
                 'row': 9,
                 'col': 5},
                {'label': 'Band 49',
                 'period': '',
                 'value': '3.9%',
                 'row': 9,
                 'col': 7},
                {'label': 'Band 50',
                 'period': '',
                 'value': '10.0%',
                 'row': 9,
                 'col': 9},
                {'label': 'Band 51',
                 'period': '',
                 'value': '17.1%',
                 'row': 10,
                 'col': 1},
                {'label': 'Band 52',
                 'period': '',
                 'value': '24.2%',
                 'row': 10,
                 'col': 3},
                {'label': 'Band 53',
                 'period': '',
                 'value': '31.3%',
                 'row': 10,
                 'col': 5},
                {'label': 'Band 54',
                 'period': '',
                 'value': '7.4%',
                 'row': 10,
                 'col': 7},
                {'label': 'Band 55',
                 'period': '',
                 'value': '14.5%',
                 'row': 10,
                 'col': 9},
                {'label': 'Band 56',
                 'period': '',
                 'value': '21.6%',
                 'row': 11,
                 'col': 1},
                {'label': 'Band 57',
                 'period': '',
                 'value': '28.7%',
                 'row': 11,
                 'col': 3},
                {'label': 'Band 58',
                 'period': '',
                 'value': '4.8%',
                 'row': 11,
                 'col': 5},
                {'label': 'Band 59',
                 'period': '',
                 'value': '11.9%',
                 'row': 11,
                 'col': 7},
                {'label': 'Band 60',
                 'period': '',
                 'value': '18.0%',
                 'row': 11,
                 'col': 9},
                {'label': 'Band 61',
                 'period': '',
                 'value': '25.1%',
                 'row': 12,
                 'col': 1},
                {'label': 'Band 62',
                 'period': '',
                 'value': '1.2%',
                 'row': 12,
                 'col': 3},
                {'label': 'Band 63',
                 'period': '',
                 'value': '8.3%',
                 'row': 12,
                 'col': 5},
                {'label': 'Band 64',
                 'period': '',
                 'value': '15.4%',
                 'row': 12,
                 'col': 7},
                {'label': 'Band 65',
                 'period': '',
                 'value': '22.5%',
                 'row': 12,
                 'col': 9},
                {'label': 'Band 66',
                 'period': '',
                 'value': '29.6%',
                 'row': 13,
                 'col': 1},
                {'label': 'Band 67',
                 'period': '',
                 'value': '5.7%',
                 'row': 13,
                 'col': 3},
                {'label': 'Band 68',
                 'period': '',
                 'value': '12.8%',
                 'row': 13,
                 'col': 5},
                {'label': 'Band 69',
                 'period': '',
                 'value': '19.9%',
                 'row': 13,
                 'col': 7},
                {'label': 'Band 70',
                 'period': '',
                 'value': '26.0%',
                 'row': 13,
                 'col': 9},
                {'label': 'Band 71',
                 'period': '',
                 'value': '2.1%',
                 'row': 14,
                 'col': 1},
                {'label': 'Band 72',
                 'period': '',
                 'value': '9.2%',
                 'row': 14,
                 'col': 3},
                {'label': 'Band 73',
                 'period': '',
                 'value': '16.3%',
                 'row': 14,
                 'col': 5},
                {'label': 'Band 74',
                 'period': '',
                 'value': '23.4%',
                 'row': 14,
                 'col': 7},
                {'label': 'Band 75',
                 'period': '',
                 'value': '30.5%',
                 'row': 14,
                 'col': 9}]},
 17: {'headings': ['Transfer matrix'],
      'not_headings': [],
      'tables': [{'head': [['From \\ To', 'North', 'East', 'South', 'West']],
                  'rows': [['North', '5', '5', '-', '0'],
                           ['East', '', '5', '0', '7'],
                           ['South', '7', '-', '', '5'],
                           ['West', '0', '7', '5', '5']],
                  'spans': [],
                  'groups': [],
                  'scope': '',
                  'unit': ''}],
      'controls': [],
      'pairs': []},
 18: {'headings': ['Annual figures'],
      'not_headings': [],
      'tables': [{'head': [['', '2025', '2026'],
                           ['Item', 'EUR thousand', 'EUR thousand']],
                  'rows': [['Operating', '', ''], ['Sales', '1 200', '1 350'],
                           ['Costs', '900', '950'], ['Financing', '', ''],
                           ['Interest', '40', '35']],
                  'spans': [],
                  'groups': [{'label': 'Operating', 'row': 0},
                             {'label': 'Financing', 'row': 3}],
                  'scope': '',
                  'unit': 'Amounts in thousands, rounded.'}],
      'controls': [],
      'pairs': []},
 19: {'headings': ['Procedure list'],
      'not_headings': ['Code Procedure'],
      'tables': [{'head': [['Code', 'Procedure']],
                  'rows': [['A10', 'Knee repair'], ['A11', 'Hip repair'],
                           ['A12', 'Wrist repair'], ['B20', 'Crown']],
                  'spans': [],
                  'groups': [],
                  'scope': '',
                  'unit': ''}],
      'controls': [],
      'pairs': []},
 20: {'headings': ['Cost sheet'],
      'not_headings': [],
      'tables': [{'head': [['Cost', 'Amount']],
                  'rows': [['Rent', '1 740'], ['Heating', '280'], ['Water', '95'],
                           ['Insurance', '1 070']],
                  'spans': [],
                  'groups': [],
                  'scope': '',
                  'unit': ''}],
      'controls': [],
      'pairs': []},
 21: {'headings': ['Handling rules, edition 2024'],
      'not_headings': [],
      'tables': [],
      'controls': [],
      'pairs': [{'label': 'Maximum claim period',
                 'period': 'edition 2024 (reference)',
                 'value': '30 days'},
                {'label': 'Excess',
                 'period': 'edition 2024 (reference)',
                 'value': '100'}]},
 22: {'headings': ['Handling rules, edition 2026'],
      'not_headings': [],
      'tables': [],
      'controls': [],
      'pairs': [{'label': 'Maximum claim period',
                 'period': 'edition 2026 (governing)',
                 'value': '45 days'},
                {'label': 'Excess',
                 'period': 'edition 2026 (governing)',
                 'value': '150'}]},
 23: {'headings': ['Options', 'Selected option', 'General option'],
      'not_headings': [],
      'tables': [{'head': [['Cover', 'Limit', 'Fee']],
                  'rows': [['Dental', '500', '12'], ['Travel', '900', '20']],
                  'spans': [],
                  'groups': [],
                  'scope': 'Selected option',
                  'unit': ''},
                 {'head': [['Cover', 'Limit', 'Fee']],
                  'rows': [['Dental', '300', '9'], ['Travel', '600', '15']],
                  'spans': [],
                  'groups': [],
                  'scope': 'General option',
                  'unit': ''}],
      'controls': [],
      'pairs': []}}

FORM_TRUTH: dict[int, dict[str, Any]] = {1: {'fields': [{'label': 'Full name',
                 'value': 'Kovács Anna',
                 'state': 'filled',
                 'visible': True},
                {'label': 'City',
                 'value': 'Szeged',
                 'state': 'filled',
                 'visible': True},
                {'label': 'Street',
                 'value': 'Tisza Lajos krt. 12',
                 'state': 'filled',
                 'visible': True},
                {'label': 'Date of birth',
                 'value': '1988-04-17',
                 'state': 'filled',
                 'visible': True},
                {'label': 'Phone',
                 'value': '+36 62 555 0147',
                 'state': 'filled',
                 'visible': True},
                {'label': 'Internal note',
                 'value': 'HIDDEN-7391',
                 'state': 'filled',
                 'visible': False},
                {'label': 'Newsletter',
                 'value': 'Yes',
                 'state': 'selected',
                 'visible': True},
                {'label': 'Call back',
                 'value': 'Off',
                 'state': 'unselected',
                 'visible': True},
                {'label': 'Paper post',
                 'value': 'Yes',
                 'state': 'selected',
                 'visible': True},
                {'label': 'E-mail copy',
                 'value': 'Off',
                 'state': 'unselected',
                 'visible': True}],
     'sentences': []},
 2: {'fields': [{'label': 'Insured: Yes',
                 'value': 'Yes',
                 'state': 'selected',
                 'visible': True},
                {'label': 'Insured: No',
                 'value': 'Yes',
                 'state': 'unselected',
                 'visible': True},
                {'label': 'Accept the terms',
                 'value': 'Yes',
                 'state': 'selected',
                 'visible': True},
                {'label': 'Send a reminder',
                 'value': 'Off',
                 'state': 'unselected',
                 'visible': True},
                {'label': 'Join the panel',
                 'value': '',
                 'state': 'unanswered',
                 'visible': True}],
     'sentences': []},
 3: {'fields': [{'label': 'Renew the contract',
                 'value': 'Yes',
                 'state': 'conflict',
                 'visible': True},
                {'label': 'Waive the notice',
                 'value': 'Off',
                 'state': 'conflict',
                 'visible': True}],
     'sentences': []},
 4: {'fields': [],
     'sentences': ['The transfer deadline is the fifteenth of March.']}}

HIDDEN_VALUES: list[str] = ['HIDDEN-7391']
# fmt: on
