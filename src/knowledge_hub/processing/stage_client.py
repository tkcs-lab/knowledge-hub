"""HTTP client for the converter's stage contract v2 (plan 3.5).

Framed bodies both ways, every size capped before it is read, no proxy from the environment, no redirect, the
token read from a file. Each call carries a job id; ``renew_lease`` and ``cancel`` name it. The errors say
what the caller does: ``StageBusy`` costs no attempt, ``StageUnavailable`` retries, ``StageRejected(code)``
fails with a fixed code.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import math
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from knowledge_hub.processing import fingerprints
from knowledge_hub.processing.contract_v2 import (
    ERROR_CODES,
    ChunkFileProblem,
    ChunkV2,
    DerivedV2,
    ErrorV2,
    EvidenceV2,
    InfoV2,
    ReadyV2,
    RecognitionV2,
    ResolvedV2,
    check_chunks,
)
from knowledge_hub.processing.frames import FrameError, FrameLimits, Part, decode, encode, gunzip

_JOB_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_MiB = 1024 * 1024


class StageBusy(Exception):
    """HTTP 429: the stage has no free slot. The job retries and it costs no attempt."""


class StageUnavailable(Exception):
    """Connection error, timeout, HTTP 5xx: the job retries."""

    def __init__(self, code: str = "stage_unavailable") -> None:
        super().__init__(code)
        self.code = code


class StageRejected(Exception):
    """The stage refused, or its answer is invalid: the work fails with ``code``, one of ``ERROR_CODES``."""

    def __init__(self, code: str) -> None:
        if code not in ERROR_CODES:
            code = "rejected"
        super().__init__(code)
        self.code = code


_CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class ProbeResult(BaseModel):
    """The answer of ``POST /v2/probe``: a fixed code and a hash, no text of the model or of the page."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    passed: bool
    code: str
    configuration_hash: str | None
    checked_at: str

    @model_validator(mode="after")
    def _shape(self) -> ProbeResult:
        if not _CODE.match(self.code) or (self.configuration_hash is not None
                                          and not _HEX64.match(self.configuration_hash)):
            raise ValueError("probe")
        try:
            when = dt.datetime.fromisoformat(self.checked_at)
        except ValueError as exc:
            raise ValueError("probe") from exc
        if when.tzinfo is None:
            raise ValueError("probe")
        # a pass with no configuration hash, or with a code other than ok, cannot be trusted
        if self.passed and (self.code != "ok" or self.configuration_hash is None):
            raise ValueError("probe")
        return self


@dataclass(frozen=True)
class StageLimits:
    json_bytes: int = 1 * _MiB
    manifest_bytes: int = 1 * _MiB
    original_bytes: int = 256 * _MiB
    native_gz_bytes: int = 128 * _MiB
    native_bytes: int = 512 * _MiB
    markdown_bytes: int = 16 * _MiB
    chunks_gz_bytes: int = 32 * _MiB
    chunks_bytes: int = 128 * _MiB


@dataclass(frozen=True)
class Recognized:
    job_id: str
    answer: RecognitionV2
    native: bytes | None  # the canonical native document; its hash is ``native_sha256``
    native_sha256: str | None


@dataclass(frozen=True)
class Derived:
    job_id: str
    answer: DerivedV2
    markdown: str
    chunks: list[ChunkV2]
    markdown_sha256: str
    chunks_sha256: str  # the hub's own hash of the chunk file's content (plan 3.4)


@dataclass(frozen=True)
class Evidenced:
    job_id: str
    answer: EvidenceV2


@dataclass
class _Reply:
    body: bytes = b""
    status: int = 200
    extra: dict[str, Any] = field(default_factory=dict)


def new_job_id() -> str:
    return uuid.uuid4().hex


def _job(job_id: str | None) -> str:
    job_id = job_id or new_job_id()
    if not _JOB_ID.match(job_id):
        raise ValueError("invalid job id")
    return job_id


def _json_value(raw: bytes) -> Any:
    def refuse(name: str) -> Any:
        raise ValueError(name)

    def finite(text: str) -> float:
        # a literal such as 1e999 parses to infinity without passing parse_constant
        value = float(text)
        if not math.isfinite(value):
            raise ValueError("number not finite")
        return value

    return json.loads(raw.decode("utf-8"), parse_constant=refuse, parse_float=finite)


def _model[M: BaseModel](cls: type[M], value: Any) -> M:
    try:
        return cls.model_validate(value)
    except ValidationError as exc:
        raise StageRejected("bad_answer") from exc


class StageClient:
    def __init__(
        self,
        url: str,
        token_file: str | Path,
        timeout_s: float = 900,
        limits: StageLimits | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = url.rstrip("/")
        self._token_file = Path(token_file)
        self._timeout_s = timeout_s
        self._limits = limits or StageLimits()
        self._transport = transport

    # -- plain JSON routes -------------------------------------------------------------------------

    async def info(self) -> InfoV2:
        return _model(InfoV2, await self._json("GET", "/v2/info"))

    async def ready(self) -> ReadyV2:
        return _model(ReadyV2, await self._json("GET", "/v2/ready"))

    async def probe(self, model: str) -> ProbeResult:
        """The conformance probe of the enhancement route (3.10): the converter sends one synthetic page
        through its gate and answers a code. It may take as long as a page call."""
        return _model(ProbeResult, await self._json("POST", "/v2/probe", body={"model": model}))

    async def catalog(self) -> dict[str, Any]:
        value = await self._json("GET", "/v2/catalog")
        if not isinstance(value, dict):
            raise StageRejected("bad_answer")
        return value

    async def resolve(self, profile: dict[str, Any]) -> ResolvedV2:
        return _model(ResolvedV2, await self._json("POST", "/v2/resolve", body=profile))

    async def renew_lease(self, job_id: str) -> None:
        """A renewal for a job the converter does not know is an error: ``StageRejected('unknown_job')``."""
        job_id = _job(job_id)
        await self._call("POST", f"/v2/jobs/{job_id}/lease", cap=self._limits.json_bytes)

    async def cancel(self, job_id: str) -> bool:
        """True only when the converter says the whole process group of the job is gone."""
        job_id = _job(job_id)
        reply = await self._call(
            "DELETE", f"/v2/jobs/{job_id}", cap=self._limits.json_bytes, headers={"X-KH-Job": job_id}
        )
        try:
            value = _json_value(reply.body)
        except ValueError as exc:
            raise StageRejected("bad_answer") from exc
        flag = value.get("terminated") if isinstance(value, dict) and len(value) == 1 else None
        if not isinstance(flag, bool):
            raise StageRejected("bad_answer")
        return flag

    # -- framed routes -----------------------------------------------------------------------------

    async def recognize(
        self,
        original: bytes,
        content_type: str,
        profile: str,
        *,
        job_id: str | None = None,
        profiles: dict[str, Any] | None = None,
        recognition_input_sha256: str | None = None,
        route_model: dict[str, Any] | None = None,
        approved_configuration_hash: str | None = None,
    ) -> Recognized:
        """``profiles`` is the administrator's profile map of ``kh.yaml``; it is sent only for a profile that
        is defined there, so the converter can resolve it (a built-in preset needs no map).

        ``recognition_input_sha256`` is the hash of the recognition input this hub resolved: the converter
        refuses with ``configuration_changed`` (a retry) before anything is built when its own differs.
        ``route_model`` is the identity of the route's model in that input; an answer that names another one
        is refused with ``configuration_changed``."""
        job_id = _job(job_id)
        lim = self._limits
        if len(original) > lim.original_bytes:
            raise StageRejected("original_too_large")
        manifest: dict[str, Any] = {"job_id": job_id, "profile": profile, "content_type": content_type}
        if profiles:
            manifest["profiles"] = profiles
        if recognition_input_sha256 is not None:
            manifest["recognition_input_sha256"] = recognition_input_sha256
        if approved_configuration_hash is not None:
            # every page of this run names it; the gate refuses a page when its own hash differs (fix-9 G)
            manifest["approved_configuration_hash"] = approved_configuration_hash
        body = self._frame(manifest, [Part("original", original)])
        cap = lim.manifest_bytes + lim.native_gz_bytes + 64
        reply = await self._call("POST", "/v2/recognize", content=body, job_id=job_id, cap=cap)
        limits = FrameLimits(lim.manifest_bytes, 1, {"native": lim.native_gz_bytes}, cap)
        manifest_out, parts = self._decode(reply.body, limits, frozenset({"native"}))
        answer = _model(RecognitionV2, manifest_out)
        if (answer.state == "failed") != ("native" not in parts):
            raise StageRejected("bad_answer")
        if answer.route_model != route_model and (answer.route_model is not None or answer.state != "failed"):
            # the pages went to a model other than the one the fingerprint names, or a result does not say
            # which model made it although one was resolved (fix-9 I): never a result of it
            raise StageRejected("configuration_changed")
        if answer.state == "failed":
            return Recognized(job_id, answer, None, None)
        raw = self._gunzip(parts["native"], lim.native_bytes)
        try:
            document = _json_value(raw)
        except (ValueError, RecursionError) as exc:
            raise StageRejected("bad_answer") from exc
        canonical_bytes = fingerprints.canonical(document)
        digest = fingerprints.sha256_hex(canonical_bytes)
        if digest != answer.native_sha256:
            raise StageRejected("hash_mismatch")
        return Recognized(job_id, answer, canonical_bytes, digest)

    async def derive(
        self,
        native: bytes,
        profile: str,
        token_budget: int,
        *,
        job_id: str | None = None,
        profiles: dict[str, Any] | None = None,
    ) -> Derived:
        """``profiles`` as for ``recognize``: the derivation options of a profile of ``kh.yaml`` reach the
        converter through it."""
        job_id = _job(job_id)
        lim = self._limits
        manifest: dict[str, Any] = {"job_id": job_id, "profile": profile, "token_budget": token_budget}
        if profiles:
            manifest["profiles"] = profiles
        body = self._frame(manifest, [Part("native", gzip.compress(native))])
        cap = lim.manifest_bytes + lim.markdown_bytes + lim.chunks_gz_bytes + 64
        reply = await self._call("POST", "/v2/derive", content=body, job_id=job_id, cap=cap)
        limits = FrameLimits(
            lim.manifest_bytes, 2, {"markdown": lim.markdown_bytes, "chunks": lim.chunks_gz_bytes}, cap
        )
        manifest_out, parts = self._decode(reply.body, limits, frozenset({"markdown", "chunks"}))
        answer = _model(DerivedV2, manifest_out)
        if set(parts) != {"markdown", "chunks"} or answer.token_budget != token_budget:
            raise StageRejected("bad_answer")
        markdown_raw = parts["markdown"]
        chunks_raw = self._gunzip(parts["chunks"], lim.chunks_bytes)
        if (
            fingerprints.sha256_hex(markdown_raw) != answer.markdown_sha256
            or fingerprints.sha256_hex(chunks_raw) != answer.chunks_sha256
        ):
            raise StageRejected("hash_mismatch")
        try:
            markdown = markdown_raw.decode("utf-8")
            value = _json_value(chunks_raw)
        except (ValueError, RecursionError) as exc:
            raise StageRejected("bad_answer") from exc
        if not isinstance(value, list) or len(value) != answer.chunk_count:
            raise StageRejected("bad_answer")
        chunks = [_model(ChunkV2, item) for item in value]
        try:
            check_chunks(chunks, token_budget)
        except ChunkFileProblem as exc:
            raise StageRejected(exc.code) from exc
        return Derived(
            job_id,
            answer,
            markdown,
            chunks,
            fingerprints.markdown_sha256(markdown),
            fingerprints.chunks_sha256([c.model_dump() for c in chunks]),
        )

    async def evidence(
        self,
        original: bytes,
        natives: list[bytes],
        markdown: str,
        chunks: list[dict[str, Any]],
        *,
        job_id: str | None = None,
        token_budget: int | None = None,
        content_type: str | None = None,
        reading: dict[str, Any] | None = None,
    ) -> Evidenced:
        """``token_budget`` is the budget of the derivation; without it ``derived_coverage`` cannot say
        whether an embedding text is above it (``budget_unknown``). ``content_type`` is the content type the
        hub stored for the original and ``reading`` how the rendition's recognition read it (``pipeline`` and
        ``ocr_engine``, 3.17); a converter that gets no content type detects the format from the bytes."""
        job_id = _job(job_id)
        lim = self._limits
        if not 1 <= len(natives) <= 2 or len(original) > lim.original_bytes:
            raise ValueError("one or two native documents, an original within the limit")
        manifest: dict[str, Any] = {"job_id": job_id, "natives": len(natives)}
        if token_budget is not None:
            manifest["token_budget"] = token_budget
        if content_type is not None:
            manifest["content_type"] = content_type
        if reading is not None:
            manifest["reading"] = reading
        parts = [
            Part("original", original),
            Part("markdown", markdown.encode("utf-8")),
            Part("chunks", gzip.compress(fingerprints.canonical(chunks))),
            *(Part(f"native{i}", gzip.compress(n)) for i, n in enumerate(natives)),
        ]
        cap = lim.manifest_bytes + 64
        reply = await self._call(
            "POST", "/v2/evidence", content=self._frame(manifest, parts), job_id=job_id, cap=cap
        )
        limits = FrameLimits(lim.manifest_bytes, 0, 0, lim.manifest_bytes + 64)
        manifest_out, _ = self._decode(reply.body, limits, frozenset())
        return Evidenced(job_id, _model(EvidenceV2, manifest_out))

    # -- transport ---------------------------------------------------------------------------------

    def _token(self) -> str:
        try:
            token = self._token_file.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise StageUnavailable("unauthorized") from exc
        if not token:
            raise StageUnavailable("unauthorized")
        return token

    def _frame(self, manifest: dict[str, Any], parts: list[Part]) -> bytes:
        try:
            body = encode(manifest, parts)
        except FrameError as exc:
            raise StageRejected(exc.code) from exc
        return body

    @staticmethod
    def _decode(body: bytes, limits: FrameLimits, names: frozenset[str]) -> tuple[dict, dict[str, bytes]]:
        try:
            return decode(body, limits, names)
        except FrameError as exc:
            raise StageRejected(exc.code) from exc

    @staticmethod
    def _gunzip(data: bytes, cap: int) -> bytes:
        try:
            return gunzip(data, cap)
        except FrameError as exc:
            raise StageRejected(exc.code) from exc

    async def _json(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        content = None
        if body is not None:
            content = json.dumps(body, allow_nan=False).encode("utf-8")
            if len(content) > self._limits.json_bytes:
                raise StageRejected("too_large")
        reply = await self._call(method, path, content=content, cap=self._limits.json_bytes)
        try:
            return _json_value(reply.body)
        except (ValueError, RecursionError) as exc:
            raise StageRejected("bad_answer") from exc

    async def _call(
        self,
        method: str,
        path: str,
        *,
        content: bytes | None = None,
        job_id: str | None = None,
        cap: int,
        headers: dict[str, str] | None = None,
    ) -> _Reply:
        # identity only: a compressed answer would be inflated by httpx before any cap could apply
        send = {"Authorization": f"Bearer {self._token()}", **(headers or {}), "Accept-Encoding": "identity"}
        if job_id:
            send["X-KH-Job"] = job_id
        if content is not None:
            send["Content-Type"] = "application/octet-stream" if job_id else "application/json"
        try:
            # trust_env=False: a proxy from the environment would get the token and the original's bytes
            async with httpx.AsyncClient(
                follow_redirects=False, timeout=self._timeout_s, transport=self._transport, trust_env=False
            ) as client:
                async with client.stream(method, self._url + path, content=content, headers=send) as resp:
                    status = resp.status_code
                    if status == 429:
                        raise StageBusy("busy")
                    if 300 <= status < 400:
                        raise StageRejected("redirect")
                    if status >= 400:
                        body = await self._read(resp, self._limits.json_bytes)
                        code = self._error_code(body)
                        if status >= 500:
                            raise StageUnavailable(code if code in ERROR_CODES else "stage_unavailable")
                        raise StageRejected(code)
                    if status != 200:
                        raise StageRejected("rejected")
                    return _Reply(await self._read(resp, cap), status)
        except httpx.TimeoutException as exc:
            raise StageUnavailable("timeout_total") from exc
        except httpx.TransportError as exc:
            raise StageUnavailable("stage_unavailable") from exc

    @staticmethod
    async def _read(resp: httpx.Response, cap: int) -> bytes:
        """The body, never more than ``cap`` bytes: a declared length above it is refused unread.

        The raw bytes are read, never decoded: an answer with any content encoding other than identity is
        refused before a byte of it is inflated, so a small compressed body cannot allocate past the cap.
        """
        encoding = resp.headers.get("content-encoding", "").strip().lower()
        if encoding not in ("", "identity"):
            raise StageRejected("bad_answer")
        declared = resp.headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > cap:
            raise StageRejected("too_large")
        if resp.is_stream_consumed:
            # an in-memory answer (a test transport): already whole, and identity, so no inflation is possible
            if len(resp.content) > cap:
                raise StageRejected("too_large")
            return resp.content
        buf = bytearray()
        async for chunk in resp.aiter_raw():
            buf.extend(chunk)
            if len(buf) > cap:
                raise StageRejected("too_large")
        return bytes(buf)

    @staticmethod
    def _error_code(body: bytes) -> str:
        try:
            return ErrorV2.model_validate(_json_value(body)).known()
        except (ValueError, ValidationError, RecursionError):
            return "rejected"
