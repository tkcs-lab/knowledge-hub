"""The reader build served by the hub: client routes, hashed assets and branding files (plan 115, 3.12).

The build is package data in ``knowledge_hub/webui/dist/`` (``index.html`` plus hashed ``assets/``); it is
absent in a plain checkout. Page head and headers come from ``knowledge_hub.webpage``.
"""

from __future__ import annotations

import base64
import os
import secrets
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from knowledge_hub.branding import branding_response, ui_config_answer
from knowledge_hub.webpage import page_headers, render_page

INDEX_PAGE = "index.html"
CLIENT_ROUTES = (
    "/",
    "/signin",
    "/library",
    "/library/{rest:path}",
    "/search",
    "/datasets",
    "/datasets/{rest:path}",
    "/reviews",
    "/reviews/{rest:path}",
    "/doc/{rest:path}",
    "/rec/{rest:path}",
    "/profile",
)
IMMUTABLE = "public, max-age=31536000, immutable"


def dist_file(directory: Path, rel: str) -> Path | None:
    """A regular file below ``directory`` (realpath guard), or None."""
    if "\x00" in rel:
        return None
    base = os.path.realpath(directory)
    full = os.path.realpath(os.path.join(base, rel))
    if os.path.commonpath([base, full]) != base or not os.path.isfile(full):
        return None
    return Path(full)


def asset_response(directory: Path, rel: str) -> Response:
    found = dist_file(directory / "assets", rel)
    if found is None:
        return JSONResponse({"error": "not_found", "detail": ""}, status_code=404)
    return FileResponse(found, headers={"Cache-Control": IMMUTABLE})


def client_page(directory: Path, config: Any) -> Response:
    page = dist_file(directory, INDEX_PAGE)
    if page is None:
        return JSONResponse(
            {"error": "not_built", "detail": "the web application is not built"}, status_code=503
        )
    answer = ui_config_answer(config)
    nonce = base64.b64encode(secrets.token_bytes(16)).decode()
    body = render_page(page.read_text(encoding="utf-8"), answer["name"], answer["favicon_url"], nonce)
    return Response(body, media_type="text/html", headers=page_headers(nonce))


def static_routes(config: Any, settings: Any) -> list[Route]:
    async def page(request: Request) -> Response:
        return client_page(settings.webui_directory, config)

    async def assets(request: Request) -> Response:
        return asset_response(settings.webui_directory, request.path_params["path"])

    async def branding(request: Request) -> Response:
        directory = settings.branding_directory
        if directory is None:
            return Response(status_code=404)
        return await branding_response(request.path_params["name"], config, directory)

    return [
        *[Route(path, page, methods=["GET"]) for path in CLIENT_ROUTES],
        Route("/assets/{path:path}", assets, methods=["GET"]),
        Route("/branding/{name}", branding, methods=["GET"]),
    ]
