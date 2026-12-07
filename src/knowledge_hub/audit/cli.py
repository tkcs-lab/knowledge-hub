"""``kh audit list [--since D] [--action A] [--target ID] [--limit N]``: JSON lines, as kh_indexer."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date
from typing import Any

import psycopg

from knowledge_hub.audit import MAX_LIMIT, list_events
from knowledge_hub.settings import load_settings


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be YYYY-MM-DD") from None


def _limit(text: str) -> int:
    value = int(text)
    if not 1 <= value <= MAX_LIMIT:
        raise argparse.ArgumentTypeError(f"must be between 1 and {MAX_LIMIT}")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kh audit")
    sub = parser.add_subparsers(dest="command", required=True)
    ls = sub.add_parser("list", help="print audit events as JSON lines, newest first")
    ls.add_argument("--since", type=_day, metavar="YYYY-MM-DD")
    ls.add_argument("--action")
    ls.add_argument("--target")
    ls.add_argument("--limit", type=_limit, default=1000)
    return parser


def _line(row: dict[str, Any]) -> str:
    return json.dumps({**row, "at": row["at"].isoformat()}, ensure_ascii=False, default=str)


async def _list(dsn: str, args: argparse.Namespace) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        rows = await list_events(
            conn, since=args.since, action=args.action, target=args.target, limit=args.limit
        )
    for row in rows:
        print(_line(row))
    return 0


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = load_settings()
        return asyncio.run(_list(settings.dsn("indexer"), args))
    except (ValueError, psycopg.Error) as exc:
        print(f"audit: {' '.join(str(exc).split())}", file=sys.stderr)
        return 2
