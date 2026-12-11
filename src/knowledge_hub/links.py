"""Links into the browser application, for MCP answers (plan 3.15). A link grants nothing: opening one
goes through sign-in and row-level security like any page."""

import uuid

from knowledge_hub.settings import Settings


def doc_url(
    settings: Settings, ident: uuid.UUID | str, page: int | None = None, revision: int | None = None
) -> str | None:
    """``<public>/doc/<uuid>[/v/<n>][#page=<p>]``; ``None`` without a public URL or the web application."""
    if not settings.public_url or not settings.web_enabled:
        return None
    url = f"{settings.public_url.rstrip('/')}/doc/{ident}"
    if revision is not None:
        url += f"/v/{revision}"
    if page is not None:
        url += f"#page={page}"
    return url
