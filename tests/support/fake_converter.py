"""A fake converter service (contract v1, plan 111 3.7), used through ``httpx.ASGITransport``."""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from knowledge_hub.processing.client import ConverterClient

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "convert" / "response-v1.json"
TOKEN = "t" * 40

INFO = {
    "contract": 1,
    "kh_convert": "0.0.test",
    "docling": "2.156.0",
    "docling_core": "2.110.0",
    "models_digest": "d" * 64,
    "tesseract": "5.3.0",
    "ocr_langs": ["eng", "hun"],
    "tokenizer": "BAAI/bge-m3",
}


DESCRIPTION = "[AI-generated picture description, unverified] A pump feeds a tank through a valve."
PICTURE_HASH = "p" * 64
PICTURE_DESCRIPTION = {"version": 1, "model": "vlm-test", "model_revision": "", "prompt_sha256": "e" * 64}
DESCRIBE_MODES = ("described", "ai_only", "enrichment_failed")


def _item(outcome: str) -> dict[str, Any]:
    return {"ref": "#/pictures/0", "image_sha256": PICTURE_HASH, "page": 1, "outcome": outcome,
            "seconds": 7.0, "prompt_tokens": 400 if outcome == "described" else 0,
            "completion_tokens": 60 if outcome == "described" else 0}


def _enrichment(status: str, described: int, failed: int, outcome: str) -> dict[str, Any]:
    return {"status": status, "pictures": 1, "described": described, "skipped": 0, "failed": failed,
            "model": "vlm-test", "model_revision": "", "prompt_sha256": "e" * 64, "items": [_item(outcome)]}


def _ai_chunk(text: str) -> dict[str, Any]:
    return {"text": text, "embed_text": f"Jelentés\n{text}", "headings": ["Jelentés"], "page_from": 1,
            "page_to": 1, "table": None, "boxes": [[1, 10.0, 200.0, 300.0, 100.0]], "ai": True}


REPLACEMENT = "\ufffd"


def _words(text: str) -> str:
    """The text cut into words of nine characters, so that it has whitespace like a real text."""
    return " ".join(text[i : i + 9] for i in range(0, len(text), 9))


def _page_chunk(page: int, text: str) -> dict[str, Any]:
    return {"text": text, "embed_text": f"Jelentés\n{text}", "headings": ["Jelentés"], "page_from": page,
            "page_to": page, "table": None, "boxes": [[page, 72.0, 700.0, 520.0, 680.0]]}


def _with_text(resp: dict[str, Any], pages: list[str], chars: int) -> None:
    """Replace the answer's text by one chunk per page; ``pages`` holds the text of each page."""
    resp.update(
        markdown="# Jelentés\n\n" + "\n\n".join(pages) + "\n",
        chunks=[_page_chunk(n, t) for n, t in enumerate(pages, 1)],
    )
    resp["pages"] = {"count": len(pages), "without_text": [], "ocr": []}
    resp["stats"].update(chars=chars, tables=0)


def _unreadable(resp: dict[str, Any]) -> None:
    # 5 pages of 1665 non-whitespace characters, 1013 of them U+FFFD: 5065 of 8325 (60.84%)
    _with_text(resp, [_words(REPLACEMENT * 1013 + "a" * 652)] * 5, 8325)


def _unreadable_page(resp: dict[str, Any]) -> None:
    clean = _words("abcdefghij" * 40)
    pages = [clean] * 40
    pages[6] = _words(REPLACEMENT * 400)  # page 7 only
    _with_text(resp, pages, 40 * 400)


def _some_unreadable(resp: dict[str, Any]) -> None:
    # 30 U+FFFD among 2000 characters: held, not failed
    _with_text(resp, [_words("a" * 1970 + REPLACEMENT * 30)], 2000)


def _replaced(resp: dict[str, Any], *entries: tuple[int, int, int]) -> None:
    resp["pages"]["ocr_replaced"] = [
        {"page": p, "chars_before": b, "chars_after": a} for p, b, a in entries
    ]


class FakeConverter:
    """Answers ``GET /v1/info`` and ``POST /v1/convert`` from the fixture response.

    ``repaired`` answers with ``text_repair`` ({symbols: 3, pages: [1]}) and a clean text (plan 144).
    ``tables`` answers with ``tables`` ({unclear: 1, marks: 4, unclear_pages: [3]}) and a table chunk with
    ``table_uncertain`` true (plan 154).
    ``recovered``, ``incomplete`` and ``not_recovered`` answer with ``pages.ocr_replaced`` (plan 142, 3.3).
    ``mode`` is ``success`` (the fixture), ``failure`` (status failure, category ``corrupt``),
    ``partial`` (status partial_success), ``http503`` (every route answers 503) or ``convert503`` (only
    the conversion does). ``delay`` makes every conversion slow.

    The describe modes offer ``picture_description`` in ``/v1/info`` and answer as a converter does when the
    request carries ``describe=1`` (a request without it gets the plain fixture): ``described`` adds an AI
    chunk to the native answer, ``ai_only`` is a file without text of its own with one description, and
    ``enrichment_failed`` is the native answer with a failed enrichment. ``text`` replaces the description.
    """

    def __init__(self, mode: str = "success", delay: float = 0.0) -> None:
        self.mode = mode
        self.delay = delay
        self.info = dict(INFO)
        self.text = DESCRIPTION
        if mode in DESCRIBE_MODES:
            self.info["picture_description"] = dict(PICTURE_DESCRIPTION)
        self.calls: list[dict[str, Any]] = []
        self.app = Starlette(
            routes=[
                Route("/v1/info", self._info, methods=["GET"]),
                Route("/v1/convert", self._convert, methods=["POST"]),
            ]
        )

    def client(self, **kw: Any) -> ConverterClient:
        transport = httpx.ASGITransport(app=self.app)
        return ConverterClient("http://converter.test", TOKEN, transport=transport, **kw)

    def _authorized(self, request: Request) -> bool:
        return request.headers.get("authorization") == f"Bearer {TOKEN}"

    async def _info(self, request: Request) -> Response:
        if not self._authorized(request):
            return Response(status_code=401)
        if self.mode == "http503":
            return Response(status_code=503)
        return JSONResponse(self.info)

    def _describe(self, resp: dict[str, Any]) -> None:
        if self.mode == "enrichment_failed":
            resp["enrichment"] = _enrichment("failed", 0, 1, "unreachable")
            return
        ai = _ai_chunk(self.text)
        if self.mode == "described":
            resp["markdown"] += f"\n{self.text} [end of AI description]\n"
            resp["chunks"].append(ai)
        else:  # ai_only: nothing native
            resp.update(markdown=f"{self.text} [end of AI description]\n", chunks=[ai])
            resp["pages"] = {"count": 1, "without_text": [1], "ocr": []}
            resp["stats"].update(chars=0, tables=0, pictures=1)
        resp["enrichment"] = _enrichment("complete", 1, 0, "described")

    async def _convert(self, request: Request) -> Response:
        if not self._authorized(request):
            return Response(status_code=401)
        body = await request.body()
        self.calls.append(
            {"content_type": request.headers.get("content-type"), "size": len(body),
             "params": dict(request.query_params)}
        )
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.mode in ("http503", "convert503"):
            return Response(status_code=503)
        resp = copy.deepcopy(json.loads(FIXTURE.read_text()))
        if self.mode == "failure":
            resp.update(
                status="failure",
                errors=[{"category": "corrupt", "message": "cannot read the file"}],
                markdown="",
                chunks=[],
            )
            resp["pages"] = {"count": 0, "without_text": [], "ocr": []}
            resp["stats"]["chars"] = 0
        elif self.mode == "partial":
            resp.update(status="partial_success", errors=[{"category": "page", "message": "page 2 failed"}])
        elif self.mode == "unreadable":
            _unreadable(resp)
        elif self.mode == "unreadable_page":
            _unreadable_page(resp)
        elif self.mode == "recovered":
            _replaced(resp, (1, 100, 98))
        elif self.mode == "repaired":
            resp["text_repair"] = {"symbols": 3, "pages": [1]}
        elif self.mode == "tables":
            resp["tables"] = {"unclear": 1, "marks": 4, "unclear_pages": [3]}
            for chunk in resp["chunks"]:
                if chunk["table"] is not None:
                    chunk["table_uncertain"] = True
        elif self.mode == "incomplete":
            _replaced(resp, (1, 100, 0))
        elif self.mode == "not_recovered":
            _unreadable(resp)
            _replaced(resp, *[(n, 1665, 1665) for n in range(1, 6)])
        elif self.mode == "some_unreadable":
            _some_unreadable(resp)
        elif self.mode in DESCRIBE_MODES and request.query_params.get("describe") == "1":
            self._describe(resp)
        return JSONResponse(resp)
