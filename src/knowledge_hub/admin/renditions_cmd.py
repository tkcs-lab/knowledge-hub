"""``kh renditions list|show``: the rendition rows as JSON lines, never artifact content (plan 111, 3.15)."""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from typing import Any

import psycopg

from knowledge_hub.admin.cli import add_common
from knowledge_hub.config import load_config
from knowledge_hub.settings import Settings, load_settings
from knowledge_hub.tools.docs import parse_id

_STATES = ("queued", "running", "passed", "degraded", "failed", "superseded")

_COLUMNS = (
    "id, document_id, sha256, config_hash, processor, state, accepted_by, job_id, quality, diagnostics,"
    " versions, config, artifacts, created_at, finished_at"
)

_SELECT = f"SELECT {_COLUMNS} FROM kh.renditions"


def _row(row: tuple[Any, ...]) -> dict[str, Any]:
    (rid, doc, sha, chash, processor, state, accepted_by, job_id, quality, diagnostics, versions, config,
     artifacts, created_at, finished_at) = row
    return {
        "id": str(rid),
        "document": f"doc:{doc}",
        "sha256": sha,
        "config_hash": chash,
        "processor": processor,
        "state": state,
        "accepted_by": accepted_by,
        "job_id": job_id,
        "quality": quality,
        "diagnostics": diagnostics,
        "versions": versions,
        "config": config,
        # keys, hashes and sizes only: the content stays in the blob store
        "artifacts": {
            name: {k: ref.get(k) for k in ("key", "sha256", "size")}
            for name, ref in (artifacts or {}).items()
            if isinstance(ref, dict)
        },
        "created_at": created_at.isoformat(),
        "finished_at": None if finished_at is None else finished_at.isoformat(),
    }


async def list_renditions(
    settings: Settings, doc: uuid.UUID | None, state: str | None, limit: int
) -> list[dict]:
    async with await psycopg.AsyncConnection.connect(settings.dsn("indexer")) as conn:
        cur = await conn.execute(
            _SELECT + " WHERE (%(doc)s::uuid IS NULL OR document_id = %(doc)s::uuid)"
            " AND (%(state)s::text IS NULL OR state = %(state)s::text)"
            " ORDER BY created_at DESC, id LIMIT %(limit)s",
            {"doc": None if doc is None else str(doc), "state": state, "limit": limit},
        )
        return [_row(r) for r in await cur.fetchall()]


async def show_rendition(settings: Settings, rendition: uuid.UUID) -> dict | None:
    async with await psycopg.AsyncConnection.connect(settings.dsn("indexer")) as conn:
        cur = await conn.execute(_SELECT + " WHERE id = %s", (str(rendition),))
        row = await cur.fetchone()
        return None if row is None else _row(row)


def _print(rows: list[dict]) -> None:
    for row in rows:
        print(json.dumps(row, ensure_ascii=False, sort_keys=True))


async def _run(args: argparse.Namespace) -> int:
    try:
        settings = load_settings()
        load_config(args.config)
    except ValueError as exc:
        print(exc)
        return 2
    try:
        if args.action == "list":
            doc = None
            if args.doc is not None:
                parsed = parse_id(args.doc)
                if parsed is None or parsed[0] != "doc":
                    print("renditions: --doc needs doc:<uuid>")
                    return 2
                doc = parsed[1]
            if args.limit < 1:
                print("renditions: --limit must be at least 1")
                return 2
            _print(await list_renditions(settings, doc, args.state, args.limit))
            return 0
        try:
            rendition = uuid.UUID(args.rendition)
        except ValueError:
            print("renditions: RENDITION must be a UUID")
            return 2
        row = await show_rendition(settings, rendition)
        if row is None:
            print(f"renditions: no rendition {rendition}")
            return 1
        _print([row])
        return 0
    except (psycopg.Error, OSError) as exc:
        print(f"renditions: {' '.join(str(exc).split())}")
        return 2


def _renditions(args: argparse.Namespace) -> int:
    return asyncio.run(_run(args))


def register(sub: Any) -> None:
    parser = sub.add_parser("renditions", help="show the rendition rows (diagnostics, no content)")
    actions = parser.add_subparsers(dest="action", required=True)
    lst = actions.add_parser("list", help="list renditions, newest first")
    lst.add_argument("--doc", help="only this document, doc:<uuid>")
    lst.add_argument("--state", choices=_STATES, help="only this state")
    lst.add_argument("--limit", type=int, default=100)
    add_common(lst, mutating=False)
    show = actions.add_parser("show", help="show one rendition")
    show.add_argument("rendition", metavar="RENDITION", help="the rendition id")
    add_common(show, mutating=False)
    parser.set_defaults(func=_renditions)
