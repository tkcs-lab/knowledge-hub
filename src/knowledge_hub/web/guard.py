"""The guard every REST handler of the browser application runs inside (plan 115, 3.7).

It resolves the signed-in person from the session cookie (401), takes a token from the per-caller rate
limiter, opens the caller's transaction (row-level security), hands the handler a ``ToolCall``, maps
failures to fixed texts, writes the usage events after the handler and counts the answer. An
``Authorization`` header is refused: REST accepts the session cookie only.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from knowledge_hub.auth.claims import Caller
from knowledge_hub.db.caller_tx import caller_tx
from knowledge_hub.mcp.errors import INTERNAL, RATE_LIMIT, KhError, ToolCall
from knowledge_hub.metrics import METRICS
from knowledge_hub.usage import UsageEvent, write_events
from knowledge_hub.web.people import WebUser, resolve_user

log = logging.getLogger(__name__)

UNAUTHORIZED = "sign in required"
FORBIDDEN = "not allowed"
NOT_FOUND = "not found"
NO_STORE = {"Cache-Control": "no-store"}

_NOT_FOUND_CODES = frozenset({"not_found", "unknown_dataset", "unknown_upload", "document_withdrawn"})
_FORBIDDEN_CODES = frozenset({"policy_denied", "only_workflows", "audience_not_held"})

Handler = Callable[[ToolCall, Request, WebUser], Awaitable[Any]]


def error_response(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    headers = dict(NO_STORE)
    retry = extra.pop("retry_after", None)
    if retry is not None:
        headers["Retry-After"] = str(retry)
    return JSONResponse({"error": code, "message": message, **extra}, status_code=status, headers=headers)


def map_kh_error(exc: KhError) -> JSONResponse:
    """A ``KhError`` as the REST error shape: its code picks the status, its text is already fixed."""
    if exc.code in _NOT_FOUND_CODES:
        return error_response(404, "not_found", exc.text)
    if exc.code in _FORBIDDEN_CODES:
        return error_response(403, "forbidden", exc.text)
    if exc.code == "proposal_changed":
        return error_response(409, "proposal_changed", exc.text)
    return error_response(400, "bad_request", exc.text)


def _count(route: str, response: Response) -> Response:
    METRICS.web_request(route, response.status_code)
    return response


def json_ok(data: Any) -> JSONResponse:
    return JSONResponse(data, headers=dict(NO_STORE))


def rest_guard(web: Any, deps: Any, route: str, handler: Handler) -> Callable[[Request], Awaitable[Response]]:
    """The Starlette endpoint for ``route`` (the registered path template, used as a metrics label).

    ``handler(call, request, user)`` returns a JSON-able value (answered 200) or a ``Response``.
    """

    async def run(request: Request) -> Response:
        if "authorization" in request.headers:
            return _count(route, error_response(401, "unauthorized", UNAUTHORIZED))
        user = await resolve_user(request, web)
        if user is None:
            return _count(route, error_response(401, "unauthorized", UNAUTHORIZED))
        limiter = deps.ratelimiter
        if limiter is not None:
            allowed, retry = limiter.allow(user.sub, time.monotonic())
            if not allowed:
                return _count(
                    route,
                    error_response(429, "rate_limited", RATE_LIMIT.format(n=retry), retry_after=retry),
                )
        caller = Caller(
            sub=user.sub,
            principal_type="claude_client",
            email=user.email,
            audiences=user.groups,
            token_id=None,
            tools=None,
            policy=None,
            zone=user.zone,
            withheld=user.withheld,
        )
        events: list[UsageEvent] = []
        try:
            async with caller_tx(web.app_pool, caller) as conn:
                result = await handler(ToolCall(conn, caller, deps, events), request, user)
        except KhError as exc:
            await write_events(deps, caller, events)
            return _count(route, map_kh_error(exc))
        except Exception:
            ref = uuid.uuid4()
            log.exception("rest %s failed ref=%s", route, ref)
            return _count(route, error_response(500, "internal", INTERNAL.format(ref=ref), ref=str(ref)))
        await write_events(deps, caller, events)
        response = result if isinstance(result, Response) else json_ok(result)
        response.headers.setdefault("Cache-Control", "no-store")
        return _count(route, response)

    async def endpoint(request: Request) -> Response:
        started = time.monotonic()
        response = await run(request)
        # One line per request: the route template, never the path, query string or any id (plan 115, 3.19).
        log.info("rest %s %d %.3fs", route, response.status_code, time.monotonic() - started)
        return response

    return endpoint
