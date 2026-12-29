"""``kh document list|withdraw|purge``: list, withdraw and purge documents as administrator (plan 157)."""

from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import os
from datetime import timedelta
from pathlib import Path
from typing import Any

import psycopg

from knowledge_hub.admin.cli import add_common
from knowledge_hub.config import KhConfig, load_config
from knowledge_hub.deps import build_deps, close_deps
from knowledge_hub.revisions import lifecycle, object_queue
from knowledge_hub.settings import Settings, load_settings
from knowledge_hub.zones import local_only_groups

MAX_IDS = 500
LOCK_TIMEOUT = "5s"


class DocumentError(Exception):
    """A refusal to print as ``documents: <text>``, with its exit status."""

    def __init__(self, text: str, status: int = 1) -> None:
        super().__init__(text)
        self.status = status


def _load(args: argparse.Namespace) -> tuple[KhConfig, Settings]:
    if args.config is None:
        raise DocumentError("--config or KH_CONFIG_FILE is required", 2)
    try:
        return load_config(args.config), load_settings()
    except ValueError as exc:  # ConfigError and pydantic's ValidationError are ValueErrors
        raise DocumentError(str(exc), 2) from None


def _limit(value: str) -> int:
    n = int(value)
    if not 1 <= n <= 500:
        raise argparse.ArgumentTypeError("--limit is from 1 to 500")
    return n


def _after(value: str) -> str:
    try:
        lifecycle.parse_id(value)
    except lifecycle.BadDocumentId:
        raise argparse.ArgumentTypeError("--after is doc:<uuid>") from None
    return value


async def do_list(
    settings: Settings, config: KhConfig, *, states: list[str], limit: int, after: str | None, **filters: Any
) -> dict[str, Any]:
    conn = await psycopg.AsyncConnection.connect(settings.dsn("migrator"))
    async with conn, conn.transaction():
        local = await local_only_groups(conn, config)
        items, nxt = await lifecycle.list_documents(
            conn, local_groups=local, states=states, limit=limit,
            after=None if after is None else lifecycle.parse_id(after), **filters,
        )
    return {"items": items, "next": nxt}


async def _list(args: argparse.Namespace) -> int:
    config, settings = _load(args)
    result = await do_list(
        settings, config, audience=args.audience, source=args.source, policy=args.policy,
        states=args.state or ["published"], limit=args.limit, after=args.after,
    )
    if args.json:
        print(json.dumps(result))
        return 0
    for item in result["items"]:
        keys = ("id", "audience", "state", "source", "source_ref", "policy")
        row = [item[k] for k in keys]
        print("\t".join(" ".join(str(part).split()) for part in row))
    return 0


def _withdraw_item(item: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "audience", "state", "revisions", "pending", "renditions", "chunks")
    return {k: item[k] for k in keys}


async def do_withdraw(
    settings: Settings, email: str, ids: list[Any], *, confirm: str | None
) -> dict[str, Any]:
    """Preview (``confirm`` None) or apply the withdrawal in one transaction as ``kh_migrator``."""
    dry_run = confirm is None
    conn = await psycopg.AsyncConnection.connect(settings.dsn("migrator"))
    try:
        async with conn, conn.transaction():
            await conn.execute(
                "SELECT set_config('kh.sub', %s, true), set_config('kh.principal_type', 'admin', true),"
                f" set_config('lock_timeout', '{LOCK_TIMEOUT}', true)",
                (f"admin:{email}",),
            )
            if dry_run:
                await conn.execute("SET TRANSACTION READ ONLY")
            items = await lifecycle.preview(conn, "withdraw", ids, lock=not dry_run)
            known = {item["id"] for item in items}
            for one in ids:
                if lifecycle.doc_id(one) not in known:
                    raise DocumentError(f"unknown document {lifecycle.doc_id(one)}")
            digest = lifecycle.digest_of("withdraw", items)
            if not dry_run:
                if not hmac.compare_digest(digest, confirm or ""):
                    raise DocumentError("the documents changed since the preview; preview again", 2)
                await conn.execute("SELECT kh.admin_withdraw_documents(%s)", (ids,))
    except (psycopg.errors.LockNotAvailable, psycopg.errors.DeadlockDetected):
        raise DocumentError("another operation is using one of these documents; try again") from None
    withdrawn = sum(1 for item in items if item["state"] != "withdrawn")
    return {
        "digest": digest,
        "operation": "withdraw",
        "dry_run": dry_run,
        "count": len(items),
        "withdrawn": withdrawn,
        "already_withdrawn": len(items) - withdrawn,
        "warnings": [],
        "items": [_withdraw_item(item) for item in items],
    }


async def _withdraw(args: argparse.Namespace) -> int:
    if args.dry_run == (args.confirm is not None):
        raise DocumentError("give --dry-run or --confirm", 2)
    try:
        ids = lifecycle.parse_ids(args.ids)
    except lifecycle.BadDocumentId as exc:
        raise DocumentError(f"{exc} is not a document id", 2) from None
    if len(ids) > MAX_IDS:
        raise DocumentError(f"give at most {MAX_IDS} documents", 2)
    config, settings = _load(args)
    email = args.by.lower()
    if email not in config.admins:
        raise DocumentError(f"{email} is not an administrator")
    print(json.dumps(await do_withdraw(settings, email, ids, confirm=args.confirm)))
    return 0


PURGE_WARNINGS = [
    "source references stay blocked until each item's blocked_until",
    "backups made before now still hold this content",
]
CONVERSION_STATE = "P0K16"


def _purge_item(item: dict[str, Any], days: int) -> dict[str, Any]:
    keys = ("id", "audience", "state", "revisions", "pending", "renditions", "chunks")
    since = item["withdrawn_at"]
    blocked = None if since is None else (since + timedelta(days=days)).date().isoformat()
    return {**{k: item[k] for k in keys}, "blocked_until": blocked}


async def do_purge(
    settings: Settings, email: str, ids: list[Any], *, confirm: str | None, pool: Any, blobs: Any
) -> dict[str, Any]:
    """Preview (``confirm`` None) or apply the purge as ``kh_migrator``, then delete the queued files.

    The rows go in one transaction (documents locked, digest compared, definer called); the files go after
    the commit through the queue, so a failed delete leaves ``objects_pending`` and nothing is orphaned.
    """
    dry_run = confirm is None
    conn = await psycopg.AsyncConnection.connect(settings.dsn("migrator"))
    try:
        async with conn, conn.transaction():
            await conn.execute(
                "SELECT set_config('kh.sub', %s, true), set_config('kh.principal_type', 'admin', true),"
                f" set_config('lock_timeout', '{LOCK_TIMEOUT}', true)",
                (f"admin:{email}",),
            )
            if dry_run:
                await conn.execute("SET TRANSACTION READ ONLY")
            items = await lifecycle.preview(conn, "purge", ids, lock=not dry_run)
            known = {item["id"] for item in items}
            for one in ids:
                if lifecycle.doc_id(one) not in known:
                    raise DocumentError(f"unknown document {lifecycle.doc_id(one)}")
            for item in items:
                if item["state"] != "withdrawn":
                    raise DocumentError(f"{item['id']} is not withdrawn; withdraw it first")
            busy = await lifecycle.converting(conn, ids)
            if busy:
                raise DocumentError(f"{busy[0]} is being converted; try again when the job ends")
            digest = lifecycle.digest_of("purge", items)
            if not dry_run:
                if not hmac.compare_digest(digest, confirm or ""):
                    raise DocumentError("the documents changed since the preview; preview again", 2)
                await conn.execute("SELECT kh.admin_purge_documents(%s)", (ids,))
    except (psycopg.errors.LockNotAvailable, psycopg.errors.DeadlockDetected):
        raise DocumentError("another operation is using one of these documents; try again") from None
    except psycopg.Error as exc:
        if exc.sqlstate != CONVERSION_STATE:
            raise
        raise DocumentError("a document is being converted; try again when the job ends") from None
    purged = sum(1 for item in items if not item["purged"])
    out: dict[str, Any] = {
        "digest": digest,
        "operation": "purge",
        "dry_run": dry_run,
        "count": len(items),
        "purged": purged,
        "already_purged": len(items) - purged,
    }
    if not dry_run:
        out.update(await _drain(pool, blobs, [str(i) for i in ids]))
    days = settings.document_purge_days
    out["warnings"] = list(PURGE_WARNINGS)
    out["items"] = [_purge_item(item, days) for item in items]
    return out


async def _drain(pool: Any, blobs: Any, documents: list[str] | None = None) -> dict[str, int]:
    result = await object_queue.drain(pool, blobs, documents)
    return {"objects_deleted": result.deleted, "objects_pending": await object_queue.pending(pool)}


async def _purge(args: argparse.Namespace) -> int:
    resume = args.resume
    if resume and (args.ids or args.dry_run or args.confirm is not None):
        raise DocumentError("--resume takes no ids, --dry-run or --confirm", 2)
    ids: list[Any] = []
    if not resume:
        if args.dry_run == (args.confirm is not None):
            raise DocumentError("give --dry-run or --confirm", 2)
        try:
            ids = lifecycle.parse_ids(args.ids)
        except lifecycle.BadDocumentId as exc:
            raise DocumentError(f"{exc} is not a document id", 2) from None
        if not ids:
            raise DocumentError("give document ids or --resume", 2)
        if len(ids) > MAX_IDS:
            raise DocumentError(f"give at most {MAX_IDS} documents", 2)
    config, settings = _load(args)
    email = args.by.lower()
    if email not in config.admins:
        raise DocumentError(f"{email} is not an administrator")
    if not settings.s3_endpoint:
        raise DocumentError("no blob store configured", 2)
    deps = await build_deps(settings, config)
    try:
        if deps.blobs is None or deps.indexer_pool is None:
            raise DocumentError("no blob store configured", 2)
        if resume:
            out = await _drain(deps.indexer_pool, deps.blobs)
        else:
            out = await do_purge(
                settings, email, ids, confirm=args.confirm, pool=deps.indexer_pool, blobs=deps.blobs
            )
    finally:
        await close_deps(deps)
    print(json.dumps(out))
    return 0


def _run(coro: Any) -> int:
    try:
        return asyncio.run(coro)
    except DocumentError as exc:
        print(f"documents: {exc}")
        return exc.status
    except (psycopg.Error, OSError) as exc:
        print(f"documents: {' '.join(str(exc).split())}")
        return 2


def register(sub: Any) -> None:
    parser = sub.add_parser("document", help="list, withdraw and purge documents as administrator")
    actions = parser.add_subparsers(dest="document_action", required=True)

    p = actions.add_parser("list", help="list documents (no content), ordered by id")
    p.add_argument("--audience", help="only this group")
    p.add_argument("--source", help="only this source")
    p.add_argument("--policy", help="only this ingestion policy")
    p.add_argument("--state", action="append", choices=lifecycle.STATES, help="repeatable; default published")
    p.add_argument("--limit", type=_limit, default=100, help="1 to 500, default 100")
    p.add_argument("--after", type=_after, help="continue after doc:<uuid>")
    add_common(p, mutating=False)
    p.set_defaults(func=lambda args: _run(_list(args)))

    p = actions.add_parser("withdraw", help="withdraw documents (--dry-run, then --confirm)")
    p.add_argument("ids", nargs="+", metavar="ID", help="doc:<uuid>")
    p.add_argument("--by", required=True, help="email of the administrator")
    env = os.environ.get("KH_CONFIG_FILE")
    p.add_argument("--config", type=Path, default=Path(env) if env else None, help="path of kh.yaml")
    p.add_argument("--dry-run", action="store_true", help="print what would change and its digest")
    p.add_argument("--confirm", metavar="DIGEST", help="apply the previewed change")
    p.set_defaults(func=lambda args: _run(_withdraw(args)))

    p = actions.add_parser("purge", help="purge withdrawn documents for good (--dry-run, then --confirm)")
    p.add_argument("ids", nargs="*", metavar="ID", help="doc:<uuid>")
    p.add_argument("--by", required=True, help="email of the administrator")
    p.add_argument("--config", type=Path, default=Path(env) if env else None, help="path of kh.yaml")
    p.add_argument("--dry-run", action="store_true", help="print what would change and its digest")
    p.add_argument("--confirm", metavar="DIGEST", help="apply the previewed change")
    p.add_argument("--resume", action="store_true", help="delete the files a failed purge left queued")
    p.set_defaults(func=lambda args: _run(_purge(args)))
