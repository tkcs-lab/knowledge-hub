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

import functools
import io
import re
from typing import Any

from docling_core.types.doc import DocItemLabel, DoclingDocument, SectionHeaderItem, TableItem, TextItem

from kh_convert import selftest_stages as _built

# the builders live in the image's self-test; tests read them from here
NAMES = _built.MK_NAMES
CONTENT_TYPES = _built.MK_CONTENT_TYPES
SECRET = _built.MK_SECRET
PARAGRAPH = _built.MK_PARAGRAPH
HEAD = _built.MK_HEAD
GROUP = _built.MK_GROUP
BODY = _built.MK_BODY
MAIN_CELLS = _built.MK_MAIN_CELLS
MAIN_MERGES = _built.MK_MAIN_MERGES
SECOND_CELLS = _built.MK_SECOND_CELLS
SECOND_MERGES = _built.MK_SECOND_MERGES
NOTE = _built.MK_NOTE
Truth = _built.MarkupTruth
format_of = _built.mk_format_of
content_type = _built.mk_content_type
original = _built.mk_original
truth = _built.mk_truth
_build = _built._mk_build
_png = _built._mk_png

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
