"""A fake model server and a small router stand-in for the enhancement checkpoint (plan 163, p32b).

Standard library only, synthetic answers only; it never runs in a deployment.

``serve`` is the model server: the two routes a model server needs, ``GET /v1/models`` and
``POST /v1/chat/completions``. The page answer is DocLang for the synthetic page, as docling-core 2.110
serializes it (a heading, a text and a table). The behaviour is read from the file ``mode`` in the state
directory at each request, so a running server can change it:

* ``normal`` (or no file): the full answer, ``finish_reason: stop``;
* ``slow``: the full answer after the seconds of the file ``slow_seconds`` (default 900), or as soon as the
  mode is changed to another one;
* ``cut``: the answer cut before the closing tag, ``finish_reason: length``;
* ``strip``: the answer without its special tokens, as ``skip_special_tokens`` would leave it.

Every page request is counted in ``pages.log`` of the state directory before it is answered: one line with
the mode, never a byte of the request. With ``--key-file`` a request without that bearer key is refused (401);
the model machine of the checkpoint has no key check here, its TLS proxy has one. With ``--tls-cert`` and
``--tls-key`` it serves TLS itself: the checkpoint uses that as a model server without a key check.

``router`` is the stand-in of a router on the hub's machine (Bifrost in 3.10): it takes the gate's requests
with its own key, drops ``fallbacks``, forwards to one upstream over TLS verified against one authority with
the upstream's key, and adds the routing information the gate checks (``extra_fields.provider`` and
``extra_fields.routing_info``). Its page requests are counted in ``router.log``. These field names follow
the gate (p26) and are not verified against a real Bifrost.
"""

from __future__ import annotations

import argparse
import json
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

MAX_BODY = 64 * 1024 * 1024
SLOW_SECONDS = 900.0
MODES = ("normal", "slow", "cut", "strip")
CHAT = "/v1/chat/completions"
MODELS = "/v1/models"

# docling-core 2.110 DocLangDocSerializer of a synthetic page: a heading, a text and a table of 3 by 2
ANSWER = """<doclang version="0.11">
  <heading level="2">
    <location value="42"/>
    <location value="32"/>
    <location value="335"/>
    <location value="52"/>
    Synthetic quarterly figures
  </heading>
  <text>
    <location value="42"/>
    <location value="65"/>
    <location value="418"/>
    <location value="78"/>
    Plain text for the enhancement checkpoint.
  </text>
  <table>
    <location value="42"/>
    <location value="97"/>
    <location value="335"/>
    <location value="162"/>
    <ched/>
    Item
    <ched/>
    Amount
    <nl/>
    <fcel/>
    Alpha
    <fcel/>
    12
    <nl/>
    <fcel/>
    Beta
    <fcel/>
    34
    <nl/>
  </table>
</doclang>"""
CLOSE_TAG = "</doclang>"


def answer_text(mode: str) -> tuple[str, str]:
    """(text, finish_reason) of the page answer in ``mode``."""
    if mode == "cut":
        return ANSWER[: ANSWER.index("<table>")], "length"
    if mode == "strip":
        words = [w for line in ANSWER.splitlines()[1:-1] if not (w := line.strip()).startswith("<")]
        return "<doclang>" + " ".join(words) + CLOSE_TAG, "stop"
    return ANSWER, "stop"


def completion(model: str, mode: str) -> dict[str, Any]:
    text, finish = answer_text(mode)
    return {
        "id": "chatcmpl-fake",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 800, "completion_tokens": 120, "total_tokens": 920},
    }


def read_mode(state: Path) -> str:
    try:
        mode = (state / "mode").read_text(encoding="ascii").strip()
    except OSError:
        return "normal"
    return mode if mode in MODES else "normal"


def slow_seconds(state: Path) -> float:
    try:
        return float((state / "slow_seconds").read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return SLOW_SECONDS


_LOCK = threading.Lock()


def count(state: Path, name: str, line: str) -> None:
    with _LOCK, open(state / name, "a", encoding="ascii") as fh:
        fh.write(line + "\n")


def read_key(path: str | None) -> str | None:
    if not path:
        return None
    key = Path(path).read_text(encoding="ascii").strip()
    if not key:
        raise SystemExit(f"{path} is empty")
    return key


class _Handler(BaseHTTPRequestHandler):
    server_version = "fake-model/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # the method, path and status only
        sys.stderr.write(f"{self.command} {urlsplit(self.path).path} {args[1] if len(args) > 1 else ''}\n")

    def _send(self, status: int, value: dict[str, Any]) -> None:
        raw = json.dumps(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _authorized(self, key: str | None) -> bool:
        return key is None or self.headers.get("Authorization", "") == f"Bearer {key}"

    def _body(self) -> dict[str, Any] | None:
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) > MAX_BODY:
            return None
        try:
            value = json.loads(self.rfile.read(int(length)))
        except ValueError:
            return None
        return value if isinstance(value, dict) else None


class ModelHandler(_Handler):
    def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
        cfg = self.server.cfg  # type: ignore[attr-defined]
        if not self._authorized(cfg["key"]):
            self._send(401, {"error": {"message": "missing or wrong key"}})
        elif urlsplit(self.path).path == MODELS:
            self._send(200, {"object": "list", "data": [{"id": cfg["model"], "object": "model"}]})
        else:
            self._send(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:  # noqa: N802
        cfg = self.server.cfg  # type: ignore[attr-defined]
        if not self._authorized(cfg["key"]):
            self._send(401, {"error": {"message": "missing or wrong key"}})
            return
        if urlsplit(self.path).path != CHAT:
            self._send(404, {"error": {"message": "not found"}})
            return
        body = self._body()
        mode = read_mode(cfg["state"])
        count(cfg["state"], "pages.log", f"page mode={mode}")
        if body is None or body.get("model") != cfg["model"] or not isinstance(body.get("messages"), list):
            self._send(400, {"error": {"message": "bad request"}})
            return
        if mode == "slow":
            end = time.monotonic() + slow_seconds(cfg["state"])
            while time.monotonic() < end and read_mode(cfg["state"]) == "slow":
                time.sleep(0.5)
        self._send(200, completion(cfg["model"], mode))


class RouterHandler(_Handler):
    def _forward(self, method: str, path: str, body: bytes | None) -> tuple[int, bytes]:
        cfg = self.server.cfg  # type: ignore[attr-defined]
        url = cfg["upstream_base"] + path
        request = urllib.request.Request(url, data=body, method=method)  # noqa: S310 - https, checked at start
        request.add_header("Authorization", f"Bearer {cfg['upstream_key']}")
        request.add_header("Accept", "application/json")
        if body is not None:
            request.add_header("Content-Type", "application/json")
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=cfg["context"])
        )
        try:
            with opener.open(request, timeout=cfg["timeout"]) as resp:
                return resp.status, resp.read(MAX_BODY)
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, exc.read(MAX_BODY)

    def do_GET(self) -> None:  # noqa: N802
        cfg = self.server.cfg  # type: ignore[attr-defined]
        if not self._authorized(cfg["key"]):
            self._send(401, {"error": {"message": "missing or wrong virtual key"}})
            return
        if urlsplit(self.path).path != MODELS:
            self._send(404, {"error": {"message": "not found"}})
            return
        try:
            status, raw = self._forward("GET", "/models", None)
            value = json.loads(raw)
        except (OSError, ValueError):
            self._send(502, {"error": {"message": "upstream failed"}})
            return
        self._send(status, value if isinstance(value, dict) else {})

    def do_POST(self) -> None:  # noqa: N802
        cfg = self.server.cfg  # type: ignore[attr-defined]
        if not self._authorized(cfg["key"]):
            self._send(401, {"error": {"message": "missing or wrong virtual key"}})
            return
        if urlsplit(self.path).path != CHAT:
            self._send(404, {"error": {"message": "not found"}})
            return
        body = self._body()
        if body is None:
            self._send(400, {"error": {"message": "bad request"}})
            return
        count(cfg["state"], "router.log", "page")
        body.pop("fallbacks", None)
        try:
            status, raw = self._forward("POST", "/chat/completions", json.dumps(body).encode("utf-8"))
            value = json.loads(raw)
        except (OSError, ValueError):
            self._send(502, {"error": {"message": "upstream failed"}})
            return
        if not isinstance(value, dict):
            self._send(502, {"error": {"message": "upstream failed"}})
            return
        if status == 200:
            value["extra_fields"] = {
                "provider": cfg["provider"],
                "routing_info": {"provider": cfg["provider"], "is_fallback": False},
            }
        self._send(status, value)


def router_config(
    upstream: str, ca_file: str, upstream_key: str, provider: str, timeout: float
) -> dict[str, Any]:
    """The router's settings of its one upstream: https only, verified against ``ca_file`` and its names."""
    parts = urlsplit(upstream)
    if parts.scheme != "https" or not parts.path.endswith("/chat/completions"):
        raise SystemExit("--upstream must be an https chat completions URL")
    return {
        "upstream_base": upstream[: -len("/chat/completions")],
        "upstream_key": upstream_key,
        "context": ssl.create_default_context(cafile=ca_file),  # the one authority; names are checked
        "provider": provider,
        "timeout": timeout,
    }


def make_server(
    handler: type[_Handler], bind: str, port: int, cfg: dict[str, Any], tls: ssl.SSLContext | None = None
) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((bind, port), handler)
    server.daemon_threads = True
    server.cfg = cfg  # type: ignore[attr-defined]
    if tls is not None:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
    return server


def _serve(
    handler: type[_Handler], bind: str, port: int, cfg: dict[str, Any], tls: ssl.SSLContext | None
) -> None:
    server = make_server(handler, bind, port, cfg, tls)
    sys.stderr.write(f"{handler.__name__} on {bind}:{port}\n")
    server.serve_forever()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fake_model_server.py")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("serve", "router"):
        p = sub.add_parser(name)
        p.add_argument("--bind", default="127.0.0.1")
        p.add_argument("--port", type=int, required=True)
        p.add_argument("--model", required=True)
        p.add_argument("--state", type=Path, required=True, help="directory of mode and the logs")
        p.add_argument("--key-file", help="the bearer key a request must carry")
    serve = sub.choices["serve"]
    serve.add_argument("--tls-cert")
    serve.add_argument("--tls-key")
    router = sub.choices["router"]
    router.add_argument("--upstream", required=True, help="https chat completions URL of the second hop")
    router.add_argument("--upstream-ca", required=True, help="the authority of the second hop")
    router.add_argument("--upstream-key-file", required=True)
    router.add_argument("--provider", required=True)
    router.add_argument("--timeout", type=float, default=1800.0)
    args = parser.parse_args(argv)
    args.state.mkdir(parents=True, exist_ok=True)
    cfg: dict[str, Any] = {"model": args.model, "state": args.state, "key": read_key(args.key_file)}
    if args.command == "serve":
        tls = None
        if args.tls_cert or args.tls_key:
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(args.tls_cert, args.tls_key)
        _serve(ModelHandler, args.bind, args.port, cfg, tls)
        return 0
    if cfg["key"] is None:
        raise SystemExit("the router needs --key-file")
    cfg.update(
        router_config(
            args.upstream,
            args.upstream_ca,
            read_key(args.upstream_key_file) or "",
            args.provider,
            args.timeout,
        )
    )
    _serve(RouterHandler, args.bind, args.port, cfg, None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
