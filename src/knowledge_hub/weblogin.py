"""The browser OIDC sign-in flow, shared by the web application and the read page (plan 116, 3.7).

``build_login_routes`` answers the login and callback paths of one ``WebLogin``: PKCE, state and nonce in a
signed flow cookie, the upstream code exchange and ID token check, then the caller's ``admit`` rule. An
admitted person gets a signed session cookie ``{email, iat, exp}`` and the caller's landing page.
"""

from __future__ import annotations

import hmac
import html
import logging
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from knowledge_hub.oauth.upstream import UpstreamError
from knowledge_hub.ratelimit import RateLimiter

_log = logging.getLogger(__name__)

REFUSED = "sign-in refused"
INVALID = "invalid request"
SLOW_DOWN = "too many requests"
LOGINS_PER_MINUTE = 20


@dataclass(frozen=True)
class Refusal:
    """An answer of ``WebLogin.admit`` that refuses the sign-in."""

    text: str
    status: int
    why: str
    result: str


@dataclass(frozen=True)
class WebLogin:
    """One browser sign-in: its cookies, purposes, paths, admission rule and landing page."""

    name: str
    flow_cookie: str
    flow_purpose: str
    session_cookie: str
    session_purpose: str
    samesite: str
    login_path: str
    callback_path: str
    admit: Callable[[str, int], Awaitable[Refusal | None]]
    landing: Callable[[str | None], str]
    headers: Mapping[str, str]
    on_result: Callable[[str], None]
    target: Callable[[Request], str | None] | None = None
    flow_ttl: int = 600
    log: logging.Logger = field(default=_log)


def build_login_routes(
    login: WebLogin,
    *,
    upstream: Any,
    signer: Any,
    now: Callable[[], float],
    session_ttl: Callable[[], int] | int,
) -> list[Route]:
    def secured(resp: Response) -> Response:
        for name, value in login.headers.items():
            resp.headers[name] = value
        return resp

    def page(text: str, status: int) -> Response:
        body = (
            '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            f"<title>{html.escape(text)}</title></head><body><p>{html.escape(text)}</p></body></html>\n"
        )
        return secured(Response(body, status_code=status, media_type="text/html; charset=utf-8"))

    def flow_cookie_off(resp: Response) -> None:
        resp.delete_cookie(login.flow_cookie, path="/", secure=True, httponly=True, samesite="lax")

    def refuse(text: str, status: int, why: str, result: str) -> Response:
        login.log.warning("%s sign-in refused: %s", login.name, why)
        login.on_result(result)
        resp = page(text, status)
        flow_cookie_off(resp)
        return resp

    def ttl_now() -> int:
        return int(session_ttl() if callable(session_ttl) else session_ttl)

    login_limiter = RateLimiter(LOGINS_PER_MINUTE)

    async def login_route(request: Request) -> Response:
        address = request.client.host if request.client else ""
        allowed, retry = login_limiter.allow(address, time.monotonic())
        if not allowed:
            resp = page(SLOW_DOWN, 429)
            resp.headers["Retry-After"] = str(retry)
            return resp
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier, challenge = upstream.new_pkce()
        try:
            url = await upstream.authorization_url(state, nonce, challenge)
        except UpstreamError as exc:
            return refuse(REFUSED, 403, exc.code, "error")
        payload: dict[str, Any] = {"state": state, "nonce": nonce, "verifier": verifier}
        if login.target is not None:
            next_value = login.target(request)
            if isinstance(next_value, str):
                payload["next"] = next_value
        token = signer.sign(login.flow_purpose, payload, login.flow_ttl, now())
        resp = secured(Response(status_code=302, headers={"Location": url}))
        resp.set_cookie(
            login.flow_cookie,
            token,
            max_age=login.flow_ttl,
            path="/",
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return resp

    async def callback_route(request: Request) -> Response:
        q = request.query_params
        cookie = request.cookies.get(login.flow_cookie)
        flow = signer.verify(login.flow_purpose, cookie, now()) if cookie else None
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
            return refuse(INVALID, 400, "bad flow cookie or state", "refused")
        if q.get("error"):
            return refuse(REFUSED, 403, f"idp_error:{q.get('error', '')[:40]!r}", "refused")
        code = q.get("code")
        if not code:
            return refuse(REFUSED, 403, "missing_code", "refused")
        try:
            tokens = await upstream.exchange(code, verifier)
            id_token = tokens.get("id_token")
            if not isinstance(id_token, str):
                raise UpstreamError("id_token_missing")
            identity = await upstream.verify_id_token(id_token, nonce)
        except UpstreamError as exc:
            return refuse(REFUSED, 403, exc.code, "refused")
        email = identity.email.strip().lower()
        at = now()
        iat = int(at)
        refusal = await login.admit(email, iat)
        if refusal is not None:
            return refuse(refusal.text, refusal.status, refusal.why, refusal.result)
        ttl = ttl_now()
        token = signer.sign(login.session_purpose, {"email": email, "iat": iat}, ttl, at)
        login.on_result("ok")
        next_value = flow.get("next") if flow else None
        landing = login.landing(next_value if isinstance(next_value, str) else None)
        resp = secured(Response(landing, media_type="text/html; charset=utf-8"))
        flow_cookie_off(resp)
        resp.set_cookie(
            login.session_cookie,
            token,
            max_age=ttl,
            path="/",
            secure=True,
            httponly=True,
            samesite=login.samesite,  # type: ignore[arg-type]
        )
        return resp

    return [
        Route(login.login_path, login_route, methods=["GET"]),
        Route(login.callback_path, callback_route, methods=["GET"]),
    ]
