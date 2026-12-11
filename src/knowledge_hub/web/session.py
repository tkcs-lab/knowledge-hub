"""Browser sign-in, the session cookie and logout (plan 115, 3.6).

The flow is the hub's upstream OIDC sign-in with the redirect URI ``<KH_PUBLIC_URL>/auth/callback``. The
session cookie ``__Host-kh_session`` holds ``{email, iat, exp}``; every request re-resolves the person's
rights (``web/people.py``).
"""

from __future__ import annotations

import hmac
import html
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from knowledge_hub.auth.claims import Caller
from knowledge_hub.config import KhConfig
from knowledge_hub.db.caller_tx import caller_tx
from knowledge_hub.metrics import METRICS
from knowledge_hub.oauth.upstream import UpstreamError
from knowledge_hub.web.csrf import CsrfError, check_write
from knowledge_hub.web.people import SESSION_COOKIE, SESSION_PURPOSE, resolve_user, user_for
from knowledge_hub.websession import Signer

log = logging.getLogger(__name__)

FLOW_COOKIE = "__Host-kh_web_flow"
FLOW_TTL = 600
FLOW_PURPOSE = "web-flow"

REFUSED = "sign-in refused"
INVALID = "invalid request"
NO_ACCESS = "you have no access to the knowledge hub"

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Frame-Options": "DENY",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}

CALLBACK_PAGE = (
    "<!doctype html>\n"
    '<html lang="en"><head><meta charset="utf-8">'
    '<meta http-equiv="refresh" content="0;url=/">'
    "<title>Signed in</title></head>"
    '<body><p><a href="/">Continue</a></p></body></html>\n'
)


@dataclass(frozen=True)
class WebContext:
    """What the browser routes need; built by ``deps.py`` when ``settings.web_enabled``."""

    settings: Any
    config: KhConfig
    signer: Signer
    key: bytes
    upstream: Any
    app_pool: Any
    review_pool: Any
    membership: Any
    blobs: Any = None
    now: Callable[[], float] = field(default=time.time)

    @property
    def session_ttl(self) -> int:
        return int(self.settings.session_minutes) * 60


def _secured(resp: Response) -> Response:
    for name, value in SECURITY_HEADERS.items():
        resp.headers[name] = value
    return resp


def _page(text: str, status: int) -> Response:
    body = (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        f"<title>{html.escape(text)}</title></head><body><p>{html.escape(text)}</p></body></html>\n"
    )
    return _secured(Response(body, status_code=status, media_type="text/html; charset=utf-8"))


def _flow_cookie_off(resp: Response) -> None:
    resp.delete_cookie(FLOW_COOKIE, path="/", secure=True, httponly=True, samesite="lax")


def _refuse(text: str, status: int, why: str, result: str) -> Response:
    log.warning("web sign-in refused: %s", why)
    METRICS.web_signin(result)
    resp = _page(text, status)
    _flow_cookie_off(resp)
    return resp


def build_session_routes(web: WebContext) -> list[Route]:
    async def login(request: Request) -> Response:
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier, challenge = web.upstream.new_pkce()
        try:
            url = await web.upstream.authorization_url(state, nonce, challenge)
        except UpstreamError as exc:
            return _refuse(REFUSED, 403, exc.code, "error")
        token = web.signer.sign(
            FLOW_PURPOSE, {"state": state, "nonce": nonce, "verifier": verifier}, FLOW_TTL, web.now()
        )
        resp = _secured(Response(status_code=302, headers={"Location": url}))
        resp.set_cookie(
            FLOW_COOKIE, token, max_age=FLOW_TTL, path="/", secure=True, httponly=True, samesite="lax"
        )
        return resp

    async def callback(request: Request) -> Response:
        q = request.query_params
        cookie = request.cookies.get(FLOW_COOKIE)
        flow = web.signer.verify(FLOW_PURPOSE, cookie, web.now()) if cookie else None
        state = q.get("state")
        want = flow.get("state") if flow else None
        nonce = flow.get("nonce") if flow else None
        verifier = flow.get("verifier") if flow else None
        if not (
            isinstance(want, str)
            and isinstance(nonce, str)
            and isinstance(verifier, str)
            and state
            and hmac.compare_digest(state.encode(), want.encode())
        ):
            return _refuse(INVALID, 400, "bad flow cookie or state", "refused")
        if q.get("error"):
            return _refuse(REFUSED, 403, f"idp_error:{q.get('error', '')[:40]}", "refused")
        code = q.get("code")
        if not code:
            return _refuse(REFUSED, 403, "missing_code", "refused")
        try:
            tokens = await web.upstream.exchange(code, verifier)
            id_token = tokens.get("id_token")
            if not isinstance(id_token, str):
                raise UpstreamError("id_token_missing")
            identity = await web.upstream.verify_id_token(id_token, nonce)
        except UpstreamError as exc:
            return _refuse(REFUSED, 403, exc.code, "refused")
        email = identity.email.strip().lower()
        now = web.now()
        iat = int(now)
        user = user_for(web, email, iat)
        if user is None:
            return _refuse(NO_ACCESS, 403, "no group and not an admin", "no_access")
        caller = Caller(
            sub=user.sub,
            principal_type="claude_client",
            email=email,
            audiences=user.groups,
            token_id=None,
        )
        try:
            async with caller_tx(web.app_pool, caller, timeout=5) as conn:
                await conn.execute("SELECT kh.audit_put('signed_in', %s, '', '{}')", (user.sub,))
        except Exception:
            log.exception("web sign-in audit failed")
            return _refuse(REFUSED, 403, "audit_failed", "error")
        ttl = web.session_ttl
        token = web.signer.sign(SESSION_PURPOSE, {"email": email, "iat": iat}, ttl, now)
        METRICS.web_signin("ok")
        resp = _secured(Response(CALLBACK_PAGE, media_type="text/html; charset=utf-8"))
        _flow_cookie_off(resp)
        resp.set_cookie(
            SESSION_COOKIE, token, max_age=ttl, path="/", secure=True, httponly=True, samesite="strict"
        )
        return resp

    async def logout(request: Request) -> Response:
        user = await resolve_user(request, web)
        if user is not None:
            try:
                check_write(request, web.settings, user, key=web.key)
            except CsrfError as exc:
                return exc.response()
        resp = _secured(Response(status_code=204))
        resp.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return resp

    return [
        Route("/auth/login", login, methods=["GET"]),
        Route("/auth/callback", callback, methods=["GET"]),
        Route("/auth/logout", logout, methods=["POST"]),
    ]
