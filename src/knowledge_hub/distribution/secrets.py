"""Generated secrets (plan 112, 3.4): the formats of ``kh distribution gen-secret <kind>``."""

from __future__ import annotations

import secrets

KINDS = ("password", "hex32", "token", "garage-key-id", "garage-secret")


def generate(kind: str) -> str:
    if kind == "password":
        return secrets.token_urlsafe(32)
    if kind in ("hex32", "token", "garage-secret"):
        return secrets.token_hex(32)
    if kind == "garage-key-id":
        return "GK" + secrets.token_hex(12)
    raise ValueError(f"gen-secret: unknown kind {kind}")
