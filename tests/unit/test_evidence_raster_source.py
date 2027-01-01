"""The evidence source for pictures and the choice of source by format (plan 163, 3.18).

The pictures are those of ``tests/support/raster_docs.py``; the OCR engine is a fake command that answers with
the TSV of the drawn words. A PDF is not touched here (``test_evidence_pdf_regression.py`` is its golden).
"""

from __future__ import annotations

import gzip
import io
import json
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from docling_core.types.doc import DoclingDocument

from kh_convert import evidence
from kh_convert.evidence import raster
from kh_convert.evidence.raster import RasterSource
from kh_convert.evidence.source import SourceError
from tests.support import raster_docs

pytestmark = pytest.mark.unit

SIZES = {1: (612.0, 792.0), 2: (612.0, 792.0)}
BASE = [
    c for name, checks in evidence.MODULES.items() if name not in ("derived", "markup_checks") for c in checks
]
DERIVED = list(evidence.MODULES["derived"])


def engine(tmp_path: Path, tsv: str) -> SimpleNamespace:
    """A fake Tesseract: reads the picture from standard input and prints ``tsv``."""
    (tmp_path / "answer.tsv").write_text(tsv, encoding="utf-8")
    command = tmp_path / "tesseract"
    command.write_text(f'#!/bin/sh\ncat > /dev/null\ncat "{tmp_path}/answer.tsv"\n', encoding="utf-8")
    command.chmod(command.stat().st_mode | stat.S_IXUSR)
    return SimpleNamespace(tesseract_cmd=str(command), ocr_lang="eng", tessdata_path=tmp_path / "none")


def source_of(name: str, tmp_path: Path, sizes: dict[int, tuple[float, float]] = SIZES) -> RasterSource:
    return RasterSource(raster_docs.picture(name), sizes, engine(tmp_path, raster_docs.tsv(name)))


def test_the_words_are_scaled_from_pixels_to_the_page_size_of_the_reading(tmp_path: Path) -> None:
    source = source_of("png", tmp_path)
    page = source.page(1)
    assert page is not None and page.origin == "ocr" and not page.has_text_layer and page.has_words
    assert (page.width, page.height) == (612.0, 792.0)
    first = page.words[0]
    assert first.text == "Quarterly"
    assert first.box == pytest.approx((100 * 0.48, 100 * 0.48, 284 * 0.48, 143 * 0.48), abs=0.6)
    half = source_of("png", tmp_path, {1: (306.0, 396.0)}).page(1)
    assert half is not None
    assert half.words[0].box == pytest.approx(tuple(v / 2 for v in first.box), abs=0.6)
    assert source.page(2) is None and source.page(0) is None
    source.close()


def test_a_word_without_confidence_or_text_is_dropped(tmp_path: Path) -> None:
    tsv = "\n".join(
        [
            raster_docs.tsv("png").splitlines()[0],
            "5\t1\t1\t1\t1\t1\t10\t10\t50\t20\t-1\tghost",
            "5\t1\t1\t1\t1\t2\t70\t10\t50\t20\t90\t ",
            "4\t1\t1\t1\t1\t0\t10\t10\t110\t20\t-1\t",
            "5\t1\t1\t1\t1\t3\t130\t10\t50\t20\t90\tkept",
        ]
    )
    source = RasterSource(raster_docs.picture("png"), SIZES, engine(tmp_path, tsv))
    page = source.page(1)
    assert page is not None and [w.text for w in page.words] == ["kept"]
    source.close()


def test_the_ruled_lines_of_both_tables_are_found(tmp_path: Path) -> None:
    page = source_of("png", tmp_path).page(1)
    assert page is not None
    horizontal = [r for r in page.rules if r.horizontal]
    vertical = [r for r in page.rules if not r.horizontal]
    # the first table has six lines, the second three; the rows of a line are joined into one rule
    lines = sorted(round(r.y0 / 0.48 / 10) * 10 for r in horizontal)
    assert lines == [200, 260, 320, 380, 440, 500, 600, 660, 720]
    assert all(abs(r.x0 - 100 * 0.48) < 1.5 and abs(r.x1 - 1100 * 0.48) < 1.5 for r in horizontal)
    assert any(abs(r.x0 - 100 * 0.48) < 1.5 and r.y1 - r.y0 > 290 * 0.48 for r in vertical)
    assert any(abs(r.x0 - 800 * 0.48) < 1.5 and abs(r.y0 - 320 * 0.48) < 1.5 for r in vertical)


def test_both_check_boxes_are_found_with_their_ink(tmp_path: Path) -> None:
    page = source_of("png", tmp_path).page(1)
    assert page is not None and len(page.marks) == 2
    marked, empty = sorted(page.marks, key=lambda m: m.box[1])
    assert marked.ink > 0.15 and empty.ink < 0.03
    assert marked.box == pytest.approx((100 * 0.48, 830 * 0.48, 126 * 0.48, 856 * 0.48), abs=1.5)
    assert empty.box[1] == pytest.approx(890 * 0.48, abs=1.5)


def test_a_jpeg_gives_the_same_marks_and_words(tmp_path: Path) -> None:
    page = source_of("jpeg", tmp_path).page(1)
    assert page is not None and len(page.marks) == 2 and page.words[0].text == "Quarterly"


def test_every_frame_of_a_tiff_is_a_page(tmp_path: Path) -> None:
    source = source_of("tiff", tmp_path)
    assert source.pages == 2
    for n in (1, 2):
        page = source.page(n)
        assert page is not None and page.number == n and len(page.marks) == 2 and page.words
    assert source.page(3) is None
    source.close()


def test_the_frames_above_the_limit_are_pages_that_were_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import Image

    monkeypatch.setattr(raster, "MAX_PAGES", 2)
    frame = Image.new("L", (200, 200), 255)
    out = io.BytesIO()
    frame.save(out, format="TIFF", save_all=True, append_images=[frame.copy(), frame.copy()])
    source = RasterSource(out.getvalue(), {}, engine(tmp_path, raster_docs.tsv("png")))
    assert source.pages == 3
    last = source.page(3)
    assert last is not None and last.truncated and not last.words and not last.marks
    first = source.page(1)
    assert first is not None and not first.truncated


def test_a_missing_engine_leaves_the_page_without_words(tmp_path: Path) -> None:
    settings = SimpleNamespace(tesseract_cmd=str(tmp_path / "absent"), ocr_lang="eng", tessdata_path=tmp_path)
    source = RasterSource(raster_docs.picture("png"), SIZES, settings)
    page = source.page(1)
    assert page is not None and page.words == [] and source.cache["ocr"] == "unavailable"
    assert len(page.marks) == 2 and page.rules  # the rest of the page is still read


def test_an_engine_that_fails_is_unavailable_too(tmp_path: Path) -> None:
    command = tmp_path / "failing"
    command.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
    command.chmod(command.stat().st_mode | stat.S_IXUSR)
    settings = SimpleNamespace(tesseract_cmd=str(command), ocr_lang="eng", tessdata_path=tmp_path)
    source = RasterSource(raster_docs.picture("png"), SIZES, settings)
    page = source.page(1)
    assert page is not None and page.words == [] and source.cache["ocr"] == "unavailable"


def test_a_picture_above_the_pixel_cap_is_too_large(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(raster, "MAX_PIXELS", 1000)
    with pytest.raises(SourceError) as caught:
        source_of("png", tmp_path)
    assert caught.value.code == "source_too_large"


def test_the_pixel_cap_is_checked_before_a_pixel_is_decoded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import Image, PngImagePlugin

    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", raster.MAX_PIXELS)  # an earlier test may have left another
    data = raster_docs.picture("png")
    # between the cap and twice the cap Pillow only warns, so the picture would be decoded in full
    monkeypatch.setattr(raster, "MAX_PIXELS", raster_docs.WIDTH * raster_docs.HEIGHT - 1)

    def decoded(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a picture above the cap was decoded")

    monkeypatch.setattr(PngImagePlugin.PngImageFile, "load", decoded)
    with pytest.raises(SourceError) as caught:
        RasterSource(data, SIZES, engine(tmp_path, ""))
    assert caught.value.code == "source_too_large"


def test_a_file_that_is_no_picture_is_unreadable(tmp_path: Path) -> None:
    with pytest.raises(SourceError) as caught:
        RasterSource(b"\x89PNG\r\n\x1a\n not really", SIZES, engine(tmp_path, ""))
    assert caught.value.code == "source_unreadable"


# --- the choice of source by format ---

PNG = raster_docs.picture("png")
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.mark.parametrize(
    ("content_type", "data", "kind"),
    [
        ("application/pdf", b"\n %PDF-1.7", "pdf"),
        ("application/pdf", PNG, "mismatch"),
        ("image/png", PNG, "raster"),
        ("image/png", b"%PDF-1.7", "mismatch"),
        ("image/jpeg", raster_docs.picture("jpeg"), "raster"),
        ("image/tiff", raster_docs.picture("tiff"), "raster"),
        ("image/tiff", PNG, "raster"),
        (DOCX, b"PK\x03\x04rest", "markup"),
        (DOCX, PNG, "mismatch"),
        ("text/html", b"\xef\xbb\xbf \n<html></html>", "markup"),
        ("text/html", "<p>é</p>".encode("latin-1"), "markup"),
        ("text/html", b"plain words", "mismatch"),
        ("text/html", PNG, "mismatch"),
        ("text/plain", b"plain words", "unknown"),
        (None, b"  %PDF-1.4", "pdf"),
        (None, PNG, "raster"),
        (None, raster_docs.picture("jpeg"), "raster"),
        (None, raster_docs.picture("tiff"), "raster"),
        (None, b"PK\x03\x04 no pdf", "markup"),
        (None, b"\xef\xbb\xbf\n <!doctype html>", "markup"),
        (None, b"just words", "unknown"),
        (None, b"", "unknown"),
    ],
)
def test_the_kind_of_a_source_follows_the_content_type_and_the_bytes(
    content_type: str | None, data: bytes, kind: str
) -> None:
    assert evidence.source_kind(content_type, data) == kind


def stage_parts(original: bytes, document: DoclingDocument) -> dict[str, bytes]:
    native = json.dumps(json.loads(document.model_dump_json())).encode()
    return {
        "original": original,
        "native0": gzip.compress(native),
        "markdown": b"",
        "chunks": gzip.compress(b"[]"),
    }


def by_check(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {m["check"]: m for m in manifest["measurements"]}


def test_a_picture_sent_as_a_pdf_gives_source_mismatch_and_the_derived_checks_still_run() -> None:
    parts = stage_parts(PNG, raster_docs.right("png"))
    manifest, out = evidence.run({"content_type": "application/pdf"}, parts, None)
    assert out == []
    found = by_check(manifest)
    for check in BASE:
        assert found[check]["status"] == "not_applicable"
        assert [i["reason"] for i in found[check]["items"]] == ["source_mismatch"]
    for check in DERIVED:  # they ran, on the empty derivation of this call
        assert "derived_parts_missing" not in {i["reason"] for i in found[check]["items"]}
    from knowledge_hub.processing.contract_v2 import EvidenceV2

    EvidenceV2.model_validate(manifest)


def test_bytes_of_no_kind_give_source_unknown() -> None:
    manifest, _ = evidence.run({}, stage_parts(b"nothing", raster_docs.right("png")), None)
    found = by_check(manifest)
    assert {found[c]["items"][0]["reason"] for c in BASE} == {"source_unknown"}


def test_a_broken_picture_is_unreadable_for_every_base_check() -> None:
    parts = stage_parts(PNG[:200], raster_docs.right("png"))
    manifest, _ = evidence.run({"content_type": "image/png"}, parts, None)
    found = by_check(manifest)
    assert {found[c]["items"][0]["reason"] for c in BASE} == {"source_unreadable"}


def test_a_picture_is_a_raster_source_that_runs_compare_and_derived(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kh_convert.evidence import compare, controls, headings, tables, text

    document = raster_docs.right("png")
    parts = stage_parts(PNG, document)
    settings = engine(tmp_path, raster_docs.tsv("png"))
    manifest, _ = evidence.run({"content_type": "image/png", "reading": {"pipeline": "vlm"}}, parts, settings)
    found = by_check(manifest)
    assert [m["check"] for m in manifest["measurements"]] == [
        c for name in evidence.MODULES_FOR["raster"] for c in evidence.MODULES[name]
    ]
    assert found["cross_recognition"]["items"][0]["reason"] == "no_second_reading"  # it ran: one reading only
    for module in (tables, controls, text, headings):  # until a module answers for pictures
        if "raster" not in getattr(module, "KINDS", ("pdf",)):
            for check in evidence.MODULES[module.__name__.rsplit(".", 1)[1]]:
                assert found[check]["items"][0]["reason"] == "source_kind_unsupported"
    assert "raster" in compare.KINDS
    assert {found[c]["status"] for c in DERIVED} <= {"not_applicable", "pass", "uncertain"}


def test_the_manifest_keys_reach_the_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = {}
    real = evidence.execute

    def spy(source: Any, *args: Any, **kwargs: Any) -> Any:
        seen.update(source.cache)
        seen["kind"] = kwargs.get("kind")
        return real(source, *args, **kwargs)

    monkeypatch.setattr(evidence, "execute", spy)
    settings = engine(tmp_path, raster_docs.tsv("png"))
    evidence.run(
        {"content_type": "image/png", "reading": {"pipeline": "standard", "ocr_engine": "tesseract"}},
        stage_parts(PNG, raster_docs.right("png")),
        settings,
    )
    assert seen["content_type"] == "image/png" and seen["kind"] == "raster"
    assert seen["reading"] == {"pipeline": "standard", "ocr_engine": "tesseract"}


def test_a_markup_original_without_a_readable_source_is_not_run_for_every_base_check() -> None:
    parts = stage_parts(b"PK\x03\x04x", raster_docs.right("png"))
    manifest, _ = evidence.run({"content_type": DOCX}, parts, None)
    found = by_check(manifest)
    assert {found[c]["status"] for c in evidence.MODULES["markup_checks"]} == {"not_applicable"}
    assert {found[c]["items"][0]["reason"] for c in evidence.MODULES["markup_checks"]} <= {
        "not_installed",
        "source_unreadable",
    }


def test_a_module_without_the_kind_is_not_run_as_unsupported(monkeypatch: pytest.MonkeyPatch) -> None:
    module = SimpleNamespace(KINDS=("pdf",), check=lambda source, document: [])
    monkeypatch.setattr(evidence, "_load", lambda name: module)
    shape = SimpleNamespace(kind="raster", cache={})
    measurements = evidence.execute(
        shape, raster_docs.right("png"), kind="raster", only=frozenset({"tables"})
    )
    assert [(m.check, m.status, m.reason) for m in measurements] == [
        (c, "not_run", "source_kind_unsupported") for c in evidence.MODULES["tables"]
    ]
    monkeypatch.setattr(evidence, "_load", lambda name: SimpleNamespace(check=lambda source, document: []))
    assert evidence.execute(shape, raster_docs.right("png"), kind="pdf", only=frozenset({"tables"})) == []
