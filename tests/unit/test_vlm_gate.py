"""The picture description gate against a stub upstream (plan 130, 3.2)."""

from __future__ import annotations

import base64
import json
import logging
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib import request as urlrequest
from urllib.error import HTTPError

import pytest

from knowledge_hub.vlm_gate import server, upstream
from knowledge_hub.vlm_gate.settings import DEFAULT_PROMPT, SettingsError, from_env

pytestmark = pytest.mark.unit

PNG = b"\x89PNG\r\n\x1a\n" + b"fake-picture-bytes"
KEY = "sk-secret-api-key-0123456789"
TOKEN = "t" * 40
PRIVATE = "10.0.0.5"


class Stub:
    """A stub model endpoint on loopback; the test makes it stand for a private address."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.status = 200
        self.reply: Any = None
        self.raw: bytes | None = None
        self.headers_out: dict[str, str] = {}
        self.delay = 0.0
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                body = self.rfile.read(int(self.headers["Content-Length"]))
                stub.requests.append({"headers": dict(self.headers), "body": body, "path": self.path})
                time.sleep(stub.delay)
                payload = stub.raw if stub.raw is not None else json.dumps(stub.reply or stub.ok()).encode()
                self.send_response(stub.status)
                for k, v in stub.headers_out.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args: Any) -> None:
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=lambda: self.httpd.serve_forever(0.02), daemon=True).start()

    @staticmethod
    def ok(**over: Any) -> dict[str, Any]:
        data = {
            "model": "alias-model",
            "choices": [
                {
                    "message": {
                        "content": "A box labelled A with an arrow to B.",
                        "reasoning_content": "secret",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 12, "completion_tokens": 7},
        }
        data.update(over)
        return data


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch):
    s = Stub()
    real = socket.create_connection

    def connect(address: tuple[str, int], *a: Any, **kw: Any):
        host, port = address
        if host == PRIVATE:
            return real(("127.0.0.1", s.port), *a, **kw)
        return real(address, *a, **kw)

    monkeypatch.setattr(upstream.socket, "create_connection", connect)
    yield s
    s.httpd.shutdown()
    s.httpd.server_close()


def _env(tmp_path: Path, **over: str) -> dict[str, str]:
    (tmp_path / "key").write_text(KEY + "\n")
    (tmp_path / "token").write_text(TOKEN)
    env = {
        "KHG_UPSTREAM_URL": "http://gateway.internal:9000/v1/chat/completions",
        "KHG_API_KEY_FILE": str(tmp_path / "key"),
        "KHG_TOKEN_FILE": str(tmp_path / "token"),
        "KHG_MODEL": "local-vlm",
        "KHG_RESPONSE_MODEL": "alias-model",
        "KHG_TIMEOUT_SECONDS": "5",
    }
    env.update(over)
    return env


def _start(tmp_path: Path, resolver=None, **over: str):
    settings = from_env(_env(tmp_path, **over))
    gate = server.Gate(("127.0.0.1", 0), settings, resolver or (lambda h, p: [PRIVATE]))
    threading.Thread(target=lambda: gate.serve_forever(0.02), daemon=True).start()
    return gate, f"http://127.0.0.1:{gate.server_address[1]}"


@pytest.fixture
def gate(tmp_path: Path, stub: Stub):
    g, url = _start(tmp_path)
    yield url
    g.shutdown()
    g.server_close()


def _post(url: str, body: bytes = PNG, token: str | None = TOKEN, ctype: str = "image/png"):
    headers = {"Content-Type": ctype}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    req = urlrequest.Request(url + "/v1/describe", data=body, headers=headers, method="POST")
    try:
        with urlrequest.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except HTTPError as e:
        return e.code, json.loads(e.read())


def test_healthz_makes_no_upstream_call(gate: str, stub: Stub) -> None:
    with urlrequest.urlopen(gate + "/healthz", timeout=5) as r:
        assert r.status == 200
    assert stub.requests == []


def test_describe_sends_exactly_the_specified_request(gate: str, stub: Stub) -> None:
    status, body = _post(gate)
    assert status == 200
    assert body == {
        "text": "A box labelled A with an arrow to B.",
        "finish_reason": "stop",
        "prompt_tokens": 12,
        "completion_tokens": 7,
        "model": "alias-model",
    }
    assert len(stub.requests) == 1
    sent = stub.requests[0]
    assert sent["path"] == "/v1/chat/completions"
    assert json.loads(sent["body"]) == {
        "model": "local-vlm",
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/png;base64," + base64.b64encode(PNG).decode()},
                    },
                    {"type": "text", "text": DEFAULT_PROMPT},
                ],
            }
        ],
        "max_tokens": 1024,
        "temperature": 0,
        "reasoning_effort": "none",
        "stream": False,
    }
    assert sent["headers"]["Authorization"] == f"Bearer {KEY}"
    assert sent["headers"]["Host"] == "gateway.internal:9000"
    assert KEY.encode() not in sent["body"]
    assert TOKEN not in json.dumps(sent["headers"])


@pytest.mark.parametrize("token", [None, "wrong" * 10, ""])
def test_auth_failures(gate: str, stub: Stub, token: str | None) -> None:
    assert _post(gate, token=token)[0] == 401
    assert stub.requests == []


def test_too_large_is_413_before_reading(gate: str, stub: Stub) -> None:
    host, port = gate.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=5) as c:
        c.sendall(
            f"POST /v1/describe HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\n"
            f"Content-Type: image/png\r\nContent-Length: {server.MAX_IMAGE_BYTES + 1}\r\n\r\n".encode()
        )
        assert c.recv(100).startswith(b"HTTP/1.0 413")
    assert stub.requests == []


@pytest.mark.parametrize(
    ("body", "ctype"),
    [(PNG, "image/jpeg"), (b"GIF89a-not-png", "image/png"), (b"", "image/png")],
)
def test_not_png_is_415(gate: str, stub: Stub, body: bytes, ctype: str) -> None:
    assert _post(gate, body=body, ctype=ctype)[0] == 415
    assert stub.requests == []


def test_second_concurrent_request_is_429(gate: str, stub: Stub) -> None:
    stub.delay = 1.0
    first: list[Any] = []
    t = threading.Thread(target=lambda: first.append(_post(gate)))
    t.start()
    time.sleep(0.3)
    assert _post(gate)[0] == 429
    t.join()
    assert first[0][0] == 200
    assert len(stub.requests) == 1


@pytest.mark.parametrize(
    ("setup", "category"),
    [
        (lambda s: setattr(s, "status", 500), "upstream_status"),
        (lambda s: setattr(s, "status", 401), "upstream_status"),
        (lambda s: setattr(s, "raw", b"not json"), "bad_response"),
        (lambda s: setattr(s, "reply", {"choices": []}), "bad_response"),
        (lambda s: setattr(s, "reply", Stub.ok(model="other-model")), "model_mismatch"),
        (lambda s: setattr(s, "raw", b"x" * (upstream.MAX_RESPONSE_BYTES + 10)), "bad_response"),
    ],
)
def test_error_categories(gate: str, stub: Stub, setup, category: str) -> None:
    setup(stub)
    status, body = _post(gate)
    assert (status, body) == (502, {"error": category})
    assert len(stub.requests) == 1


def test_reasoning_content_is_never_the_text(gate: str, stub: Stub) -> None:
    stub.reply = Stub.ok(choices=[{"message": {"reasoning_content": "thoughts"}, "finish_reason": "stop"}])
    assert _post(gate) == (502, {"error": "bad_response"})


def test_timeout_is_a_total_deadline(tmp_path: Path, stub: Stub) -> None:
    g, url = _start(tmp_path, KHG_TIMEOUT_SECONDS="1")
    stub.delay = 3.0
    started = time.monotonic()
    assert _post(url) == (502, {"error": "timeout"})
    assert time.monotonic() - started < 2.5
    g.shutdown()
    g.server_close()


def test_slow_resolution_ends_as_timeout(tmp_path: Path, stub: Stub) -> None:
    def slow(host: str, port: int) -> list[str]:
        time.sleep(1.3)
        return [PRIVATE]

    g, url = _start(tmp_path, resolver=slow, KHG_TIMEOUT_SECONDS="1")
    try:
        assert _post(url) == (502, {"error": "timeout"})
        assert stub.requests == []
    finally:
        g.shutdown()
        g.server_close()


@pytest.mark.parametrize("key", ["abc\ndef", "abc\rdef", "abc def", "k\u00e9y", "a\x00b"])
def test_key_with_unprintable_characters_is_refused(tmp_path: Path, key: str) -> None:
    env = _env(tmp_path)
    (tmp_path / "key").write_bytes(key.encode() + b"\n")
    with pytest.raises(SettingsError) as exc:
        from_env(env)
    assert key not in str(exc.value)


def test_header_value_error_is_a_fixed_category(tmp_path: Path, stub: Stub) -> None:
    import dataclasses

    g, url = _start(tmp_path)
    g.settings = dataclasses.replace(g.settings, api_key="bad\nkey-value")
    try:
        assert _post(url) == (502, {"error": "unreachable"})
        assert stub.requests == []
    finally:
        g.shutdown()
        g.server_close()


def test_unreachable(tmp_path: Path) -> None:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    g, url = _start(tmp_path, KHG_UPSTREAM_URL=f"http://127.0.0.1:{port}/x", resolver=None)
    g.resolver = lambda h, p: ["10.255.255.1"]
    g.settings = from_env(_env(tmp_path, KHG_UPSTREAM_URL=f"http://gw:{port}/x", KHG_TIMEOUT_SECONDS="1"))
    status, body = _post(url)
    assert status == 502
    assert body["error"] in ("unreachable", "timeout")
    g.shutdown()
    g.server_close()


def test_resolution_failure_is_unreachable(tmp_path: Path) -> None:
    def boom(host: str, port: int) -> list[str]:
        raise socket.gaierror("no such host")

    g, url = _start(tmp_path, resolver=boom)
    assert _post(url) == (502, {"error": "unreachable"})
    g.shutdown()
    g.server_close()


@pytest.mark.parametrize(
    "address",
    [
        "8.8.8.8",
        "1.1.1.1",
        "127.0.0.1",
        "::1",
        "169.254.169.254",
        "fe80::1",
        "0.0.0.0",
        "224.0.0.1",
        "::ffff:8.8.8.8",
        "172.32.0.1",
        "100.128.0.1",
    ],
)
def test_public_loopback_and_link_local_are_refused(tmp_path: Path, stub: Stub, address: str) -> None:
    g, url = _start(tmp_path, resolver=lambda h, p: [address])
    assert _post(url) == (502, {"error": "forbidden_destination"})
    assert stub.requests == []
    g.shutdown()
    g.server_close()


def test_one_public_address_among_private_ones_is_refused(tmp_path: Path, stub: Stub) -> None:
    g, url = _start(tmp_path, resolver=lambda h, p: [PRIVATE, "8.8.8.8"])
    assert _post(url) == (502, {"error": "forbidden_destination"})
    assert stub.requests == []
    g.shutdown()
    g.server_close()


@pytest.mark.parametrize(
    "address", ["10.1.2.3", "172.16.0.1", "172.31.255.255", "192.168.1.1", "100.64.0.1", "fd00::1"]
)
def test_private_destinations_are_allowed(address: str) -> None:
    assert upstream.allowed(address)


def test_redirect_is_not_followed(gate: str, stub: Stub) -> None:
    stub.status = 307
    stub.headers_out = {"Location": "http://127.0.0.1:1/elsewhere"}
    assert _post(gate) == (502, {"error": "upstream_status"})
    assert len(stub.requests) == 1


def test_proxy_variables_are_ignored(gate: str, stub: Stub, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    monkeypatch.setenv("NO_PROXY", "")
    assert _post(gate)[0] == 200
    assert len(stub.requests) == 1


def test_one_upstream_request_per_describe_even_on_failure(gate: str, stub: Stub) -> None:
    stub.status = 503
    _post(gate)
    assert len(stub.requests) == 1


def test_logs_hold_no_key_image_prompt_or_answer(
    tmp_path: Path, stub: Stub, caplog: pytest.LogCaptureFixture
) -> None:
    g, url = _start(tmp_path, KHG_PROMPT="unique-prompt-marker")
    with caplog.at_level(logging.DEBUG):
        assert _post(url)[0] == 200
        stub.status = 500
        assert _post(url)[0] == 502
        _post(url, token="bad" * 20)
    g.shutdown()
    g.server_close()
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "describe status=200" in logged and "category=upstream_status" in logged
    for secret in (KEY, TOKEN, base64.b64encode(PNG).decode(), "unique-prompt-marker", "A box labelled"):
        assert secret not in logged


def test_settings_validation(tmp_path: Path) -> None:
    (tmp_path / "short").write_text("x" * 31)
    for over in (
        {"KHG_UPSTREAM_URL": "ftp://x/y"},
        {"KHG_UPSTREAM_URL": "http://user:pw@x/y"},
        {"KHG_MODEL": ""},
        {"KHG_TOKEN_FILE": str(tmp_path / "short")},
        {"KHG_API_KEY_FILE": str(tmp_path / "missing")},
        {"KHG_REASONING_EFFORT": "max"},
        {"KHG_PORT": "x"},
    ):
        with pytest.raises(SettingsError):
            from_env(_env(tmp_path, **over))
    s = from_env(_env(tmp_path, KHG_RESPONSE_MODEL=""))
    assert (s.response_model, s.timeout_seconds, s.max_output_tokens, s.port) == (
        "local-vlm",
        5.0,
        1024,
        8091,
    )
    assert KEY not in repr(s)


def test_cli_registers_vlm_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    from knowledge_hub.distribution import cli

    monkeypatch.setattr(server, "serve", lambda *a, **k: 7)
    assert cli.main(["vlm-gate"]) == 7


def test_stalled_body_does_not_block_later_requests(
    gate: str, stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "BODY_SECONDS", 0.3)
    host, port = gate.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=5) as c:
        c.sendall(
            f"POST /v1/describe HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\n"
            "Content-Type: image/png\r\nContent-Length: 1000\r\n\r\nabc".encode()
        )
        time.sleep(0.1)  # let the server take the lock
        assert _post(gate)[0] == 429  # the stalled request holds the lock for now
        assert c.recv(100).startswith(b"HTTP/1.0 408")
    assert _post(gate)[0] == 200


def test_idle_connection_is_closed(tmp_path: Path, stub: Stub, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server._Handler, "timeout", 0.2)
    g, url = _start(tmp_path)
    try:
        host, port = url.removeprefix("http://").split(":")
        with socket.create_connection((host, int(port)), timeout=5) as c:
            assert c.recv(10) == b""
    finally:
        g.shutdown()
        g.server_close()


def test_early_answers_read_the_body_first(gate: str, stub: Stub) -> None:
    host, port = gate.removeprefix("http://").split(":")
    for token, ctype, want in ((None, "image/png", b"401"), (TOKEN, "text/plain", b"415")):
        auth = f"Authorization: Bearer {token}\r\n" if token else ""
        body = PNG * 1000
        with socket.create_connection((host, int(port)), timeout=5) as c:
            c.sendall(
                f"POST /v1/describe HTTP/1.1\r\nHost: x\r\n{auth}Content-Type: {ctype}\r\n"
                f"Content-Length: {len(body)}\r\n\r\n".encode() + body
            )
            c.shutdown(socket.SHUT_WR)
            data = b""
            while chunk := c.recv(1000):  # a reset instead of the answer would raise here
                data += chunk
        assert data.startswith(b"HTTP/1.0 " + want)
    assert stub.requests == []
