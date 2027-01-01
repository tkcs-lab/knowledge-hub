"""The Library list and the facet counts (plan 115, 3.7), always under the caller's row-level security."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any
from urllib.parse import urlencode

from psycopg.rows import dict_row

from knowledge_hub.api.models import DocumentListParams
from knowledge_hub.links import doc_url
from knowledge_hub.mcp.errors import KhError, ToolCall
from knowledge_hub.search.snippet import doubt
from knowledge_hub.search.sql import assessment_lateral
from knowledge_hub.web.cursor import decode_list_cursor, encode_list_cursor
from knowledge_hub.zones import local_only_groups

BAD_LABEL = "labels: unknown label"
BAD_DATE = "{name}: must be a date, YYYY-MM-DD"

NOT_CONVERTED = {"assessment": None, "assessment_reasons": None, "recognition": None, "provisional": None}

# sort -> (ORDER BY, the value column the keyset compares, direction of that value)
_ORDER = {
    "updated_desc": "d.updated_at DESC, d.id ASC",
    "updated_asc": "d.updated_at ASC, d.id ASC",
    "title_asc": "lower(d.title) ASC, d.id ASC",
    "title_desc": "lower(d.title) DESC, d.id ASC",
    "review_by_asc": "d.review_by ASC NULLS LAST, d.id ASC",
}
_COLUMNS = (
    "d.id, d.title, d.audience, d.labels, d.authority, d.state, d.stale, d.review_by, d.source,"
    " d.source_ref, d.source_url, d.updated_at, d.superseded_by, d.active_rendition,"
    " lower(d.title) AS title_key"
)


def canonical_filters(params: DocumentListParams) -> str:
    """The filter part of the request as one canonical query string (a cursor is bound to it)."""
    pairs: list[tuple[str, str]] = [("labels", v) for v in sorted(set(params.labels))]
    pairs += [("authority", v) for v in sorted(set(params.authority))]
    for name in ("prefix", "label", "source", "group", "q_title", "updated_after", "updated_before"):
        value = getattr(params, name)
        if value not in (None, ""):
            pairs.append((name, str(value)))
    if params.stale is not None:
        pairs.append(("stale", str(params.stale).lower()))
    if params.include_superseded:
        pairs.append(("include_superseded", "true"))
    if params.confidentiality:
        pairs.append(("confidentiality", params.confidentiality))
    return urlencode(sorted(pairs))


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _date(name: str, value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise KhError("bad_request", BAD_DATE.format(name=name)) from None


def _where(
    call: ToolCall, params: DocumentListParams, local: frozenset[str]
) -> tuple[list[str], list[Any]]:
    cfg = call.deps.config
    where = ["d.state = 'published'"]
    args: list[Any] = []
    if not params.include_superseded:
        where.append("d.superseded_by IS NULL")
    labels = list(params.labels)
    if params.prefix and params.label:
        labels.append(params.prefix + params.label)
    if set(labels) & cfg.archived_label_set:
        raise KhError("bad_request", BAD_LABEL)
    if labels:
        where.append("d.labels @> %s::text[]")
        args.append(sorted(set(labels)))
    if params.prefix and not params.label:
        where.append(
            "EXISTS (SELECT 1 FROM unnest(d.labels) AS l"
            " WHERE left(l, %s) = %s AND NOT (l = ANY(%s::text[])))"
        )
        args += [len(params.prefix), params.prefix, sorted(cfg.archived_label_set)]
    if params.source:
        where.append("d.source = %s")
        args.append(params.source)
    if params.group:
        where.append("d.audience = %s")
        args.append(params.group)
    if params.authority:
        where.append("d.authority = ANY(%s)")
        args.append(sorted(set(params.authority)))
    if params.stale is not None:
        where.append("d.stale = %s")
        args.append(params.stale)
    if params.updated_after:
        day = _date("updated_after", params.updated_after)
        where.append("d.updated_at >= %s")
        args.append(dt.datetime.combine(day, dt.time(), dt.UTC))
    if params.updated_before:
        day = _date("updated_before", params.updated_before) + dt.timedelta(days=1)
        where.append("d.updated_at < %s")
        args.append(dt.datetime.combine(day, dt.time(), dt.UTC))
    if params.confidentiality:
        # an empty group list makes ``= ANY`` false, so "local_only" gives an empty page and "shared" all rows
        negate = "" if params.confidentiality == "local_only" else "NOT "
        where.append(f"{negate}d.audience = ANY(%s)")
        args.append(sorted(local))
    if params.q_title:
        where.append("(d.title ILIKE %s OR d.source_ref ILIKE %s)")
        args += [_like(params.q_title)] * 2
    return where, args


def _keyset(sort: str, last: Any, ident: uuid.UUID) -> tuple[str, list[Any]]:
    """The condition for the rows after ``(last, ident)`` in ``sort`` order."""
    try:
        if sort in ("updated_desc", "updated_asc"):
            when = dt.datetime.fromisoformat(last) if isinstance(last, str) else None
            if when is None:
                raise ValueError
            op = "<" if sort == "updated_desc" else ">"
            return f"(d.updated_at {op} %s OR (d.updated_at = %s AND d.id > %s))", [when, when, ident]
        if sort in ("title_asc", "title_desc"):
            if not isinstance(last, str):
                raise ValueError
            op = ">" if sort == "title_asc" else "<"
            return f"(lower(d.title) {op} %s OR (lower(d.title) = %s AND d.id > %s))", [last, last, ident]
        if last is None:  # review_by_asc: the NULLs come last
            return "(d.review_by IS NULL AND d.id > %s)", [ident]
        day = dt.date.fromisoformat(last)
        return (
            "(d.review_by > %s OR d.review_by IS NULL OR (d.review_by = %s AND d.id > %s))",
            [day, day, ident],
        )
    except (ValueError, TypeError):
        raise KhError("bad_request", "cursor: invalid") from None


def _sort_value(sort: str, row: dict[str, Any]) -> str | None:
    if sort.startswith("updated"):
        return row["updated_at"].isoformat()
    if sort.startswith("title"):
        return row["title_key"]
    return row["review_by"].isoformat() if row["review_by"] is not None else None


async def _revisions(call: ToolCall, rows: list[dict[str, Any]]) -> dict[Any, tuple[Any, str | None]]:
    """Published revision number and content type, and the active rendition's state, of the page's rows."""
    if not rows:
        return {}
    async with call.conn.cursor() as cur:
        await cur.execute(
            "SELECT d.id, kh.published_revision(d.id), rn.state"
            " FROM kh.documents d LEFT JOIN kh.renditions rn ON rn.id = d.active_rendition"
            " WHERE d.id = ANY(%s)",
            ([r["id"] for r in rows],),
        )
        return {i: (rev, state) for i, rev, state in await cur.fetchall()}


async def _doubts(call: ToolCall, rows: list[dict[str, Any]]) -> dict[Any, dict[str, Any]]:
    """The 3.11 fields of the converted documents on the page (newest assessment of the active text)."""
    if not rows:
        return {}
    async with call.conn.cursor() as cur:
        await cur.execute(
            "SELECT d.id, asm.outcome, asm.checks, coalesce(rc.kind, 'legacy'), kh.provisional(d.id)"
            " FROM kh.documents d JOIN kh.renditions rn ON rn.id = d.active_rendition"
            " LEFT JOIN kh.recognitions rc ON rc.id = rn.recognition_id"
            " LEFT JOIN LATERAL " + assessment_lateral("rn") + " asm ON true"
            " WHERE d.id = ANY(%s)",
            ([r["id"] for r in rows],),
        )
        found = await cur.fetchall()
    out: dict[Any, dict[str, Any]] = {}
    for ident, outcome, checks, recognition, provisional in found:
        shown = doubt(
            converted=True, outcome=outcome, checks=checks, recognition=recognition, place=None
        ).fields()
        out[ident] = {
            "assessment": shown["assessment"],
            "assessment_reasons": shown["assessment_reasons"],
            "recognition": shown["recognition"],
            "provisional": provisional,
        }
    return out


async def list_documents(
    call: ToolCall, params: DocumentListParams, cursor_key: bytes, email: str
) -> dict[str, Any]:
    """One page of published, readable documents: ``{"items": [DocumentRow], "next_cursor": str | None}``."""
    sort = params.sort
    filters = canonical_filters(params)
    local = await local_only_groups(call.conn, call.deps.config)
    where, args = _where(call, params, local)
    if params.cursor:
        last, ident = decode_list_cursor(cursor_key, email, sort, filters, params.cursor)
        cond, more = _keyset(sort, last, ident)
        where.append(cond)
        args += more
    sql = (
        f"SELECT {_COLUMNS} FROM kh.documents d WHERE {' AND '.join(where)}"
        f" ORDER BY {_ORDER[sort]} LIMIT %s"
    )
    async with call.conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(sql, [*args, params.limit + 1])
        rows = await cur.fetchall()
    more_rows = len(rows) > params.limit
    rows = rows[: params.limit]
    revs = await _revisions(call, rows)
    doubts = await _doubts(call, rows)
    visible = call.deps.config.visible_labels
    items = []
    for row in rows:
        rev, rendition_state = revs.get(row["id"], (None, None))
        items.append(
            {
                "id": f"doc:{row['id']}",
                "uuid": str(row["id"]),
                "title": row["title"],
                "group": row["audience"],
                "labels": visible(row["labels"] or []),
                "authority": row["authority"],
                "state": row["state"],
                "stale": bool(row["stale"]),
                "review_by": row["review_by"].isoformat() if row["review_by"] is not None else None,
                "source": row["source"] or "",
                "source_ref": row["source_ref"] or "",
                "source_url": row["source_url"] or "",
                "content_type": rev["content_type"] if rev else None,
                "extraction": rendition_state if rendition_state in ("passed", "degraded") else None,
                "revision": rev["number"] if rev else None,
                "updated_at": row["updated_at"].isoformat(),
                "superseded_by": f"doc:{row['superseded_by']}" if row["superseded_by"] is not None else None,
                "url": doc_url(call.deps.settings, row["id"]),
                "local_only": row["audience"] in local,
                **doubts.get(row["id"], NOT_CONVERTED),
            }
        )
    next_cursor = None
    if more_rows and rows:
        last = rows[-1]
        next_cursor = encode_list_cursor(
            cursor_key, email, sort, (_sort_value(sort, last), last["id"]), filters
        )
    return {"items": items, "next_cursor": next_cursor}


async def facets(call: ToolCall, ui: Any) -> dict[str, Any]:
    """Counts over the published, readable, not superseded documents (row-level security does the hiding)."""
    hidden = call.deps.config.archived_label_set
    async with call.conn.cursor() as cur:
        await cur.execute(
            "SELECT l, count(*) FROM kh.documents d, unnest(d.labels) AS l"
            " WHERE d.state = 'published' AND d.superseded_by IS NULL GROUP BY l"
        )
        by_label = {label: int(n) for label, n in await cur.fetchall() if label not in hidden}
        await cur.execute(
            "SELECT source, count(*) FROM kh.documents d"
            " WHERE d.state = 'published' AND d.superseded_by IS NULL GROUP BY source"
            " ORDER BY count(*) DESC, source"
        )
        sources = [{"source": s, "count": int(n)} for s, n in await cur.fetchall()]
        await cur.execute(
            "SELECT audience, count(*) FROM kh.documents d"
            " WHERE d.state = 'published' AND d.superseded_by IS NULL GROUP BY audience"
            " ORDER BY count(*) DESC, audience"
        )
        groups = [{"group": g, "count": int(n)} for g, n in await cur.fetchall()]
        await cur.execute(
            "SELECT a.name, a.rank, count(d.id) FROM kh.authority a"
            " LEFT JOIN kh.documents d ON d.authority = a.name AND d.state = 'published'"
            " AND d.superseded_by IS NULL GROUP BY a.name, a.rank ORDER BY a.rank DESC, a.name"
        )
        authority = [{"name": n, "rank": int(r), "count": int(c)} for n, r, c in await cur.fetchall()]
    out = []
    for facet in ui.facets:
        values = [
            {"label": label[len(facet.prefix) :], "count": count}
            for label, count in by_label.items()
            if label.startswith(facet.prefix) and len(label) > len(facet.prefix)
        ]
        values.sort(key=lambda v: (-v["count"], v["label"]))
        out.append({"prefix": facet.prefix, "title": facet.title, "values": values})
    return {"facets": out, "sources": sources, "groups": groups, "authority": authority}
