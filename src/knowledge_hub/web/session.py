"""Browser sign-in, the session cookie and logout (plan 115, 3.6).

The flow is the hub's upstream OIDC sign-in with the redirect URI ``<KH_PUBLIC_URL>/auth/callback``. The
session cookie ``__Host-kh_session`` holds ``{email, iat, exp}``; every request re-resolves the person's
rights (``web/people.py``).
"""

from __future__ import annotations

import logging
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
from knowledge_hub.web.csrf import CsrfError, check_write
from knowledge_hub.web.people import SESSION_COOKIE, SESSION_PURPOSE, resolve_user, user_for
from knowledge_hub.weblogin import REFUSED, Refusal, WebLogin, build_login_routes
from knowledge_hub.websession import Signer

log = logging.getLogger(__name__)

FLOW_COOKIE = "__Host-kh_web_flow"
FLOW_TTL = 600
FLOW_PURPOSE = "web-flow"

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


def build_session_routes(web: WebContext) -> list[Route]:
    async def admit(email: str, iat: int) -> Refusal | None:
        user = user_for(web, email, iat)
        if user is None:
            return Refusal(NO_ACCESS, 403, "no group and not an admin", "no_access")
        caller = Caller(
            sub=user.sub,
            principal_type="claude_client",
            email=email,
            audiences=user.groups,
            token_id=None,
            zone=user.zone,
            withheld=user.withheld,
        )
        try:
            async with caller_tx(web.app_pool, caller, timeout=5) as conn:
                await conn.execute("SELECT kh.audit_put('signed_in', %s, '', '{}')", (user.sub,))
        except Exception:
            log.exception("web sign-in audit failed")
            return Refusal(REFUSED, 403, "audit_failed", "error")
        return None

    login = WebLogin(
        name="web",
        flow_cookie=FLOW_COOKIE,
        flow_purpose=FLOW_PURPOSE,
        session_cookie=SESSION_COOKIE,
        session_purpose=SESSION_PURPOSE,
        samesite="strict",
        login_path="/auth/login",
        callback_path="/auth/callback",
        admit=admit,
        landing=lambda _next: CALLBACK_PAGE,
        headers=SECURITY_HEADERS,
        on_result=lambda result: METRICS.web_signin(result),
        flow_ttl=FLOW_TTL,
        log=log,
    )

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
        *build_login_routes(
            login,
            upstream=web.upstream,
            signer=web.signer,
            now=lambda: web.now(),
            session_ttl=lambda: web.session_ttl,
        ),
        Route("/auth/logout", logout, methods=["POST"]),
    ]
