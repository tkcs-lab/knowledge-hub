"""Read API of the panel: ``/api/me``, labels, groups, datasets and pipeline."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import psycopg
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from knowledge_hub.branding import ui_config_answer
from knowledge_hub.config import ConfigError, KhConfig, governance_digest
from knowledge_hub.datasets.model import COLUMN_RE, DATASET_NAME_MAX, DATASET_NAME_PATTERN, MAX_TEXT
from knowledge_hub.panel import masking, stats
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.ops import MAX_DESCRIPTION, PREVIEWABLE_OPS
from knowledge_hub.revisions import lifecycle

log = logging.getLogger(__name__)

RENDITION_STATES = ("queued", "running", "passed", "degraded", "failed", "superseded")
MAX_LIMIT = 200
DEFAULT_LIMIT = 50
MAX_DAYS = 180
DEFAULT_DAYS = 30
TOP_DOCUMENTS = 10
FILTER_CHARS = 100
DOCUMENT_LIMIT = 40


class BadQuery(ValueError):
    """A query parameter that is not valid; answered as 400 ``bad_args``."""


def _config_sha256(ctx: PanelContext) -> str | None:
    path = ctx.settings.config_file
    if path is None:
        return None
    try:
        return sha256(Path(path).read_text().encode()).hexdigest()
    except OSError:
        return None


POLICY_COLUMNS = (
    "audience", "kind", "sources", "scope", "content_types", "authority", "max_authority", "labels",
    "operations", "publish", "on_update", "reduced_authority", "on_source_delete", "approver_group",
)


async def load_authority(pool: Any) -> list[dict[str, Any]]:
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT name, rank, weight, description FROM kh.authority ORDER BY rank")
        rows = await cur.fetchall()
    return [{"name": n, "rank": r, "weight": float(w), "description": d} for n, r, w, d in rows]


async def load_policies(pool: Any) -> tuple[list[dict[str, Any]], str | None, str | None]:
    """The stored policies, the digest of the applied governance and when it was applied."""
    cols = ", ".join(POLICY_COLUMNS)
    async with pool.connection() as conn:
        cur = await conn.execute(f"SELECT name, {cols} FROM kh.policies ORDER BY name")  # noqa: S608 (constants)
        rows = await cur.fetchall()
        cur = await conn.execute("SELECT config_digest, applied_at FROM kh.governance_state WHERE id = 1")
        state = await cur.fetchone()
    policies = [{"name": r[0], **dict(zip(POLICY_COLUMNS, r[1:], strict=True))} for r in rows]
    applied_at = state[1].isoformat() if state and state[1] is not None else None
    return policies, (state[0] if state else None), applied_at


def _limit(request: Request) -> int:
    raw = request.query_params.get("limit")
    if raw is None:
        return DEFAULT_LIMIT
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= MAX_LIMIT:
        raise BadQuery(f"limit must be 1 to {MAX_LIMIT}")
    return int(raw)


def encode_cursor(created_at: datetime, row_id: str) -> str:
    raw = f"{created_at.astimezone(UTC).isoformat()}|{row_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(value: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode()
        stamp, _, ident = raw.partition("|")
        at = datetime.fromisoformat(stamp)
        if at.tzinfo is None:
            raise ValueError("no zone")
        return at, uuid.UUID(ident)
    except (ValueError, binascii.Error, UnicodeError) as exc:
        raise BadQuery("before is not valid") from exc


_RENDITION_SELECT = (
    "SELECT r.id, r.document_id, d.title, d.audience, r.state, rv.content_type, r.created_at,"
    " r.finished_at, r.quality, r.diagnostics, r.versions, r.accepted_by"
    " FROM kh.renditions r JOIN kh.documents d ON d.id = r.document_id"
    " LEFT JOIN LATERAL (SELECT v.content_type FROM kh.document_revisions v"
    " WHERE v.document_id = r.document_id AND v.sha256 = r.sha256 LIMIT 1) rv ON true"
)


def _rendition(row: tuple[Any, ...], local: frozenset[str]) -> dict[str, Any]:
    rid, doc, title, group, state, ctype, created, finished, quality, diagnostics, versions, accepted = row
    quality, diagnostics = quality or {}, diagnostics or {}
    errors = [
        {
            "category": str(e.get("category", "")),
            "message": masking.mask(str(e.get("message", "")), group, local),
        }
        for e in diagnostics.get("errors") or []
        if isinstance(e, dict)
    ]
    return {
        "id": str(rid),
        "document": f"doc:{doc}",
        "title": masking.mask(title, group, local),
        "group": group,
        "state": state,
        "content_type": ctype,
        "created_at": _iso(created),
        "finished_at": _iso(finished),
        "reasons": list(quality.get("reasons") or []),
        "metrics": _metrics(quality.get("metrics") or {}, group, local),
        "diagnostics_errors": errors,
        "versions": versions or {},
        "accepted_by": accepted,
    }


def _metrics(metrics: dict[str, Any], group: str, local: frozenset[str]) -> dict[str, Any]:
    """The rendition's metrics; a local-only group loses its picture fingerprints, the counts stay."""
    if group in local and "described_images" in metrics:
        return {k: v for k, v in metrics.items() if k != "described_images"}
    return metrics


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


async def list_renditions(
    pool: Any,
    state: str | None,
    doc: uuid.UUID | None,
    limit: int,
    before: tuple[datetime, uuid.UUID] | None,
    local: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    where, params = [], []
    if state is not None:
        where.append("r.state = %s")
        params.append(state)
    if doc is not None:
        where.append("r.document_id = %s")
        params.append(doc)
    if before is not None:
        where.append("(r.created_at, r.id) < (%s, %s)")
        params.extend(before)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    async with stats._read(pool) as conn:
        cur = await conn.execute(
            f"{_RENDITION_SELECT}{clause} ORDER BY r.created_at DESC, r.id DESC LIMIT %s",  # noqa: S608
            [*params, limit + 1],
        )
        rows = await cur.fetchall()
    items = [_rendition(r, local) for r in rows[:limit]]
    nxt = encode_cursor(rows[limit - 1][6], str(rows[limit - 1][0])) if len(rows) > limit else None
    return {"items": items, "next": nxt}


async def get_rendition(
    pool: Any, rendition: uuid.UUID, local: frozenset[str] = frozenset()
) -> dict[str, Any] | None:
    async with stats._read(pool) as conn:
        cur = await conn.execute(f"{_RENDITION_SELECT} WHERE r.id = %s", (rendition,))  # noqa: S608
        row = await cur.fetchone()
    return None if row is None else _rendition(row, local)


async def list_admin_documents(
    pool: Any,
    local: frozenset[str],
    *,
    audience: str | None,
    source: str | None,
    policy: str | None,
    state: str,
    limit: int,
    after: uuid.UUID | None,
) -> dict[str, Any]:
    """One page of ``kh.documents``; title, source reference and link of a local-only group are masked."""
    async with stats._read(pool) as conn:
        items, nxt = await lifecycle.list_documents(
            conn,
            local_groups=local,
            audience=audience,
            source=source,
            policy=policy,
            states=(state,),
            limit=limit,
            after=after,
        )
    for item in items:
        for key in ("title", "source_ref", "source_url"):
            item[key] = masking.mask(item[key], item["audience"], local)
    return {"items": items, "next": nxt}


async def _local_documents(pool: Any, targets: list[str], local: frozenset[str]) -> set[str]:
    """The ``doc:`` targets whose document is local-only, or gone (its group is then unknown)."""
    ids: dict[str, str] = {}
    for target in targets:
        try:
            ids[str(uuid.UUID(target.removeprefix("doc:")))] = target
        except ValueError:
            continue
    if not ids:
        return set()
    async with stats._read(pool) as conn:
        cur = await conn.execute(
            "SELECT id::text, audience FROM kh.documents WHERE id = ANY(%s::uuid[])", (list(ids),)
        )
        found = dict(await cur.fetchall())
    return {t for i, t in ids.items() if i not in found or found[i] in local}


async def list_audit(
    pool: Any,
    since: date | None,
    action: str | None,
    target: str | None,
    before: int | None,
    limit: int,
    local: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    where, params = [], []
    for clause, value in (
        ("at >= %s", since), ("action = %s", action), ("target = %s", target), ("id < %s", before),
    ):
        if value is not None:
            where.append(clause)
            params.append(value)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    async with stats._read(pool) as conn:
        cur = await conn.execute(
            "SELECT id, at, actor_sub, actor_type, action, target, policy, detail"  # noqa: S608
            f" FROM kh.audit_events{clause} ORDER BY id DESC LIMIT %s",
            [*params, limit + 1],
        )
        rows = await cur.fetchall()
    items = [
        {
            "id": r[0], "at": _iso(r[1]), "actor_sub": r[2], "actor_type": r[3], "action": r[4],
            "target": r[5], "policy": r[6], "detail": r[7] or {},
        }
        for r in rows[:limit]
    ]
    # a ``withdrawn`` event carries the source_ref of its document, which can be a revealing path
    masked = await _local_documents(
        pool, [i["target"] for i in items if i["target"].startswith("doc:") and "source_ref" in i["detail"]],
        local,
    )
    for item in items:
        if item["target"] in masked:
            item["detail"] = {**item["detail"], "source_ref": masking.MASKED}
    return {"items": items, "next": str(items[-1]["id"]) if len(rows) > limit else None}


async def usage(pool: Any, days: int, local: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Counts per day and for the most opened documents; never a query text and never ``who``."""
    async with stats._read(pool) as conn:
        cur = await conn.execute(
            "SELECT (at AT TIME ZONE 'UTC')::date AS day,"
            " count(*) FILTER (WHERE kind = 'search'), count(*) FILTER (WHERE kind = 'open'),"
            " count(DISTINCT who) FROM kh.usage_events"
            " WHERE at >= now() - make_interval(days => %s) GROUP BY 1 ORDER BY 1 DESC",
            (days,),
        )
        per_day = await cur.fetchall()
        cur = await conn.execute(
            "SELECT substr(e.owner_keys[1], 5)::uuid AS doc, count(*) AS opens FROM kh.usage_events e"
            " WHERE e.kind = 'open' AND e.owner_keys[1] LIKE 'doc:%%'"
            " AND e.at >= now() - make_interval(days => %s)"
            " GROUP BY 1 ORDER BY opens DESC, doc LIMIT %s",
            (days, TOP_DOCUMENTS),
        )
        tops = await cur.fetchall()
        titles: dict[Any, str] = {}
        audiences: dict[Any, str] = {}
        if tops:
            cur = await conn.execute(
                "SELECT id, title, audience FROM kh.documents WHERE id = ANY(%s)", ([t[0] for t in tops],)
            )
            for doc_id, title, audience in await cur.fetchall():
                titles[doc_id], audiences[doc_id] = title, audience
    return {
        "days": [
            {"day": d.isoformat(), "searches": s, "opens": o, "people": p} for d, s, o, p in per_day
        ],
        "top_documents": [
            {
                "id": f"doc:{doc}",
                "title": masking.mask(titles.get(doc, ""), audiences.get(doc), local),
                "opens": n,
            }
            for doc, n in tops
        ],
    }


_KEYS_SQL = (
    "SELECT id, name, audience, tools, policy, created_by, created_at, expires_at, last_used_at, revoked_at"
    " FROM kh.api_keys ORDER BY created_at, id"
)


def _read_keys(dsn: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as conn:
        conn.execute("SET statement_timeout = '5s'")
        conn.execute("SET default_transaction_read_only = on")
        return conn.execute(_KEYS_SQL).fetchall()


async def list_keys(ctx: PanelContext) -> dict[str, Any] | None:
    """The hub keys without ``secret_sha256``; ``None`` without a migrator password file."""
    hub = ctx.hub_settings
    if hub is None or hub.db_migrator_password_file is None:
        return None
    rows = await asyncio.to_thread(_read_keys, hub.dsn("migrator"))
    return {
        "items": [
            {
                "id": r[0], "name": r[1], "group": r[2], "tools": list(r[3]), "policy": r[4],
                "created_by": r[5], "created_at": _iso(r[6]), "expires_at": _iso(r[7]),
                "last_used_at": _iso(r[8]), "revoked_at": _iso(r[9]),
            }
            for r in rows
        ]
    }


def _mask_dataset(dataset: dict[str, Any], local: frozenset[str]) -> dict[str, Any]:
    audiences = dataset.get("audiences") or []
    out = dict(dataset)
    for key in ("title", "description"):
        if key in out:
            out[key] = masking.mask(out[key], audiences, local)
    out["columns"] = [_mask_column(c, audiences, local) for c in dataset.get("columns", [])]
    return out


def _mask_column(column: dict[str, Any], audiences: list[str], local: frozenset[str]) -> dict[str, Any]:
    out = dict(column)
    for key in ("label", "source_name"):
        if key in out:
            out[key] = masking.mask(out[key], audiences, local)
    if "choices" in out:
        out["choices"] = [masking.mask(v, audiences, local) for v in out["choices"] or []]
    return out


def _error(status: int, code: str, detail: str = "") -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail}, status_code=status)


def _load(ctx: PanelContext) -> KhConfig | JSONResponse:
    try:
        return ctx.load_config()
    except ConfigError as exc:
        return _error(503, "config_invalid", str(exc))


def build_read_routes(ctx: PanelContext) -> list[Route]:
    def with_config(
        handler: Callable[[Request, KhConfig], Awaitable[dict[str, Any]]],
    ) -> Callable[[Request], Awaitable[Response]]:
        async def endpoint(request: Request) -> Response:
            config = _load(ctx)
            if isinstance(config, JSONResponse):
                return config
            return JSONResponse(await handler(request, config))

        return endpoint

    async def me(request: Request) -> Response:
        return JSONResponse(
            {
                "email": getattr(request.state, "email", None),
                "config_sha256": _config_sha256(ctx),
                "previewable_ops": PREVIEWABLE_OPS,
            }
        )

    async def labels(request: Request, config: KhConfig) -> dict[str, Any]:
        usage = await stats.label_usage(ctx.pool)
        archived = config.archived_label_set
        return {
            "labels": [
                {
                    "name": name,
                    "description": description,
                    "archived": name in archived,
                    "documents": usage.get(name, {}).get("documents", 0),
                    "records": usage.get(name, {}).get("records", 0),
                }
                for name, description in config.labels.items()
            ],
            "config_sha256": _config_sha256(ctx),
        }

    async def groups(request: Request, config: KhConfig) -> dict[str, Any]:
        per_group = await stats.group_stats(ctx.pool)
        applied = await masking.applied_local_groups(ctx.pool)
        return {
            "groups": [
                {
                    "name": name,
                    "archived": group.archived,
                    "local_only": group.local_only,
                    "local_only_applied": name in applied,
                    "members": list(group.members),
                    "approvers": list(group.approvers),
                    "directory": {
                        provider: {"members": list(ref.members), "approvers": list(ref.approvers)}
                        for provider, ref in group.directory.items()
                    },
                    "stats": per_group.get(name) or stats.empty_group_stats(),
                }
                for name, group in config.groups.items()
            ],
            "people": [{"login": login, "email": email} for login, email in config.people.items()],
            "config_sha256": _config_sha256(ctx),
        }

    async def ui_config(request: Request, config: KhConfig) -> dict[str, Any]:
        return ui_config_answer(config)

    async def authority(request: Request) -> Response:
        return JSONResponse({"authority": await load_authority(ctx.pool)})

    async def policies(request: Request, config: KhConfig) -> dict[str, Any]:
        rows, applied_digest, applied_at = await load_policies(ctx.pool)
        wanted = governance_digest(config)
        return {
            "policies": rows,
            "applied_digest": applied_digest,
            "applied_at": applied_at,
            "config_digest": wanted,
            "in_sync": applied_digest == wanted,
        }

    async def datasets(request: Request) -> Response:
        config = _load(ctx)
        loaded = not isinstance(config, JSONResponse)
        # group names are company-wide (plan 128, 3.3); only content of local-only groups is masked,
        # and a local-only group is not offered as an audience of a public dataset
        local = await masking.local_groups(ctx.pool, config) if loaded else None
        options = [g for g in config.groups if config.is_active(g) and g not in local] if loaded else []
        rules = {
            "name_pattern": DATASET_NAME_PATTERN,
            "name_max": DATASET_NAME_MAX,
            "title_max": MAX_TEXT,
            "description_max": MAX_DESCRIPTION,
            "column_pattern": COLUMN_RE.pattern,
            "column_max": 63,
        }
        # without a loadable kh.yaml a mark that is only there cannot be read: every dataset is masked
        catalog = [
            _mask_dataset(d, frozenset(d.get("audiences") or ()) if local is None else local)
            for d in await stats.dataset_catalog(ctx.pool)
        ]
        return JSONResponse({"datasets": catalog, "audience_options": options, "rules": rules})

    async def pipeline(request: Request, config: KhConfig) -> dict[str, Any]:
        answer = await stats.pipeline(ctx.pool)
        local = await masking.local_groups(ctx.pool, config)
        # a job carries no group: when any group is local-only every error text is withheld
        for job in answer.get("failed", []):
            job["last_error"] = masking.mask(job.get("last_error"), local, local)
        return answer

    def guarded(
        handler: Callable[[Request], Awaitable[Response]],
    ) -> Callable[[Request], Awaitable[Response]]:
        async def endpoint(request: Request) -> Response:
            try:
                return await handler(request)
            except BadQuery as exc:
                return _error(400, "bad_args", str(exc))
            except (psycopg.Error, OSError):
                log.exception("panel read failed: %s", request.url.path)
                return JSONResponse({"error": "unavailable"}, status_code=503)

        return endpoint

    async def renditions(request: Request) -> Response:
        q = request.query_params
        state = q.get("state")
        if state is not None and state not in RENDITION_STATES:
            raise BadQuery("state is not valid")
        doc = None
        if q.get("doc"):
            raw = q["doc"].removeprefix("doc:")
            try:
                doc = uuid.UUID(raw)
            except ValueError as exc:
                raise BadQuery("doc is not valid") from exc
        before = decode_cursor(q["before"]) if q.get("before") else None
        config = _load(ctx)
        if isinstance(config, JSONResponse):
            return config
        local = await masking.local_groups(ctx.pool, config)
        return JSONResponse(await list_renditions(ctx.pool, state, doc, _limit(request), before, local))

    async def rendition(request: Request) -> Response:
        try:
            rid = uuid.UUID(request.path_params["id"])
        except ValueError:
            return _error(404, "not_found")
        config = _load(ctx)
        if isinstance(config, JSONResponse):
            return config
        found = await get_rendition(ctx.pool, rid, await masking.local_groups(ctx.pool, config))
        return _error(404, "not_found") if found is None else JSONResponse(found)

    async def documents(request: Request) -> Response:
        q = request.query_params
        state = q.get("state", "published")
        if state not in lifecycle.STATES:
            raise BadQuery("state is not valid")
        raw = q.get("limit")
        limit = DOCUMENT_LIMIT
        if raw is not None:
            if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= DOCUMENT_LIMIT:
                raise BadQuery(f"limit must be 1 to {DOCUMENT_LIMIT}")
            limit = int(raw)
        after = None
        if q.get("after"):
            try:
                after = lifecycle.parse_id(q["after"])
            except lifecycle.BadDocumentId as exc:
                raise BadQuery("after is not valid") from exc
        filters = {k: q.get(k) or None for k in ("audience", "source", "policy")}
        if any(v is not None and len(v) > FILTER_CHARS for v in filters.values()):
            raise BadQuery("filter is too long")
        config = _load(ctx)
        if isinstance(config, JSONResponse):
            return config
        local = await masking.local_groups(ctx.pool, config)
        return JSONResponse(
            await list_admin_documents(ctx.pool, local, state=state, limit=limit, after=after, **filters)
        )

    async def keys(request: Request) -> Response:
        answer = await list_keys(ctx)
        if answer is None:
            return JSONResponse({"error": "unavailable"}, status_code=503)
        return JSONResponse(answer)

    async def audit_events(request: Request) -> Response:
        q = request.query_params
        since = None
        if q.get("since"):
            try:
                since = date.fromisoformat(q["since"][:10]) if len(q["since"]) >= 10 else None
                if since is None:
                    raise ValueError
            except ValueError as exc:
                raise BadQuery("since is not valid") from exc
        before = None
        if q.get("before"):
            if not q["before"].isascii() or not q["before"].isdigit() or int(q["before"]) > 2**62:
                raise BadQuery("before is not valid")
            before = int(q["before"])
        action, target = q.get("action") or None, q.get("target") or None
        if any(v is not None and len(v) > FILTER_CHARS for v in (action, target)):
            raise BadQuery("filter is too long")
        config = _load(ctx)
        if isinstance(config, JSONResponse):
            return config
        local = await masking.local_groups(ctx.pool, config)
        return JSONResponse(await list_audit(ctx.pool, since, action, target, before, _limit(request), local))

    async def usage_counts(request: Request) -> Response:
        raw = request.query_params.get("days")
        days = DEFAULT_DAYS
        if raw is not None:
            if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= MAX_DAYS:
                raise BadQuery(f"days must be 1 to {MAX_DAYS}")
            days = int(raw)
        config = _load(ctx)
        if isinstance(config, JSONResponse):
            return config
        return JSONResponse(await usage(ctx.pool, days, await masking.local_groups(ctx.pool, config)))

    return [
        Route("/api/renditions", guarded(renditions), methods=["GET"]),
        Route("/api/renditions/{id}", guarded(rendition), methods=["GET"]),
        Route("/api/documents", guarded(documents), methods=["GET"]),
        Route("/api/keys", guarded(keys), methods=["GET"]),
        Route("/api/audit", guarded(audit_events), methods=["GET"]),
        Route("/api/usage", guarded(usage_counts), methods=["GET"]),
        Route("/api/me", me, methods=["GET"]),
        Route("/api/ui/config", with_config(ui_config), methods=["GET"]),
        Route("/api/labels", with_config(labels), methods=["GET"]),
        Route("/api/groups", with_config(groups), methods=["GET"]),
        Route("/api/authority", authority, methods=["GET"]),
        Route("/api/policies", with_config(policies), methods=["GET"]),
        Route("/api/datasets", datasets, methods=["GET"]),
        Route("/api/pipeline", with_config(pipeline), methods=["GET"]),
    ]
