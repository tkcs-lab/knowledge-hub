"""CSRF protection of the browser application's writes (plan 115, 3.6)."""

from __future__ import annotations

import hashlib
import hmac
from typing import Any
from urllib.parse import urlsplit

from starlette.requests import Request
from starlette.responses import JSONResponse

from knowledge_hub.web.people import WebUser

HEADER = "X-KH-CSRF"
LOGOUT_PATH = "/auth/logout"


class CsrfError(Exception):
    """The write is refused: 403 ``{"error":"csrf"}``."""

    status_code = 403
    body = {"error": "csrf"}

    def response(self) -> JSONResponse:
        return JSONResponse(self.body, status_code=self.status_code, headers={"Cache-Control": "no-store"})


def csrf_token(key: bytes, iat: int, email: str) -> str:
    """HMAC-SHA256(session key, ``web-csrf|<iat>|<email>``) as hex."""
    return hmac.new(key, f"web-csrf|{iat}|{email}".encode(), hashlib.sha256).hexdigest()


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def check_write(request: Request, settings: Any, user: WebUser, *, key: bytes | None = None) -> None:
    """Raise ``CsrfError`` unless the POST comes from the application itself for this session."""
    public = settings.public_url
    if not public:
        raise CsrfError
    origin = request.headers.get("origin")
    if origin is None or origin.lower() != _origin(public):
        raise CsrfError
    if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
        raise CsrfError
    if request.url.path != LOGOUT_PATH:
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise CsrfError
    supplied = request.headers.get(HEADER)
    if not supplied:
        raise CsrfError
    secret = key if key is not None else settings.read_session_key()
    want = csrf_token(secret, user.iat, user.email)
    if not hmac.compare_digest(supplied.encode(), want.encode()):
        raise CsrfError
