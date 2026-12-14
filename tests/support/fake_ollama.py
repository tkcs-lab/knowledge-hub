"""A fake Ollama for the external embedding CI job (stdlib only).

usage: fake_ollama.py PORT [--down-file PATH]
`GET /api/tags` lists bge-m3, `POST /api/embed` answers one deterministic 1024-float vector per input
(503 while the down file exists), `POST /api/pull` answers success. Each request path is logged to stdout.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIM = 1024
MODEL = "bge-m3:latest"


def vector(text: str) -> list[float]:
    """1024 deterministic floats in [-1, 1) derived from the SHA-256 of the text."""
    out: list[float] = []
    counter = 0
    while len(out) < DIM:
        block = hashlib.sha256(f"{counter}:{text}".encode()).digest()
        out.extend(v / 2**31 - 1.0 for v in struct.unpack(">8I", block))
        counter += 1
    return out[:DIM]


def make_handler(down_file: str | None) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                parsed = json.loads(raw or b"{}")
            except ValueError:
                return {}
            return parsed if isinstance(parsed, dict) else {}

        def do_GET(self) -> None:  # noqa: N802
            print(f"GET {self.path}", flush=True)
            if self.path == "/api/tags":
                self._send(200, {"models": [{"name": MODEL}]})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            print(f"POST {self.path}", flush=True)
            body = self._body()
            if self.path == "/api/embed":
                if down_file and os.path.exists(down_file):
                    self._send(503, {"error": "down"})
                    return
                inputs = body.get("input", [])
                if isinstance(inputs, str):
                    inputs = [inputs]
                self._send(200, {"embeddings": [vector(str(t)) for t in inputs]})
            elif self.path == "/api/pull":
                self._send(200, {"status": "success"})
            else:
                self._send(404, {"error": "not found"})

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

    return Handler


def serve(port: int, down_file: str | None = None) -> ThreadingHTTPServer:
    """Bind on all interfaces and return the server; the caller runs ``serve_forever``."""
    return ThreadingHTTPServer(("0.0.0.0", port), make_handler(down_file))  # noqa: S104


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    parser.add_argument("--down-file", default=None)
    args = parser.parse_args(argv)
    server = serve(args.port, args.down_file)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
