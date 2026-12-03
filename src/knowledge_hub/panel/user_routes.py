"""Routes for every signed-in person under ``/api/user/`` (later phases append to this list)."""

from __future__ import annotations

from starlette.routing import Route

from knowledge_hub.panel.context import PanelContext


def build_user_routes(ctx: PanelContext) -> list[Route]:
    # Each route added here is marked with mark(routes, "user").
    return []
