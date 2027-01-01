"""The HTTP application: ``/mcp`` behind the caller middleware, ``/ingest/upload``, ``/healthz``,
``/metrics``."""

import asyncio
import contextlib
import hmac
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route

from knowledge_hub.auth.hostguard import PublicHostGuard
from knowledge_hub.auth.middleware import CallerMiddleware
from knowledge_hub.config import KhConfig
from knowledge_hub.config_watch import config_digest
from knowledge_hub.ingest.upload import UploadEndpoint
from knowledge_hub.mcp.server import Deps, build_mcp
from knowledge_hub.metrics import JOB_STATES, METRICS, processing_snapshot
from knowledge_hub.oauth.routes import build_oauth_routes
from knowledge_hub.read.app import build_read_routes
from knowledge_hub.settings import Settings
from knowledge_hub.web.routes import build_web_routes

log = logging.getLogger("knowledge_hub.app")

DRAIN_SECONDS = 60

PUBLIC_PATHS = frozenset(
    {
        "/mcp",
        "/authorize",
        "/token",
        "/register",
        "/revoke",
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-protected-resource/mcp",
        "/oauth/callback",
        "/oauth/consent",
        "/review",
        "/",
        "/signin",
        "/search",
        "/profile",
    }
)


_OLD_REVIEW_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


def build_review_redirects() -> list[Route]:
    """The old review page's addresses (plan 115, 3.21): ``/review`` and ``/review/<revision uuid>`` answer
    308 to ``/reviews`` and ``/reviews/<revision uuid>`` for GET and HEAD; every other method and every
    other path under ``/review/`` (sign-in, callback, stylesheet, sign-out) answers 404."""

    async def old_list(request: Request) -> Response:
        if request.method not in ("GET", "HEAD"):
            return Response(status_code=404)
        return RedirectResponse("/reviews", status_code=308)

    async def old_one(request: Request) -> Response:
        rev = request.path_params["rev"]
        try:
            canonical = str(uuid.UUID(rev)) == rev.lower()
        except ValueError:
            canonical = False
        if request.method not in ("GET", "HEAD") or not canonical:
            return Response(status_code=404)
        return RedirectResponse(f"/reviews/{rev.lower()}", status_code=308)

    async def gone(request: Request) -> Response:
        return Response(status_code=404)

    return [
        Route("/review", old_list, methods=_OLD_REVIEW_METHODS),
        Route("/review/", gone, methods=_OLD_REVIEW_METHODS),
        Route("/review/{rev}", old_one, methods=_OLD_REVIEW_METHODS),
        Route("/review/{rest:path}", gone, methods=_OLD_REVIEW_METHODS),
    ]


async def old_doc_link(request: Request) -> Response:
    """An instance with the read page but no application: ``/doc/<uuid>`` links that MCP answers gave out
    lead to the citation page, without a lookup (plan 151, 3.1)."""
    ident = request.path_params["ident"]
    try:
        canonical = str(uuid.UUID(ident)) == ident
    except ValueError:
        canonical = False
    if not canonical:
        return Response(status_code=404)
    return RedirectResponse(
        f"/read/doc:{ident}",
        status_code=307,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def allowed_hosts(settings: Settings) -> list[str]:
    return [h.strip() for h in settings.allowed_hosts.split(",") if h.strip()]


def make_healthz(config: KhConfig):
    digest = config_digest(config)

    async def healthz(request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok", headers={"X-KH-Config-Digest": digest})

    return healthz


def make_readyz(settings: Settings, deps: Deps):
    async def readyz(request: Request) -> JSONResponse:
        checks: dict[str, str] = {}
        try:
            async with asyncio.timeout(2):
                async with deps.app_pool.connection() as conn:
                    await conn.execute("SELECT 1")
            checks["database"] = "ok"
        except Exception:
            checks["database"] = "fail"
        checks["blobs"] = "ok" if deps.blobs is not None else "missing"
        checks["embedder"] = "ok" if deps.embedder is not None else "missing"
        checks["oauth"] = "on" if deps.oauth else "off"
        checks["web"] = "on" if deps.web is not None else "off"
        checks["read"] = "on" if deps.read is not None else "off"
        checks["mcp"] = "on" if settings.mcp else "off"
        ready = checks["database"] == "ok"
        body = {
            "status": "ready" if ready else "not_ready",
            "checks": checks,
            "directory_snapshot_age_seconds": METRICS.directory_age(),
        }
        return JSONResponse(body, status_code=200 if ready else 503)

    return readyz


def make_metrics_endpoint(settings: Settings, deps: Deps):
    async def metrics(request: Request) -> Response:
        path = settings.metrics_token_file
        try:
            expected = path.read_text().strip().encode() if path is not None else b""
        except OSError:
            expected = b""
        header = request.headers.get("authorization", "")
        scheme, _, given = header.partition(" ")
        if not expected or scheme.lower() != "bearer" or not hmac.compare_digest(given.encode(), expected):
            return Response(status_code=401, headers={"www-authenticate": "Bearer"})
        states: dict[str, int] | None = None
        if deps.indexer_pool is not None:
            try:
                async with deps.indexer_pool.connection() as conn:
                    cur = await conn.execute("SELECT state, count(*) FROM kh.index_jobs GROUP BY state")
                    counts = {s: int(n) for s, n in await cur.fetchall()}
                states = {s: counts.get(s, 0) for s in JOB_STATES}
            except Exception:
                states = None
        processing = None
        if deps.indexer_pool is not None:
            try:
                processing = await processing_snapshot(deps.indexer_pool)
            except Exception:
                processing = None  # the other figures still answer
        return PlainTextResponse(
            METRICS.render(states, processing), media_type="text/plain; version=0.0.4; charset=utf-8"
        )

    return metrics


def build_app(
    settings: Settings,
    deps: Deps,
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> Any:
    """Root app. The caller opens ``deps.app_pool`` before the first request."""
    mcp = mcp_handler = None
    if settings.mcp:
        mcp = build_mcp(deps)
        sdk_app = mcp.streamable_http_app(
            stateless_http=True,
            json_response=True,
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=allowed_hosts(settings),
                allowed_origins=[],
            ),
        )
        mcp_handler = next(r for r in sdk_app.routes if getattr(r, "path", None) == "/mcp").endpoint
    holder: dict[str, Any] = {}

    class McpRoute:
        """ASGI app (not a function, so Starlette does not wrap it as a request handler)."""

        async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
            await holder["middleware"](scope, receive, send)

    async def refresh_loop() -> None:
        while True:
            await sleep(settings.directory_view_seconds)
            try:
                await deps.membership.refresh()
            except Exception:
                log.exception("membership refresh failed")

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        if mcp is not None:
            holder["middleware"] = CallerMiddleware(
                mcp_handler, deps.bearer, settings, config=deps.config, public_url=settings.public_url
            )
        refresher = None
        if deps.membership is not None:
            await deps.membership.refresh()
            refresher = asyncio.create_task(refresh_loop())
        workers = [
            w for w in (deps.worker, deps.processing_worker, deps.enhancement_worker) if w is not None
        ]
        tasks = [(w, asyncio.create_task(w.run_forever())) for w in workers]
        try:
            if mcp is not None:
                async with mcp.session_manager.run():
                    yield
            else:
                yield
        finally:
            if refresher is not None:
                refresher.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await refresher
            for w, _ in tasks:
                w.stop()
            if tasks:
                # One budget for all workers together, so the drain never takes DRAIN_SECONDS per worker.
                _, pending = await asyncio.wait([task for _, task in tasks], timeout=DRAIN_SECONDS)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*(task for _, task in tasks), return_exceptions=True)

    routes = [
        # internal only: not a public path, and the endpoint checks the Host header itself (plan 111, 3.6),
        # then the method; no methods= here, so a wrong host gets 404 before any 405 shows the route exists
        Route("/ingest/upload", endpoint=UploadEndpoint(settings, deps)),
        Route("/healthz", make_healthz(deps.config)),
        Route("/readyz", make_readyz(settings, deps), methods=["GET"]),
    ]
    if settings.metrics_token_file is not None:
        routes.append(Route("/metrics", make_metrics_endpoint(settings, deps), methods=["GET"]))
    if settings.mcp:
        routes = [Route("/mcp", endpoint=McpRoute()), *routes]
    if settings.mcp and settings.oauth_enabled and deps.oauth:
        routes = [*build_oauth_routes(settings, deps.oauth["provider"], deps.oauth["flow"]), *routes]
    if deps.web is not None:
        routes = [*build_review_redirects(), *build_web_routes(deps.web, deps, settings), *routes]
    if deps.read is not None and deps.web is None:
        routes = [Route("/doc/{ident}", old_doc_link, methods=["GET"]), *routes]
    if deps.read is not None:
        # Before the browser application's routes; none of them matches /read/... (no catch-all).
        routes = [*build_read_routes(deps.read, deps), *routes]
    app = Starlette(routes=routes, lifespan=lifespan)
    if settings.public_url:
        return PublicHostGuard(app, urlsplit(settings.public_url).hostname or "", PUBLIC_PATHS)
    return app
