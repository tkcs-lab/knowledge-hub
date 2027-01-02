"""The reader of Word, PowerPoint, Excel and HTML originals (plan 163, 3.17 and 3.18): ``evidence.markup``.

Every fixture of ``tests/support/markup_docs.py`` is read and compared with what its builder wrote; the
limits are lowered by monkeypatch; the files that cannot be read give ``source_unreadable``. Nothing here
prints or logs a text of a fixture.
"""

from __future__ import annotations

import io
import re
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest

from kh_convert.evidence import markup
from kh_convert.evidence.markup import MarkupSource
from kh_convert.evidence.source import SourceError
from tests.support import markup_docs as docs

pytestmark = pytest.mark.unit

DOCX, PPTX, XLSX, HTML = (docs.CONTENT_TYPES[k] for k in ("docx", "pptx", "xlsx", "html"))


def read(name: str) -> MarkupSource:
    return MarkupSource(docs.original(name), docs.content_type(name))


def shape(source: MarkupSource) -> dict[str, Any]:
    """The parsed source in the shape of ``Truth`` (without the reading order)."""
    return {
        "tables": [
            {
                "rows": [[c.text for c in row] for row in t.rows],
                "header_rows": None if t.header_rows is None else tuple(sorted(t.header_rows)),
                "spans": sorted(
                    {
                        (c.row, c.col, c.row_span, c.col_span)
                        for row in t.rows
                        for c in row
                        if c.row_span > 1 or c.col_span > 1
                    }
                ),
                "sheet": t.sheet,
            }
            for t in source.tables
        ],
        "headings": [(h.text, h.level) for h in source.headings],
        "units": [(u.text, u.kind) for u in source.units],
        "controls": [(c.kind, c.state, c.hidden) for c in source.controls],
        "glyphs": source.glyphs,
        "pictures": source.pictures,
    }


def expected(name: str) -> dict[str, Any]:
    truth = docs.truth(name)
    return {
        "tables": [dict(t, spans=sorted(t["spans"])) for t in truth.tables],
        "headings": truth.headings,
        "units": truth.units,
        "controls": truth.controls,
        "glyphs": truth.glyphs,
        "pictures": truth.pictures,
    }


def code(data: bytes, content_type: str) -> str:
    with pytest.raises(SourceError) as caught:
        MarkupSource(data, content_type)
    return caught.value.code


def zipped(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, blob in members.items():
            zf.writestr(name, blob)
    return out.getvalue()


def rewritten(data: bytes, name: str, change: Any) -> bytes:
    """``data`` with the member ``name`` passed through ``change``."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            blob = src.read(info)
            dst.writestr(info.filename, change(blob) if info.filename == name else blob)
    return out.getvalue()


# -- every fixture equals its truth -----------------------------------------------------------------------


@pytest.mark.parametrize("name", docs.NAMES)
def test_fixture_equals_its_truth(name: str) -> None:
    source = read(name)
    assert source.kind == "markup"
    assert source.format == docs.format_of(name)
    assert shape(source) == expected(name)


@pytest.mark.parametrize("name", docs.NAMES)
def test_reading_order_is_one_sequence(name: str) -> None:
    source = read(name)
    orders = [u.order for u in source.units]
    assert orders == sorted(set(orders))
    control_orders = [c.order for c in source.controls]
    sheet_names = {h.order for h in source.headings} - set(orders)  # only a sheet name is no unit
    assert source.format == "xlsx" or not sheet_names
    assert not sheet_names & set(control_orders)
    assert len(set(control_orders)) == len(control_orders)
    assert not set(control_orders) & set(orders)


@pytest.mark.parametrize("name", docs.NAMES)
def test_a_spanned_cell_repeats_its_text_at_every_position(name: str) -> None:
    for table in read(name).tables:
        for row in table.rows:
            for cell in row:
                for r in range(cell.row, cell.row + cell.row_span):
                    for c in range(cell.col, cell.col + cell.col_span):
                        assert table.rows[r][c] == cell


def test_the_hidden_input_is_counted_and_its_value_is_nowhere() -> None:
    source = read("html_form")
    assert [c for c in source.controls if c.hidden] == [
        markup.MControl("other", "unknown", True, order=source.controls[6].order),
        markup.MControl("text", "selected", True, order=source.controls[7].order),
    ]
    kept = repr(
        (source.tables, source.headings, source.units, source.controls, source.cache, source.pictures)
    )
    assert docs.SECRET not in kept
    assert "kept in a hidden element" not in kept
    assert "Alice Example" not in kept
    assert "Text of a hidden element" not in repr(read("html_table").units)


def test_markup_that_is_not_content_is_not_read() -> None:
    kept = repr(read("html_table").units) + repr(read("xlsx_table").units)
    for word in ("zebra", "Text of a template", "Text for no script", "Not read", "Summary page"):
        assert word not in kept


def test_the_reader_imports_no_docling_backend() -> None:
    text = Path(markup.__file__).read_text()
    assert "import docling.backend" not in text
    assert "from docling.backend" not in text


# -- the parts of each format the fixtures do not hold -------------------------------------------------------


def docx_with(body: str) -> bytes:
    from docx import Document
    from docx.oxml import parse_xml

    doc = Document()
    ns = (
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:v="urn:schemas-microsoft-com:vml"'
    )
    doc.element.body.insert(0, parse_xml(f"<w:p {ns}>{body}</w:p>"))
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def test_docx_text_box_nested_table_title_and_outline_level() -> None:
    from docx import Document

    box = "<w:txbxContent><w:p><w:r><w:t>Boxed words</w:t></w:r></w:p></w:txbxContent>"
    data = docx_with(
        '<w:r><w:t>Before</w:t></w:r><w:r><mc:AlternateContent><mc:Choice Requires="wps">'
        "<w:drawing><wp:inline>"
        f"<a:graphic><a:graphicData><wps:wsp><wps:txbx>{box}</wps:txbx></wps:wsp></a:graphicData></a:graphic>"
        f"</wp:inline></w:drawing></mc:Choice><mc:Fallback><w:pict><v:shape><v:textbox>{box}</v:textbox></v:shape>"
        "</w:pict></mc:Fallback></mc:AlternateContent></w:r>"
    )
    doc = Document(io.BytesIO(data))
    doc.add_paragraph("Main title", style="Title")
    outline = doc.add_paragraph("Outlined line")
    outline.paragraph_format.element.get_or_add_pPr().append(
        __import__("docx.oxml", fromlist=["parse_xml"]).parse_xml(
            '<w:outlineLvl xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" w:val="2"/>'
        )
    )
    doc.add_paragraph("Listed line", style="List Bullet")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Outer"
    inner = table.cell(0, 1).add_table(rows=1, cols=1)
    inner.cell(0, 0).text = "Inner"
    out = io.BytesIO()
    doc.save(out)
    source = MarkupSource(out.getvalue(), DOCX)
    assert [(u.text, u.kind) for u in source.units] == [
        ("Before", "paragraph"),
        ("Boxed words", "text_box"),
        ("Main title", "paragraph"),
        ("Outlined line", "paragraph"),
        ("Listed line", "list_item"),
        ("Outer", "cell"),
        ("Inner", "cell"),
    ]
    assert [(h.text, h.level) for h in source.headings] == [("Main title", 0), ("Outlined line", 3)]
    assert [[[c.text for c in row] for row in t.rows] for t in source.tables] == [
        [["Outer", ""]],
        [["Inner"]],
    ]
    assert [t.index for t in source.tables] == [0, 1]


def test_pptx_controls_pictures_and_tables_without_a_header_flag(tmp_path: Path) -> None:
    from pptx import Presentation
    from pptx.util import Inches

    from tests.support.markup_docs import _png

    prs = Presentation(io.BytesIO(docs.original("pptx_table")))
    prs.slides[0].shapes.add_picture(io.BytesIO(_png()), Inches(1), Inches(1))
    prs.slides[0].shapes[1].table.first_row = False
    out = io.BytesIO()
    prs.save(out)
    data = rewritten(
        out.getvalue(),
        "ppt/slides/slide1.xml",
        lambda blob: blob.replace(
            b"</p:cSld>",
            b'<p:controls><p:control name="Check Box 1" spid="9"/></p:controls></p:cSld>',
        ),
    )
    source = MarkupSource(data, PPTX)
    assert source.pictures == 1
    assert [(c.kind, c.state, c.hidden) for c in source.controls] == [("other", "unknown", False)]
    assert source.tables[0].header_rows is None


def test_xlsx_pictures_and_the_header_of_a_defined_table() -> None:
    from openpyxl import load_workbook
    from openpyxl.drawing.image import Image

    from tests.support.markup_docs import _png

    wb = load_workbook(io.BytesIO(docs.original("xlsx_table")))
    wb["Notes"].add_image(Image(io.BytesIO(_png())), "E5")
    wb["Sales"].tables["Regional"].headerRowCount = 0
    out = io.BytesIO()
    wb.save(out)
    source = MarkupSource(out.getvalue(), XLSX)
    assert source.pictures == 1
    assert source.tables[0].header_rows is None
    assert source.headings and [h.text for h in source.headings] == ["Sales", "Notes"]


def test_html_spans_are_capped_and_loose_text_is_a_unit() -> None:
    data = (
        b"<body>Loose text<div>Block</div>tail<!-- a comment --><br>more"
        b'<table><tr><td colspan="99999" rowspan="99999">Wide</td></tr></table></body>'
    )
    source = MarkupSource(data, "text/html; charset=utf-8")
    assert [(u.text, u.kind) for u in source.units] == [
        ("Loose text", "html_block"),
        ("Block", "html_block"),
        ("tail more", "html_block"),
        ("Wide", "cell"),
    ]
    cell = source.tables[0].rows[0][0]
    assert (cell.row_span, cell.col_span) == (1, markup.MAX_SPAN)


def test_texts_are_nfkc_with_white_space_collapsed() -> None:
    source = MarkupSource("<p>\uff21\u00a0 B\n\tC \ufb01</p>".encode(), "text/html")
    assert [u.text for u in source.units] == ["A B C fi"]


@pytest.mark.parametrize("glyph", ["\u2610", "\u2611", "\u2612", "\u25a1"])
def test_check_box_glyphs_are_counted(glyph: str) -> None:
    source = MarkupSource(f"<p>{glyph} one {glyph}</p><p>\u2713 not counted</p>".encode(), "text/html")
    assert source.glyphs == 2


# -- the limits --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["docx_table", "pptx_table", "xlsx_table"])
@pytest.mark.parametrize(
    ("limit", "value"), [("MAX_MEMBERS", 3), ("MAX_MEMBER_BYTES", 200), ("MAX_TOTAL_BYTES", 3000)]
)
def test_zip_limits_give_source_too_large(
    name: str, limit: str, value: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(markup, limit, value)
    assert code(docs.original(name), docs.content_type(name)) == "source_too_large"


@pytest.mark.parametrize("name", ["docx_table", "pptx_table", "xlsx_table", "html_table"])
def test_the_cell_limit_gives_source_too_large(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(markup, "MAX_CELLS", 10)
    assert code(docs.original(name), docs.content_type(name)) == "source_too_large"


def test_wide_spanned_cells_count_every_position_they_cover() -> None:
    data = b"<table>" + b'<tr><td colspan="1000">x</td></tr>' * 250 + b"</table>"
    assert code(data, "text/html") == "source_too_large"


def test_a_sheet_with_a_far_away_cell_is_too_large() -> None:
    from openpyxl import Workbook

    wb = Workbook()
    wb.active["XFD1048576"] = "far"
    out = io.BytesIO()
    wb.save(out)
    assert code(out.getvalue(), XLSX) == "source_too_large"


def test_the_html_limit_gives_source_too_large(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(markup, "MAX_HTML_BYTES", 100)
    assert code(docs.original("html_table"), "text/html") == "source_too_large"


def test_the_limits_are_counted_on_what_is_read_not_on_the_directory() -> None:
    from kh_convert.evidence import markup as module

    data = zipped({"word/document.xml": b"x" * 4000})
    info_size = zipfile.ZipFile(io.BytesIO(data)).infolist()[0].file_size
    assert info_size == 4000
    old = module.MAX_TOTAL_BYTES
    try:
        module.MAX_TOTAL_BYTES = 3999
        assert code(data, DOCX) == "source_too_large"
    finally:
        module.MAX_TOTAL_BYTES = old


# -- what cannot be read -----------------------------------------------------------------------------------


@pytest.mark.parametrize("content_type", [DOCX, PPTX, XLSX])
def test_a_broken_zip_is_unreadable(content_type: str) -> None:
    assert code(b"PK\x03\x04 this is not a zip", content_type) == "source_unreadable"
    assert code(b"", content_type) == "source_unreadable"
    assert code(docs.original("docx_table")[:-40], content_type) == "source_unreadable"


@pytest.mark.parametrize("content_type", [DOCX, PPTX, XLSX])
def test_a_zip_without_the_main_part_is_unreadable(content_type: str) -> None:
    assert code(zipped({"other/readme.txt": b"hello"}), content_type) == "source_unreadable"
    assert code(zipped({"[Content_Types].xml": b"<Types/>"}), content_type) == "source_unreadable"


def test_a_document_of_another_format_is_unreadable() -> None:
    assert code(docs.original("docx_table"), XLSX) == "source_unreadable"
    assert code(docs.original("xlsx_table"), DOCX) == "source_unreadable"
    assert code(docs.original("pptx_table"), DOCX) == "source_unreadable"


def test_an_unknown_content_type_is_unreadable() -> None:
    assert code(b"%PDF-1.7", "application/pdf") == "source_unreadable"


def test_a_part_that_is_not_xml_is_unreadable() -> None:
    data = rewritten(docs.original("docx_table"), "word/document.xml", lambda _: b"<w:document><unclosed")
    assert code(data, DOCX) == "source_unreadable"


def test_an_external_entity_is_not_resolved(tmp_path: Path) -> None:
    secret = tmp_path / "outside.txt"
    secret.write_text("ENTITY-CONTENT-7f3a")
    dtd = f'<!DOCTYPE d [<!ENTITY x SYSTEM "file://{secret}">]>'

    def inject(blob: bytes) -> bytes:
        text = blob.decode()
        head, rest = text.split("?>", 1) if text.startswith("<?xml") else ("", text)
        return (
            (head + "?>" if head else "").encode()
            + dtd.encode()
            + rest.replace("<w:t>", "<w:t>&x;", 1).encode()
        )

    data = rewritten(docs.original("docx_table"), "word/document.xml", inject)
    try:
        kept = repr(read_units(data, DOCX))
    except SourceError as exc:
        assert exc.code == "source_unreadable"
    else:
        assert "ENTITY-CONTENT-7f3a" not in kept

    def inject_sheet(blob: bytes) -> bytes:
        text = blob.decode()
        head, rest = text.split("?>", 1)
        return (head + "?>" + dtd + rest.replace("<t>", "<t>&x;", 1).replace("<t ", "<t>&x;<t ", 0)).encode()

    data = rewritten(docs.original("xlsx_table"), "xl/sharedStrings.xml", inject_sheet)
    try:
        kept = repr(read_units(data, XLSX))
    except SourceError as exc:
        assert exc.code == "source_unreadable"
    else:
        assert "ENTITY-CONTENT-7f3a" not in kept


def read_units(data: bytes, content_type: str) -> list[Any]:
    return MarkupSource(data, content_type).units


# -- the fixtures of the checks ----------------------------------------------------------------------------


@pytest.mark.parametrize("name", docs.NAMES)
def test_right_converts_in_under_ten_seconds(name: str) -> None:
    docs._right.cache_clear()
    started = time.monotonic()
    document = docs.right(name)
    assert time.monotonic() - started < 10
    assert document.texts or document.tables or document.pictures


def test_every_fault_is_made_somewhere_and_changes_the_document() -> None:
    assert sorted(docs.APPLIES) == sorted(docs.FAULTS)
    for fault in docs.FAULTS:
        assert any(fault in docs.faults_of(name) for name in docs.NAMES), fault
    changed = 0
    for name in docs.NAMES:
        base = docs.right(name).export_to_dict()
        for fault in docs.faults_of(name):
            assert docs.wrong(name, fault).export_to_dict() != base, (name, fault)
            changed += 1
    assert changed >= 40


def test_a_fault_is_refused_where_the_fixture_does_not_hold_it() -> None:
    with pytest.raises(ValueError):
        docs.wrong("html_form", "cell_lost")
    with pytest.raises(ValueError):
        docs.wrong("docx_table", "no_such_fault")


def test_wrong_leaves_right_alone() -> None:
    before = docs.right("docx_table").export_to_dict()
    docs.wrong("docx_table", "cell_lost")
    assert docs.right("docx_table").export_to_dict() == before


def test_the_truth_is_a_copy() -> None:
    first = docs.truth("docx_table")
    first.units.clear()
    assert docs.truth("docx_table").units
    assert re.fullmatch(r"[a-z]+_[a-z]+", "docx_table")


CANARIES = ("zqxheader", "zqxfooter", "zqxcomment", "zqxfootnote", "zqxnotes", "zqxhidden", "zqxpicture")


def _all_read_text(source: MarkupSource) -> str:
    cells = [c.text for t in source.tables for row in t.rows for c in row]
    return " ".join([*(u.text for u in source.units), *(h.text for h in source.headings), *cells]).lower()


def _text_picture(word: str) -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (160, 40), "white")
    ImageDraw.Draw(image).text((4, 10), word, fill="black")
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def test_headers_footers_comments_notes_and_picture_text_are_not_compared() -> None:
    """Spec document-indexing, "What the comparison leaves out": a word that only a header, footer, comment,
    note, hidden sheet or picture holds is in no unit, heading or table that the reading is compared with."""
    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation

    body = "plainbodytext"
    document = Document()
    document.add_paragraph(body)
    document.sections[0].header.paragraphs[0].text = CANARIES[0]
    document.sections[0].footer.paragraphs[0].text = CANARIES[1]
    document.add_comment(document.paragraphs[0].runs, text=CANARIES[2], author="Tester")
    document.add_paragraph().add_run().add_picture(io.BytesIO(_text_picture(CANARIES[6])))
    out = io.BytesIO()
    document.save(out)
    docx = MarkupSource(out.getvalue(), DOCX)

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = body
    slide.notes_slide.notes_text_frame.text = CANARIES[4]
    out = io.BytesIO()
    deck.save(out)
    pptx = MarkupSource(out.getvalue(), PPTX)

    book = Workbook()
    book.active["A1"] = body
    book.create_sheet("Hidden")["A1"] = CANARIES[5]
    book["Hidden"].sheet_state = "hidden"
    out = io.BytesIO()
    book.save(out)
    xlsx = MarkupSource(out.getvalue(), XLSX)

    try:
        for source in (docx, pptx, xlsx):
            text = _all_read_text(source)
            assert body in text  # the body itself is read, so the absence below is not an empty reading
            assert not [word for word in CANARIES if word in text]
        assert docx.pictures == 1  # a picture is counted, and the words drawn in it are not read
    finally:
        for source in (docx, pptx, xlsx):
            source.close()
