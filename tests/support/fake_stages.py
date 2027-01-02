"""A fake converter for the stage contract v2 (plan 163, 3.5), used through ``httpx.ASGITransport``.

Outcomes are scripted per route with ``script(route, *outcomes)``; each request takes the next one and
the last scripted outcome is not repeated (an empty queue answers ``success``). Outcomes: ``success``,
``partial``, ``other`` (another valid answer to the same request), ``busy`` (429), ``gone`` (410),
``wrong_hash`` (a manifest claim that does not match the bytes) and ``oversize`` (a body above any cap).
Routes: ``info``, ``ready``, ``catalog``, ``resolve``, ``recognize``, ``derive``, ``evidence``, ``lease``,
``cancel``. ``counts`` holds a counter per route, the lease route too. ``terminated`` is the answer of the
cancel route. ``configuration_hash`` is what ``/v2/ready`` reports. ``v2=False`` is a converter without v2:
every v2 route answers 404.

The evidence route measures every check of ``assessment.APPLICABLE`` for the content type and the pipeline of
the reading it is given (PDF, and the pipeline the content type has when it names none), each ``pass``
(``partial``: the first one fails with a wrong cell). It answers with the hashes of the Markdown and chunk
file it received (``wrong_hash``: another Markdown hash) and with the source facts of ``facts`` (3.17;
default: both facts of version 1 ``confirmed``).
A subclass that answers evidence itself gets the same facts added when its answer names none.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from collections import Counter, deque
from pathlib import Path
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from knowledge_hub.processing import assessment as verdicts
from knowledge_hub.processing import fingerprints
from knowledge_hub.processing.frames import FrameLimits, Part, decode, encode, gunzip
from knowledge_hub.processing.stage_client import StageClient, StageLimits

TOKEN = "s" * 40
CONFIGURATION_HASH = "c" * 64
OUTCOMES = ("success", "partial", "other", "busy", "down", "gone", "wrong_hash", "oversize")
_BIG = 1 << 28
FACT_NAMES = ("source_text_layer", "no_form_controls")

INFO = {
    "contract": 2,
    "stages": ["recognize", "derive", "evidence"],
    "formats": ["application/pdf"],
    "versions": {"docling": "2.159.2", "docling_core": "2.110.0"},
    "models": [{"id": "layout", "revision": "r1"}],
    "catalog_hash": "a" * 64,
    "limits": {"original_bytes": 268435456},
}


def tokens(text: str) -> int:
    return len(text.split())


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def native_document(original: bytes, variant: str = "a") -> dict[str, Any]:
    return {"schema": "fake-docling", "origin": _sha(original)[:16], "variant": variant, "score": 0.5}


def fact(
    name: str, state: str = "confirmed", *, version: int | None = None, reason: str | None = None
) -> dict[str, Any]:
    """One source fact of an evidence answer (contract_v2.SourceFact): codes and counts only; in the
    current version of ``FACT_VERSIONS`` unless ``version`` names another."""
    if version is None:
        version = verdicts.FACT_VERSIONS.get(name, 1)
    return {"fact": name, "version": version, "state": state, "reason": reason,
            "pages": [{"page": 1, "state": state, "reason": reason}], "numbers": [1.0]}


def confirmed_facts() -> list[dict[str, Any]]:
    return [fact(name) for name in FACT_NAMES]


def chunk(text: str, page: int = 1) -> dict[str, Any]:
    return {
        "text": text,
        "embed_text": f"Report\n{text}",
        "headings": ["Report"],
        "page_from": page,
        "page_to": page,
        "table": None,
        "boxes": [[page, 72.0, 700.0, 520.0, 680.0]],
        "tokens": tokens(f"Report\n{text}"),
    }


class FakeStages:
    def __init__(self, *, v2: bool = True, configuration_hash: str = CONFIGURATION_HASH) -> None:
        self.v2 = v2
        self.ready_down = False  # /v2/ready answers 503: the converter did not answer in time
        self.configuration_hash = configuration_hash
        self.terminated = True
        # what /v2/resolve reports as the inputs of the two fingerprints; a test changes one of them to
        # change that fingerprint only (a new serializer leaves ``recognition_input`` alone)
        self.recognition_input: dict[str, Any] = {"contract": 2, "pipeline": "standard"}
        self.derived_input: dict[str, Any] = {"serializer": "markdown", "token_budget": 512}
        # the route model a recognition answer names; None: the one of ``recognition_input`` (a test sets
        # another to play a converter whose route named a model other than its input)
        self.answered_route_model: dict[str, Any] | None = None
        self.oversize_bytes = 2 * 1024 * 1024
        # the source facts the evidence route answers with; a test replaces them
        self.facts: list[dict[str, Any]] = confirmed_facts()
        self.counts: Counter[str] = Counter()
        self.jobs: list[str] = []
        self.requests: list[dict[str, Any]] = []
        self._script: dict[str, deque[str]] = {}
        self.app = Starlette(
            routes=[
                Route("/v2/info", self._get("info", self._info), methods=["GET"]),
                Route("/v2/ready", self._get("ready", self._ready), methods=["GET"]),
                Route("/v2/catalog", self._get("catalog", self._catalog), methods=["GET"]),
                Route("/v2/resolve", self._post("resolve", self._resolve), methods=["POST"]),
                Route("/v2/recognize", self._post("recognize", self._recognize), methods=["POST"]),
                Route("/v2/derive", self._post("derive", self._derive), methods=["POST"]),
                Route("/v2/evidence", self._post("evidence", self._evidence_route), methods=["POST"]),
                Route("/v2/jobs/{job}/lease", self._lease, methods=["POST"]),
                Route("/v2/jobs/{job}", self._cancel, methods=["DELETE"]),
            ]
        )

    # -- test side ---------------------------------------------------------------------------------

    def script(self, route: str, *outcomes: str) -> None:
        for outcome in outcomes:
            assert outcome in OUTCOMES, outcome
        self._script.setdefault(route, deque()).extend(outcomes)

    def client(self, tmp_path: Path, **kw: Any) -> StageClient:
        token_file = tmp_path / "stage.token"
        token_file.write_text(TOKEN + "\n")
        limits = kw.pop("limits", None) or StageLimits()
        transport = httpx.ASGITransport(app=self.app)
        return StageClient("http://stages.test", token_file, limits=limits, transport=transport, **kw)

    # -- plumbing ----------------------------------------------------------------------------------

    def _next(self, route: str) -> str:
        queue = self._script.get(route)
        return queue.popleft() if queue else "success"

    def _guard(self, request: Request, route: str) -> tuple[Response | None, str]:
        self.counts[route] += 1
        if not self.v2:
            return JSONResponse({"code": "not_found"}, status_code=404), "success"
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return JSONResponse({"code": "unauthorized"}, status_code=401), "success"
        outcome = self._next(route)
        if outcome == "busy":
            return JSONResponse({"code": "stage_unavailable"}, status_code=429), outcome
        if outcome == "down":  # a 5xx: the stage did not answer
            return JSONResponse({"code": "stage_unavailable"}, status_code=503), outcome
        if outcome == "gone":
            return JSONResponse({"code": "job_gone"}, status_code=410), outcome
        if outcome == "oversize":
            return Response(b"\0" * self.oversize_bytes, media_type="application/octet-stream"), outcome
        return None, outcome

    def _get(self, route: str, make):
        async def handler(request: Request) -> Response:
            early, outcome = self._guard(request, route)
            return early or make(outcome)

        return handler

    def _post(self, route: str, make):
        async def handler(request: Request) -> Response:
            early, outcome = self._guard(request, route)
            if early:
                return early
            return await make(request, outcome)

        return handler

    # -- plain routes ------------------------------------------------------------------------------

    def _info(self, outcome: str) -> Response:
        return JSONResponse(INFO)

    def _ready(self, outcome: str) -> Response:
        if self.ready_down:
            return JSONResponse({"code": "stage_unavailable"}, status_code=503)
        return JSONResponse({"ready": True, "configuration_hash": self.configuration_hash})

    def _catalog(self, outcome: str) -> Response:
        return JSONResponse({"formats": {"application/pdf": {}}})

    async def _resolve(self, request: Request, outcome: str) -> Response:
        profile = json.loads(await request.body())
        self.requests.append({"route": "resolve", "profile": profile})
        if profile.get("bad"):
            problem = {"path": "bad", "code": "profile_invalid", "message": "unknown key"}
            return JSONResponse({"ok": False, "errors": [problem]})
        return JSONResponse(
            {
                "ok": True,
                "effective": profile,
                "recognition_input": {**self.recognition_input, "profile": profile.get("profile")},
                "derived_input": self.derived_input,
                "sends_pages": False,
            }
        )

    # -- framed routes -----------------------------------------------------------------------------

    async def _framed(self, request: Request, route: str, names: set[str]) -> tuple[dict, dict[str, bytes]]:
        limits = FrameLimits(1 << 20, 5, _BIG, _BIG)
        manifest, parts = decode(await request.body(), limits, frozenset(names))
        job = request.headers.get("x-kh-job")
        assert job == manifest["job_id"]
        self.jobs.append(job)
        sizes = {k: len(v) for k, v in parts.items()}
        self.requests.append({"route": route, "manifest": manifest, "parts": sizes})
        return manifest, parts

    def _reply(self, manifest: dict, parts: list[Part]) -> Response:
        return Response(encode(manifest, parts), media_type="application/octet-stream")

    async def _recognize(self, request: Request, outcome: str) -> Response:
        manifest_in, parts = await self._framed(request, "recognize", {"original"})
        # the converter resolves again and refuses an input other than the one the hub resolved (IR05)
        current = {**self.recognition_input, "profile": manifest_in.get("profile")}
        expected = manifest_in.get("recognition_input_sha256")
        if expected is not None and expected != _sha(fingerprints.canonical(current)):
            return JSONResponse({"code": "configuration_changed"}, status_code=503)
        original = parts["original"]
        document = native_document(original, "b" if outcome == "other" else "a")
        raw = fingerprints.canonical(document)
        digest = _sha(raw)
        pages = [{"page": 1, "outcome": "ok"}, {"page": 2, "outcome": "ok"}]
        state = "succeeded"
        if outcome == "partial":
            state, pages[1] = "partial", {"page": 2, "outcome": "model_error", "code": "corrupt"}
        if outcome == "wrong_hash":
            digest = "0" * 64
        manifest = {
            "state": state,
            "pages": pages,
            "diagnostics": [],
            "versions": INFO["versions"],
            "model_requests_sent": 2,
            "model_requests_answered": 2 if state == "succeeded" else 1,
            "native_sha256": digest,
        }
        route_model = self.answered_route_model or current.get("route_model")
        if route_model is not None:
            manifest["route_model"] = route_model
        return self._reply(manifest, [Part("native", gzip.compress(raw))])

    async def _derive(self, request: Request, outcome: str) -> Response:
        manifest_in, parts = await self._framed(request, "derive", {"native"})
        native = json.loads(gunzip(parts["native"], _BIG))
        word = "second" if outcome == "other" else "first"
        origin = native.get("origin", "none")
        if native.get("variant", "a") != "a":
            origin += "-" + native["variant"]  # a derivation shows which native document it read
        chunks = [chunk(f"{word} paragraph of {origin}"), chunk(f"{word} table of {origin}", 2)]
        markdown = f"# Report\n\n{chunks[0]['text']}\n\n{chunks[1]['text']}\n".encode()
        chunks_raw = fingerprints.canonical(chunks)
        manifest = {
            "markdown_sha256": _sha(b"x") if outcome == "wrong_hash" else _sha(markdown),
            "chunks_sha256": _sha(chunks_raw),
            "chunk_count": len(chunks),
            "tokenizer": "fake-tokenizer",
            "token_budget": manifest_in["token_budget"],
        }
        return self._reply(manifest, [Part("markdown", markdown), Part("chunks", gzip.compress(chunks_raw))])

    async def _evidence_route(self, request: Request, outcome: str) -> Response:
        """``_evidence`` (which a subclass may replace), with ``facts`` added to an answer that names none."""
        response = await self._evidence(request, outcome)
        if response.status_code != 200:
            return response
        limits = FrameLimits(1 << 20, 5, _BIG, _BIG)
        manifest, parts = decode(bytes(response.body), limits, frozenset())
        if "facts" in manifest:
            return response
        return self._reply({**manifest, "facts": self.facts}, [Part(k, v) for k, v in parts.items()])

    async def _evidence(self, request: Request, outcome: str) -> Response:
        manifest, parts = await self._framed(
            request, "evidence", {"original", "markdown", "chunks", "native0", "native1"}
        )
        content_type = manifest.get("content_type") or "application/pdf"
        pipeline = (manifest.get("reading") or {}).get("pipeline")
        pipeline = verdicts.pipeline_of(content_type, {"pipeline": pipeline})
        checks = verdicts.applicable_checks(content_type, pipeline)
        measurements = [{"check": c, "version": 1, "status": "pass", "items": []} for c in checks]
        if outcome == "partial":  # the first check found a wrong cell
            item = {"reason": "cell_mismatch", "page": 2, "box": [1.0, 2.0, 3.0, 4.0], "numbers": [0.5]}
            measurements[0] = {**measurements[0], "status": "fail", "items": [item]}
        markdown_sha = "0" * 64 if outcome == "wrong_hash" else _sha(parts["markdown"])
        chunks_sha = _sha(gunzip(parts["chunks"], _BIG))
        body = {"measurements": measurements, "markdown_sha256": markdown_sha, "chunks_sha256": chunks_sha,
                "facts": self.facts}
        return self._reply(body, [])

    # -- job routes --------------------------------------------------------------------------------

    async def _lease(self, request: Request) -> Response:
        early, _ = self._guard(request, "lease")
        if early:
            return early
        if request.path_params["job"] not in self.jobs:
            return JSONResponse({"code": "unknown_job"}, status_code=404)
        return JSONResponse({"ok": True})

    async def _cancel(self, request: Request) -> Response:
        early, _ = self._guard(request, "cancel")
        if early:
            return early
        return JSONResponse({"terminated": self.terminated})
