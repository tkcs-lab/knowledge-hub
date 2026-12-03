"""Routes for every signed-in person under ``/api/user/`` (later phases append to this list)."""

from __future__ import annotations

from starlette.routing import Route

from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.prs_read import build_prs_read_routes
from knowledge_hub.panel.prs_write import build_prs_write_routes
from knowledge_hub.panel.user_docs import build_user_docs_routes
from knowledge_hub.panel.user_read import build_user_read_routes


def build_user_routes(ctx: PanelContext) -> list[Route]:
    # Each builder makes its own user routes; a route left unmarked defaults to admin (deny by default).
    return [*build_user_read_routes(ctx), *build_user_docs_routes(ctx),
        *build_prs_read_routes(ctx), *build_prs_write_routes(ctx),
    ]
