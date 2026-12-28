"""REST reads of one document, its revisions, a record and search (plan 115, 3.7, 3.9 and 3.10).

Every handler runs inside ``rest_guard`` (the caller's transaction, row-level security); a missing row and a
row the caller may not read answer the same 404.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from psycopg.rows import dict_row
from starlette.requests import Request

from knowledge_hub.api.models import SearchParams
from knowledge_hub.links import doc_url
from knowledge_hub.mcp import errors
from knowledge_hub.mcp.errors import KhError, ToolCall
from knowledge_hub.tools.docs import get_doc
from knowledge_hub.tools.search import search
from knowledge_hub.web.people import WebUser
from knowledge_hub.zones import local_only_groups


def parse_uuid(raw: str) -> uuid.UUID:
    """A bare canonical lower-case UUID from a path; anything else is a 400 naming ``id``."""
    try:
        parsed = uuid.UUID(raw)
    except ValueError:
        raise KhError("bad_request", "id: invalid") from None
    if str(parsed) != raw:
        raise KhError("bad_request", "id: invalid")
    return parsed


async def _history(call: ToolCall, key: uuid.UUID) -> list[dict[str, Any]]:
    async with call.conn.cursor() as cur:
        await cur.execute("SELECT kh.document_history(%s)", (key,))
        rows = await cur.fetchall()
    out: list[dict[str, Any]] = []
    for (value,) in rows:
        out.append(json.loads(value) if isinstance(value, str) else value)
    return out


async def _superseded_title(call: ToolCall, doc_id: str) -> str | None:
    if not doc_id:
        return None
    async with call.conn.cursor(row_factory=dict_row) as cur:
        await cur.execute("SELECT title FROM kh.documents WHERE id = %s", (doc_id.removeprefix("doc:"),))
        row = await cur.fetchone()
    return row["title"] if row is not None else None


async def document_detail(call: ToolCall, request: Request, user: WebUser) -> dict[str, Any]:
    key = parse_uuid(request.path_params["id"])
    answer = await get_doc(call, f"doc:{key}")  # a hidden or missing document: not found
    answer.pop("body", None)
    answer["url"] = doc_url(call.deps.settings, key)
    answer["superseded_by_title"] = await _superseded_title(call, answer["superseded_by"])
    answer["history_count"] = len(await _history(call, key))
    answer["local_only"] = answer["audience"] in await local_only_groups(call.conn, call.deps.config)
    return answer


async def document_revisions(call: ToolCall, request: Request, user: WebUser) -> dict[str, Any]:
    key = parse_uuid(request.path_params["id"])
    async with call.conn.cursor() as cur:  # hidden and missing answer alike
        await cur.execute("SELECT 1 FROM kh.documents WHERE id = %s", (key,))
        if await cur.fetchone() is None:
            raise KhError("not_found", errors.NOT_FOUND)
    items = await _history(call, key)
    if not items:  # not published, or not readable
        raise KhError("not_found", errors.NOT_FOUND)
    for item in items:
        item["url"] = doc_url(call.deps.settings, key, revision=item["number"])
    return {"items": items}


async def record_detail(call: ToolCall, request: Request, user: WebUser) -> dict[str, Any]:
    key = parse_uuid(request.path_params["id"])
    answer = await get_doc(call, f"rec:{key}")
    answer["local_only"] = answer["audience"] in await local_only_groups(call.conn, call.deps.config)
    return answer


async def search_hits(call: ToolCall, request: Request, user: WebUser) -> dict[str, Any]:
    from knowledge_hub.web.routes import parse_query

    params: SearchParams = parse_query(SearchParams, request)
    answer = await search(
        call,
        params.q,
        min_authority=params.min_authority or "",
        authority=params.authority,
        labels=params.labels,
        audience=params.audience or "",
        limit=params.limit,
        cursor=params.cursor or "",
        include_outdated=params.include_outdated,
    )
    local = await local_only_groups(call.conn, call.deps.config)
    for hit in answer["hits"]:
        hit["local_only"] = hit["audience"] in local
        is_doc = hit["id"].startswith("doc:")
        hit["url"] = doc_url(call.deps.settings, hit["id"][4:], page=hit["page_from"]) if is_doc else None
    answer["next_cursor"] = answer["next_cursor"] or None
    return answer
