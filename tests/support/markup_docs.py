"""Word, PowerPoint, Excel and HTML originals with known content, and the documents Docling reads from them.

``original(name)`` builds a synthetic file with python-docx, python-pptx, openpyxl or a literal HTML string.
``truth(name)`` is what the builder wrote: the tables (the text of every grid position, the header rows, the
spans), the headings with their levels, the text units, the controls, the check box glyphs and the pictures,
in reading order. ``right(name)`` converts the original with Docling's own backend for its format (no model
is needed for these formats); ``wrong(name, fault)`` is a copy of ``right`` with one deliberate fault.

The fixtures (all synthetic):

- ``docx_table``: two headings, a paragraph with digits, a table with a marked header row, a group row over
  all columns and a subtotal, then a second table with a vertically merged label;
- ``docx_form``: the first part of ``docx_table`` with a check box content control, a legacy check box and
  a legacy text field;
- ``docx_picture``: a heading, a paragraph and a picture;
- ``pptx_table``: a slide with a title, a table (first row flag, a merged group row) and a text box, and a
  second slide;
- ``xlsx_table``: a sheet with a defined table (header row, merged group row) and a second sheet;
- ``xlsx_form``: the same with two ``xl/ctrlProps`` members and a ``<control>`` element;
- ``html_table``: the page of ``docx_table`` with markup that must not be read (script, style, template,
  noscript, a hidden element);
- ``html_form``: check boxes, a radio, text inputs, a text area, a choice, a hidden input with a secret value,
  a control inside a hidden element and two pictures.
"""

from __future__ import annotations

import copy
import functools
import io
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any

from docling_core.types.doc import DocItemLabel, DoclingDocument, SectionHeaderItem, TableItem, TextItem

NAMES = (
    "docx_table",
    "docx_form",
    "docx_picture",
    "pptx_table",
    "xlsx_table",
    "xlsx_form",
    "html_table",
    "html_form",
)
CONTENT_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "html": "text/html",
}
FAULTS = (
    "cell_lost",
    "cell_moved",
    "header_lost",
    "span_lost",
    "tables_joined",
    "control_flipped",
    "control_missing",
    "heading_level",
    "text_as_heading",
    "digit_changed",
    "paragraph_lost",
    "label_lost",
)
SECRET = "SECRET-TOKEN-4711"  # the value of the hidden input of html_form: it must be in no measurement

PARAGRAPH = "Revenue grew 12 percent to 3450 units in 2024."
HEAD = ["Region", "Q1", "Q2", "Total"]
GROUP = ["North region", "", "", ""]
BODY = [["Alpha", "10", "20", "30"], ["Beta", "15", "25", "40"], ["Subtotal", "25", "45", "70"]]
MAIN_CELLS = [HEAD, GROUP, *BODY]
MAIN_MERGES = [(1, 0, 1, 4)]
SECOND_CELLS = [["Item", "Count"], ["Widgets", "7"], ["", "8"]]
SECOND_MERGES = [(1, 0, 2, 1)]
NOTE = "Figures are in thousands."


def format_of(name: str) -> str:
    return name.split("_")[0]


def content_type(name: str) -> str:
    return CONTENT_TYPES[format_of(name)]


@dataclass
class Truth:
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

    def finish(self) -> Truth:
        self.glyphs = sum(1 for text, _ in self.units for ch in text if ch in "\u2610\u2611\u2612\u25a1")
        return self


# -- the builders ------------------------------------------------------------------------------------------


def _png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 30, 30)).save(out, "PNG")
    return out.getvalue()


def _docx_table(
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


_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_W14 = 'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"'


def _docx_xml(xml: str) -> Any:
    from docx.oxml import parse_xml

    return parse_xml(xml)


def _docx_checkbox_control(paragraph: Any, checked: bool, label: str) -> None:
    glyph = "\u2612" if checked else "\u2610"
    paragraph._p.append(
        _docx_xml(
            f'<w:sdt {_W} {_W14}><w:sdtPr><w14:checkbox><w14:checked w14:val="{int(checked)}"/>'
            "</w14:checkbox></w:sdtPr><w:sdtContent><w:r><w:t>"
            f"{glyph}</w:t></w:r></w:sdtContent></w:sdt>"
        )
    )
    paragraph.add_run(f" {label}")


def _docx_legacy(paragraph: Any, inner: str, instr: str) -> None:
    paragraph._p.append(
        _docx_xml(
            f'<w:r {_W}><w:fldChar w:fldCharType="begin"><w:ffData>{inner}</w:ffData></w:fldChar></w:r>'
        )
    )
    paragraph._p.append(_docx_xml(f"<w:r {_W}><w:instrText> {instr} </w:instrText></w:r>"))
    paragraph._p.append(_docx_xml(f'<w:r {_W}><w:fldChar w:fldCharType="end"/></w:r>'))


def _docx(name: str) -> tuple[bytes, Truth]:
    from docx import Document

    t = Truth("docx")
    doc = Document()
    doc.add_heading("Quarterly summary", level=1)
    t.heading("Quarterly summary", 1)
    doc.add_paragraph(PARAGRAPH)
    t.unit(PARAGRAPH)
    doc.add_heading("Regional detail", level=2)
    t.heading("Regional detail", 2)
    _docx_table(doc, MAIN_CELLS, MAIN_MERGES, True)
    t.table(MAIN_CELLS, MAIN_MERGES, (0,))
    if name == "docx_table":
        doc.add_paragraph(NOTE)
        t.unit(NOTE)
        _docx_table(doc, SECOND_CELLS, SECOND_MERGES, True)
        t.table(SECOND_CELLS, SECOND_MERGES, (0,))
    elif name == "docx_form":
        p = doc.add_paragraph()
        _docx_checkbox_control(p, True, "Approved by the manager")
        t.unit("\u2612 Approved by the manager")
        t.control("checkbox", "selected")
        p = doc.add_paragraph("Reviewed")
        _docx_legacy(p, '<w:checkBox><w:sizeAuto/><w:default w:val="0"/></w:checkBox>', "FORMCHECKBOX")
        t.unit("Reviewed")
        t.control("checkbox", "unselected")
        p = doc.add_paragraph("Comment")
        _docx_legacy(p, "<w:textInput/>", "FORMTEXT")
        t.unit("Comment")
        t.control("text", "unanswered")
    else:  # docx_picture
        doc.add_paragraph("The picture shows the site.")
        t.unit("The picture shows the site.")
        doc.add_picture(io.BytesIO(_png()))
        t.pictures = 1
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue(), t.finish()


def _pptx_table(slide: Any, cells: list[list[str]], merges: list[tuple[int, int, int, int]]) -> None:
    from pptx.util import Inches

    shape = slide.shapes.add_table(len(cells), len(cells[0]), Inches(0.5), Inches(1.6), Inches(8), Inches(2))
    table = shape.table
    for r, row in enumerate(cells):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
    for r, c, rs, cs in merges:
        table.cell(r, c).merge(table.cell(r + rs - 1, c + cs - 1))


def _pptx() -> tuple[bytes, Truth]:
    from pptx import Presentation
    from pptx.util import Inches

    t = Truth("pptx")
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])  # title only
    slide.shapes.title.text = "Sales overview"
    t.heading("Sales overview", 1, "slide_text")
    _pptx_table(slide, MAIN_CELLS, MAIN_MERGES)
    t.table(MAIN_CELLS, MAIN_MERGES, (0,))
    box = slide.shapes.add_textbox(Inches(0.5), Inches(5), Inches(8), Inches(1))
    box.text_frame.text = "Units shipped 4200 in 2024"
    t.unit("Units shipped 4200 in 2024", "slide_text")
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "Outlook"
    t.heading("Outlook", 1, "slide_text")
    box = slide.shapes.add_textbox(Inches(0.5), Inches(2), Inches(8), Inches(1))
    box.text_frame.text = NOTE
    t.unit(NOTE, "slide_text")
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue(), t.finish()


def _xlsx(form: bool) -> tuple[bytes, Truth]:
    from openpyxl import Workbook
    from openpyxl.worksheet.table import Table

    t = Truth("xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "Sales"
    for r, row in enumerate(MAIN_CELLS, start=1):
        for c, text in enumerate(row, start=1):
            value: Any = int(text) if text.isdigit() else text
            if text:
                ws.cell(row=r, column=c, value=value)
    ws.merge_cells("A2:D2")
    ws.add_table(Table(displayName="Regional", ref="A1:D5"))
    t.headings.append(("Sales", 1))
    t.table(MAIN_CELLS, MAIN_MERGES, (0,), "Sales", "sheet_cell")
    notes = wb.create_sheet("Notes")
    for r, row in enumerate(SECOND_CELLS, start=1):
        for c, text in enumerate(row, start=1):
            if text:
                notes.cell(row=r, column=c, value=int(text) if text.isdigit() else text)
    notes.merge_cells("A2:A3")
    t.headings.append(("Notes", 1))
    t.table(SECOND_CELLS, SECOND_MERGES, None, "Notes", "sheet_cell")
    hidden = wb.create_sheet("Hidden")
    hidden.cell(row=1, column=1, value="Not read")
    hidden.sheet_state = "hidden"
    out = io.BytesIO()
    wb.save(out)
    data = out.getvalue()
    if form:
        data = _xlsx_controls(data)
        t.control("checkbox", "selected")
        t.control("checkbox", "unselected")
        t.control("other", "unknown")
    return data, t.finish()


_SPREADSHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_CTRL = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
_CONTROLS_XML = (
    '<controls xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
    '<mc:AlternateContent><mc:Choice Requires="x14"><control shapeId="1027" r:id="rId91" name="Control 3"/>'
    '</mc:Choice><mc:Fallback><control shapeId="1027" r:id="rId91" name="Control 3"/></mc:Fallback>'
    "</mc:AlternateContent></controls>"
)


def _xlsx_controls(data: bytes) -> bytes:
    """The workbook with two ``xl/ctrlProps`` members and one ``<control>`` element, by rewriting the zip."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            blob = src.read(info)
            if info.filename == "xl/worksheets/sheet1.xml":
                blob = blob.replace(b"</worksheet>", _CONTROLS_XML.encode() + b"</worksheet>")
            dst.writestr(info.filename, blob)
        dst.writestr(
            "xl/ctrlProps/ctrlProp1.xml",
            f'<formControlPr xmlns="{_CTRL}" objectType="CheckBox" checked="Checked"/>',
        )
        dst.writestr("xl/ctrlProps/ctrlProp2.xml", f'<formControlPr xmlns="{_CTRL}" objectType="CheckBox"/>')
    return out.getvalue()


HTML_TABLE = """<!DOCTYPE html>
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
HTML_FORM = f"""<!DOCTYPE html>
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
<input type="hidden" name="token" value="{SECRET}">
<div hidden><input type="text" name="h" value="kept in a hidden element"></div>
<p><input type="submit" value="Send"></p>
</form>
<p><img src="site.png" alt=""></p>
<svg width="10" height="10"></svg>
</body></html>
"""


def _html(name: str) -> tuple[bytes, Truth]:
    t = Truth("html")
    if name == "html_table":
        t.heading("Quarterly summary", 1, "html_block")
        t.unit(PARAGRAPH, "html_block")
        t.heading("Regional detail", 2, "html_block")
        t.table(MAIN_CELLS, MAIN_MERGES, (0,))
        t.unit(NOTE, "html_block")
        second = [["Item", "Count"], ["Widgets", "7"], ["", "8"]]
        t.table(second, SECOND_MERGES, (0,))
        return HTML_TABLE.encode(), t.finish()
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
    return HTML_FORM.encode(), t.finish()


@functools.cache
def _build(name: str) -> tuple[bytes, Truth]:
    if name not in NAMES:
        raise KeyError(name)
    fmt = format_of(name)
    if fmt == "docx":
        return _docx(name)
    if fmt == "pptx":
        return _pptx()
    if fmt == "xlsx":
        return _xlsx(name == "xlsx_form")
    return _html(name)


def original(name: str) -> bytes:
    return _build(name)[0]


def truth(name: str) -> Truth:
    return copy.deepcopy(_build(name)[1])


# -- the recognized documents -------------------------------------------------------------------------------


@functools.cache
def _right(name: str) -> DoclingDocument:
    from docling.datamodel.base_models import DocumentStream, InputFormat
    from docling.document_converter import DocumentConverter

    fmt = {
        "docx": InputFormat.DOCX,
        "pptx": InputFormat.PPTX,
        "xlsx": InputFormat.XLSX,
        "html": InputFormat.HTML,
    }[format_of(name)]
    stream = DocumentStream(name=f"{name}.{format_of(name)}", stream=io.BytesIO(original(name)))
    return DocumentConverter(allowed_formats=[fmt]).convert(stream).document


def right(name: str) -> DoclingDocument:
    """The document Docling's backend reads from the original (a fresh copy each time)."""
    return _right(name).model_copy(deep=True)


# -- the faults ---------------------------------------------------------------------------------------------

_WITH_TABLES = (
    "docx_table",
    "docx_form",
    "docx_picture",
    "pptx_table",
    "xlsx_table",
    "xlsx_form",
    "html_table",
)
_TWO_TABLES = ("docx_table", "xlsx_table", "xlsx_form", "html_table")
_WITH_CHECKBOXES = ("docx_form", "html_form")
_WITH_LEVELS = ("docx_table", "docx_form", "docx_picture")
_WITH_PARAGRAPH = ("docx_table", "docx_form", "docx_picture", "pptx_table", "html_table", "html_form")
_WITH_DIGITS = tuple(n for n in NAMES if n != "html_form")
APPLIES: dict[str, tuple[str, ...]] = {
    "cell_lost": _WITH_TABLES,
    "cell_moved": _WITH_TABLES,
    "header_lost": _WITH_TABLES,
    "span_lost": _WITH_TABLES,
    "tables_joined": _TWO_TABLES,
    "control_flipped": _WITH_CHECKBOXES,
    "control_missing": _WITH_CHECKBOXES,
    "heading_level": _WITH_LEVELS,
    "text_as_heading": _WITH_PARAGRAPH,
    "digit_changed": _WITH_DIGITS,
    "paragraph_lost": _WITH_PARAGRAPH,
    "label_lost": _WITH_TABLES,
}
assert tuple(APPLIES) == FAULTS


def faults_of(name: str) -> tuple[str, ...]:
    """The faults that ``wrong(name, fault)`` can make in this fixture."""
    return tuple(f for f in FAULTS if name in APPLIES[f])


def _tables(doc: DoclingDocument) -> list[TableItem]:
    return [item for item, _ in doc.iterate_items() if isinstance(item, TableItem)]


def _cell(table: TableItem, row: int, col: int) -> Any:
    for cell in table.data.table_cells:
        if (cell.start_row_offset_idx, cell.start_col_offset_idx) == (row, col):
            return cell
    raise LookupError((row, col))


def _paragraph(doc: DoclingDocument, words: int = 2) -> TextItem:
    """The first plain text item of the body with at least ``words`` words of four or more letters."""
    for item, _ in doc.iterate_items():
        if isinstance(item, TextItem) and item.label == DocItemLabel.TEXT:
            if sum(1 for w in re.findall(r"[^\W\d_]+", item.text) if len(w) >= 4) >= words:
                return item
    raise LookupError("no paragraph")


def _wrong_table(doc: DoclingDocument, fault: str) -> None:
    table = _tables(doc)[0]
    cells = table.data.table_cells
    if fault == "cell_lost":
        _cell(table, 2, 2).text = ""
    elif fault == "cell_moved":
        a, b = _cell(table, 2, 1), _cell(table, 2, 2)
        a.text, b.text = b.text, a.text
    elif fault == "header_lost":
        for cell in cells:
            if cell.start_row_offset_idx == 0:
                cell.column_header = False
    elif fault == "span_lost":
        group = _cell(table, 1, 0)
        group.col_span, group.end_col_offset_idx = 1, group.start_col_offset_idx + 1
    elif fault == "label_lost":
        _cell(table, 2, 0).text = ""
    else:  # tables_joined: the rows of the second table go below those of the first
        second = _tables(doc)[1]
        offset = table.data.num_rows
        for cell in second.data.table_cells:
            moved = cell.model_copy(deep=True)
            moved.start_row_offset_idx += offset
            moved.end_row_offset_idx += offset
            moved.column_header = False
            cells.append(moved)
        table.data.num_rows += second.data.num_rows
        doc.delete_items(node_items=[second])


def wrong(name: str, fault: str) -> DoclingDocument:
    """A copy of ``right(name)`` with one deliberate fault; ``faults_of(name)`` lists the possible faults."""
    if name not in APPLIES.get(fault, ()):
        raise ValueError(f"{fault} is not made in {name}")
    doc = right(name)
    if fault in ("cell_lost", "cell_moved", "header_lost", "span_lost", "tables_joined", "label_lost"):
        _wrong_table(doc, fault)
    elif fault in ("control_flipped", "control_missing"):
        item = next(
            i
            for i, _ in doc.iterate_items()
            if isinstance(i, TextItem)
            and i.label in (DocItemLabel.CHECKBOX_SELECTED, DocItemLabel.CHECKBOX_UNSELECTED)
        )
        if fault == "control_missing":
            doc.delete_items(node_items=[item])
        else:
            selected = item.label == DocItemLabel.CHECKBOX_SELECTED
            item.label = DocItemLabel.CHECKBOX_UNSELECTED if selected else DocItemLabel.CHECKBOX_SELECTED
    elif fault == "heading_level":
        first, second = [i for i, _ in doc.iterate_items() if isinstance(i, SectionHeaderItem)][:2]
        first.level, second.level = second.level, first.level
    elif fault == "text_as_heading":
        item = _paragraph(doc, 1)
        doc.insert_heading(item, item.text, level=2, after=False)
        doc.delete_items(node_items=[item])
    elif fault == "paragraph_lost":
        doc.delete_items(node_items=[_paragraph(doc)])
    else:  # digit_changed
        digits = [
            i
            for i, _ in doc.iterate_items()
            if isinstance(i, TextItem) and i.label == DocItemLabel.TEXT and re.search(r"\d", i.text)
        ]
        if digits:
            item = digits[0]
            item.text = re.sub(r"\d", lambda m: str((int(m.group()) + 1) % 10), item.text, count=1)
            item.orig = item.text
        else:
            _cell(_tables(doc)[0], 4, 3).text = "71"
    return doc
