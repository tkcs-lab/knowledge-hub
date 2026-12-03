"""Route audiences, the person gate and the write limits of the panel (plan 107, 3.1)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Match, Route

from knowledge_hub.config import ConfigError
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.ratelimit import RateLimiter

Audience = Literal["public", "user", "admin"]

SESSION_COOKIE = "kh_panel"
UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
MAX_BODY = 16384
WRITES_PER_MINUTE = 10
RECENT_SECONDS = 3600

CallNext = Callable[[Request], Awaitable[Response]]


@dataclass(frozen=True)
class Person:
    email: str
    is_admin: bool
    iat: int


class AudienceRoute(Route):
    """A route that states who may call it."""

    def __init__(self, path: str, endpoint: Any, *, audience: Audience, **kwargs: Any) -> None:
        super().__init__(path, endpoint, **kwargs)
        self.audience: Audience = audience


def mark(routes: Iterable[Route], audience: Audience) -> list[Route]:
    """Return the routes as AudienceRoutes; a route that already has an audience keeps it."""
    out: list[Route] = []
    for route in routes:
        if isinstance(route, AudienceRoute):
            out.append(route)
            continue
        out.append(
            AudienceRoute(
                route.path,
                route.endpoint,
                audience=audience,
                methods=sorted(route.methods or ()) or None,
                name=route.name,
            )
        )
    return out


def _error(status: int, code: str, detail: str = "") -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail}, status_code=status)


class Reauth(Exception):
    """Raised by require_recent; the error handler of a route answers 401 reauth."""

    def response(self) -> JSONResponse:
        return _error(401, "reauth", "sign in again")


def require_recent(person: Person, now: float, seconds: int = RECENT_SECONDS) -> None:
    if now - person.iat > seconds:
        raise Reauth


def current_person(request: Request, ctx: PanelContext) -> Person | None:
    now = int(ctx.now())
    dev_admin = ctx.settings.dev_admin
    dev_user = ctx.settings.dev_user
    if dev_admin:
        return Person(dev_admin, True, now)
    if dev_user:
        try:
            admins = ctx.load_config().admins
        except ConfigError:
            return None
        return Person(dev_user, dev_user in admins, now)
    if ctx.signer is None:
        return None
    token = request.cookies.get(ctx.cookie_name(SESSION_COOKIE))
    if not token:
        return None
    data = ctx.signer.verify("session", token, ctx.now())
    email = data.get("email") if data else None
    if not isinstance(email, str) or not email:
        return None
    try:
        config = ctx.load_config()
    except ConfigError:
        return None
    email = email.lower()
    iat = data.get("iat") if data else None
    return Person(email, email in config.admins, iat if isinstance(iat, int) else 0)


def _audience_of(request: Request) -> str:
    partial: Any = None
    for route in request.app.router.routes:
        match, _ = route.matches(request.scope)
        if match == Match.FULL:
            return getattr(route, "audience", "admin")
        if match == Match.PARTIAL and partial is None:
            partial = route
    # A method mismatch is only PARTIAL: it still carries the route's audience.
    if partial is None:
        return "unmatched"  # no route: the router answers 404, no handler runs
    return getattr(partial, "audience", "admin")


class GateMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, ctx: PanelContext) -> None:  # type: ignore[no-untyped-def]
        super().__init__(app)
        self.ctx = ctx

    async def dispatch(self, request: Request, call_next: CallNext) -> Response:
        person = current_person(request, self.ctx)
        request.state.person = person
        request.state.email = person.email if person else None
        audience = _audience_of(request)
        if audience in ("public", "unmatched"):
            return await call_next(request)
        if person is None:
            # Default deny: a user or admin route never reaches its handler without a session.
            return _error(401, "unauthorized", "sign in required")
        if audience == "admin" and not person.is_admin:
            return _error(403, "forbidden")
        return await call_next(request)


class LimitsMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, ctx: PanelContext) -> None:  # type: ignore[no-untyped-def]
        super().__init__(app)
        self.ctx = ctx
        self.limiter = RateLimiter(WRITES_PER_MINUTE)

    async def dispatch(self, request: Request, call_next: CallNext) -> Response:
        if not request.url.path.startswith("/api/user/") or request.method not in UNSAFE_METHODS:
            return await call_next(request)
        length = request.headers.get("content-length")
        if length is None or not length.isdigit() or int(length) > MAX_BODY:
            return _error(413, "too_large")
        email = getattr(request.state, "email", None)
        if email:
            allowed, retry = self.limiter.allow(email, self.ctx.now())
            if not allowed:
                resp = _error(429, "rate_limited")
                resp.headers["Retry-After"] = str(retry)
                return resp
        return await call_next(request)
