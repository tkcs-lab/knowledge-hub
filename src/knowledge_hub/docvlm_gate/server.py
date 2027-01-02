"""The full page gate's HTTP service (plan 163, 3.10).

``POST /v1/chat/completions`` accepts the one request shape Docling's API engine sends, ``GET /v1/ready``
asks the endpoint's model list and reports the configuration hash, ``GET /healthz`` makes no upstream call.
Answers are fixed codes; the log holds status, category and time only.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import struct
import sys
import threading
import time
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from knowledge_hub.docvlm_gate import upstream
from knowledge_hub.docvlm_gate.settings import Settings, SettingsError, from_env

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
DATA_URL_PREFIX = "data:image/png;base64,"
SOCKET_TIMEOUT = 10.0  # one socket operation of a client, idle connections included
BODY_SECONDS = 60.0  # the whole request body
JSON_ALLOWANCE = 64 * 1024  # the request body around the image
MAX_PROMPT_BYTES = 64 * 1024
MAX_STOP = 16
MAX_STOP_CHARS = 256
MAX_TOKENS = 65536

REQUIRED_KEYS = frozenset({"model", "messages"})
OPTIONAL_KEYS = frozenset(
    {"temperature", "max_tokens", "stop", "skip_special_tokens", "include_stop_str_in_output"}
)

log = logging.getLogger("kh.docvlm_gate")


class RequestError(Exception):
    """A page call is refused before any upstream contact; ``status`` and ``code`` are fixed."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def max_body_bytes(settings: Settings) -> int:
    return (settings.max_image_bytes + 2) // 3 * 4 + JSON_ALLOWANCE


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _png(url: object, settings: Settings) -> bytes:
    if not isinstance(url, str) or not url.startswith(DATA_URL_PREFIX):
        raise RequestError(415, "unsupported")
    try:
        png = base64.b64decode(url[len(DATA_URL_PREFIX) :], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise RequestError(400, "bad_request") from exc
    if len(png) > settings.max_image_bytes:
        raise RequestError(413, "too_large")
    # signature, then the IHDR chunk of length 13 with a width and height above zero
    if len(png) < 33 or not png.startswith(PNG_SIGNATURE) or png[8:16] != b"\x00\x00\x00\rIHDR":
        raise RequestError(415, "unsupported")
    width, height = struct.unpack(">II", png[16:24])
    if width == 0 or height == 0:
        raise RequestError(415, "unsupported")
    return png


def _params(data: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if "temperature" in data:
        value = data["temperature"]
        if not _is_number(value) or not 0 <= value <= 2:
            raise RequestError(400, "bad_request")
        params["temperature"] = value
    if "max_tokens" in data:
        value = data["max_tokens"]
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_TOKENS:
            raise RequestError(400, "bad_request")
        params["max_tokens"] = value
    if "stop" in data:
        value = data["stop"]
        items = [value] if isinstance(value, str) else value
        if (
            not isinstance(items, list)
            or len(items) > MAX_STOP
            or not all(isinstance(s, str) and 0 < len(s) <= MAX_STOP_CHARS for s in items)
        ):
            raise RequestError(400, "bad_request")
        params["stop"] = value
    for name in ("skip_special_tokens", "include_stop_str_in_output"):
        if name in data:
            if not isinstance(data[name], bool):
                raise RequestError(400, "bad_request")
            params[name] = data[name]
    return params


def parse_page(raw: bytes, settings: Settings) -> dict[str, Any]:
    """Check the one request shape of 3.10; answers what the upstream request is rebuilt from."""
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise RequestError(400, "bad_request") from exc
    if not isinstance(data, dict) or not REQUIRED_KEYS <= data.keys():
        raise RequestError(400, "bad_request")
    if not data.keys() <= REQUIRED_KEYS | OPTIONAL_KEYS:
        raise RequestError(400, "unknown_key")
    if data["model"] != settings.model:
        raise RequestError(400, "model_mismatch")
    messages = data["messages"]
    if not isinstance(messages, list) or len(messages) != 1 or not isinstance(messages[0], dict):
        raise RequestError(400, "bad_request")
    message = messages[0]
    if not {"role", "content"} <= message.keys() or message["role"] != "user":
        raise RequestError(400, "bad_request")
    if message.keys() != {"role", "content"}:
        raise RequestError(400, "unknown_key")
    content = message["content"]
    if not isinstance(content, list) or len(content) != 2 or not all(isinstance(p, dict) for p in content):
        raise RequestError(400, "bad_request")
    order = [part.get("type") for part in content]
    if sorted(order, key=str) != ["image_url", "text"]:
        raise RequestError(400, "bad_request")
    image = next(p for p in content if p.get("type") == "image_url")
    text = next(p for p in content if p.get("type") == "text")
    if image.keys() != {"type", "image_url"} or text.keys() != {"type", "text"}:
        raise RequestError(400, "unknown_key")
    if not isinstance(image["image_url"], dict) or image["image_url"].keys() != {"url"}:
        raise RequestError(400, "unknown_key")
    prompt = text["text"]
    if not isinstance(prompt, str):
        raise RequestError(400, "bad_request")
    try:
        encoded = prompt.encode("utf-8")  # strict: the hashed bytes are exactly the forwarded text
    except UnicodeEncodeError as exc:
        raise RequestError(400, "bad_request") from exc
    if len(encoded) > MAX_PROMPT_BYTES:
        raise RequestError(400, "bad_request")
    if hashlib.sha256(encoded).hexdigest() not in settings.prompt_hashes:
        raise RequestError(400, "prompt_not_allowed")
    png = _png(image["image_url"]["url"], settings)
    return {"png": png, "prompt": prompt, "order": order, "params": _params(data)}


class Gate(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        settings: Settings,
        resolver: upstream.Resolver = upstream.resolve,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(address, _Handler)
        self.settings = settings
        self.resolver = resolver
        self.environ = environ  # the second hop's variables; None: the process environment
        self.pin = upstream.Pin()
        self.slots = threading.BoundedSemaphore(settings.concurrency)

    def handle_error(self, request: Any, client_address: Any) -> None:
        log.info("page status=- category=internal_error ms=-")  # no traceback: it could quote a value


class _Handler(BaseHTTPRequestHandler):
    server: Gate
    server_version = "kh-docvlm-gate"
    sys_version = ""
    timeout = SOCKET_TIMEOUT

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        supplied = self.headers.get("Authorization", "")
        expected = b"Bearer " + self.server.settings.token
        return hmac.compare_digest(supplied.encode("utf-8", "replace"), expected)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/healthz":
            self._send(200, {"status": "ok"})
        elif self.path == "/v1/ready":
            if not self._authorized():
                self._send(401, {"error": "unauthorized"})
                return
            started = time.monotonic()
            result = upstream.ready(self.server.settings, self.server.resolver, self.server.pin,
                                    self.server.environ)
            status = 200 if result["ready"] else 503
            log.info("ready status=%d category=%s ms=%d", status, result["reason"], _ms(started))
            self._send(status, result)
        else:
            self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/v1/chat/completions":
            self._send(404, {"error": "not_found"})
            return
        started = time.monotonic()
        self._body_left = 0
        try:
            status, category, body = self._complete()
        except TimeoutError:
            status, category, body = 408, "timeout", {"error": "timeout"}
            self._body_left = 0
        log.info("page status=%d category=%s ms=%d", status, category, _ms(started))
        self._drain()
        self._send(status, body)

    def _read_body(self, length: int) -> bytes:
        """Read `length` bytes within BODY_SECONDS in total; a stalled client raises TimeoutError."""
        deadline = time.monotonic() + BODY_SECONDS
        chunks: list[bytes] = []
        while length > 0:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            self.connection.settimeout(min(left, SOCKET_TIMEOUT))
            chunk = self.rfile.read1(min(length, 65536))
            if not chunk:
                break
            chunks.append(chunk)
            length -= len(chunk)
            self._body_left = length
        return b"".join(chunks)

    def _drain(self) -> None:
        """Read the unread body (within the cap and BODY_SECONDS) so the answer is not met by reset."""
        left = min(self._body_left, max_body_bytes(self.server.settings))
        self._body_left = 0
        try:
            self._read_body(left)
        except OSError:
            self.close_connection = True

    def _complete(self) -> tuple[int, str, dict[str, Any]]:
        settings = self.server.settings
        if not self._authorized():
            return 401, "unauthorized", {"error": "unauthorized"}
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return 400, "bad_request", {"error": "bad_request"}
        if length < 0:
            return 400, "bad_request", {"error": "bad_request"}
        if length > max_body_bytes(settings):
            return 413, "too_large", {"error": "too_large"}
        self._body_left = length  # drained before any early answer
        ctype = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            return 415, "unsupported", {"error": "unsupported"}
        if not self.server.slots.acquire(blocking=False):
            return 429, "busy", {"error": "busy"}
        try:
            raw = self._read_body(length)
            self._body_left = 0
            if len(raw) != length:
                return 400, "bad_request", {"error": "bad_request"}
            try:
                page = parse_page(raw, settings)
            except RequestError as exc:
                return exc.status, exc.code, {"error": exc.code}
            try:
                answer = upstream.complete(settings, page, self.server.resolver, self.server.pin,
                                           self.server.environ,
                                           self.headers.get(upstream.CONFIGURATION_HEADER))
            except upstream.UpstreamError as exc:
                return (424 if exc.contacted else 503), exc.category, {"error": exc.category}
            return 200, "ok", answer
        finally:
            self.server.slots.release()


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def serve(environ: Mapping[str, str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=sys.stderr)
    try:
        settings = from_env(os.environ if environ is None else environ)
    except SettingsError as exc:
        print(f"docvlm-gate: {exc}", file=sys.stderr)
        return 2
    with Gate(("0.0.0.0", settings.port), settings) as gate:  # noqa: S104
        try:
            gate.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
