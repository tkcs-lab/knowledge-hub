"""The table, control, text and heading checks for pictures (plan 163, 3.18 and 3.9).

The pictures are those of ``tests/support/raster_docs.py``; the OCR engine is a fake command that answers with
the TSV of the drawn words. A right reading gives no item from any check; each fault gives an item of its
check. ``text_agreement`` runs only when the reading is independent of the OCR engine of the evidence.
"""

from __future__ import annotations

import stat
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from kh_convert import evidence
from kh_convert.evidence.raster import RasterSource
from tests.support import raster_docs

pytestmark = pytest.mark.unit

SIZES = {1: (612.0, 792.0), 2: (612.0, 792.0)}
MODULES = frozenset({"tables", "controls", "text", "headings"})
VLM = {"pipeline": "vlm", "ocr_engine": None}
STANDARD = {"pipeline": "standard", "ocr_engine": "tesseract"}
CHECK_OF = {
    "cell_lost": "table_text_coverage",
    "header_lost": "table_header",
    "tables_joined": "table_boundary",
    "subtotal_moved": "table_alignment",
    "control_flipped": "control_state",
    "control_missing": "control_state",
    "heading_in_table": "heading_scope",
    "digit_changed": "text_agreement",
}


def engine(tmp_path: Path, tsv: str) -> SimpleNamespace:
    """A fake Tesseract: reads the picture from standard input and prints ``tsv``."""
    (tmp_path / "answer.tsv").write_text(tsv, encoding="utf-8")
    command = tmp_path / "tesseract"
    command.write_text(f'#!/bin/sh\ncat > /dev/null\ncat "{tmp_path}/answer.tsv"\n', encoding="utf-8")
    command.chmod(command.stat().st_mode | stat.S_IXUSR)
    return SimpleNamespace(tesseract_cmd=str(command), ocr_lang="eng", tessdata_path=tmp_path / "none")


@pytest.fixture
def run(tmp_path: Path) -> Iterator[Any]:
    """``run(name, document, reading, tsv=None)``: the measurements by check, in the wire form."""
    opened: list[RasterSource] = []

    def go(name: str, document: Any, reading: Any, tsv: str | None = None) -> dict[str, Any]:
        source = RasterSource(
            raster_docs.picture(name), SIZES, engine(tmp_path, tsv or raster_docs.tsv(name))
        )
        opened.append(source)
        if reading is not None:
            source.cache["reading"] = reading
        done = evidence.execute(source, document, None, None, MODULES, "raster")
        return {m.check: m for m in done}

    yield go
    for source in opened:
        source.close()


def measured(source: RasterSource, document: Any) -> dict[str, Any]:
    return {m.check: m for m in evidence.execute(source, document, None, None, MODULES, "raster")}


def reasons(measurement: Any) -> list[str]:
    return (
        [item.reason for item in measurement.items]
        if measurement.status != "not_run"
        else [measurement.reason]
    )


@pytest.mark.parametrize("name", raster_docs.NAMES)
def test_a_right_reading_gives_no_item_from_any_check(run: Any, name: str) -> None:
    for check, measurement in run(name, raster_docs.right(name), VLM).items():
        assert measurement.status == "pass", (name, check, reasons(measurement))


@pytest.mark.parametrize("name", raster_docs.NAMES)
def test_an_ocr_reading_is_not_independent_evidence_of_the_text(run: Any, name: str) -> None:
    done = run(name, raster_docs.right(name), STANDARD)
    assert done["text_agreement"].status == "not_run"
    assert done["text_agreement"].reason == "ocr_not_independent"
    for check, measurement in done.items():
        if check != "text_agreement":
            assert measurement.status == "pass", (name, check, reasons(measurement))


def test_a_reading_that_is_not_known_gives_reading_unknown(run: Any) -> None:
    done = run("png", raster_docs.right("png"), None)
    assert (done["text_agreement"].status, done["text_agreement"].reason) == ("not_run", "reading_unknown")


def test_another_ocr_engine_is_independent(run: Any) -> None:
    same = {"pipeline": "standard", "ocr_engine": "rapidocr"}
    assert run("png", raster_docs.right("png"), same)["text_agreement"].status == "pass"


@pytest.mark.parametrize("fault", raster_docs.FAULTS)
@pytest.mark.parametrize("name", raster_docs.NAMES)
def test_each_fault_gives_an_item_of_its_check(run: Any, name: str, fault: str) -> None:
    done = run(name, raster_docs.wrong(name, fault), VLM)
    assert done[CHECK_OF[fault]].status == "uncertain", (name, fault, reasons(done[CHECK_OF[fault]]))


def test_the_control_faults_name_their_reasons(run: Any) -> None:
    flipped = run("png", raster_docs.wrong("png", "control_flipped"), VLM)["control_state"]
    assert reasons(flipped) == ["control_state_differs"]
    missing = run("png", raster_docs.wrong("png", "control_missing"), VLM)["control_state"]
    assert reasons(missing) == ["control_not_recognized"]


def test_a_digit_that_changed_is_found_at_its_line(run: Any) -> None:
    done = run("png", raster_docs.wrong("png", "digit_changed"), VLM)["text_agreement"]
    assert reasons(done) == ["ocr_number_not_in_reading"]
    (item,) = done.items
    assert item.page == 1 and item.box is not None and item.numbers == (1.0,)


def test_a_recognized_control_without_a_mark_and_a_mark_without_a_control(run: Any) -> None:
    document = raster_docs.right("png")
    for item in document.texts:
        if item.label.value == "checkbox_unselected":
            item.prov[0].bbox.t += 300  # the reading puts the second control where no drawn box is
            item.prov[0].bbox.b += 300
    assert sorted(reasons(run("png", document, VLM)["control_state"])) == [
        "control_not_recognized",
        "control_without_mark",
    ]


def test_a_mark_is_paired_by_overlap_or_the_mark_width_to_its_left() -> None:
    from kh_convert.evidence import controls

    mark = SimpleNamespace(box=(10.0, 10.0, 22.0, 22.0))
    near = SimpleNamespace(box=(30.0, 10.0, 80.0, 22.0))
    far = SimpleNamespace(box=(40.0, 10.0, 80.0, 22.0))
    over = SimpleNamespace(box=(12.0, 8.0, 80.0, 24.0))
    assert controls._pair_marks([mark], [near]) == [(0, 0)]  # noqa: SLF001
    assert controls._pair_marks([mark], [far]) == [(0, None), (None, 0)]  # noqa: SLF001
    assert controls._pair_marks([mark], [over]) == [(0, 0)]  # noqa: SLF001


@pytest.mark.parametrize("ink, reason", [(0.5, None), (0.15, None), (0.08, "mark_unreadable"), (0.0, None)])
def test_the_ink_of_a_mark_decides_its_state(
    monkeypatch: pytest.MonkeyPatch, ink: float, reason: str | None
) -> None:
    from kh_convert.evidence import controls
    from kh_convert.evidence.source import Mark, SourcePage
    from kh_convert.evidence.text import Control

    page = SourcePage(1, 612.0, 792.0, origin="ocr")
    page.marks.append(Mark((10.0, 10.0, 22.0, 22.0), ink))
    page.words.append(SimpleNamespace(text="x", box=(0, 0, 1, 1)))  # type: ignore[arg-type]
    state = "selected" if ink >= 0.15 else "unselected"
    control = Control("a", state, 1, (10.0, 10.0, 60.0, 22.0))
    source = SimpleNamespace(page=lambda n: page if n == 1 else None)
    reading = SimpleNamespace(controls={1: [control]}, strings={1: ["a"]})
    monkeypatch.setattr(controls, "read", lambda _document: reading)
    got = controls._raster_control_state(source, None)  # noqa: SLF001
    assert [i.reason for i in got.items] == ([reason] if reason else [])


def test_a_picture_without_ocr_words_gives_no_ocr_words(tmp_path: Path) -> None:
    empty = raster_docs.tsv("png").splitlines()[0] + "\n"
    source = RasterSource(raster_docs.picture("png"), SIZES, engine(tmp_path, empty))
    source.cache["reading"] = VLM
    done = measured(source, raster_docs.right("png"))
    source.close()
    for check in ("table_text_coverage", "table_header", "table_groups", "table_boundary", "table_alignment"):
        assert (done[check].status, done[check].reason) == ("not_run", "no_ocr_words"), check
    assert (done["text_agreement"].status, done["text_agreement"].reason) == ("not_run", "no_ocr_words")
    assert done["control_state"].status == "pass"  # the drawn boxes are read from the pixels, not the words


def test_an_engine_that_cannot_start_gives_ocr_unavailable(tmp_path: Path) -> None:
    settings = SimpleNamespace(tesseract_cmd=str(tmp_path / "missing"), ocr_lang="eng", tessdata_path=None)
    source = RasterSource(raster_docs.picture("png"), SIZES, settings)
    source.cache["reading"] = VLM
    done = measured(source, raster_docs.right("png"))
    source.close()
    assert (done["text_agreement"].status, done["text_agreement"].reason) == ("not_run", "ocr_unavailable")
    assert done["control_state"].status == "pass"


def test_a_page_without_words_and_without_marks_is_not_read(tmp_path: Path) -> None:
    import io

    from PIL import Image

    blank = io.BytesIO()
    Image.new("L", (1275, 1650), 255).save(blank, format="PNG", dpi=(150, 150))
    empty = raster_docs.tsv("png").splitlines()[0] + "\n"
    source = RasterSource(blank.getvalue(), SIZES, engine(tmp_path, empty))
    source.cache["reading"] = VLM
    done = measured(source, raster_docs.right("png"))
    source.close()
    (item,) = done["control_state"].items
    assert (item.reason, item.page, item.numbers) == ("page_not_read", 1, (2.0,))


def test_a_source_page_that_was_not_read_is_named(tmp_path: Path) -> None:
    source = RasterSource(raster_docs.picture("tiff"), SIZES, engine(tmp_path, raster_docs.tsv("tiff")))
    source.cache["reading"] = VLM
    source.page(1)
    # page 2 stays without words: the fake engine answers for the second frame with nothing
    source._read[2] = source._load(2)  # noqa: SLF001
    source._read[2].words.clear()  # noqa: SLF001
    done = measured(source, raster_docs.right("tiff"))
    source.close()
    unread = [i for i in done["text_agreement"].items if i.reason == "areas_not_read"]
    assert len(unread) == 1 and unread[0].numbers == (2.0,)


def test_unreadable_characters_of_the_reading_are_found(run: Any) -> None:
    document = raster_docs.wrong("png", "digit_changed")
    for item in document.texts:
        if item.text.startswith("Ref"):
            item.text = "Ref 2024 4711 0815 \ufffd"
    done = run("png", document, VLM)["text_agreement"]
    assert reasons(done) == ["unreadable_characters"]
