"""The gate's HTTP service (plan 130, 3.2)."""

from __future__ import annotations

import hmac
import json
import logging
import os
import sys
import threading
import time
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from knowledge_hub.vlm_gate import upstream
from knowledge_hub.vlm_gate.settings import Settings, SettingsError, from_env

MAX_IMAGE_BYTES = 8 * 1024 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SOCKET_TIMEOUT = 10.0  # one socket operation of a client, idle connections included
BODY_SECONDS = 30.0  # the whole request body

log = logging.getLogger("kh.vlm_gate")


class Gate(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        settings: Settings,
        resolver: upstream.Resolver = upstream.resolve,
    ) -> None:
        super().__init__(address, _Handler)
        self.settings = settings
        self.resolver = resolver
        self.busy = threading.Lock()


class _Handler(BaseHTTPRequestHandler):
    server: Gate
    server_version = "kh-vlm-gate"
    sys_version = ""
    timeout = SOCKET_TIMEOUT

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send(self, status: int, body: dict[str, Any] | None = None) -> None:
        data = json.dumps(body if body is not None else {}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/healthz":
            self._send(200, {"status": "ok"})
        else:
            self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/v1/describe":
            self._send(404, {"error": "not_found"})
            return
        started = time.monotonic()
        self._body_left = 0
        try:
            status, category, body = self._describe()
        except TimeoutError:
            status, category, body = 408, "timeout", {"error": "timeout"}
            self._body_left = 0
        log.info(
            "describe status=%d category=%s ms=%d",
            status,
            category or "-",
            (time.monotonic() - started) * 1000,
        )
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
        """Read the unread body (at most MAX_IMAGE_BYTES, BODY_SECONDS) so the answer is not met by reset."""
        left = min(self._body_left, MAX_IMAGE_BYTES)
        self._body_left = 0
        try:
            self._read_body(left)
        except OSError:
            self.close_connection = True

    def _describe(self) -> tuple[int, str, dict[str, Any]]:
        supplied = self.headers.get("Authorization", "")
        expected = b"Bearer " + self.server.settings.token
        if not hmac.compare_digest(supplied.encode("utf-8", "replace"), expected):
            return 401, "unauthorized", {"error": "unauthorized"}
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return 400, "bad_request", {"error": "bad_request"}
        if length < 0:
            return 400, "bad_request", {"error": "bad_request"}
        if length <= MAX_IMAGE_BYTES:
            self._body_left = length  # drained before any early answer; a larger body is not read
        if length > MAX_IMAGE_BYTES:
            return 413, "too_large", {"error": "too_large"}
        ctype = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if ctype != "image/png":
            return 415, "unsupported", {"error": "unsupported"}
        if not self.server.busy.acquire(blocking=False):
            return 429, "busy", {"error": "busy"}
        try:
            png = self._read_body(length)
            self._body_left = 0
            if len(png) != length or not png.startswith(PNG_SIGNATURE):
                return 415, "unsupported", {"error": "unsupported"}
            try:
                answer = upstream.describe(self.server.settings, png, self.server.resolver)
            except upstream.UpstreamError as exc:
                return 502, exc.category, {"error": exc.category}
            return 200, "ok", answer
        finally:
            self.server.busy.release()


def serve(environ: Mapping[str, str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=sys.stderr)
    try:
        settings = from_env(os.environ if environ is None else environ)
    except SettingsError as exc:
        print(f"vlm-gate: {exc}", file=sys.stderr)
        return 2
    with Gate(("0.0.0.0", settings.port), settings) as gate:  # noqa: S104
        try:
            gate.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
