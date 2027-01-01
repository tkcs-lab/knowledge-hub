"""``kh candidates list|show|grant|revoke|search|compare``: evaluate a candidate as a person (plan 163, 3.9).

Every row of the output is marked ``candidate``. Output holds ids, numbers and reasons, never text. ``grant``
and ``revoke`` are administrators' (``--by``); ``search`` and ``compare`` run as the person of ``--as`` with
their present groups and the zone of this process, and are audited as ``candidate_evaluated``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import uuid
from pathlib import Path
from typing import Any

import psycopg

from knowledge_hub.candidates import service
from knowledge_hub.config import KhConfig, load_config
from knowledge_hub.db.pool import make_app_pool
from knowledge_hub.embed.factory import make_embedder, read_applied_local_groups
from knowledge_hub.settings import Settings, load_settings


class CandidatesError(Exception):
    def __init__(self, text: str, status: int = 1) -> None:
        super().__init__(text)
        self.status = status


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise argparse.ArgumentTypeError("an id is a UUID") from None


def _load(args: argparse.Namespace) -> tuple[KhConfig, Settings]:
    if args.config is None:
        raise CandidatesError("--config or KH_CONFIG_FILE is required", 2)
    try:
        return load_config(args.config), load_settings()
    except ValueError as exc:
        raise CandidatesError(str(exc), 2) from None


def _admin(config: KhConfig, args: argparse.Namespace) -> str:
    email = args.by.lower()
    if email not in config.admins:
        raise CandidatesError(f"{email} is not an administrator")
    return email


def _print(rows: list[dict[str, Any]], args: argparse.Namespace) -> None:
    for row in rows:
        if args.json:
            print(json.dumps(row, ensure_ascii=False, sort_keys=True, default=str))
        else:
            print(" ".join(f"{k}={row[k]}" for k in sorted(row) if not isinstance(row[k], (dict, list))))


async def _list(args: argparse.Namespace) -> int:
    _config, settings = _load(args)
    rows = await service.list_candidates(settings, limit=args.limit)
    _print(rows, args)
    return 0


async def _show(args: argparse.Namespace) -> int:
    _config, settings = _load(args)
    rows = await service.list_candidates(settings, build=args.build)
    if not rows:
        raise CandidatesError(f"no candidate build {args.build}")
    _print(rows, args)
    return 0


async def _grant(args: argparse.Namespace) -> int:
    config, settings = _load(args)
    by = _admin(config, args)
    if not 1 <= args.hours <= 168:
        raise CandidatesError("--hours is from 1 to 168", 2)
    out = await service.grant(settings, args.build, args.email, args.hours, by)
    _print([{"candidate": True, **out}], args)
    return 0 if out.get("ok") else 1


async def _revoke(args: argparse.Namespace) -> int:
    config, settings = _load(args)
    by = _admin(config, args)
    out = await service.revoke(settings, args.build, args.email, by)
    _print([{"candidate": True, **out}], args)
    return 0 if out.get("ok") else 1


async def _search(args: argparse.Namespace) -> int:
    config, settings = _load(args)
    _admin(config, args)
    applied = read_applied_local_groups(settings) if settings.embed_provider == "http" else frozenset()
    embedder = make_embedder(settings, config, applied)
    membership = await service.present_membership(config, settings)
    pool = make_app_pool(settings)
    await pool.open(wait=True)
    try:
        try:
            rows = await service.search_as(
                pool, settings, config, embedder, args.as_, args.query, list(args.build), membership
            )
        except service.EvaluationRefused as exc:
            raise CandidatesError(str(exc)) from None
    finally:
        await pool.close()
    _print(rows, args)
    return 0


async def _compare(args: argparse.Namespace) -> int:
    config, settings = _load(args)
    _admin(config, args)
    membership = await service.present_membership(config, settings)
    pool = make_app_pool(settings)
    await pool.open(wait=True)
    try:
        try:
            out = await service.compare(pool, settings, config, args.as_, args.rendition, membership)
        except service.EvaluationRefused as exc:
            raise CandidatesError(str(exc)) from None
    finally:
        await pool.close()
    _print([out], args)
    return 0


def _run(coro: Any) -> int:
    try:
        return asyncio.run(coro)
    except CandidatesError as exc:
        print(f"candidates: {exc}")
        return exc.status
    except (psycopg.Error, OSError, ValueError) as exc:
        print(f"candidates: {' '.join(str(exc).split())}")
        return 2


def _common(parser: argparse.ArgumentParser, *, by: bool = False) -> None:
    env = os.environ.get("KH_CONFIG_FILE")
    parser.add_argument("--config", type=Path, default=Path(env) if env else None, help="path of kh.yaml")
    parser.add_argument("--json", action="store_true")
    if by:
        parser.add_argument("--by", required=True, help="email of the administrator")


def register(sub: Any) -> None:
    parser = sub.add_parser("candidates", help="let a person evaluate a candidate text and compare it")
    actions = parser.add_subparsers(dest="candidates_action", required=True)

    p = actions.add_parser("list", help="ready builds of candidates with their unexpired grants")
    p.add_argument("--limit", type=int, default=100)
    _common(p)
    p.set_defaults(func=lambda a: _run(_list(a)))

    p = actions.add_parser("show", help="one candidate build")
    p.add_argument("build", type=_uuid, metavar="BUILD")
    _common(p)
    p.set_defaults(func=lambda a: _run(_show(a)))

    for name, text in (("grant", "let one person evaluate a build (at most 168 hours)"),
                       ("revoke", "end a grant")):
        p = actions.add_parser(name, help=text)
        p.add_argument("--build", required=True, type=_uuid)
        p.add_argument("--email", required=True)
        if name == "grant":
            p.add_argument("--hours", required=True, type=int)
        _common(p, by=True)
        p.set_defaults(func=(lambda a: _run(_grant(a))) if name == "grant" else (lambda a: _run(_revoke(a))))

    p = actions.add_parser("search", help="search as a person with the staged rows of named builds")
    p.add_argument("--as", dest="as_", required=True, metavar="EMAIL")
    p.add_argument("--build", required=True, type=_uuid, action="append")
    p.add_argument("query")
    _common(p, by=True)
    p.set_defaults(func=lambda a: _run(_search(a)))

    p = actions.add_parser("compare", help="a candidate against the active text, as a person")
    p.add_argument("rendition", type=_uuid, metavar="RENDITION")
    p.add_argument("--as", dest="as_", required=True, metavar="EMAIL")
    _common(p, by=True)
    p.set_defaults(func=lambda a: _run(_compare(a)))
