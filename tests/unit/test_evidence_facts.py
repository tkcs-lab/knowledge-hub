"""The source facts of the further conditions (plan 163, 3.17): ``kh_convert.evidence.facts``.

``source_text_layer`` and ``no_form_controls`` are read from the original; the reading never proves either
(a scanned page with recognized text is ``disproven``, never ``confirmed``; no recognized control proves
nothing). The OCR call (``text.read_area``) is replaced by a fake that reads what the page draws, as in
``test_evidence_content.py``: the text layer of the words in the area, with one page whose layer swaps two
digits read as drawn. The originals are the form corpus, the layout corpus without its two pages of check
boxes, the pictures of ``raster_docs`` and the files of ``markup_docs``.
"""

# ruff: noqa: E501 - the XML of the fixtures is one line each

from __future__ import annotations

import gzip
import io
import json
import re
import stat
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from docling_core.types.doc import (
    BoundingBox,
    CoordOrigin,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
)

from kh_convert import evidence
from kh_convert.evidence import facts, markup, text
from kh_convert.evidence.raster import RasterSource
from kh_convert.evidence.source import Box, Source
from tests.support import form_truth, layout_truth, native_docs, raster_docs
from tests.support import markup_docs as docs

pytestmark = pytest.mark.unit

SWAP = str.maketrans("47", "74")
CHECK_BOX_PAGES = (11, 12)
KEPT = [n for n in sorted(layout_truth.TRUTH) if n not in CHECK_BOX_PAGES]
SWAPPED_PAGE = KEPT.index(20) + 1  # page 20 of the corpus, in the PDF without the check box pages


def drawn(source: Source, number: int, box: Box) -> str:
    page = source.page(number)
    assert page is not None
    inside = [
        w
        for w in page.words
        if box[0] - 2 <= w.centre[0] <= box[2] + 2 and box[1] - 2 <= w.centre[1] <= box[3] + 2
    ]
    line = " ".join(w.text for w in sorted(inside, key=lambda w: w.box[0]))
    return line.translate(SWAP) if number == SWAPPED_PAGE and source.cache.get("swap") else line


@pytest.fixture(autouse=True)
def fake_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(text, "read_area", drawn)


def layout_without_boxes() -> bytes:
    import pypdfium2 as pdfium

    original = pdfium.PdfDocument(layout_truth.PDF.read_bytes())
    new = pdfium.PdfDocument.new()
    new.import_pages(original, pages=[n - 1 for n in KEPT])
    out = io.BytesIO()
    new.save(out)
    original.close()
    new.close()
    return out.getvalue()


def layout_reading() -> DoclingDocument:
    truth = layout_truth.truth_document()
    return native_docs.build(
        list(range(1, len(KEPT) + 1)), truth={new: truth[old] for new, old in enumerate(KEPT, start=1)}
    )


@pytest.fixture(scope="module")
def layout_pdf() -> bytes:
    return layout_without_boxes()


@pytest.fixture
def layout(layout_pdf: bytes) -> Iterator[Source]:
    source = Source(layout_pdf)
    source.cache["swap"] = False
    yield source
    source.close()


def by_name(found: list[facts.Fact]) -> dict[str, facts.Fact]:
    assert [f.fact for f in found] == ["source_text_layer", "no_form_controls"]
    assert {f.fact: f.version for f in found} == {"source_text_layer": 1, "no_form_controls": 2}
    return {f.fact: f for f in found}


def states(fact: facts.Fact) -> dict[int, tuple[str, str | None]]:
    return {p.page: (p.state, p.reason) for p in fact.pages}


def with_box(document: DoclingDocument, page: int = 1) -> DoclingDocument:
    prov = ProvenanceItem(
        page_no=page,
        bbox=BoundingBox(l=72, t=100, r=84, b=112, coord_origin=CoordOrigin.TOPLEFT),
        charspan=(0, 1),
    )
    document.add_text(label=DocItemLabel.CHECKBOX_SELECTED, text="Agreed", prov=prov)
    return document


# --- a PDF ---


def test_the_form_corpus_has_form_fields() -> None:
    source = Source(form_truth.FORM_PDF.read_bytes())
    try:
        inventory = facts.controls.form_inventory(source)
        assert inventory.readable and inventory.fields > 0 and inventory.widgets >= inventory.fields
        assert inventory.hidden == 1  # the hidden note field of the form corpus
        found = by_name(facts.facts(source, native_docs.corpus("form")))
    finally:
        source.close()
    form = found["no_form_controls"]
    assert (form.state, form.reason) == ("disproven", "form_field")
    assert form.numbers[0] == inventory.fields and form.numbers[1] == inventory.widgets
    assert {p.reason for p in form.pages if p.state == "disproven"} == {"form_field"}


def test_pages_with_a_text_layer_the_ocr_agrees_with_and_no_box_are_confirmed(layout: Source) -> None:
    found = by_name(facts.facts(layout, layout_reading()))
    for fact in found.values():
        assert (fact.state, fact.reason) == ("confirmed", None), states(fact)
        assert [p.state for p in fact.pages] == ["confirmed"] * len(KEPT)
    assert found["source_text_layer"].numbers == (float(len(KEPT)), float(len(KEPT)))
    assert found["no_form_controls"].numbers[:5] == (0.0, 0.0, 0.0, 0.0, 0.0)
    assert facts.controls.drawn_boxes(layout, 1) == 0


def test_a_reading_with_a_check_box_disproves_no_form_controls_and_nothing_else(layout: Source) -> None:
    found = by_name(facts.facts(layout, with_box(layout_reading(), 3)))
    form = found["no_form_controls"]
    assert (form.state, form.reason) == ("disproven", "recognized_control")
    assert states(form)[3] == ("disproven", "recognized_control")
    assert found["source_text_layer"].state == "confirmed"


def test_a_drawn_box_and_a_box_glyph_of_the_original_disprove() -> None:
    source = Source(layout_truth.PDF.read_bytes())  # pages 11 and 12 draw check boxes
    try:
        source.cache["swap"] = False
        assert facts.controls.drawn_boxes(source, 11) == 4 and facts.controls.drawn_boxes(source, 1) == 0
        form = by_name(facts.facts(source, native_docs.corpus()))["no_form_controls"]
    finally:
        source.close()
    assert (form.state, form.reason) == ("disproven", "drawn_box")
    assert states(form)[11] == ("disproven", "drawn_box") and states(form)[12][0] == "disproven"

    page = SimpleNamespace(
        words=[
            SimpleNamespace(text="\u2610 Option", font=""),
            SimpleNamespace(text="plain", font=""),
        ]
    )
    assert facts._glyphs(page) == (1, False)  # noqa: SLF001
    wingdings = SimpleNamespace(words=[SimpleNamespace(text="\uf0fc q", font="/ABCDEF+Wingdings")])
    assert facts._glyphs(wingdings) == (2, False)  # noqa: SLF001 - U+F0FC a check mark, q a shadowed box
    unknown = SimpleNamespace(words=[SimpleNamespace(text="\ue123", font="/ABCDEF+Arial")])
    assert facts._glyphs(unknown) == (0, True)  # noqa: SLF001 - a glyph that cannot be known may be a box


def test_digits_swapped_on_one_page_make_the_text_layer_doubted(layout: Source) -> None:
    layout.cache["swap"] = True
    found = by_name(facts.facts(layout, layout_reading()))
    layer = found["source_text_layer"]
    assert (layer.state, layer.reason) == ("unknown", "text_layer_doubted")
    assert states(layer)[SWAPPED_PAGE] == ("unknown", "text_layer_doubted")
    assert sum(p.state == "confirmed" for p in layer.pages) == len(KEPT) - 1
    assert found["no_form_controls"].state == "confirmed"  # a doubted layer has no box


def scanned_page() -> bytes:
    import pypdfium2 as pdfium

    page = pdfium.PdfDocument(layout_truth.PDF.read_bytes())[0]
    image = page.render(scale=1.0).to_pil().convert("RGB")
    out = io.BytesIO()
    image.save(out, format="PDF")
    return out.getvalue()


def test_a_scanned_page_with_recognized_text_is_disproven_never_confirmed() -> None:
    source = Source(scanned_page())
    try:
        found = by_name(facts.facts(source, native_docs.right(1)))
    finally:
        source.close()
    layer, form = found["source_text_layer"], found["no_form_controls"]
    assert (layer.state, layer.reason) == ("disproven", "no_text_layer")
    assert states(layer) == {1: ("disproven", "no_text_layer")}
    # the reading has no control and the page no vector that shows one: that proves nothing
    assert (form.state, form.reason) == ("unknown", "page_without_text_layer")


def test_a_missing_ocr_engine_is_unknown_never_confirmed(
    layout: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(*_: Any) -> str:
        raise text.OcrUnavailable

    monkeypatch.setattr(text, "read_area", missing)
    layer = by_name(facts.facts(layout, layout_reading()))["source_text_layer"]
    assert (layer.state, layer.reason) == ("unknown", "ocr_unavailable")
    assert {p.reason for p in layer.pages} == {"ocr_unavailable"}


def test_a_page_beyond_the_bound_is_not_compared(layout: Source, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(text, "MAX_AREAS", 1)  # text_agreement reads one line of the document
    monkeypatch.setattr(facts, "MAX_FACT_AREAS", 1)  # and the fact one more, for the first page left
    layer = by_name(facts.facts(layout, layout_reading()))["source_text_layer"]
    assert (layer.state, layer.reason) == ("unknown", "page_not_compared")
    confirmed = [p.page for p in layer.pages if p.state == "confirmed"]
    assert len(confirmed) == 2 and layer.numbers[0] == 2.0
    assert {p.reason for p in layer.pages if p.state == "unknown"} == {"page_not_compared"}


def test_a_page_the_reading_does_not_have_is_unknown(layout: Source) -> None:
    truth = layout_truth.truth_document()
    shorter = native_docs.build(
        list(range(1, len(KEPT))), truth={new: truth[old] for new, old in enumerate(KEPT, start=1)}
    )
    layer = by_name(facts.facts(layout, shorter))["source_text_layer"]
    assert (layer.state, layer.reason) == ("unknown", "page_not_in_reading")
    assert states(layer)[len(KEPT)] == ("unknown", "page_not_in_reading")


def test_a_document_of_more_pages_than_the_bound_is_unknown_unless_a_page_is_disproven(
    layout: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(facts, "MAX_PAGES", 3)
    found = by_name(facts.facts(layout, layout_reading()))
    for fact in found.values():
        assert (fact.state, fact.reason) == ("unknown", "pages_truncated")
        assert [p.page for p in fact.pages] == [1, 2, 3]
    disproven = by_name(facts.facts(layout, with_box(layout_reading(), 2)))["no_form_controls"]
    assert (disproven.state, disproven.reason) == ("disproven", "recognized_control")


def test_a_reading_with_another_page_count_is_not_confirmed(layout: Source) -> None:
    longer = layout_reading()
    longer.add_page(page_no=len(KEPT) + 1, size=native_docs.PAGE_SIZE)
    layer = by_name(facts.facts(layout, longer))["source_text_layer"]
    assert (layer.state, layer.reason) == ("unknown", "page_count_differs")


# --- a picture ---


def engine(tmp_path: Path, tsv: str) -> SimpleNamespace:
    """A fake Tesseract: reads the picture from standard input and prints ``tsv``."""
    (tmp_path / "answer.tsv").write_text(tsv, encoding="utf-8")
    command = tmp_path / "tesseract"
    command.write_text(f'#!/bin/sh\ncat > /dev/null\ncat "{tmp_path}/answer.tsv"\n', encoding="utf-8")
    command.chmod(command.stat().st_mode | stat.S_IXUSR)
    return SimpleNamespace(tesseract_cmd=str(command), ocr_lang="eng", tessdata_path=tmp_path / "none")


def blank_picture() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("L", (raster_docs.WIDTH, raster_docs.HEIGHT), 255).save(out, format="PNG")
    return out.getvalue()


SIZES = {1: (612.0, 792.0), 2: (612.0, 792.0)}
HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"


def test_a_picture_has_no_text_layer_and_a_drawn_box_disproves_the_controls(tmp_path: Path) -> None:
    source = RasterSource(raster_docs.picture("png"), SIZES, engine(tmp_path, raster_docs.tsv("png")))
    try:
        found = by_name(facts.facts(source, raster_docs.right("png")))
        assert facts.controls.drawn_boxes(source, 1) > 0
    finally:
        source.close()
    layer, form = found["source_text_layer"], found["no_form_controls"]
    assert (layer.state, layer.reason) == ("disproven", "raster_source")
    assert (form.state, form.reason) == ("disproven", "drawn_box")


def test_a_picture_without_a_box_cannot_prove_that_no_control_is_drawn(tmp_path: Path) -> None:
    source = RasterSource(blank_picture(), SIZES, engine(tmp_path, HEADER + "\n"))
    try:
        found = by_name(facts.facts(source, DoclingDocument(name="blank")))
        recognized = by_name(facts.facts(source, with_box(DoclingDocument(name="blank"))))
    finally:
        source.close()
    assert (found["source_text_layer"].state, found["source_text_layer"].reason) == (
        "disproven",
        "raster_source",
    )
    assert (found["no_form_controls"].state, found["no_form_controls"].reason) == (
        "unknown",
        "raster_source",
    )
    assert (recognized["no_form_controls"].state, recognized["no_form_controls"].reason) == (
        "disproven",
        "recognized_control",
    )


# --- a Word, PowerPoint, Excel or HTML file ---


def markup_facts(name: str) -> list[facts.Fact]:
    source = markup.MarkupSource(docs.original(name), docs.content_type(name))
    try:
        return facts.facts(source, docs.right(name))
    finally:
        source.close()


CLEAN_HTML = b"<!DOCTYPE html><html><body><h1>Title</h1><p>Some text.</p><table><tr><td>a</td></tr></table></body></html>"


def facts_of(original: bytes, content_type: str, document: DoclingDocument | None = None) -> facts.Fact:
    """``no_form_controls`` of an original that is not one of the fixtures."""
    source = markup.MarkupSource(original, content_type)
    try:
        return by_name(facts.facts(source, document or DoclingDocument(name="x")))["no_form_controls"]
    finally:
        source.close()


def patched(name: str, parts: dict[str, Any]) -> bytes:
    """The fixture ``name`` with parts of its zip replaced (``bytes``), added (``bytes``) or changed (a
    function of the old bytes)."""
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(docs.original(name))) as old, zipfile.ZipFile(out, "w") as new:
        for info in old.infolist():
            data = old.read(info)
            change = parts.pop(info.filename, None) if info.filename in parts else None
            new.writestr(info, change(data) if callable(change) else data if change is None else change)
        for extra, data in parts.items():
            new.writestr(extra, data)
    return out.getvalue()


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
DOCX = docs.content_type("docx")
PPTX = docs.content_type("pptx")


def in_body(xml: str) -> Any:
    return lambda data: data.replace(b"</w:body>", xml.encode() + b"</w:body>", 1)


def test_a_clean_html_file_confirms() -> None:
    form = facts_of(CLEAN_HTML, "text/html")
    assert (form.state, form.reason) == ("confirmed", None)


@pytest.mark.parametrize(
    ("original", "content_type", "state", "reason"),
    [
        # 1. symbol font characters: resolved by the symbol fonts, or unknown
        (
            patched(
                "docx_table",
                {
                    "word/document.xml": in_body(
                        '<w:p><w:r><w:sym w:font="Wingdings" w:char="F0FE"/></w:r></w:p>'
                    )
                },
            ),
            DOCX,
            "disproven",
            "box_glyph",
        ),
        (
            patched(
                "docx_table",
                {
                    "word/document.xml": in_body(
                        '<w:p><w:r><w:rPr><w:rFonts w:ascii="Wingdings"/></w:rPr><w:t>\u00fe</w:t></w:r></w:p>'
                    )
                },
            ),
            DOCX,
            "disproven",
            "box_glyph",
        ),
        (
            patched(
                "docx_table",
                {
                    "word/document.xml": in_body(
                        '<w:p><w:r><w:sym w:font="Mystery Dingbats" w:char="F021"/></w:r></w:p>'
                    )
                },
            ),
            DOCX,
            "unknown",
            "unreadable_characters",
        ),
        (
            patched(
                "docx_table", {"word/document.xml": in_body("<w:p><w:r><w:t>a\ue123b</w:t></w:r></w:p>")}
            ),
            DOCX,
            "unknown",
            "unreadable_characters",
        ),
        # 2. parts the reader skips
        (
            patched(
                "docx_table",
                {
                    "word/footer1.xml": f'<w:ftr {W} xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"><w:sdt><w:sdtPr><w14:checkbox/></w:sdtPr><w:sdtContent/></w:sdt></w:ftr>'
                },
            ),
            DOCX,
            "disproven",
            "form_field",
        ),
        (
            patched(
                "docx_table",
                {
                    "word/footnotes.xml": f"<w:footnotes {W}><w:p><w:r><w:t>\u2610 ok</w:t></w:r></w:p></w:footnotes>"
                },
            ),
            DOCX,
            "disproven",
            "box_glyph",
        ),
        (
            patched(
                "docx_table",
                {
                    "word/comments.xml": f"<w:comments {W}><w:p><w:r><w:instrText> FORMCHECKBOX </w:instrText></w:r></w:p></w:comments>"
                },
            ),
            DOCX,
            "disproven",
            "form_field",
        ),
        (
            patched(
                "pptx_table",
                {
                    "ppt/notesSlides/notesSlide1.xml": '<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:p><a:r><a:t>\u2612</a:t></a:r></a:p></p:notes>'
                },
            ),
            PPTX,
            "disproven",
            "box_glyph",
        ),
        # 3. drawn shapes that can be a box
        (
            patched(
                "docx_table",
                {
                    "word/document.xml": in_body(
                        '<w:p><w:r><w:pict><v:rect xmlns:v="urn:schemas-microsoft-com:vml" style="width:10pt;height:10pt"/></w:pict></w:r></w:p>'
                    )
                },
            ),
            DOCX,
            "unknown",
            "drawn_shapes",
        ),
        (
            patched(
                "pptx_table",
                {
                    "ppt/slideLayouts/slideLayout9.xml": '<p:sldLayout xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree><p:sp><p:nvSpPr><p:cNvPr id="2" name="Box"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="127000" cy="127000"/></a:xfrm></p:spPr></p:sp></p:spTree></p:cSld></p:sldLayout>'
                },
            ),
            PPTX,
            "unknown",
            "drawn_shapes",
        ),
        # 4. HTML that a reader drops or does not see as a control
        (b'<p role="checkbox" aria-checked="true">x</p>', "text/html", "disproven", "form_field"),
        (b'<div contenteditable="true">x</div>', "text/html", "disproven", "form_field"),
        (b"<template><input type='checkbox'></template><p>x</p>", "text/html", "disproven", "form_field"),
        (b"<p>a</p><script>document.body.append('x')</script>", "text/html", "unknown", "unread_content"),
        (
            b"<p>a</p><iframe src='https://example.invalid/'></iframe>",
            "text/html",
            "unknown",
            "unread_content",
        ),
        (b"<p>a</p><p>&#9744; agreed</p>", "text/html", "disproven", "box_glyph"),
        (b"<p style='font-family: Wingdings'>\xc3\xbe</p>", "text/html", "disproven", "box_glyph"),
        (b"<p>a&#xE123;b</p>", "text/html", "unknown", "unreadable_characters"),
    ],
)
def test_a_markup_original_is_confirmed_only_when_every_part_was_inspected(
    original: bytes, content_type: str, state: str, reason: str
) -> None:
    if content_type == "text/html":
        original = b"<!DOCTYPE html><html><body>" + original + b"</body></html>"
    form = facts_of(original, content_type)
    assert (form.state, form.reason) == (state, reason)


@pytest.mark.parametrize("name", ["docx_table"])
def test_a_file_without_controls_or_pictures_confirms_and_has_no_pages(name: str) -> None:
    found = by_name(markup_facts(name))
    layer, form = found["source_text_layer"], found["no_form_controls"]
    assert (layer.state, layer.reason, layer.pages) == ("not_applicable", "no_pages", ())
    assert (form.state, form.reason) == ("confirmed", None)
    assert form.numbers == (0.0, 0.0, 0.0, 0.0)


def test_the_html_fixture_has_a_script_that_was_not_inspected() -> None:
    form = by_name(markup_facts("html_table"))["no_form_controls"]
    assert (form.state, form.reason) == ("unknown", "unread_content")


@pytest.mark.parametrize("name", ["docx_form", "xlsx_form", "html_form"])
def test_a_control_element_disproves(name: str) -> None:
    form = by_name(markup_facts(name))["no_form_controls"]
    assert (form.state, form.reason) == ("disproven", "form_field")
    assert form.numbers[0] >= 1


def test_an_embedded_picture_may_show_a_form() -> None:
    form = by_name(markup_facts("docx_picture"))["no_form_controls"]
    assert (form.state, form.reason) == ("unknown", "pictures_present")
    assert form.numbers[3] == 1.0


def _png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(out, format="PNG")
    return out.getvalue()


def _saved(document: Any) -> bytes:
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _is_unknown_for_pictures(form: facts.Fact) -> None:
    assert (form.state, form.reason) == ("unknown", "pictures_present")
    assert form.numbers[3] >= 1.0


def test_a_docx_whose_only_picture_is_in_a_header_is_not_confirmed() -> None:
    """Finding 3: the pictures of the main part are counted by the reader; a header, footer or footnote is not."""
    from docx import Document

    document = Document()
    document.add_paragraph("Plain body text.")
    assert facts_of(_saved(document), DOCX_TYPE).state == "confirmed"  # the same file without the picture
    document.sections[0].header.paragraphs[0].add_run().add_picture(io.BytesIO(_png()))
    _is_unknown_for_pictures(facts_of(_saved(document), DOCX_TYPE))


def test_a_pptx_whose_only_picture_is_on_the_master_is_not_confirmed() -> None:
    from pptx import Presentation
    from pptx.oxml.shapes.picture import CT_Picture

    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[5]).shapes.title.text = "Plain title"
    assert facts_of(_saved(deck), PPTX_TYPE).state == "confirmed"
    master = deck.slide_master
    _, rid = master.part.get_or_add_image_part(io.BytesIO(_png()))
    master.shapes._spTree.append(CT_Picture.new_pic(99, "logo", "", rid, 0, 0, 100, 100))  # noqa: SLF001
    _is_unknown_for_pictures(facts_of(_saved(deck), PPTX_TYPE))


def test_an_image_fill_without_a_picture_shape_is_a_picture() -> None:
    """A blip with no ``pic`` element and no media folder name: the element itself counts."""
    def blip(old: bytes) -> bytes:
        return old.replace(b"</w:body>", b'<w:p><a:blip xmlns:a="urn:x"/></w:p></w:body>')

    form = facts_of(patched("docx_table", {"word/document.xml": blip}), DOCX_TYPE)
    _is_unknown_for_pictures(form)


def test_an_xlsx_picture_is_counted_from_its_media_part() -> None:
    """Found for XLSX: the reader counts ``xl/media/`` of the whole zip, so no gap; this keeps it so."""
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as SheetImage

    book = Workbook()
    book.active["A1"] = "Plain"
    assert facts_of(_saved(book), XLSX_TYPE).state == "confirmed"
    book.active.add_image(SheetImage(io.BytesIO(_png())))
    _is_unknown_for_pictures(facts_of(_saved(book), XLSX_TYPE))


@pytest.mark.parametrize(
    "fragment",
    [
        b"<p hidden><img src='a.png'></p>",
        b"<body background='a.gif'><p>text</p></body>",
        b"<table background='a.gif'><tr><td>a</td></tr></table>",
        b"<div lowsrc='a.gif'>text</div>",
        b"<div dynsrc='a.avi'>text</div>",
        b"<picture><source srcset='a.webp'></picture>",
        b"<p style='background-image: url(a.png)'>text</p>",
        b"<style>p { background: url(a.png) }</style><p>text</p>",
        b"<input type='image' src='a.png'>",
    ],
)
def test_an_html_picture_anywhere_is_a_picture(fragment: bytes) -> None:
    """Found for HTML: the reader skips hidden and inert elements and styles, the scan of the raw file does not."""
    original = b"<!DOCTYPE html><html><body>" + fragment + b"</body></html>"
    form = facts_of(original, "text/html")
    assert form.reason in {"pictures_present", "form_field"}, form
    if form.reason == "pictures_present":
        assert form.state == "unknown"


VML_NS = ('xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office"'
          ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')


@pytest.mark.parametrize("attribute", ['r:id="rId9"', 'o:relid="rId9"'])
def test_a_vml_fill_with_a_picture_part_is_a_picture(attribute: str) -> None:
    def fill(old: bytes) -> bytes:
        return old.replace(b"</w:body>", f"<w:p><v:fill {VML_NS} {attribute}/></w:p></w:body>".encode())

    assert facts_of(patched("docx_table", {}), DOCX_TYPE).state == "confirmed"
    _is_unknown_for_pictures(facts_of(patched("docx_table", {"word/document.xml": fill}), DOCX_TYPE))


def _declared(old: bytes) -> bytes:
    return old.replace(b"</Types>", b'<Override PartName="/word/blobs/p1.dat" ContentType="image/png"/></Types>')


def test_a_part_with_an_image_content_type_is_a_picture_whatever_its_name() -> None:
    form = facts_of(patched("docx_table", {"[Content_Types].xml": _declared, "word/blobs/p1.dat": b"x"}), DOCX_TYPE)
    _is_unknown_for_pictures(form)
    by_default = patched("docx_table", {
        "[Content_Types].xml": lambda old: old.replace(b"</Types>", b'<Default Extension="pic" ContentType="image/x-pic"/></Types>'),
        "word/art/p2.pic": b"x"})
    _is_unknown_for_pictures(facts_of(by_default, DOCX_TYPE))


def test_the_target_of_an_image_relationship_is_a_picture_whatever_its_name() -> None:
    image = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"

    def related(old: bytes) -> bytes:
        return old.replace(b"</Relationships>", f'<Relationship Id="rId99" Type="{image}" Target="blobs/p3.bin"/></Relationships>'.encode())

    typed = lambda old: old.replace(  # noqa: E731
        b"</Types>", b'<Override PartName="/word/blobs/p3.bin" ContentType="application/octet-stream"/></Types>')
    parts = {"word/_rels/document.xml.rels": related, "[Content_Types].xml": typed, "word/blobs/p3.bin": _png()}
    original = patched("docx_table", parts)
    import zipfile

    with zipfile.ZipFile(io.BytesIO(original)) as zf:  # the reader may count it too; the scan names it itself
        assert "word/blobs/p3.bin" in facts._image_parts(zf)  # noqa: SLF001
    _is_unknown_for_pictures(facts_of(original, DOCX_TYPE))


def test_the_package_thumbnail_is_not_a_shown_picture() -> None:
    """``docProps/thumbnail.jpeg`` is declared an image by its content type and is no picture of the text."""
    parts = {
        "[Content_Types].xml": lambda old: old.replace(b"</Types>", b'<Default Extension="jpeg" ContentType="image/jpeg"/></Types>') if b'Extension="jpeg"' not in old else old,
        "docProps/thumbnail.jpeg": b"x",
    }
    original = patched("docx_table", parts)
    import zipfile

    with zipfile.ZipFile(io.BytesIO(original)) as zf:
        assert "docprops/thumbnail.jpeg" in facts._image_parts(zf)  # noqa: SLF001 - declared, yet not counted
    assert facts_of(original, DOCX_TYPE).state == "confirmed"


def test_a_box_glyph_of_the_text_disproves_a_file_without_control_elements() -> None:
    source = markup.MarkupSource(docs.original("html_table"), docs.content_type("html_table"))
    try:
        source.units.append(markup.MUnit("\u2713 yes", "paragraph", 9999))
        form = by_name(facts.facts(source, docs.right("html_table")))["no_form_controls"]
    finally:
        source.close()
    assert (form.state, form.reason) == ("disproven", "box_glyph")


# --- the stage ---


def stage(name: str, document: DoclingDocument, original: bytes, content_type: str) -> dict[str, Any]:
    native = json.dumps(json.loads(document.model_dump_json())).encode()
    answer, parts = evidence.run(
        {"content_type": content_type}, {"original": original, "native0": gzip.compress(native)}, None
    )
    assert parts == []
    return answer


def test_the_stage_answers_the_facts_and_the_strict_model_takes_them() -> None:
    from knowledge_hub.processing.contract_v2 import EvidenceV2

    answer = stage(
        "docx_form", docs.right("docx_form"), docs.original("docx_form"), docs.content_type("docx")
    )
    assert [f["fact"] for f in answer["facts"]] == ["source_text_layer", "no_form_controls"]
    assert {f["state"] for f in answer["facts"]} == {"not_applicable", "disproven"}
    parsed = EvidenceV2.model_validate(answer)
    assert [f.reason for f in parsed.facts] == ["no_pages", "form_field"]


def test_a_pdf_through_the_stage_has_its_facts_and_the_same_measurements(layout_pdf: bytes) -> None:
    answer = stage("pdf", layout_reading(), layout_pdf, "application/pdf")
    assert {f["fact"]: f["state"] for f in answer["facts"]} == {
        "source_text_layer": "confirmed",
        "no_form_controls": "confirmed",
    }
    assert len(answer["facts"][0]["pages"]) == len(KEPT)
    assert {m["check"] for m in answer["measurements"]} >= {"text_agreement", "control_state"}


def test_a_broken_zip_gives_source_unreadable() -> None:
    answer = stage("docx_table", docs.right("docx_table"), b"PK\x03\x04 not a zip", docs.content_type("docx"))
    assert [(f["state"], f["reason"]) for f in answer["facts"]] == [("unknown", "source_unreadable")] * 2


def test_a_picture_that_cannot_be_read_is_still_no_text_layer() -> None:
    found = {f.fact: f for f in facts.unbuilt("raster", "source_unreadable")}
    assert (found["source_text_layer"].state, found["source_text_layer"].reason) == (
        "disproven",
        "raster_source",
    )
    assert (found["no_form_controls"].state, found["no_form_controls"].reason) == (
        "unknown",
        "source_unreadable",
    )
    mismatch = {f.fact: f for f in facts.unbuilt("raster", "source_mismatch")}
    assert mismatch["source_text_layer"].state == "unknown"


# --- no fact holds a word ---


def all_facts(tmp_path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    form = Source(form_truth.FORM_PDF.read_bytes())
    out += [f.wire() for f in facts.facts(form, native_docs.corpus("form"))]
    form.close()
    for name in docs.NAMES:
        out += [f.wire() for f in markup_facts(name)]
    raster = RasterSource(raster_docs.picture("png"), SIZES, engine(tmp_path, raster_docs.tsv("png")))
    out += [f.wire() for f in facts.facts(raster, raster_docs.right("png"))]
    raster.close()
    return out


def test_no_fact_holds_a_word(tmp_path: Path) -> None:
    wires = all_facts(tmp_path)
    for i in range(0, len(wires), 2):  # the two facts of one original
        evidence.validate_facts(wires[i : i + 2])
    blob = json.dumps(wires)
    secrets = [docs.SECRET, docs.PARAGRAPH, docs.NOTE, *form_truth.HIDDEN_VALUES, raster_docs.DIGITS]
    assert not [s for s in secrets if s in blob]
    for wire in wires:
        assert set(wire) == {"fact", "version", "state", "reason", "pages", "numbers"}
        assert all(isinstance(v, int | float) for v in wire["numbers"])
        assert all(set(p) == {"page", "state", "reason"} for p in wire["pages"])


VALID: dict[str, Any] = {
    "fact": "source_text_layer",
    "version": 1,
    "state": "confirmed",
    "reason": None,
    "pages": [{"page": 1, "state": "confirmed", "reason": None}],
    "numbers": [1.0],
}


@pytest.mark.parametrize(
    "change",
    [
        {"state": "maybe"},
        {"reason": "A word here"},
        {"extra": 1},
        {"numbers": [float(n) for n in range(21)]},
        {"pages": [{"page": 1, "state": "confirmed", "reason": "Some Text"}]},
        {"pages": [{"page": 0, "state": "confirmed", "reason": None}]},
        {"pages": [{"page": n, "state": "unknown", "reason": None} for n in range(1, 2002)]},
        {"version": True},
    ],
)
def test_validate_facts_refuses_anything_that_could_carry_text(change: dict[str, Any]) -> None:
    evidence.validate_facts([VALID])
    with pytest.raises(ValueError):
        evidence.validate_facts([{**VALID, **change}])


def test_a_reader_that_fails_gives_unknown_and_changes_no_measurement(
    layout_pdf: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any, **__: Any) -> list[Any]:
        raise RuntimeError("secret words")

    measured = stage("pdf", layout_reading(), layout_pdf, "application/pdf")["measurements"]
    monkeypatch.setattr(facts, "facts", broken)
    answer = stage("pdf", layout_reading(), layout_pdf, "application/pdf")
    assert [(f["state"], f["reason"]) for f in answer["facts"]] == [("unknown", "check_error")] * 2
    assert answer["measurements"] == measured
    assert "secret" not in json.dumps(answer)


def test_form_inventory_of_a_pdf_without_a_form_is_readable_and_empty(layout: Source) -> None:
    assert facts.controls.form_inventory(layout) == facts.controls.FormInventory(0, 0, 0, True)


def test_an_unreadable_form_is_said(layout: Source, monkeypatch: pytest.MonkeyPatch) -> None:
    layout.cache["form_pages"] = None
    assert facts.controls.form_inventory(layout) == facts.controls.FormInventory(0, 0, 0, False)
    form = by_name(facts.facts(layout, layout_reading()))["no_form_controls"]
    assert (form.state, form.reason) == ("unknown", "form_unreadable")


# --- a form that may hide fields, and one read in part (IR06: no_form_controls version 2) ---


def with_acroform(pdf: bytes, acroform: str, objects: tuple[bytes, ...] = ()) -> bytes:
    """``pdf`` with an incremental update that gives its catalog (object 1, as pdfium writes the layout corpus)
    the AcroForm ``acroform``; ``objects`` are numbered from the trailer's size on (``{n}`` in ``acroform``
    names the first, ``{n1}`` the second)."""
    size = int(re.findall(rb"/Size (\d+)", pdf)[-1])
    prev = int(re.findall(rb"startxref\s+(\d+)", pdf)[-1])
    catalog = re.search(rb"1 0 obj\s*<<(.*?)>>\s*endobj", pdf, re.S)
    assert catalog is not None and b"/Catalog" in catalog.group(1)
    form = acroform.format(n=size, n1=size + 1).encode()
    body = bytearray(pdf if pdf.endswith(b"\n") else pdf + b"\n")
    offsets: dict[int, int] = {1: len(body)}
    body += b"1 0 obj\n<<" + catalog.group(1) + b" /AcroForm " + form + b">>\nendobj\n"
    for i, obj in enumerate(objects):
        offsets[size + i] = len(body)
        body += f"{size + i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(body)
    body += b"xref\n"
    for number, offset in sorted(offsets.items()):
        body += f"{number} 1\n{offset:010d} 00000 n \n".encode()
    total = size + len(objects)
    body += f"trailer\n<< /Size {total} /Root 1 0 R /Prev {prev} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(body)


XFA_STREAM = b"<< /Length 19 >>\nstream\n<xdp:xdp></xdp:xdp>\nendstream"


def form_fact(pdf: bytes) -> tuple[facts.Fact, facts.controls.FormInventory]:
    source = Source(pdf)
    source.cache["swap"] = False
    try:
        inventory = facts.controls.form_inventory(source)
        return by_name(facts.facts(source, layout_reading()))["no_form_controls"], inventory
    finally:
        source.close()


def test_an_xfa_form_is_never_a_confirmed_absence(layout_pdf: bytes) -> None:
    """An XFA form keeps its fields in XFA packets that this pdfium does not read: no widget shows them."""
    for acroform in (
        "<< /Fields [] /XFA {n} 0 R >>",
        "<< /Fields [] /XFA [(template) {n} 0 R] /NeedsRendering true >>",
    ):
        form, inventory = form_fact(with_acroform(layout_pdf, acroform, (XFA_STREAM,)))
        assert inventory.readable and inventory.doubt == "xfa_form"
        assert (form.state, form.reason) == ("unknown", "xfa_form"), states(form)
        assert {p.state for p in form.pages} == {"unknown"}


def test_a_field_without_a_widget_is_never_a_confirmed_absence(layout_pdf: bytes) -> None:
    """A field of the AcroForm that no page shows as a widget (a value the reading never sees)."""
    field = b"<< /FT /Tx /T (hidden_total) /V (42) >>"
    form, inventory = form_fact(with_acroform(layout_pdf, "<< /Fields [{n} 0 R] >>", (field,)))
    assert (inventory.widgets, inventory.doubt) == (0, "form_without_widgets")
    assert (form.state, form.reason) == ("unknown", "form_without_widgets"), states(form)
    # an empty AcroForm says no more: no widget is no proof, so it is not confirmed either
    empty, _ = form_fact(with_acroform(layout_pdf, "<< /Fields [] >>"))
    assert (empty.state, empty.reason) == ("unknown", "form_without_widgets")


def test_the_same_pdf_without_a_form_is_still_confirmed(layout_pdf: bytes) -> None:
    form, inventory = form_fact(layout_pdf)
    assert inventory == facts.controls.FormInventory(0, 0, 0, True, None)
    assert (form.state, form.reason) == ("confirmed", None)


def test_a_form_environment_that_cannot_be_made_is_unreadable(
    layout_pdf: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pypdfium2 as pdfium

    monkeypatch.setattr(pdfium.PdfDocument, "init_forms", lambda self, config=None: False)
    form, inventory = form_fact(with_acroform(layout_pdf, "<< /Fields [] >>"))
    assert not inventory.readable
    assert (form.state, form.reason) == ("unknown", "form_unreadable")


@pytest.mark.parametrize("broken", ["annotation_count", "page_count"])
def test_an_inspection_that_is_not_complete_is_unreadable(
    layout_pdf: bytes, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    source = Source(layout_pdf)
    source.cache["swap"] = False
    if broken == "annotation_count":
        monkeypatch.setattr(raw, "FPDFPage_GetAnnotCount", lambda page: -1)
    else:  # the form's document has a page fewer than the source: its last page would go unread
        real = pdfium.PdfDocument.__len__
        monkeypatch.setattr(pdfium.PdfDocument, "__len__", lambda self: real(self) - 1)
    try:
        assert facts.controls.form_pages(source) is None
        assert facts.controls.form_inventory(source) == facts.controls.FormInventory(0, 0, 0, False)
    finally:
        source.close()
