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


class FakeConverter:
    """Answers ``GET /v1/info`` and ``POST /v1/convert`` from the fixture response.

    ``mode`` is ``success`` (the fixture), ``failure`` (status failure, category ``corrupt``),
    ``partial`` (status partial_success), ``http503`` (every route answers 503) or ``convert503`` (only
    the conversion does). ``delay`` makes every conversion slow.
    """

    def __init__(self, mode: str = "success", delay: float = 0.0) -> None:
        self.mode = mode
        self.delay = delay
        self.info = dict(INFO)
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
        return JSONResponse(resp)
