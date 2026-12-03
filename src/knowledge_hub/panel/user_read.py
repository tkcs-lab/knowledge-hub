"""``GET /api/user/overview`` and ``GET /api/user/sources`` (plan 107, 3.3): what the person may see."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from knowledge_hub import catalog_view
from knowledge_hub.config import KhConfig
from knowledge_hub.config_watch import config_digest
from knowledge_hub.db.caller_tx import caller_tx
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.gate import AudienceRoute
from knowledge_hub.panel.health import run_user_checks
from knowledge_hub.panel.person import PersonView, load_person_view

SOURCES_TTL = 60
_RANK = {"ok": 0, "n/a": 0, "warn": 1, "fail": 2}

LABEL_COUNTS = (
    "SELECT l AS name, count(*) FROM kh.documents d, unnest(d.labels) AS l"
    " WHERE d.superseded_by IS NULL AND d.tier = 'T0' GROUP BY l"
)
DOC_COUNTS = (
    "SELECT repo, audience, tier, count(*), max(indexed_at) FROM kh.documents"
    " WHERE superseded_by IS NULL GROUP BY repo, audience, tier"
)
RECORDS = "SELECT * FROM kh.source_summary() ORDER BY audience, source, key_name"
DATASETS = "SELECT name, title, description, audiences FROM kh.datasets ORDER BY name"
SYNCS = (
    "SELECT DISTINCT ON (dataset, audience) dataset, audience, started_at, finished_at, rows_seen, outdated"
    " FROM kh.dataset_syncs ORDER BY dataset, audience, started_at DESC"
)


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def overall(checks: list[dict[str, str]]) -> str:
    worst = max((_RANK.get(c["status"], 2) for c in checks), default=0)
    return ("ok", "warn", "fail")[worst]


def _empty_overview(view: PersonView) -> dict[str, Any]:
    return {
        "email": view.person.email,
        "is_admin": view.person.is_admin,
        "held": [],
        "labels": [],
        "groups": [],
        "status": None,
    }


async def _overview(ctx: PanelContext, view: PersonView) -> dict[str, Any]:
    config, membership = view.config, view.membership
    if not view.held:
        return _empty_overview(view)
    async with caller_tx(ctx.app_pool, view.caller, read_only=True) as conn:
        cur = await conn.execute(LABEL_COUNTS)
        counts = {name: n for name, n in await cur.fetchall()}
    labels = [
        {**label, "documents": counts.get(label["name"], 0)}
        for label in catalog_view.build_labels(config.labels, config.archived_label_set)
    ]
    groups = [
        {
            "name": g["name"],
            "repo": g["repo"],
            "approvers": [{"login": a["login"], "email": a["email"]} for a in g["approvers"]],
            "held": g["name"] in view.held,
        }
        for g in catalog_view.build_groups(config, membership)["groups"]
    ]
    checks = await run_user_checks(ctx)
    return {
        "email": view.person.email,
        "is_admin": view.person.is_admin,
        "held": sorted(view.held),
        "labels": labels,
        "groups": groups,
        "status": {"overall": overall(checks), "checks": checks},
    }


def _group_sources(
    config: KhConfig,
    group: str,
    docs: dict[tuple[str, str, str], tuple[int, datetime | None]],
    records: list[dict[str, Any]],
    datasets: list[tuple[str, str, str, list[str]]],
    syncs: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    def doc_fields(repo: str, tier: str) -> dict[str, Any]:
        count, last = docs.get((repo, group, tier), (0, None))
        return {"documents": count, "last_document_at": _iso(last)}

    repo = config.repo_for_group(group)
    t0a = [
        {
            "repo": name,
            "dirs": config.tech_dirs(name),
            "labels": config.visible_labels(config.tech_labels(name)),
            **doc_fields(name, "T0a"),
        }
        for name in config.tech_repo_names
        if config.tech_audience(name) == group
    ]
    return {
        "group": group,
        "t0": {"repo": repo, **doc_fields(repo, "T0")},
        "t0a": t0a,
        "t3": {
            "records": [
                {k: v for k, v in r.items() if k != "audience"} for r in records if r["audience"] == group
            ],
            "datasets": [
                {"name": n, "title": t, "description": d, "last_sync": syncs.get((n, group))}
                for n, t, d, audiences in datasets
                if group in audiences
            ],
        },
    }


async def _sources(ctx: PanelContext, view: PersonView) -> dict[str, Any]:
    if not view.held:
        return {"groups": []}
    key = (config_digest(view.config), tuple(sorted(view.held)))
    now = ctx.now()
    hit = ctx.source_cache.get(key)
    if hit is not None and now - hit[0] < SOURCES_TTL:
        return hit[1]
    async with caller_tx(ctx.app_pool, view.caller, read_only=True) as conn:
        docs = {
            (repo, audience, tier): (n, last)
            for repo, audience, tier, n, last in await (await conn.execute(DOC_COUNTS)).fetchall()
        }
        records = [
            {
                "audience": audience,
                "source": source,
                "key_id": key_id,
                "key_name": key_name,
                "workflow_url": workflow_url,
                "key_status": key_status,
                "live": live,
                "outdated": outdated,
                "first_at": _iso(first_at),
                "last_at": _iso(last_at),
            }
            for (
                audience,
                source,
                key_id,
                key_name,
                workflow_url,
                key_status,
                live,
                outdated,
                first_at,
                last_at,
            ) in await (await conn.execute(RECORDS)).fetchall()
        ]
        datasets = [
            (name, title, description, list(audiences))
            for name, title, description, audiences in await (await conn.execute(DATASETS)).fetchall()
        ]
        syncs = {
            (dataset, audience): {
                "started_at": _iso(started),
                "finished_at": _iso(finished),
                "rows_seen": rows_seen,
                "outdated": outdated,
            }
            for dataset, audience, started, finished, rows_seen, outdated in await (
                await conn.execute(SYNCS)
            ).fetchall()
        }
    body = {
        "groups": [_group_sources(view.config, g, docs, records, datasets, syncs) for g in sorted(view.held)]
    }
    ctx.source_cache[key] = (now, body)
    return body


def build_user_read_routes(ctx: PanelContext) -> list[AudienceRoute]:
    async def overview(request: Request) -> Response:
        view = await load_person_view(request, ctx)
        if isinstance(view, JSONResponse):
            return view
        return JSONResponse(await _overview(ctx, view))

    async def sources(request: Request) -> Response:
        view = await load_person_view(request, ctx)
        if isinstance(view, JSONResponse):
            return view
        return JSONResponse(await _sources(ctx, view))

    return [
        AudienceRoute("/api/user/overview", overview, audience="user", methods=["GET"]),
        AudienceRoute("/api/user/sources", sources, audience="user", methods=["GET"]),
    ]
