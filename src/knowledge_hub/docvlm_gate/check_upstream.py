"""Check the second hop behind a router (plan 163, 3.10).

Started as ``python -m knowledge_hub.docvlm_gate.check_upstream``.

Run from the gate's network with ``--endpoint`` (the https address of the TLS proxy on the model machine) and
``--ca-file`` (its private authority). Three things must hold: plain text at the address is not served, the
certificate verifies against the named authority for the endpoint's name, and a request without a key is
refused.
It sends no page and no key, and prints one code: ``ok`` (exit 0) or the first failed check (exit 1).
"""

from __future__ import annotations

import argparse
import socket
import ssl
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlsplit

from knowledge_hub.docvlm_gate import upstream
from knowledge_hub.docvlm_gate.settings import CHAT_SUFFIX, address_allowed

SECONDS = 5.0
# the plain text step: a TLS server that stays silent to plain text must leave the budget to the TLS steps
PLAIN_SECONDS = 0.5
READ_BYTES = 4096


class CheckFailed(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _status(data: bytes) -> int | None:
    """The status of an HTTP answer's first line, or None when the bytes are not an HTTP answer."""
    line = data.split(b"\r\n", 1)[0].split(b" ")
    if len(line) < 2 or not line[0].startswith(b"HTTP/") or not line[1].isdigit():
        return None
    return int(line[1])


def _exchange(sock: socket.socket, request: bytes, deadline: float) -> bytes:
    """Send the request and read the first line; every socket operation gets only what is left of the
    deadline, so a peer that sends a byte at a time cannot stretch the check (fix-9 H)."""
    sock.settimeout(_left(deadline))
    sock.sendall(request)
    data = b""
    while b"\r\n" not in data and len(data) < READ_BYTES:
        sock.settimeout(_left(deadline))
        chunk = sock.recv(READ_BYTES)
        if not chunk:
            break
        data += chunk
    return data


def _request(path: str, host_header: str) -> bytes:
    lines = [f"GET {path} HTTP/1.1", f"Host: {host_header}", "Accept: application/json", "Connection: close"]
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")


def check(
    endpoint: str, ca_file: str, resolver: upstream.Resolver = upstream.resolve, seconds: float = SECONDS
) -> str:
    """Run the three checks; answers ``ok`` or the code of the first that failed. ``seconds`` bounds all of
    them together (each socket operation gets what is left, at most ``SECONDS``): the gate runs this check
    inside its readiness answer and before every page, so it must end before the caller's own limit."""
    try:
        _check(endpoint, ca_file, resolver, time.monotonic() + seconds)
    except CheckFailed as exc:
        return exc.code
    return "ok"


def _left(deadline: float) -> float:
    left = min(SECONDS, deadline - time.monotonic())
    if left <= 0:
        raise CheckFailed("unreachable")  # the budget is spent: nothing was verified
    return left


def _check(endpoint: str, ca_file: str, resolver: upstream.Resolver, deadline: float) -> None:
    parts = urlsplit(endpoint)
    if parts.scheme == "http":
        raise CheckFailed("plaintext_route")
    if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc or parts.query or "?" in endpoint:
        raise CheckFailed("invalid_endpoint")
    try:
        port = parts.port or 443
    except ValueError as exc:
        raise CheckFailed("invalid_endpoint") from exc
    if not ca_file or not Path(ca_file).is_file():
        raise CheckFailed("ca_missing")
    try:
        context = upstream.tls_context(ca_file)
    except (ssl.SSLError, OSError, ValueError) as exc:
        raise CheckFailed("ca_invalid") from exc
    host = parts.hostname
    try:
        addresses = resolver(host, port)
    except (OSError, UnicodeError) as exc:
        raise CheckFailed("unreachable") from exc
    if not addresses:
        raise CheckFailed("unreachable")
    if len(set(addresses)) != 1:
        raise CheckFailed("address_ambiguous")
    address = addresses[0]
    if not address_allowed(address, False):
        raise CheckFailed("forbidden_destination")
    path = parts.path or "/"
    if path.endswith(CHAT_SUFFIX):
        path = path[: -len(CHAT_SUFFIX)] + "/models"
    name = f"[{host}]" if ":" in host else host
    host_header = name if port == 443 else f"{name}:{port}"
    request = _request(path, host_header)

    # 1. plain text at the address: any HTTP answer but 400 (a TLS server's answer to plain text) is served
    try:
        sock = socket.create_connection((address, port), timeout=_left(deadline))
    except OSError as exc:
        raise CheckFailed("unreachable") from exc
    with sock:
        try:
            plain = _exchange(sock, request, min(deadline, time.monotonic() + PLAIN_SECONDS))
        except (OSError, CheckFailed):  # reset, closed or silent within its share: plain text is not served
            plain = b""
    status = _status(plain)
    if status is not None and status != 400:
        raise CheckFailed("plaintext_served")

    # 2. the certificate verifies against the named authority, for the endpoint's name
    # 3. a request without a key is refused
    try:
        raw = socket.create_connection((address, port), timeout=_left(deadline))
    except OSError as exc:
        raise CheckFailed("unreachable") from exc
    with raw:
        try:
            raw.settimeout(_left(deadline))
            tls = context.wrap_socket(raw, server_hostname=host)
        except (ssl.SSLError, ssl.CertificateError, ValueError) as exc:
            raise CheckFailed("tls_unverified") from exc  # only a TLS or certificate failure is one
        except OSError as exc:
            raise CheckFailed("unreachable") from exc  # a timeout or a reset in the handshake proves nothing
        with tls:
            try:
                answer = _exchange(tls, request, deadline)
            except OSError as exc:
                raise CheckFailed("unreachable") from exc
    if _status(answer) not in (401, 403):
        raise CheckFailed("key_not_required")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m knowledge_hub.docvlm_gate.check_upstream")
    parser.add_argument("--endpoint", required=True, help="https address of the second hop")
    parser.add_argument("--ca-file", required=True, help="the private authority of the second hop")
    args = parser.parse_args(argv)
    code = check(args.endpoint, args.ca_file)
    print(code)
    return 0 if code == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
