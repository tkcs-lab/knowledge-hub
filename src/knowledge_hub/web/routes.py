"""Routes of the browser application: sign-in and the REST catalog reads (plan 115, 3.6 and 3.7)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from knowledge_hub.api.models import DocumentListParams
from knowledge_hub.branding import ui_config_answer
from knowledge_hub.datasets.catalog import load_catalog
from knowledge_hub.mcp.errors import KhError, ToolCall
from knowledge_hub.metrics import METRICS
from knowledge_hub.read.documents import facets, list_documents
from knowledge_hub.web.content import dataset_rows, datasets_list, document_content, make_original
from knowledge_hub.web.csrf import csrf_token
from knowledge_hub.web.guard import UNAUTHORIZED, error_response, json_ok, rest_guard
from knowledge_hub.web.people import WebUser
from knowledge_hub.web.reads import (
    document_detail,
    document_revisions,
    record_detail,
    search_hits,
)
from knowledge_hub.web.reviews import review_routes
from knowledge_hub.web.session import WebContext, build_session_routes
from knowledge_hub.web.static import static_routes

_LIST_FIELDS = frozenset({"labels", "authority", "order"})


def _iso_utc(epoch: int) -> str:
    return dt.datetime.fromtimestamp(epoch, dt.UTC).isoformat().replace("+00:00", "Z")


def parse_query(model: type, request: Request) -> Any:
    """The query string as ``model`` (repeatable fields as lists); a bad field is a 400 naming it."""
    data: dict[str, Any] = {}
    for key in request.query_params:
        values = request.query_params.getlist(key)
        data[key] = values if key in _LIST_FIELDS else values[-1]
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        field = ".".join(str(p) for p in exc.errors()[0]["loc"]) or "query"
        raise KhError("bad_request", f"{field}: invalid") from None


def _cursor_key(settings: Any) -> bytes:
    path = settings.cursor_key_file
    if path is None:
        raise RuntimeError("KH_CURSOR_KEY_FILE is not set")
    return Path(path).read_bytes().strip()


def build_web_routes(web: WebContext, deps: Any, settings: Any) -> list[Route]:
    async def me(call: ToolCall, request: Request, user: WebUser) -> dict[str, Any]:
        datasets = await load_catalog(call.conn)
        return {
            "email": user.email,
            "groups": sorted(user.groups),
            "approver_groups": sorted(user.approver_groups),
            "admin": user.admin,
            "admin_url": settings.admin_url if user.admin else None,
            "csrf": csrf_token(web.key, user.iat, user.email),
            "datasets": [d.name for d in datasets],
            "session_expires_at": _iso_utc(user.iat + web.session_ttl),
        }

    async def documents(call: ToolCall, request: Request, user: WebUser) -> dict[str, Any]:
        params = parse_query(DocumentListParams, request)
        return await list_documents(call, params, _cursor_key(settings), user.email)

    async def facet_counts(call: ToolCall, request: Request, user: WebUser) -> dict[str, Any]:
        return await facets(call, web.config.ui)

    async def ui_config(request: Request) -> Response:
        route = "/api/v1/ui/config"
        if "authorization" in request.headers:
            METRICS.web_request(route, 401)
            return error_response(401, "unauthorized", UNAUTHORIZED)
        answer = ui_config_answer(web.config)
        answer["font_family"] = answer["font_family"] or ""  # the contract (p1) types it as a string
        METRICS.web_request(route, 200)
        return json_ok(answer)

    def route(path: str, handler: Any) -> Route:
        return Route(path, rest_guard(web, deps, path, handler), methods=["GET"])

    return [
        *build_session_routes(web),
        *static_routes(web.config, settings),
        route("/api/v1/me", me),
        Route("/api/v1/ui/config", ui_config, methods=["GET"]),
        route("/api/v1/facets", facet_counts),
        route("/api/v1/documents", documents),
        route("/api/v1/documents/{id}", document_detail),
        route("/api/v1/documents/{id}/revisions", document_revisions),
        route("/api/v1/documents/{id}/content", document_content),
        route("/api/v1/documents/{id}/original", make_original(settings.download_concurrency)),
        route("/api/v1/records/{id}", record_detail),
        route("/api/v1/search", search_hits),
        route("/api/v1/datasets", datasets_list),
        route("/api/v1/datasets/{name}/rows", dataset_rows),
        *[Route(path, fn, methods=[m]) for path, m, fn in review_routes(web, deps, settings)],
    ]
