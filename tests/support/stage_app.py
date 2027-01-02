"""The converter of contract v2 with its real stages behind the routes (plan 163, p38).

``StageApp`` is the fake converter of ``fake_stages`` with three differences: ``/v2/derive`` is the
real ``kh_convert.derive`` stage (the tokenizer is a word-level one built from a small vocabulary,
as in the unit tests), ``/v2/evidence`` is the real ``kh_convert.evidence`` stage (the real checks,
the real source readers and the real source facts), and ``/v2/recognize`` answers with a recognized
document that the test registered for the original (``read``): the reading of a perfect reader, one
with a fault, or the reading of Docling's own Word, PowerPoint, Excel and HTML backends. Nothing
else is simulated: no OCR model, no layout model and no language model runs.

Two engines stay fake, because neither the image nor the container has them here:

- ``install_pdf_ocr`` replaces the area OCR of ``text_agreement`` and of the fact
  ``source_text_layer`` by a reader of what the page draws (the text layer of the words in the area;
  page 20 of the layout corpus stores two digits that are drawn the other way round);
- the Tesseract of a picture is a small shell command (``engine``) that prints the TSV of
  ``raster_docs``.

``resolve`` reports what the real resolver reports for the built-in presets: a pipeline and the OCR
engine of the recognition (``tesseract`` for the native ones), so the hub stores the same
``reading`` that a real run sends to the evidence stage. ``ENHANCED`` (the profile ``granite-full``)
sends pages and reads with the model pipeline ``vlm``.

What this does not exercise of a real run (listed in the report of p38): the frames over a real
socket and the real converter server, the child process and its limits, the recognition of a PDF by
Docling and its models, the baked tokenizer, Tesseract itself and the model endpoint.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from docling_core.types.doc import DoclingDocument
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from kh_convert import child, derive, evidence
from kh_convert.evidence import text
from kh_convert.evidence.source import Box, Source
from knowledge_hub.processing.frames import FrameLimits, Part, decode
from tests.support import native_docs, raster_docs
from tests.support.fake_stages import FakeStages, _sha
from tests.unit.test_kh_convert_derive import TOKENIZER

NATIVE = "native-quality"
ENHANCED = "granite-full"
PDF = "application/pdf"
PICTURES = ("image/png", "image/jpeg", "image/tiff")
MARKUP = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "text/html",
)
CONTENT_TYPES = (PDF, *PICTURES, *MARKUP)
SWAP = str.maketrans("47", "74")  # page 20 of the layout corpus stores 4 where 7 is drawn, and the reverse
_BIG = 1 << 28


def drawn(source: Source, number: int, box: Box) -> str:
    """What the page draws in the area: the words of its text layer (the fake OCR of ``text_agreement``)."""
    page = source.page(number)
    assert page is not None
    inside = [
        w
        for w in page.words
        if box[0] - 2 <= w.centre[0] <= box[2] + 2 and box[1] - 2 <= w.centre[1] <= box[3] + 2
    ]
    line = " ".join(w.text for w in sorted(inside, key=lambda w: w.box[0]))
    return line.translate(SWAP) if number == source.cache.get("swapped_page") else line


def install_pdf_ocr(monkeypatch: pytest.MonkeyPatch, swapped_page: int | None = 20) -> None:
    """Replace the OCR of areas of a PDF page. ``swapped_page`` is the page of the corpus whose layer lies
    (None: no page does; a PDF of another page order must name its own page)."""

    def read(source: Source, number: int, box: Box) -> str:
        source.cache["swapped_page"] = swapped_page
        return drawn(source, number, box)

    monkeypatch.setattr(text, "read_area", read)


def engine(folder: Path, tsv: str) -> Path:
    """A fake Tesseract: reads the picture from standard input and prints ``tsv``."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "answer.tsv").write_text(tsv, encoding="utf-8")
    command = folder / "tesseract"
    command.write_text(f'#!/bin/sh\ncat > /dev/null\ncat "{folder}/answer.tsv"\n', encoding="utf-8")
    command.chmod(command.stat().st_mode | stat.S_IEXEC)
    return command


@dataclass
class Reading:
    """What the converter gives for one original: the native reading, the enhanced one and the TSV of the OCR
    engine that reads a picture (``raster_docs.tsv``)."""

    native: DoclingDocument
    enhanced: DoclingDocument | None = None
    tsv: str | None = None


class ModelEndpoint:
    """The fake model endpoint behind the enhancement converter's gate. An enhanced recognition "sends" the
    pages of an original to it, and it keeps exactly what arrived: the SHA-256 of the original and the page
    numbers, as the gate passes a page image and a prompt and nothing else. A test that expects the route
    to be closed asserts ``received == []``; one that expects a run asserts what it got and nothing else."""

    def __init__(self) -> None:
        self.received: list[tuple[str, tuple[int, ...]]] = []

    def pages(self) -> int:
        return sum(len(p) for _, p in self.received)

    def take(self, original: bytes, pages: list[int]) -> None:
        self.received.append((hashlib.sha256(original).hexdigest(), tuple(pages)))


class StageApp(FakeStages):
    """See the module text. ``read`` registers the reading of an original; ``facts`` of the base class is not
    used (the source facts are measured). ``evidence_calls`` keeps the manifest of every evidence request.

    ``role`` is ``native`` (its security policy forbids the profile that sends pages, as the converter of the
    hub's own network) or ``enhance`` (it allows ``ENHANCED`` and sends the pages to ``endpoint``). ``tamper``
    replaces the derived files after the real stage made them, with the hashes of the answer made again: a
    fault in the derived files only. ``hold`` (an ``asyncio.Event``, set by default) keeps an enhanced
    recognition "in the model" until it is set, as in test_enhancement_worker."""

    def __init__(
        self,
        tmp_path: Path,
        *,
        role: str = "native",
        tokenizer: Any = TOKENIZER,
        endpoint: ModelEndpoint | None = None,
        readings: dict[str, Reading] | None = None,
        **kw: Any,
    ) -> None:
        super().__init__(**kw)
        assert role in ("native", "enhance")
        self.role = role
        self.tmp_path = tmp_path
        self.tokenizer = tokenizer
        self.endpoint = endpoint or ModelEndpoint()
        self.readings: dict[str, Reading] = {} if readings is None else readings
        self.evidence_calls: list[dict[str, Any]] = []
        self.answers: list[dict[str, Any]] = []
        self.tamper: Callable[[str, list[dict[str, Any]]], tuple[str, list[dict[str, Any]]]] | None = None
        self.hold = asyncio.Event()
        self.hold.set()
        self.ready_flag = True

    @classmethod
    def pair(cls, tmp_path: Path, endpoint: ModelEndpoint | None = None) -> tuple[StageApp, StageApp]:
        """The native converter and the enhancement converter; they read the same registered originals."""
        readings: dict[str, Reading] = {}
        native = cls(tmp_path, role="native", readings=readings)
        enhance = cls(tmp_path, role="enhance", readings=readings, endpoint=endpoint)
        return native, enhance

    # -- test side ---------------------------------------------------------------------------------

    def read(
        self,
        original: bytes,
        native: DoclingDocument,
        enhanced: DoclingDocument | None = None,
        tsv: str | None = None,
    ) -> str:
        """Register the readings of ``original``; returns its SHA-256."""
        digest = _sha(original)
        self.readings[digest] = Reading(native, enhanced, tsv)
        return digest

    def picture(
        self, name: str, native: DoclingDocument | None = None, enhanced: DoclingDocument | None = None
    ):
        """A synthetic picture (``raster_docs``) and its readings; returns the original."""
        original = raster_docs.picture(name)
        self.read(original, native or raster_docs.right(name), enhanced, raster_docs.tsv(name))
        return original

    # -- the routes ----------------------------------------------------------------------------------

    def _ready(self, outcome: str) -> Response:
        return JSONResponse({"ready": self.ready_flag, "configuration_hash": self.configuration_hash})

    async def _resolve(self, request: Request, outcome: str) -> Response:
        answer = await super()._resolve(request, outcome)
        body = json.loads(answer.body)
        if not body.get("ok"):
            return answer
        asked = body["effective"]
        content_type = asked.get("content_type") or PDF
        enhanced = asked.get("profile") == ENHANCED
        if enhanced and self.role == "native":
            problem = {"path": "", "code": "sends_pages_forbidden", "message": "this converter sends no page"}
            return JSONResponse({"ok": False, "errors": [problem]})
        if enhanced:
            pipeline, ocr = "vlm", None
        else:
            pipeline, ocr = ("simple", None) if content_type in MARKUP else ("standard", "tesseract")
        effective = {**asked, "pipeline": pipeline}
        if ocr:
            effective["recognition"] = {"options": {"ocr_options": {"kind": ocr}}}
        body["effective"] = effective
        body["sends_pages"] = enhanced
        body["recognition_input"] = {**body["recognition_input"], "pipeline": pipeline}
        return JSONResponse(body)

    async def _recognize(self, request: Request, outcome: str) -> Response:
        manifest, parts = await self._framed(request, "recognize", {"original"})
        found = self.readings.get(_sha(parts["original"]))
        if found is None:
            return JSONResponse({"code": "document_invalid"}, status_code=422)
        enhanced = manifest.get("profile") == ENHANCED and found.enhanced is not None
        document = found.enhanced if enhanced else found.native
        assert document is not None
        raw = native_docs.canonical_bytes(document)
        pages = [{"page": n, "outcome": "ok"} for n in sorted(document.pages)]
        if enhanced:
            self.endpoint.take(parts["original"], [p["page"] for p in pages])
            await asyncio.shield(asyncio.create_task(self.hold.wait()))
        count = len(pages) if enhanced else 0
        answer = {
            "state": "succeeded",
            "pages": pages,
            "diagnostics": [],
            "versions": {"docling": "2.159.2", "docling_core": "2.110.0"},
            "model_requests_sent": count,
            "model_requests_answered": count,
            "native_sha256": _sha(raw),
        }
        return self._reply(answer, [Part("native", gzip.compress(raw, mtime=0))])

    async def _derive(self, request: Request, outcome: str) -> Response:
        manifest, parts = await self._framed(request, "derive", {"native"})
        # the stage of the image, with the small tokenizer in place of the baked one
        with mock.patch.object(derive, "load_tokenizer", lambda *_a: self.tokenizer):
            try:
                answer, out = await asyncio.to_thread(
                    derive.run, manifest, parts, SimpleNamespace(artifacts_path="")
                )
            except child.StageFailure as exc:
                return JSONResponse({"code": exc.code}, status_code=422)
        if self.tamper is not None:
            answer, out = self._tampered(answer, out)
        return self._reply(answer, out)

    def _tampered(self, answer: dict[str, Any], out: list[Part]) -> tuple[dict[str, Any], list[Part]]:
        assert self.tamper is not None
        from knowledge_hub.processing.frames import gunzip

        parts = {p.name: p.data for p in out}
        markdown, chunks = self.tamper(
            parts["markdown"].decode("utf-8"), json.loads(gunzip(parts["chunks"], _BIG))
        )
        raw_md = markdown.encode("utf-8")
        raw_chunks = json.dumps(chunks, sort_keys=True, separators=(",", ":")).encode("utf-8")
        answer = {
            **answer,
            "markdown_sha256": _sha(raw_md),
            "chunks_sha256": _sha(raw_chunks),
            "chunk_count": len(chunks),
        }
        return answer, [Part("markdown", raw_md), Part("chunks", gzip.compress(raw_chunks, mtime=0))]

    async def _evidence(self, request: Request, outcome: str) -> Response:
        limits = FrameLimits(1 << 20, 5, _BIG, _BIG)
        manifest, parts = decode(
            await request.body(), limits, frozenset({"original", "markdown", "chunks", "native0", "native1"})
        )
        self.jobs.append(request.headers["x-kh-job"])
        self.requests.append(
            {"route": "evidence", "manifest": manifest, "parts": {k: len(v) for k, v in parts.items()}}
        )
        self.evidence_calls.append(manifest)
        found = self.readings.get(_sha(parts["original"]))
        settings = SimpleNamespace(tesseract_cmd="/nonexistent/tesseract", ocr_lang="eng", tessdata_path=None)
        if found is not None and found.tsv is not None:
            settings.tesseract_cmd = str(
                engine(self.tmp_path / f"engine-{_sha(parts['original'])[:12]}", found.tsv)
            )
        try:
            answer, out = await asyncio.to_thread(evidence.run, manifest, parts, settings)
        except child.StageFailure as exc:
            return JSONResponse({"code": exc.code}, status_code=422)
        self.answers.append(answer)
        return self._reply(answer, out)


def submit_original(
    admin: Any,
    cluster: Any,
    data: bytes,
    content_type: str = PDF,
    *,
    policy: str = "auto",
    ref: str = "drive:specs/p",
    audience: str = "all",
    **revision: Any,
) -> dict[str, Any]:
    """``submit_pdf`` of test_process_revision for any content type: the upload of ``data`` and the submission
    of its revision through the key of ``policy``. The policy must list the content type (``allow_types``)."""
    from tests.integration.test_rendition_definers import key_sub, policy_key
    from tests.integration.test_submit_definer import submit
    from tests.support.processed import make_upload

    upload = make_upload(
        admin, key_sub=key_sub(policy), policy=policy, audience=audience, content_type=content_type, data=data
    )
    with policy_key(cluster, policy) as key:
        return submit(
            key,
            ref=ref,
            policy=policy,
            upload=str(upload),
            blob_key="",
            sha256=hashlib.sha256(data).hexdigest(),
            size=len(data),
            content_type=content_type,
            **revision,
        )


def allow_types(admin: Any, *policies: str, types: tuple[str, ...] = CONTENT_TYPES) -> None:
    """Let the named policies take the content types of the formats (the shared fixture lists PDF only)."""
    for name in policies:
        admin.execute("UPDATE kh.policies SET content_types = %s WHERE name = %s", (list(types), name))


def _run_box(page: Any, wanted: list[str]) -> Box | None:
    """The union box of the first run of the page's words (reading order) that spell ``wanted``."""
    from kh_convert.evidence import tables

    order = tables._lines(page)  # noqa: SLF001 - the reading order that the checks use
    words = [tables.tokens(page.words[i].text) for i in order]
    flat = [(t, n) for n, toks in enumerate(words) for t in toks]
    for start in range(len(flat) - len(wanted) + 1):
        if [t for t, _ in flat[start : start + len(wanted)]] == wanted:
            boxes = [page.words[order[n]].box for _, n in flat[start : start + len(wanted)]]
            return (
                min(b[0] for b in boxes),
                min(b[1] for b in boxes),
                max(b[2] for b in boxes),
                max(b[3] for b in boxes),
            )
    return None


def anchor(document: DoclingDocument, pdf: bytes) -> DoclingDocument:
    """A copy of ``document`` whose items stand where the words of the PDF stand (the documents of
    ``native_docs`` are built on a made-up page, where a real reader would give the real boxes). A table gets
    the region that the checks find for it, a text item the box of its words; an item that cannot be placed
    keeps its box. Nothing of the text changes."""
    from docling_core.types.doc import BoundingBox, CoordOrigin, TableItem, TextItem

    from kh_convert.evidence import tables
    from kh_convert.evidence.source import Source

    out = document.model_copy(deep=True)
    source = Source(pdf)
    try:
        views = tables.analyse(source, out).tables
        found = iter(views)
        for item, _ in out.iterate_items():
            provs = getattr(item, "prov", None)
            if not provs:
                continue
            page = source.page(provs[0].page_no)
            box: Box | None = None
            if isinstance(item, TableItem):
                view = next(found, None)
                box = view.region if view is not None else None
            elif isinstance(item, TextItem) and page is not None:
                box = _run_box(page, tables.tokens(item.text))
            if box is not None:
                provs[0].bbox = BoundingBox(
                    l=box[0], t=box[1], r=box[2], b=box[3], coord_origin=CoordOrigin.TOPLEFT
                )
    finally:
        source.close()
    return out


def measured(answer: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The measurements of an evidence answer by check name."""
    return {m["check"]: m for m in answer["measurements"]}
