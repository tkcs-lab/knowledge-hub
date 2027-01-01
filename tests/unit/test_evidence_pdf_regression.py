"""A PDF gives the same measurements as before the evidence stage learned pictures and markup (plan 163, 3.18).

Every measurement of ``evidence.execute(Source(pdf), document)`` for the right twin of each page of the layout
and the form corpus and for each wrong twin, in the wire form, is compared with
``tests/fixtures/evidence/pdf_measurements.json``. The file is written by this test when ``KH_WRITE_GOLDEN=1``
is set. The OCR call is replaced as ``test_evidence_content.py`` replaces it.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from docling_core.types.doc import DoclingDocument

from kh_convert import evidence
from kh_convert.evidence import text
from kh_convert.evidence.source import Box, Source
from tests.support import form_truth, layout_truth, native_docs

pytestmark = pytest.mark.unit

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "evidence" / "pdf_measurements.json"
SWAP = str.maketrans("47", "74")  # page 20 of the layout corpus stores 4 where 7 is drawn and the other way


def drawn(source: Source, number: int, box: Box) -> str:
    page = source.page(number)
    assert page is not None
    inside = [
        w
        for w in page.words
        if box[0] - 2 <= w.centre[0] <= box[2] + 2 and box[1] - 2 <= w.centre[1] <= box[3] + 2
    ]
    line = " ".join(w.text for w in sorted(inside, key=lambda w: w.box[0]))
    return line.translate(SWAP) if number == 20 and source.cache.get("swap") else line


@pytest.fixture(autouse=True)
def fake_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(text, "read_area", drawn)


@pytest.fixture(scope="module")
def pdf() -> Iterator[Source]:
    source = Source(layout_truth.PDF.read_bytes())
    yield source
    source.close()


@pytest.fixture(scope="module")
def form() -> Iterator[Source]:
    source = Source(form_truth.FORM_PDF.read_bytes())
    yield source
    source.close()


def wire(source: Source, document: DoclingDocument) -> list[dict[str, Any]]:
    source.cache.clear()
    source.cache["swap"] = True
    return [m.wire() for m in evidence.execute(source, document)]


def measured(pdf: Source, form: Source) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for page in native_docs.LAYOUT_PAGES:
        out[f"layout/right/{page}"] = wire(pdf, native_docs.right(page))
    for d_class in native_docs.D_CLASSES:
        out[f"layout/wrong/{d_class}"] = wire(pdf, native_docs.wrong(d_class))
    for page in native_docs.FORM_PAGES:
        out[f"form/right/{page}"] = wire(form, native_docs.right(page, "form"))
    for d_class in ("D8", "D9"):
        out[f"form/wrong/{d_class}"] = wire(form, native_docs.wrong(d_class, "form"))
    return out


def test_a_pdf_gives_the_measurements_of_the_golden_file(pdf: Source, form: Source) -> None:
    now = measured(pdf, form)
    if os.environ.get("KH_WRITE_GOLDEN") == "1":
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(now, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert sorted(now) == sorted(golden)
    for key in now:
        assert json.dumps(now[key], sort_keys=True) == json.dumps(golden[key], sort_keys=True), key
