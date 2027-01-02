"""REST content, original download and datasets (plan 115, 3.7, 3.11 and 3.19).

Every handler runs inside ``rest_guard`` (the caller's transaction, row-level security). A missing document,
a hidden one and a revision the caller may not read all answer the same 404.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from psycopg.rows import dict_row
from starlette.requests import Request
from starlette.responses import Response

from knowledge_hub.api.models import ContentParams, DatasetRowsParams
from knowledge_hub.datasets.catalog import load_dataset
from knowledge_hub.mcp import errors
from knowledge_hub.mcp.errors import KhError, ToolCall, kh_error
from knowledge_hub.metrics import METRICS
from knowledge_hub.processing.artifacts import read_artifact
from knowledge_hub.processing.formats import NATIVE_TYPES
from knowledge_hub.revisions.store import read_verified
from knowledge_hub.tools.datasets import list_datasets, query
from knowledge_hub.usage import UsageEvent
from knowledge_hub.web.guard import error_response
from knowledge_hub.web.people import WebUser
from knowledge_hub.web.reads import parse_uuid
from knowledge_hub.zones import local_only_groups

MAX_CONTENT_BYTES = 1024 * 1024
DOWNLOAD_BUSY = "too many downloads in progress, try again shortly"
_EXTENSIONS = {
    "application/pdf": "pdf",
    "text/markdown": "md",
    "text/plain": "txt",
    "text/html": "html",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/tiff": "tiff",
}
_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")


def _not_found() -> KhError:
    return kh_error("not_found", errors.NOT_FOUND)


def _revision_param(request: Request) -> int | None:
    from knowledge_hub.web.routes import parse_query

    params: ContentParams = parse_query(ContentParams, request)
    return params.revision


def filename(title: str, content_type: str) -> str:
    """``<title sanitized>.<ext>``: ASCII letters, digits and ``._ -`` only, at most 100 title characters."""
    stem = _UNSAFE.sub("_", title).strip(" ._-")[:100].strip(" ._-") or "document"
    ext = _EXTENSIONS.get(content_type, "bin")
    return f"{stem}.{ext}"


async def _published(call: ToolCall, key: uuid.UUID) -> dict[str, Any] | None:
    async with call.conn.cursor() as cur:
        await cur.execute("SELECT kh.published_revision(%s)", (key,))
        row = await cur.fetchone()
    value = row[0] if row is not None else None
    return json.loads(value) if isinstance(value, str) else value


async def _revision(call: ToolCall, key: uuid.UUID, number: int | None) -> dict[str, Any]:
    """The revision to serve (blob, hash, type, number, and for the published one its active rendition).

    The published revision comes from ``kh.published_revision``; any other number goes through
    ``kh.reader_revision`` (published and retired revisions since the last move, nothing else).
    """
    published = await _published(call, key)
    if published is not None and (number is None or number == published["number"]):
        return published
    if number is None:
        raise _not_found()
    async with call.conn.cursor() as cur:
        await cur.execute("SELECT kh.reader_revision(%s, %s)", (key, number))
        row = await cur.fetchone()
    value = row[0] if row is not None else None
    if value is None:
        raise _not_found()
    return json.loads(value) if isinstance(value, str) else value


# The state a superseded rendition had before it was replaced, as its quality says (as a restore sets it).
_SHOWN_STATE = (
    "CASE WHEN r.state <> 'superseded' THEN r.state"
    " WHEN r.quality ->> 'state' IN ('passed', 'degraded') THEN r.quality ->> 'state'"
    " WHEN jsonb_array_length(coalesce(r.quality -> 'reasons', '[]'::jsonb)) = 0 THEN 'passed'"
    " ELSE 'degraded' END"
)


async def _rendition_of(call: ToolCall, key: uuid.UUID, rev: dict[str, Any]) -> dict[str, Any] | None:
    """The usable rendition (passed or degraded, with Markdown) of the revision's original."""
    if "rendition" in rev:  # the published revision carries its active rendition
        active = rev["rendition"]
        if active is None or active["state"] not in ("passed", "degraded") or not active["markdown_key"]:
            return None
        return {
            "id": active["id"],
            "state": active["state"],
            "key": active["markdown_key"],
            "sha256": active["markdown_sha256"],
        }
    # A retired revision: the active rendition when it is of the same original, else the newest one of that
    # original that was ever active (a superseded one included). A result that was never active (a held
    # native replacement, an enhanced candidate) is not shown; row-level security hides it from kh_app too.
    async with call.conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            "SELECT r.id, " + _SHOWN_STATE + " AS state, r.artifacts -> 'markdown' ->> 'key' AS key,"
            " r.artifacts -> 'markdown' ->> 'sha256' AS sha256"
            " FROM kh.renditions r JOIN kh.documents d ON d.id = r.document_id"
            " WHERE r.document_id = %s AND r.sha256 = %s"
            " AND (r.id = d.active_rendition OR r.first_active_at IS NOT NULL)"
            " AND r.state IN ('passed', 'degraded', 'superseded')"
            " AND r.artifacts -> 'markdown' ->> 'key' IS NOT NULL"
            " ORDER BY (r.id = d.active_rendition) DESC, r.first_active_at DESC NULLS LAST,"
            " r.finished_at DESC NULLS LAST LIMIT 1",
            (key, rev["sha256"]),
        )
        row = await cur.fetchone()
    return None if row is None else {**row, "id": str(row["id"])}


def _cut(data: bytes) -> tuple[str, bool]:
    """The text of ``data`` cut to 1 MiB on a character boundary, and whether it was cut."""
    cut = len(data) > MAX_CONTENT_BYTES
    return data[:MAX_CONTENT_BYTES].decode("utf-8", errors="ignore" if cut else "replace"), cut


async def document_content(call: ToolCall, request: Request, user: WebUser) -> dict[str, Any]:
    key = parse_uuid(request.path_params["id"])
    number = _revision_param(request)
    blobs = call.deps.blobs
    if blobs is None:
        raise RuntimeError("no blob store configured")
    rev = await _revision(call, key, number)
    call.events.append(UsageEvent.opened(f"doc:{key}"))
    if rev["content_type"] in NATIVE_TYPES:
        data = await read_verified(blobs, rev["blob_key"], rev["sha256"])
        body, truncated = _cut(data)
        fmt = "markdown" if rev["content_type"] == "text/markdown" else "text"
        return {"format": fmt, "body": body, "truncated": truncated, "extraction": None, "rendition": None}
    rendition = await _rendition_of(call, key, rev)
    if rendition is None:
        raise _not_found()
    data = await read_artifact(blobs, {"key": rendition["key"], "sha256": rendition["sha256"]})
    body, truncated = _cut(data)
    return {
        "format": "markdown",
        "body": body,
        "truncated": truncated,
        "extraction": rendition["state"],
        "rendition": rendition["id"],
    }


def make_original(concurrency: int) -> Callable[[ToolCall, Request, WebUser], Awaitable[Response]]:
    """The download handler; at most ``concurrency`` run at once in this process, the rest answer 429."""
    slots = asyncio.Semaphore(concurrency)

    async def document_original(call: ToolCall, request: Request, user: WebUser) -> Response:
        if slots.locked():  # tried without waiting
            METRICS.download("limited")
            return error_response(429, "rate_limited", DOWNLOAD_BUSY, retry_after=1)
        await slots.acquire()
        try:
            return await _serve_original(call, request)
        finally:
            slots.release()

    return document_original


async def _serve_original(call: ToolCall, request: Request) -> Response:
    key = parse_uuid(request.path_params["id"])
    number = _revision_param(request)
    blobs = call.deps.blobs
    if blobs is None:
        raise RuntimeError("no blob store configured")
    try:
        rev = await _revision(call, key, number)
    except KhError as exc:
        if exc.code == "not_found":
            METRICS.download("not_found")
        raise
    etag = f'"{rev["sha256"]}"'
    headers = {
        "Cache-Control": "private, max-age=0, must-revalidate",
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'",
    }
    if etag in {t.strip() for t in request.headers.get("if-none-match", "").split(",")}:
        return Response(status_code=304, headers=headers)  # nothing is delivered, nothing is audited
    data = await read_verified(blobs, rev["blob_key"], rev["sha256"])
    async with call.conn.cursor() as cur:
        await cur.execute(
            "SELECT kh.audit_put('original_downloaded', %s, '', %s::jsonb)",
            (f"doc:{key}", json.dumps({"revision": rev["number"]})),
        )
    METRICS.download("ok")
    title = await _title(call, key, rev)
    ctype = rev["content_type"]
    headers["Content-Disposition"] = f'attachment; filename="{filename(title, ctype)}"'
    media = "application/pdf" if ctype == "application/pdf" else "application/octet-stream"
    return Response(data, media_type=media, headers=headers)


async def _title(call: ToolCall, key: uuid.UUID, rev: dict[str, Any]) -> str:
    if rev.get("title"):
        return str(rev["title"])
    async with call.conn.cursor() as cur:
        await cur.execute("SELECT title FROM kh.documents WHERE id = %s", (key,))
        row = await cur.fetchone()
    return str(row[0]) if row is not None else ""


async def datasets_list(call: ToolCall, request: Request, user: WebUser) -> dict[str, Any]:
    answer = await list_datasets(call)
    local = await local_only_groups(call.conn, call.deps.config)
    for dataset in answer["datasets"]:
        dataset["local_only"] = bool(local.intersection(dataset["audiences"]))
    return answer


async def dataset_rows(call: ToolCall, request: Request, user: WebUser) -> dict[str, Any]:
    from knowledge_hub.web.routes import parse_query

    name = request.path_params["name"]
    params: DatasetRowsParams = parse_query(DatasetRowsParams, request)
    ds = await load_dataset(call.conn, name)
    if ds is None:
        raise kh_error("unknown_dataset", errors.UNKNOWN_DATASET)
    select = [c.name for c in ds.columns if not c.sensitive]
    return await query(
        call,
        dataset=name,
        select=select,
        where=params.where,
        order=params.order,
        limit=params.limit,
        include_outdated=params.include_outdated,
        as_of=params.as_of,
    )

