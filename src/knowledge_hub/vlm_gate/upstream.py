"""The one upstream request of a describe call (plan 130, 3.2).

The destination is resolved once and must be private; the connection goes to that address while the
host name stays in ``Host`` and in TLS. No redirect, no proxy variable, one attempt, one deadline.
"""

from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import socket
import ssl
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from knowledge_hub.vlm_gate.settings import Settings

MAX_RESPONSE_BYTES = 1024 * 1024

ALLOWED_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")
)

Resolver = Callable[[str, int], list[str]]


class UpstreamError(Exception):
    """A describe call failed; ``category`` is the one the gate reports."""

    def __init__(self, category: str) -> None:
        super().__init__(category)
        self.category = category


def resolve(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(i[4][0]) for i in infos))


def allowed(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        return False
    return any(ip in net for net in ALLOWED_NETWORKS if net.version == ip.version)


def destination(host: str, port: int, resolver: Resolver) -> str:
    """Resolve once; every address must be private, else the destination is refused."""
    try:
        addresses = resolver(host, port)
    except OSError as exc:
        raise UpstreamError("unreachable") from exc
    if not addresses:
        raise UpstreamError("unreachable")
    if not all(allowed(a) for a in addresses):
        raise UpstreamError("forbidden_destination")
    return addresses[0]


class _Deadline:
    def __init__(self, seconds: float) -> None:
        self.end = time.monotonic() + seconds

    def left(self) -> float:
        left = self.end - time.monotonic()
        if left <= 0:
            raise TimeoutError("deadline")
        return left


def _connection(
    scheme: str, host: str, port: int, address: str, deadline: _Deadline
) -> http.client.HTTPConnection:
    class Pinned(http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection):  # type: ignore[misc]
        def connect(self) -> None:
            sock = socket.create_connection((address, port), timeout=deadline.left())
            if scheme == "https":
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            self.sock = sock
            self.kept = sock

        def close(self) -> None:
            # getresponse() closes the connection of a "Connection: close" answer before the body is
            # read; the socket stays open until describe() is done, so the deadline can still be set.
            if not self.hold:
                super().close()

    Pinned.hold = True  # type: ignore[attr-defined]

    return Pinned(host, port, timeout=deadline.left())


def request_body(settings: Settings, png: bytes) -> bytes:
    url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    body: dict[str, Any] = {
        "model": settings.model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": url}},
                    {"type": "text", "text": settings.prompt},
                ],
            }
        ],
        "max_tokens": settings.max_output_tokens,
        "temperature": 0,
        "reasoning_effort": settings.reasoning_effort,
        "stream": False,
    }
    return json.dumps(body, separators=(",", ":")).encode("utf-8")


def _answer(settings: Settings, raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw)
        choice = data["choices"][0]
        text = choice["message"]["content"]
        finish = choice["finish_reason"]
        model = data["model"]
        usage = data["usage"]
        prompt_tokens = usage["prompt_tokens"]
        completion_tokens = usage["completion_tokens"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise UpstreamError("bad_response") from exc
    ints = all(isinstance(v, int) and not isinstance(v, bool) for v in (prompt_tokens, completion_tokens))
    if not isinstance(text, str) or not isinstance(finish, str) or not isinstance(model, str) or not ints:
        raise UpstreamError("bad_response")
    if model != settings.response_model:
        raise UpstreamError("model_mismatch")
    return {
        "text": text,
        "finish_reason": finish,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "model": model,
    }


def describe(settings: Settings, png: bytes, resolver: Resolver = resolve) -> dict[str, Any]:
    """One request to the upstream; raises ``UpstreamError`` with the category on any failure."""
    deadline = _Deadline(settings.timeout_seconds)
    parts = urlsplit(settings.upstream_url)
    host = parts.hostname or ""
    scheme = parts.scheme
    port = parts.port or (443 if scheme == "https" else 80)
    address = destination(host, port, resolver)
    try:
        deadline.left()  # name resolution has no deadline of its own
    except TimeoutError as exc:
        raise UpstreamError("timeout") from exc
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    host_header = host if port == (443 if scheme == "https" else 80) else f"{host}:{port}"
    if ":" in host:
        host_header = f"[{host}]" + host_header[len(host) :]
    headers = {
        "Host": host_header,
        "Authorization": f"Bearer {settings.api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Connection": "close",
    }
    conn: http.client.HTTPConnection | None = None
    try:
        try:
            conn = _connection(scheme, host, port, address, deadline)
            conn.request("POST", target, body=request_body(settings, png), headers=headers)
            conn.kept.settimeout(deadline.left())  # type: ignore[attr-defined]
            resp = conn.getresponse()
            chunks: list[bytes] = []
            size = 0
            while True:
                conn.kept.settimeout(deadline.left())  # type: ignore[attr-defined]
                chunk = resp.read1(65536)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise UpstreamError("bad_response")
                chunks.append(chunk)
        except UpstreamError:
            raise
        except TimeoutError as exc:
            raise UpstreamError("timeout") from exc
        except ValueError:
            # a header value the HTTP library refuses; its message holds the value, so it is dropped
            raise UpstreamError("unreachable") from None
        except (OSError, http.client.HTTPException) as exc:
            raise UpstreamError("unreachable") from exc
        if not 200 <= resp.status < 300:
            raise UpstreamError("upstream_status")
        return _answer(settings, b"".join(chunks))
    finally:
        if conn is not None:
            conn.hold = False  # type: ignore[attr-defined]
            conn.close()
