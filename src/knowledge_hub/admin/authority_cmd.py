"""``kh authority set ID CATEGORY --by EMAIL``: set the authority of a document or a record (plan 109)."""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

import psycopg

from knowledge_hub.admin.cli import add_common
from knowledge_hub.config import load_config
from knowledge_hub.settings import Settings, load_settings

NOT_FOUND = "not found"
SQLSTATE_NOT_FOUND = "P0K13"
SQLSTATE_DATASET_ROW = "P0K0B"


class AuthorityError(Exception):
    """A refusal to print as ``authority: <text>`` (exit 1)."""


async def do_set_authority(settings: Settings, email: str, id: str, category: str) -> dict[str, Any]:
    """Run ``kh.set_authority`` as ``kh_migrator`` for administrator ``email``."""
    try:
        conn = await psycopg.AsyncConnection.connect(settings.dsn("migrator"))
        async with conn, conn.transaction():
            await conn.execute(
                "SELECT set_config('kh.sub', %s, true), set_config('kh.principal_type', 'admin', true)",
                (f"admin:{email}",),
            )
            await conn.execute("SELECT kh.set_authority(%s, %s)", (id, category))
    except psycopg.errors.Error as exc:
        if exc.sqlstate == SQLSTATE_NOT_FOUND:
            raise AuthorityError(NOT_FOUND) from None
        if exc.sqlstate == SQLSTATE_DATASET_ROW:
            raise AuthorityError("the record mirrors a dataset row; its authority is fixed") from None
        if isinstance(exc, psycopg.errors.InvalidParameterValue):
            raise AuthorityError(" ".join((exc.diag.message_primary or "invalid argument").split())) from None
        raise
    return {"id": id, "authority": category}


async def _run(args: argparse.Namespace) -> int:
    email = args.by.lower()
    if args.config is None:
        print("authority: --config or KH_CONFIG_FILE is required")
        return 2
    try:
        config = load_config(args.config)
        settings = load_settings()
    except ValueError as exc:  # ConfigError and pydantic's ValidationError are ValueErrors
        print(f"authority: {exc}")
        return 2
    if email not in config.admins:
        print(f"authority: {email} is not an administrator")
        return 1
    try:
        result = await do_set_authority(settings, email, args.id, args.category)
    except AuthorityError as exc:
        print(f"authority: {exc}")
        return 1
    except (psycopg.Error, OSError) as exc:
        print(f"authority: {' '.join(str(exc).split())}")
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


def _set(args: argparse.Namespace) -> int:
    return asyncio.run(_run(args))


def register(sub: Any) -> None:
    parser = sub.add_parser("authority", help="set the authority of a document or a record")
    actions = parser.add_subparsers(dest="authority_action", required=True)
    p = actions.add_parser("set", help="set the authority category of doc:<uuid> or rec:<uuid>")
    p.add_argument("id", help="doc:<uuid> or rec:<uuid>")
    p.add_argument("category", help="an authority category of kh.yaml")
    p.add_argument("--by", required=True, help="email of the administrator who asks for the change")
    add_common(p, mutating=False)
    p.set_defaults(func=_set)

