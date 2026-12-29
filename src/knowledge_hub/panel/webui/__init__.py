"""The admin build served by the panel (plan 115, 3.4 and 3.12).

The build is package data in ``dist/`` (``admin.html`` plus hashed ``assets/``); it is absent in a plain
checkout. Page head and headers come from ``knowledge_hub.webpage``, never from hub code.
"""

from __future__ import annotations

import base64
import secrets
from pathlib import Path

from starlette.responses import JSONResponse, Response

from knowledge_hub.branding import ui_config_answer
from knowledge_hub.config import ConfigError, KhConfig
from knowledge_hub.webpage import dist_file, page_headers, render_page

DEFAULT_DIST = Path(__file__).parent / "dist"
ADMIN_PAGE = "admin.html"
ADMIN_ROUTES = (
    "/", "/groups", "/people", "/labels", "/documents", "/datasets", "/authority", "/processing", "/pipeline",
    "/keys", "/audit", "/usage",
)


def admin_page(directory: Path, config: KhConfig | ConfigError) -> Response:
    page = dist_file(directory, ADMIN_PAGE)
    if page is None:
        return JSONResponse(
            {"error": "not_built", "detail": "the admin application is not built"}, status_code=503
        )
    title, favicon = "Knowledge Hub", None
    if isinstance(config, KhConfig):
        answer = ui_config_answer(config)
        title, favicon = answer["name"], answer["favicon_url"]
    nonce = base64.b64encode(secrets.token_bytes(16)).decode()
    body = render_page(page.read_text(encoding="utf-8"), title, favicon, nonce)
    return Response(body, media_type="text/html", headers=page_headers(nonce))
