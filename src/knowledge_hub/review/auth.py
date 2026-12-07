"""Sign-in of the review page and the per-request approver check (plan 109, 3.9).

The flow is the hub's upstream OIDC sign-in (PKCE, state and nonce) with the redirect URI
``<KH_PUBLIC_URL>/review/callback``. The session cookie ``__Host-kh_review`` holds only ``{email, iat}``
signed for the purpose ``review-session``; every request re-resolves the person's approver groups from the
effective membership (config plus directory snapshot; a stale snapshot falls back to the config alone) and
the database re-checks with ``kh.approvers``.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from knowledge_hub.config import KhConfig
from knowledge_hub.oauth.upstream import UpstreamError
from knowledge_hub.websession import Signer

log = logging.getLogger(__name__)

SESSION_COOKIE = "__Host-kh_review"
FLOW_COOKIE = "__Host-kh_review_flow"
FLOW_TTL = 600
FLOW_PURPOSE = "review-flow"
SESSION_PURPOSE = "review-session"
LOGIN_PATH = "/review/login"

REFUSED = "sign-in refused"
INVALID = "invalid request"
NOT_APPROVER = "you approve no group"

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
    '<meta http-equiv="refresh" content="0;url=/review">'
    "<title>Signed in</title></head>"
    '<body><p><a href="/review">Continue</a></p></body></html>\n'
)


@dataclass
class ReviewContext:
    """What the review routes need; built by ``app.py`` from the hub's dependencies."""

    settings: Any
    config: KhConfig
    signer: Signer
    key: bytes
    upstream: Any
    pool: Any
    membership: Any
    blobs: Any = None
    now: Callable[[], float] = field(default=time.time)

    @property
    def session_ttl(self) -> int:
        return int(self.settings.review_session_minutes) * 60


@dataclass(frozen=True)
class Reviewer:
    email: str
    iat: int
    groups: frozenset[str]  # approver groups, re-resolved on this request
    audiences: frozenset[str]

    @property
    def sub(self) -> str:
        return f"u:{self.email}"


def load_key(path: Any) -> bytes:
    """The review key from ``KH_REVIEW_KEY_FILE``: at least 32 bytes after stripping whitespace."""
    key = path.read_bytes().strip()
    if len(key) < 32:
        raise ValueError("KH_REVIEW_KEY_FILE must hold at least 32 bytes")
    return key


def secured(resp: Response) -> Response:
    for name, value in SECURITY_HEADERS.items():
        resp.headers[name] = value
    return resp


def text_response(text: str, status: int) -> Response:
    return secured(Response(text, status_code=status, media_type="text/plain; charset=utf-8"))


def empty(status: int) -> Response:
    return secured(Response(b"", status_code=status))


def to_login() -> Response:
    return secured(Response(status_code=303, headers={"Location": LOGIN_PATH}))


def _membership(ctx: ReviewContext) -> Any:
    if ctx.membership is not None:
        return ctx.membership.current()
    from knowledge_hub.directory.model import Membership

    return Membership.from_config(ctx.config)


def approver_groups(ctx: ReviewContext, email: str) -> frozenset[str]:
    """The active groups whose effective approvers include a login of ``email``."""
    current = _membership(ctx)
    low = email.lower()
    logins = {login.casefold() for login, e in current.people.items() if e.lower() == low}
    if not logins:
        return frozenset()
    return frozenset(
        group
        for group, approvers in current.approvers.items()
        if ctx.config.is_active(group) and logins & {a.casefold() for a in approvers}
    )


def resolve(ctx: ReviewContext, email: str, iat: int) -> Reviewer:
    current = _membership(ctx)
    audiences = current.audiences_for_email(email, ctx.config.is_active)
    return Reviewer(email, iat, approver_groups(ctx, email), audiences)


def current_reviewer(request: Request, ctx: ReviewContext) -> Reviewer | None:
    """The signed-in person with freshly resolved rights, or None without a valid session cookie."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    data = ctx.signer.verify(SESSION_PURPOSE, token, ctx.now())
    if data is None:
        return None
    email, iat = data.get("email"), data.get("iat")
    if not isinstance(email, str) or not email or isinstance(iat, bool) or not isinstance(iat, int):
        return None
    if iat > ctx.now() + 60:
        return None
    return resolve(ctx, email.lower(), iat)


def csrf_token(key: bytes, iat: int, email: str, rev: str, digest: str) -> str:
    """HMAC(review key, ``csrf|<session iat>|<email>|<rev>|<digest>``) as hex."""
    msg = f"csrf|{iat}|{email}|{rev}|{digest}".encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


@asynccontextmanager
async def review_tx(ctx: ReviewContext, who: Reviewer) -> AsyncIterator[Any]:
    """A ``kh_review`` transaction as the person: ``kh.sub = u:<email>``, type reviewer, their audiences."""
    async with ctx.pool.connection(timeout=5) as conn, conn.transaction():
        await conn.execute(
            "SELECT set_config('kh.audiences', %s, true), set_config('kh.principal_type', 'reviewer', true),"
            " set_config('kh.sub', %s, true), set_config('kh.policy', '', true)",
            (",".join(sorted(who.audiences)), who.sub),
        )
        await conn.execute("SET LOCAL statement_timeout = '5s'")
        yield conn


def _flow_cookie_off(resp: Response) -> None:
    resp.delete_cookie(FLOW_COOKIE, path="/", secure=True, httponly=True, samesite="lax")


def _refuse(text: str, status: int, why: str) -> Response:
    log.warning("review sign-in refused: %s", why)
    resp = text_response(text, status)
    _flow_cookie_off(resp)
    return resp


def build_auth_routes(ctx: ReviewContext) -> list[Route]:
    async def login(request: Request) -> Response:
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier, challenge = ctx.upstream.new_pkce()
        try:
            url = await ctx.upstream.authorization_url(state, nonce, challenge)
        except UpstreamError as exc:
            return _refuse(REFUSED, 403, exc.code)
        token = ctx.signer.sign(
            FLOW_PURPOSE, {"state": state, "nonce": nonce, "verifier": verifier}, FLOW_TTL, ctx.now()
        )
        resp = secured(Response(status_code=302, headers={"Location": url}))
        resp.set_cookie(
            FLOW_COOKIE, token, max_age=FLOW_TTL, path="/", secure=True, httponly=True, samesite="lax"
        )
        return resp

    async def callback(request: Request) -> Response:
        q = request.query_params
        cookie = request.cookies.get(FLOW_COOKIE)
        flow = ctx.signer.verify(FLOW_PURPOSE, cookie, ctx.now()) if cookie else None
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
            return _refuse(INVALID, 400, "bad flow cookie or state")
        if q.get("error"):
            return _refuse(REFUSED, 403, f"idp_error:{q.get('error', '')[:40]}")
        code = q.get("code")
        if not code:
            return _refuse(REFUSED, 403, "missing_code")
        try:
            tokens = await ctx.upstream.exchange(code, verifier)
            id_token = tokens.get("id_token")
            if not isinstance(id_token, str):
                raise UpstreamError("id_token_missing")
            identity = await ctx.upstream.verify_id_token(id_token, nonce)
        except UpstreamError as exc:
            return _refuse(REFUSED, 403, exc.code)
        email = identity.email.strip().lower()
        if not approver_groups(ctx, email):
            return _refuse(NOT_APPROVER, 403, "not an approver")
        now = ctx.now()
        ttl = ctx.session_ttl
        token = ctx.signer.sign(SESSION_PURPOSE, {"email": email, "iat": int(now)}, ttl, now)
        resp = secured(Response(CALLBACK_PAGE, media_type="text/html; charset=utf-8"))
        _flow_cookie_off(resp)
        resp.set_cookie(
            SESSION_COOKIE, token, max_age=ttl, path="/", secure=True, httponly=True, samesite="strict"
        )
        return resp

    return [
        Route(LOGIN_PATH, login, methods=["GET"]),
        Route("/review/callback", callback, methods=["GET"]),
    ]
