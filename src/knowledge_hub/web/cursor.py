"""Keyset cursors of the Library list (plan 115, 3.7).

Token = base64url(HMAC-SHA256(key, ``web-list|<email>|<payload>``) + payload) without padding, payload =
compact JSON ``{"s": <sort>, "k": [<last sort value or null>, <last uuid>], "f": <sha256 of the filters>}``.
A token that fails the MAC, belongs to another person, sort or filter set, or does not decode is refused
with the one text ``cursor: invalid``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from typing import Any

from knowledge_hub.mcp.errors import KhError

_MAC_LEN = 32
INVALID = "cursor: invalid"


def _invalid() -> KhError:
    return KhError("bad_request", INVALID)


def filter_digest(filters: str) -> str:
    """SHA-256 hex of the canonical filter query string."""
    return hashlib.sha256(filters.encode()).hexdigest()


def _mac(key: bytes, email: str, payload: bytes) -> bytes:
    return hmac.new(key, b"web-list|" + email.encode() + b"|" + payload, hashlib.sha256).digest()


def encode_list_cursor(key: bytes, email: str, sort: str, last: Any, filters: str) -> str:
    """The token for the page after the row whose sort value is ``last`` (str or None) and uuid ``id``.

    ``last`` is the pair ``(sort value or None, uuid)`` of the last row on the page.
    """
    value, ident = last
    payload = json.dumps(
        {"s": sort, "k": [value, str(ident)], "f": filter_digest(filters)},
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    token = _mac(key, email, payload) + payload
    return base64.urlsafe_b64encode(token).decode().rstrip("=")


def decode_list_cursor(
    key: bytes, email: str, sort: str, filters: str, token: str
) -> tuple[Any, uuid.UUID]:
    """The ``(last sort value, last uuid)`` a token carries, or ``bad_request`` "cursor: invalid"."""
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    except (ValueError, TypeError):
        raise _invalid() from None
    if len(raw) <= _MAC_LEN:
        raise _invalid()
    mac, payload = raw[:_MAC_LEN], raw[_MAC_LEN:]
    if not hmac.compare_digest(mac, _mac(key, email, payload)):
        raise _invalid()
    try:
        data = json.loads(payload)
        s, k, f = data["s"], data["k"], data["f"]
        value, ident = k
        last_id = uuid.UUID(ident)
    except (ValueError, KeyError, TypeError):
        raise _invalid() from None
    if s != sort or f != filter_digest(filters):
        raise _invalid()
    if value is not None and not isinstance(value, str):
        raise _invalid()
    return value, last_id
