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


def hub_url(settings: Settings, item_id: str) -> str:
    """``<public>/read/<id>`` for a ``doc:`` or ``rec:`` id when the read page is on, else ``""``."""
    if not settings.read_enabled or not item_id.startswith(("doc:", "rec:")):
        return ""
    return f"{settings.public_url.rstrip('/')}/read/{item_id}"


def lifecycle(is_doc: bool, stale: bool, outdated: bool) -> str:
    """``superseded`` (document) or ``outdated`` (record) beat ``stale``; else ``current``."""
    if outdated:
        return "superseded" if is_doc else "outdated"
    return "stale" if stale else "current"


def citation_text(
    title: str,
    revision: int | None,
    heading_path: str | None,
    page_from: int | None,
    page_to: int | None,
    hub_url: str,
    record_date: str = "",
) -> str:
    """One citation line: the title, the non-empty parts in parentheses, then the link."""
    parts: list[str] = []
    if revision is not None:
        parts.append(f"rev {revision}")
    if heading_path:
        parts.append(heading_path)
    if page_from is not None:
        if page_to is None or page_to == page_from:
            parts.append(f"p. {page_from}")
        else:
            parts.append(f"pp. {page_from}-{page_to}")
    if record_date:
        parts.append(f"record {record_date}")
    out = f"{title} ({', '.join(parts)})" if parts else title
    return f"{out} {hub_url}" if hub_url else out
