"""``GET /api/user/documents`` and ``/api/user/documents/{doc_id}`` (plan 107, 3.3): the document browser."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from knowledge_hub.config import LABEL_RE, KhConfig
from knowledge_hub.db.caller_tx import caller_tx
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.gate import AudienceRoute
from knowledge_hub.panel.person import PersonView, load_person_view

DEFAULT_LIMIT = 50
MAX_Q = 100
MAX_OFFSET = 100000
TIERS = {"T0": ["T0"], "T0a": ["T0a"], "all": ["T0", "T0a"]}

LIST_SQL = (
    "SELECT id, title, audience, tier, repo, path, labels, review_by, stale, updated_at,"
    " count(*) OVER () AS total FROM kh.documents"
    " WHERE superseded_by IS NULL AND tier = ANY(%s)"
    " AND (%s = '' OR %s = ANY(labels)) AND (%s = '' OR audience = %s)"
    " AND (%s = '' OR title ILIKE %s ESCAPE '\\')"
    " ORDER BY title, id LIMIT %s OFFSET %s"
)
DETAIL_SQL = (
    "SELECT id, title, audience, tier, repo, path, labels, review_by, stale, updated_at,"
    " body, commit_sha, superseded_by FROM kh.documents WHERE id = %s"
)


def like_escape(text: str) -> str:
    """Escape backslash, percent and underscore so ``text`` matches literally inside ILIKE."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _source_link(config: KhConfig, repo: str, commit_sha: str, path: str) -> str:
    """Link into the original repository of a T0a document (as ``tools/docs.py``); empty without one."""
    tech = config.tech_repos.get(repo)
    if tech is None or not tech.origin_url:
        return ""
    return f"{tech.origin_url}/blob/{commit_sha}/{path}"


def _bad(name: str) -> JSONResponse:
    return JSONResponse({"error": "bad_args", "detail": name}, status_code=400)


def _not_found() -> JSONResponse:
    return JSONResponse({"error": "not_found", "detail": ""}, status_code=404)


def _int(value: str | None, default: int, low: int, high: int) -> int | None:
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError:
        return None
    return number if low <= number <= high else None


def _iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _fields(config: KhConfig, row: Any) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        "title": row[1],
        "group": row[2],
        "tier": row[3],
        "repo": row[4],
        "path": row[5],
        "labels": config.visible_labels(row[6] or []),
        "review_by": _iso(row[7]),
        "stale": bool(row[8]),
        "updated_at": _iso(row[9]),
    }


async def _list(ctx: PanelContext, view: PersonView, request: Request) -> Response:
    params = request.query_params
    config = view.config
    label = params.get("label", "")
    if label and not (
        LABEL_RE.fullmatch(label) and label in config.labels and label not in config.archived_label_set
    ):
        return _bad("label")
    tier = params.get("tier", "T0")
    if tier not in TIERS:
        return _bad("tier")
    group = params.get("group", "")
    if group and group not in view.held:
        return _bad("group")
    q = params.get("q", "")
    if len(q) > MAX_Q:
        return _bad("q")
    limit = _int(params.get("limit"), DEFAULT_LIMIT, 1, 100)
    if limit is None:
        return _bad("limit")
    offset = _int(params.get("offset"), 0, 0, MAX_OFFSET)
    if offset is None:
        return _bad("offset")
    if not view.held:
        return JSONResponse({"documents": [], "total": 0, "offset": offset, "limit": limit})
    pattern = f"%{like_escape(q)}%" if q else ""
    args = (TIERS[tier], label, label, group, group, q, pattern, limit, offset)
    async with caller_tx(ctx.app_pool, view.caller, read_only=True) as conn:
        rows = await (await conn.execute(LIST_SQL, args)).fetchall()
    return JSONResponse(
        {
            "documents": [_fields(config, row) for row in rows],
            "total": rows[0][10] if rows else 0,
            "offset": offset,
            "limit": limit,
        }
    )


async def _detail(ctx: PanelContext, view: PersonView, doc_id: str) -> Response:
    try:
        key = uuid.UUID(doc_id)
    except ValueError:
        return _not_found()
    if not view.held:
        return _not_found()
    async with caller_tx(ctx.app_pool, view.caller, read_only=True) as conn:
        row = await (await conn.execute(DETAIL_SQL, (key,))).fetchone()
    if row is None:
        return _not_found()
    body = _fields(view.config, row)
    body.update(
        {
            "body": row[10],
            "commit_sha": row[11],
            "superseded_by": str(row[12]) if row[12] is not None else None,
            "source_link": _source_link(view.config, row[4], row[11], row[5]) if row[3] == "T0a" else "",
            "unreviewed": row[3] == "T0a",
        }
    )
    return JSONResponse(body)


def build_user_docs_routes(ctx: PanelContext) -> list[AudienceRoute]:
    async def documents(request: Request) -> Response:
        view = await load_person_view(request, ctx)
        if isinstance(view, JSONResponse):
            return view
        return await _list(ctx, view, request)

    async def document(request: Request) -> Response:
        view = await load_person_view(request, ctx)
        if isinstance(view, JSONResponse):
            return view
        return await _detail(ctx, view, request.path_params["doc_id"])

    return [
        AudienceRoute("/api/user/documents", documents, audience="user", methods=["GET"]),
        AudienceRoute("/api/user/documents/{doc_id}", document, audience="user", methods=["GET"]),
    ]
