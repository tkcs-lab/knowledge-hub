"""HTTP client for the converter (plan 3.7): the failures it raises decide whether a job retries or fails."""

from __future__ import annotations

import json

import httpx
from pydantic import ValidationError

from knowledge_hub.processing.config import ProcessingConfig
from knowledge_hub.processing.contract import ConverterInfo, ConvertResponse


class ConverterUnavailable(Exception):
    """Connection error, HTTP 5xx or 429: the job retries."""


class ConverterRejected(Exception):
    """HTTP 3xx or 4xx (not 429), or an invalid or oversize answer: the rendition fails."""


class ConverterBadEncoding(ConverterRejected):
    """The answer is not valid UTF-8 or its text cannot be encoded: the rendition fails with
    ``invalid_encoding``. The message never holds a part of the body."""


class ConverterTimeout(Exception):
    """The conversion did not answer in time: the rendition fails with ``timeout_total``."""


def _bad_encoding(body: bytes) -> bool:
    """True when the body is not valid UTF-8, or is JSON whose text cannot be encoded as UTF-8 (a lone
    surrogate)."""
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return True
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError):  # not JSON, or nested too deep: a bad answer, not bad text
        return False
    try:
        json.dumps(parsed, ensure_ascii=False).encode("utf-8")
    except (UnicodeEncodeError, RecursionError):
        return True
    return False


class ConverterClient:
    def __init__(
        self,
        url: str,
        token: str,
        timeout_s: float = 900,
        max_response_bytes: int = 67108864,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = url.rstrip("/")
        self._token = token
        self._timeout_s = timeout_s
        self._max = max_response_bytes
        self._transport = transport

    async def info(self) -> ConverterInfo:
        body = await self._request("GET", "/v1/info")
        try:
            return ConverterInfo.model_validate_json(body)
        except ValidationError as exc:
            raise ConverterRejected("invalid info answer") from exc

    async def convert(
        self, data: bytes, content_type: str, cfg: ProcessingConfig, *, describe: bool = False
    ) -> ConvertResponse:
        params: dict[str, object] = {
            "ocr_lang": cfg.ocr_lang,
            "max_pages": cfg.max_pages,
            "timeout": cfg.document_timeout,
            "max_tokens": cfg.max_tokens,
        }
        if describe:
            params["describe"] = 1
        body = await self._request(
            "POST", "/v1/convert", params=params, content=data, content_type=content_type
        )
        try:
            return ConvertResponse.model_validate_json(body)
        except ValidationError as exc:
            if _bad_encoding(body):
                raise ConverterBadEncoding("invalid text encoding in convert answer") from exc
            raise ConverterRejected("invalid convert answer") from exc

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, object] | None = None,
        content: bytes | None = None,
        content_type: str | None = None,
    ) -> bytes:
        # identity only: a compressed answer would be inflated by httpx before the cap could apply (fix-9 I)
        headers = {"Authorization": f"Bearer {self._token}", "Accept-Encoding": "identity"}
        if content_type:
            headers["Content-Type"] = content_type
        try:
            # trust_env=False: a proxy from the environment would get the token and the original's bytes
            async with httpx.AsyncClient(
                follow_redirects=False, timeout=self._timeout_s, transport=self._transport, trust_env=False
            ) as client:
                async with client.stream(
                    method, self._url + path, params=params, content=content, headers=headers
                ) as resp:
                    status = resp.status_code
                    if status == 429 or status >= 500:
                        raise ConverterUnavailable(f"HTTP {status}")
                    if status != 200:
                        raise ConverterRejected(f"HTTP {status}")
                    encoding = resp.headers.get("content-encoding", "").strip().lower()
                    if encoding not in ("", "identity"):
                        raise ConverterRejected("compressed answer")  # refused before a byte is inflated
                    declared = resp.headers.get("content-length")
                    if declared is not None and declared.isdigit() and int(declared) > self._max:
                        raise ConverterRejected("response too large")
                    if resp.is_stream_consumed:  # an in-memory answer (a test transport): whole and identity
                        if len(resp.content) > self._max:
                            raise ConverterRejected("response too large")
                        return resp.content
                    buf = bytearray()
                    async for chunk in resp.aiter_raw():
                        buf.extend(chunk)
                        if len(buf) > self._max:
                            raise ConverterRejected("response too large")
                    return bytes(buf)
        except httpx.ConnectTimeout as exc:
            raise ConverterUnavailable("connect timeout") from exc
        except httpx.TimeoutException as exc:
            raise ConverterTimeout(str(exc) or "timeout") from exc
        except httpx.TransportError as exc:
            raise ConverterUnavailable(type(exc).__name__) from exc
