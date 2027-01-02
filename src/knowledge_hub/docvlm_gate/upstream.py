"""The one upstream request of a page call, and the model list of the readiness check (plan 163, 3.10).

The endpoint's name is resolved once per call and must give exactly one allowed address, the same address
as the first resolution of this process; the connection goes to that address while the host name stays in
``Host`` and in TLS, verified against the pinned authority only. No redirect, no proxy variable, one attempt,
one deadline. A failure before the endpoint was contacted is ``contacted=False`` (the gate answers 503),
every later one ``contacted=True`` (424).
Upstream text never leaves this module: every failure is a fixed category.

With a router the gate also checks the router's second hop (p32b): the address and authority of
``converter.enhancement.upstream`` reach the gate as ``KHD_UPSTREAM_ENDPOINT`` and ``KHD_UPSTREAM_CA_FILE``,
and ``check_upstream`` must answer ``ok`` (TLS against that authority, a request without a key refused, no
plain text). Both values are part of the configuration hash. The check runs on every readiness call (not
ready with ``upstream_<code>``) **and before every page** (the page is refused with 503 ``upstream_<code>``
before any byte of it leaves, fix-6 IR03): an earlier passed readiness or conformance probe never lets a page
through a second hop that fails now. The check talks to the TLS proxy in front of the runtime, never to the
runtime, so a busy single-threaded runtime does not slow it.

Time limits, from the inside out: the readiness answer ends within ``READY_SECONDS`` (4 s; the second hop gets
at most ``HOP_SECONDS`` of it), below the converter's 5 s limit for relaying it, so a slow second hop is
reported as the gate's own code with the configuration hash instead of the converter's ``gate_unreachable``
without one. A page gets ``HOP_SECONDS`` for the check, then ``KHD_TIMEOUT_SECONDS`` for the one request.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import socket
import ssl
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from knowledge_hub.docvlm_gate.settings import Settings, address_allowed, literal_address, loopback_ok

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
READY_SECONDS = 4.0  # the whole readiness answer; the converter relays it with a limit of 5 s
# the page header that names the configuration hash the hub approved for the run (fix-9 G)
CONFIGURATION_HEADER = "X-KH-Configuration-Hash"
HOP_SECONDS = 2.5  # the check of the router's second hop, in a readiness answer and before a page
FINISH_REASONS = frozenset({"stop", "length"})
BIFROST_PASSTHROUGH = "x-bf-passthrough-extra-params"
ANSWER_ID = "chatcmpl-kh-docvlm-gate"
UPSTREAM_ENDPOINT_ENV = "KHD_UPSTREAM_ENDPOINT"
UPSTREAM_CA_ENV = "KHD_UPSTREAM_CA_FILE"

Resolver = Callable[[str, int], list[str]]


class UpstreamError(Exception):
    """A call failed; ``category`` is what the gate reports, ``contacted`` whether the endpoint was met."""

    def __init__(self, category: str, contacted: bool) -> None:
        super().__init__(category)
        self.category = category
        self.contacted = contacted


def resolve(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(i[4][0]) for i in infos))


class Pin:
    """The endpoint's address as first resolved by this process; any other address later is refused."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.address: str | None = None

    def check(self, address: str) -> None:
        with self._lock:
            if self.address is None:
                self.address = address
            elif self.address != address:
                raise UpstreamError("address_changed", False)


def destination(settings: Settings, resolver: Resolver, pin: Pin) -> str:
    """Resolve once: exactly one address, allowed, and the pinned one; nothing is contacted otherwise."""
    try:
        addresses = resolver(settings.host, settings.port_number)
    except (OSError, UnicodeError) as exc:
        raise UpstreamError("unreachable", False) from exc
    if not addresses:
        raise UpstreamError("unreachable", False)
    if len(set(addresses)) != 1:
        raise UpstreamError("address_ambiguous", False)
    address = addresses[0]
    if not address_allowed(address, loopback_ok(settings.host, settings.same_host)):
        raise UpstreamError("forbidden_destination", False)
    literal = literal_address(settings.host)
    if literal is not None and literal_address(address) != literal:
        raise UpstreamError("forbidden_destination", False)  # an address names only itself
    pin.check(address)
    return address


def tls_context(ca_file: str) -> ssl.SSLContext:
    """Only the pinned authority is trusted; the host name and the validity period are checked."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_verify_locations(cafile=ca_file)
    return context


def second_hop(settings: Settings, environ: Mapping[str, str] | None = None) -> dict[str, str] | None:
    """The router's second hop as the gate was given it: ``{endpoint, ca_file, ca_sha256}``; None without a
    router. With a router and no endpoint, ``endpoint`` is empty (the readiness check then fails)."""
    if settings.router == "none":
        return None
    env = os.environ if environ is None else environ
    ca_file = env.get(UPSTREAM_CA_ENV, "")
    try:
        ca_sha256 = hashlib.sha256(Path(ca_file).read_bytes()).hexdigest() if ca_file else ""
    except OSError:
        ca_sha256 = ""
    return {"endpoint": env.get(UPSTREAM_ENDPOINT_ENV, ""), "ca_file": ca_file, "ca_sha256": ca_sha256}


def configuration_hash(settings: Settings, address: str, environ: Mapping[str, str] | None = None) -> str:
    """SHA-256 over address, resolved address, SHA-256 of the key, model, router and the gate's settings, and
    with a router the address and the authority's SHA-256 of its second hop."""
    value: dict[str, Any] = {
        "endpoint": settings.endpoint,
        "resolved_address": address,
        "key_sha256": settings.key_sha256,
        "model": settings.model,
        "router": settings.router,
        "router_provider": settings.router_provider,
        "gate": {
            "ca_sha256": settings.ca_sha256,
            "same_host": settings.same_host,
            "prompt_hashes": sorted(settings.prompt_hashes),
            "timeout_seconds": settings.timeout_seconds,
            "max_image_bytes": settings.max_image_bytes,
            "concurrency": settings.concurrency,
        },
    }
    hop = second_hop(settings, environ)
    if hop is not None:
        value["upstream"] = {"endpoint": hop["endpoint"], "ca_sha256": hop["ca_sha256"]}
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class _Deadline:
    def __init__(self, seconds: float) -> None:
        self.end = time.monotonic() + seconds

    def left(self) -> float:
        left = self.end - time.monotonic()
        if left <= 0:
            raise TimeoutError("deadline")
        return left


class _Held(http.client.HTTPConnection):
    """A connection over a socket opened by the gate; it is closed only when the call is done.

    ``getresponse()`` closes the connection of a ``Connection: close`` answer before its body is read; the
    socket stays open, so the deadline can still be set on it.
    """

    hold = True

    def connect(self) -> None:  # never opens a connection of its own
        raise OSError("no connection")

    def close(self) -> None:
        if not self.hold:
            super().close()


def _host_header(host: str, port: int, scheme: str) -> str:
    name = f"[{host}]" if ":" in host else host
    return name if port == (443 if scheme == "https" else 80) else f"{name}:{port}"


def exchange(
    settings: Settings,
    method: str,
    path: str,
    body: bytes | None,
    headers: dict[str, str],
    seconds: float,
    resolver: Resolver,
    pin: Pin,
) -> tuple[int, bytes]:
    """One request to the endpoint; answers (status, body) or raises ``UpstreamError``."""
    deadline = _Deadline(seconds)
    address = destination(settings, resolver, pin)
    host, port, scheme = settings.host, settings.port_number, settings.scheme
    try:
        sock = socket.create_connection((address, port), timeout=deadline.left())
    except TimeoutError as exc:
        raise UpstreamError("timeout", False) from exc
    except OSError as exc:
        raise UpstreamError("unreachable", False) from exc
    conn: _Held | None = None
    try:
        context = None
        if scheme == "https":
            try:
                context = tls_context(settings.ca_file)
            except (OSError, ValueError) as exc:  # no pinned authority is a security failure, not absence
                raise UpstreamError("tls", True) from exc
        try:
            if context is not None:
                sock = context.wrap_socket(sock, server_hostname=host)
        except TimeoutError as exc:
            raise UpstreamError("timeout", True) from exc
        except (ssl.SSLError, ssl.CertificateError, ValueError) as exc:
            raise UpstreamError("tls", True) from exc  # only a TLS or certificate failure is a security one
        except OSError as exc:
            raise UpstreamError("unreachable", True) from exc  # a reset in the handshake: the runtime is away
        try:
            conn = _Held(host, port, timeout=deadline.left())
            conn.sock = sock
            all_headers = {
                "Host": _host_header(host, port, scheme),
                "Authorization": f"Bearer {settings.api_key}",
                "Accept": "application/json",
                "Accept-Encoding": "identity",
                "Connection": "close",
                **headers,
            }
            conn.request(method, path, body=body, headers=all_headers)
            sock.settimeout(deadline.left())
            resp = conn.getresponse()
            chunks: list[bytes] = []
            size = 0
            while True:
                sock.settimeout(deadline.left())
                chunk = resp.read1(65536)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise UpstreamError("bad_response", True)
                chunks.append(chunk)
            declared = resp.getheader("Content-Length")
            if declared is not None and (not declared.isdigit() or int(declared) != size):
                raise UpstreamError("cut", True)
        except UpstreamError:
            raise
        except TimeoutError as exc:
            raise UpstreamError("timeout", True) from exc
        except http.client.IncompleteRead:
            raise UpstreamError("cut", True) from None
        except ValueError:
            # a header value the HTTP library refuses; its message holds the value, so it is dropped
            raise UpstreamError("bad_response", True) from None
        except (OSError, http.client.HTTPException):
            raise UpstreamError("unreachable", True) from None
        return resp.status, b"".join(chunks)
    finally:
        if conn is not None:
            conn.hold = False
            conn.close()
        sock.close()


def request_body(settings: Settings, page: dict[str, Any]) -> bytes:
    """The request is rebuilt from the checked page call; nothing of the caller's body is forwarded as is."""
    url = "data:image/png;base64," + base64.b64encode(page["png"]).decode("ascii")
    parts = {
        "image_url": {"type": "image_url", "image_url": {"url": url}},
        "text": {"type": "text", "text": page["prompt"]},
    }
    body: dict[str, Any] = {
        "model": settings.model,
        "messages": [{"role": "user", "content": [parts[kind] for kind in page["order"]]}],
        "stream": False,
    }
    body.update(page["params"])
    if settings.router == "bifrost":
        body["fallbacks"] = []
    return json.dumps(body, separators=(",", ":")).encode("utf-8")


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _check_routing(settings: Settings, data: dict[str, Any]) -> None:
    """Bifrost: routing information must be present, name no fallback and only the configured provider."""
    extra = data.get("extra_fields")
    info = extra.get("routing_info") if isinstance(extra, dict) else None
    if not isinstance(info, dict):
        raise UpstreamError("routing_missing", True)
    if info.get("is_fallback", False) is not False:  # an absent flag is false (omitted when false)
        raise UpstreamError("routing_fallback", True)
    providers = [p for p in (info.get("provider"), extra.get("provider")) if p is not None]
    if not providers:
        raise UpstreamError("routing_missing", True)
    if any(p != settings.router_provider for p in providers):
        raise UpstreamError("routing_provider", True)


def answer(settings: Settings, raw: bytes) -> dict[str, Any]:
    """Check the endpoint's answer and rebuild it; only the generated text and fixed fields go back."""
    try:
        data = json.loads(raw)
        model = data["model"]
        choices = data["choices"]
        message = choices[0]["message"]
        text = message["content"]
        refusal = message.get("refusal")
        finish = choices[0]["finish_reason"]
        usage = data["usage"]
        prompt_tokens = usage["prompt_tokens"]
        completion_tokens = usage["completion_tokens"]
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise UpstreamError("bad_response", True) from None  # the parser's message may quote the answer
    if not isinstance(data, dict) or not isinstance(choices, list) or len(choices) != 1:
        raise UpstreamError("bad_response", True)
    if model != settings.model:
        raise UpstreamError("model_mismatch", True)
    if settings.router == "bifrost":
        _check_routing(settings, data)
    if refusal not in (None, ""):
        raise UpstreamError("refused", True)
    if not isinstance(text, str) or finish not in FINISH_REASONS:
        raise UpstreamError("bad_response", True)
    if not _is_count(prompt_tokens) or not _is_count(completion_tokens):
        raise UpstreamError("bad_response", True)
    # ``id`` and ``created`` are fixed by the gate (the upstream's are not passed on): Docling's API engine
    # refuses an answer without them, and then every page fails as an inference error (p32b)
    return {
        "id": ANSWER_ID,
        "object": "chat.completion",
        "created": int(time.time()),
        "model": settings.model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": finish}],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def require_second_hop(
    settings: Settings, resolver: Resolver, environ: Mapping[str, str] | None = None,
    seconds: float = HOP_SECONDS,
) -> None:
    """With a router: raise ``UpstreamError("upstream_<code>", contacted=False)`` unless its second hop passes
    the check now. Without a router there is no second hop and nothing to check."""
    hop = second_hop(settings, environ)
    if hop is None:
        return
    code = check_second_hop(hop, resolver, seconds)
    if code != "ok":
        raise UpstreamError(f"upstream_{code}"[:64], False)


def complete(
    settings: Settings, page: dict[str, Any], resolver: Resolver, pin: Pin,
    environ: Mapping[str, str] | None = None, approved: str | None = None,
) -> dict[str, Any]:
    """One page call; raises ``UpstreamError`` with the category on any failure. The route's security is
    checked for this very page first: the endpoint's address (``destination``, inside ``exchange``) and,
    with a router, its second hop; a failure sends nothing.

    ``approved`` is the configuration hash the hub approved for the run (the page's
    ``CONFIGURATION_HEADER``): a page whose hash differs from the gate's own now is refused with
    ``configuration_changed`` before any contact (fix-9 G). A run in flight may keep its hash while a
    readiness answer is missing; it never keeps it over a real change of the gate's configuration."""
    if approved is not None:
        if configuration_hash(settings, destination(settings, resolver, pin), environ) != approved:
            raise UpstreamError("configuration_changed", False)
    require_second_hop(settings, resolver, environ)
    headers = {"Content-Type": "application/json"}
    if settings.router == "bifrost":
        headers[BIFROST_PASSTHROUGH] = "true"
    status, raw = exchange(
        settings,
        "POST",
        settings.chat_path,
        request_body(settings, page),
        headers,
        settings.timeout_seconds,
        resolver,
        pin,
    )
    if not 200 <= status < 300:
        raise UpstreamError("upstream_status", True)
    return answer(settings, raw)


def check_second_hop(hop: dict[str, str], resolver: Resolver = resolve, seconds: float = HOP_SECONDS) -> str:
    """``ok`` or the code of ``check_upstream`` for the router's second hop; ``not_named`` without one."""
    from knowledge_hub.docvlm_gate import check_upstream  # it imports this module

    if not hop["endpoint"]:
        return "not_named"
    return check_upstream.check(hop["endpoint"], hop["ca_file"], resolver, seconds)


def ready(
    settings: Settings, resolver: Resolver, pin: Pin, environ: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """Ask the endpoint's model list with a short limit: {ready, reason, configuration_hash}. With a router,
    its second hop is checked first; a failed check is ``upstream_<code>`` and asks nothing of the router.
    The whole answer ends within ``READY_SECONDS``."""
    started = time.monotonic()
    try:
        address = destination(settings, resolver, pin)
    except UpstreamError as exc:
        return {"ready": False, "reason": exc.category, "configuration_hash": None}
    digest = configuration_hash(settings, address, environ)
    hop = second_hop(settings, environ)
    if hop is not None:
        code = check_second_hop(hop, resolver, HOP_SECONDS)
        if code != "ok":
            return {"ready": False, "reason": f"upstream_{code}"[:64], "configuration_hash": digest}
    left = READY_SECONDS - (time.monotonic() - started)
    if left < 0.1:  # resolution and the second hop spent the budget: the runtime is not asked now
        return {"ready": False, "reason": "timeout", "configuration_hash": digest}
    try:
        status, raw = exchange(
            settings,
            "GET",
            settings.models_path,
            None,
            {},
            min(left, settings.timeout_seconds),
            lambda h, p: [address],
            pin,
        )
    except UpstreamError as exc:
        return {"ready": False, "reason": exc.category, "configuration_hash": digest}
    if not 200 <= status < 300:
        return {"ready": False, "reason": "upstream_status", "configuration_hash": digest}
    try:
        ids = [item["id"] for item in json.loads(raw)["data"]]
    except (ValueError, KeyError, TypeError):
        return {"ready": False, "reason": "bad_response", "configuration_hash": digest}
    if settings.model not in ids:
        return {"ready": False, "reason": "model_missing", "configuration_hash": digest}
    return {"ready": True, "reason": "ok", "configuration_hash": digest}
