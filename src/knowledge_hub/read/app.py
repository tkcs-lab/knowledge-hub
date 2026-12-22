"""The read page behind citation links: ``GET /read/<id>`` with its own sign-in (plan 116, 3.7).

The session cookie ``__Host-kh_read`` is ``SameSite=Lax`` so a citation link followed from another site
arrives signed in. Every request re-resolves the person's groups; the read runs ``get_doc`` under the
caller's row-level security with no read budget and no usage event, and is charged to the per-minute limiter.
Every read that reaches the limiter writes one audit line with the tool name ``read_page``.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

import knowledge_hub.tools.docs as docs
from knowledge_hub.auth.claims import Caller
from knowledge_hub.config import KhConfig
from knowledge_hub.db.caller_tx import caller_tx
from knowledge_hub.mcp.audit import write_line
from knowledge_hub.mcp.errors import KhError, ToolCall
from knowledge_hub.read import render
from knowledge_hub.web.people import FUTURE_IAT_SECONDS, _membership
from knowledge_hub.weblogin import Refusal, WebLogin, build_login_routes
from knowledge_hub.websession import Signer

if TYPE_CHECKING:
    from knowledge_hub.mcp.server import Deps

log = logging.getLogger(__name__)

SESSION_COOKIE = "__Host-kh_read"
FLOW_COOKIE = "__Host-kh_read_flow"
SESSION_PURPOSE = "read-session"
FLOW_PURPOSE = "read-flow"

HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Frame-Options": "DENY",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}

NOT_FOUND_TITLE = "Not found"
NOT_FOUND_TEXT = "There is no document here that you can read."
SLOW_DOWN = "Too many requests. Try again in a minute."


@dataclass
class ReadContext:
    """What the read page needs; built by ``deps.py`` when ``settings.read_enabled``."""

    settings: Any
    config: KhConfig
    signer: Signer
    upstream: Any
    membership: Any
    now: Callable[[], float] = field(default=time.time)


def audiences_split(ctx: ReadContext, email: str) -> tuple[frozenset[str], frozenset[str]]:
    """``(served, withheld)``: the person's groups now in this process's zone."""
    held = _membership(ctx).audiences_for_email(email, ctx.config.is_active)  # type: ignore[arg-type]
    return ctx.config.split_served(held, ctx.settings.trust_zone)


def audiences(ctx: ReadContext, email: str) -> frozenset[str]:
    """The person's groups served now, by the membership lookup the browser application uses."""
    return audiences_split(ctx, email)[0]


def _html(body: str, status: int = 200, media_type: str = "text/html; charset=utf-8") -> Response:
    return Response(body, status_code=status, media_type=media_type, headers=dict(HEADERS))


def _not_found() -> Response:
    return _html(render.message_page(NOT_FOUND_TITLE, NOT_FOUND_TEXT), 404)


def _target(request: Request) -> str | None:
    value = request.query_params.get("id")
    return value if isinstance(value, str) and render.ID_RE.fullmatch(value) else None


def _session_email(ctx: ReadContext, request: Request) -> str | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    now = ctx.now()
    data = ctx.signer.verify(SESSION_PURPOSE, token, now)
    if data is None:
        return None
    email, iat = data.get("email"), data.get("iat")
    if not isinstance(email, str) or not email or isinstance(iat, bool) or not isinstance(iat, int):
        return None
    if iat > now + FUTURE_IAT_SECONDS:
        return None
    return email.lower()


def build_read_routes(ctx: ReadContext, deps: Deps) -> list[Route]:
    async def admit(email: str, iat: int) -> Refusal | None:
        if not audiences(ctx, email):
            return Refusal("you hold no group", 403, "no group", "no_access")
        return None

    login = WebLogin(
        name="read",
        flow_cookie=FLOW_COOKIE,
        flow_purpose=FLOW_PURPOSE,
        session_cookie=SESSION_COOKIE,
        session_purpose=SESSION_PURPOSE,
        samesite="lax",
        login_path="/read/login",
        callback_path="/read/callback",
        admit=admit,
        on_result=lambda _result: None,
        landing=render.landing_page,
        headers=HEADERS,
        target=_target,
        log=log,
    )

    async def stylesheet(request: Request) -> Response:
        return _html(render.STYLE, media_type="text/css; charset=utf-8")

    async def document(request: Request) -> Response:
        item = request.path_params["item"]
        if not render.ID_RE.fullmatch(item):
            return _not_found()
        email = _session_email(ctx, request)
        if email is None:
            resp = Response(status_code=303, headers={"Location": f"/read/login?id={quote(item, safe=':')}"})
            for name, value in HEADERS.items():
                resp.headers[name] = value
            return resp
        groups, withheld = audiences_split(ctx, email)
        if not groups:
            return _not_found()
        caller = Caller(
            sub=f"u:{email}",
            principal_type="claude_client",
            email=email,
            audiences=frozenset(groups),
            token_id=None,
            zone=ctx.settings.trust_zone,
            withheld=withheld,
        )
        request_id = uuid.uuid4().hex
        started = time.monotonic()

        def audit(outcome: str, ids: list[str]) -> None:
            write_line(
                settings=deps.settings, caller=caller, request_id=request_id, tool="read_page",
                outcome=outcome, seconds=time.monotonic() - started, ids=ids,
            )

        limiter = deps.ratelimiter
        if limiter is not None:
            allowed, _retry = limiter.allow(f"u:{email}", time.monotonic())
            if not allowed:
                audit("rate_limited", [])
                return _html(render.message_page("Slow down", SLOW_DOWN), 429)
        try:
            async with caller_tx(deps.app_pool, caller) as conn:
                data = await docs.get_doc(ToolCall(conn, caller, deps, [], budget=False), item)
        except KhError:
            audit("error", [])
            return _not_found()
        except Exception:
            audit("internal", [])
            log.exception("read page failed")
            return _html(render.message_page("Error", "The page could not be shown."), 500)
        audit("ok", [item])
        return _html(render.document_page(data, email=email))

    return [
        *build_login_routes(
            login,
            upstream=ctx.upstream,
            signer=ctx.signer,
            now=lambda: ctx.now(),
            session_ttl=int(ctx.settings.review_session_minutes) * 60,
        ),
        Route("/read/static/read.css", stylesheet, methods=["GET"]),
        Route("/read/{item}", document, methods=["GET"]),
    ]
