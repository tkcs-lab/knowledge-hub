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
3. A DOCX, a PPTX, an HTML file and a PDF that name a remote image or an external relation run through the
   real recognition with ``socket.connect`` and ``socket.getaddrinfo`` replaced by a recorder that raises: the
   record must stay empty.

The output is one JSON line per page with numbers and names of checks, never a word of a document. The
truth below the code is data: ``tests/unit/test_selftest_stages.py`` compares it with the scripts that make
the corpus files (``scripts/make_layout_pdf.py`` and ``scripts/make_form_pdf.py``), which the image lacks.
"""

from __future__ import annotations

import contextlib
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
from collections.abc import Callable, Iterator, Mapping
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


def stage_settings(artifacts: Path) -> Any:
    from kh_convert.stages import StageSettings

    return StageSettings(
        artifacts_path=str(artifacts),
        tesseract_cmd=os.environ.get("KHC_TESSERACT_CMD") or "tesseract",
        ocr_lang=os.environ.get("KHC_OCR_LANG") or "eng+hun",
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
    answer, _ = evidence.run({**job, "token_budget": TOKEN_BUDGET}, given, settings)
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
    return {
        "stage": "document",
        "document": doc.name,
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
