"""``kh client create|list|rotate|revoke``: registered confidential OAuth clients (plan 128, 3.5).

Connects as ``kh_migrator``, like ``kh key``; never imported by the server. The secret is 256 random bits,
shown once in a mode 0600 file; the database keeps its SHA-256 only.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from knowledge_hub.config import load_config
from knowledge_hub.settings import load_settings

SCOPE = "kh:read"
ZONE = "local"
NAME_MAX = 100
HEADER = "id\tname\tredirect_uri\tregistered_by\tcreated\tlast_used\tstatus"


class _NotFound(Exception):
    pass


def _fail(text: str) -> int:
    print(text)
    return 1


def redirect_problem(uri: str) -> str | None:
    """Why ``uri`` cannot be a redirect URI of a registered client, or ``None``."""
    try:
        parts = urlsplit(uri)
        host = parts.hostname
    except ValueError:
        return "is not a URI"
    if parts.scheme != "https" or not host:
        return "must be an https URI"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return "must not carry userinfo"
    if parts.fragment or uri.endswith("#"):
        return "must not carry a fragment"
    return None


def new_secret() -> tuple[str, str]:
    """A secret of 256 random bits and its SHA-256 (hex)."""
    secret = secrets.token_urlsafe(32)
    return secret, hashlib.sha256(secret.encode()).hexdigest()


def client_info(client_id: str, name: str, redirect_uri: str) -> dict[str, Any]:
    return {
        "client_id": client_id,
        "client_name": name,
        "redirect_uris": [redirect_uri],
        "token_endpoint_auth_method": "client_secret_post",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "scope": SCOPE,
    }


def open_secret_file(path: Path) -> int | None:
    """A new file of mode 0600, or ``None`` when ``path`` exists (nothing is overwritten)."""
    try:
        return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return None


def _write(fd: int, client_id: str, secret: str) -> None:
    with os.fdopen(fd, "w") as fh:
        fh.write(f"client_id: {client_id}\nclient_secret: {secret}\n")


def _actor(args: argparse.Namespace) -> str:
    return getattr(args, "by", None) or getpass.getuser()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kh client")
    sub = parser.add_subparsers(dest="action", required=True)
    c = sub.add_parser("create")
    c.add_argument("--name", required=True)
    c.add_argument("--redirect-uri", required=True)
    c.add_argument("--out", type=Path, required=True)
    ls = sub.add_parser("list")
    ls.add_argument("--json", action="store_true")
    r = sub.add_parser("rotate")
    r.add_argument("id")
    r.add_argument("--out", type=Path, required=True)
    sub.add_parser("revoke").add_argument("id")
    for p in sub.choices.values():
        p.add_argument("--config", type=Path, help="path of kh.yaml")
        if p is not ls:
            p.add_argument("--by", help="who does it (default: the OS user)")
    return parser


async def _audit(conn: psycopg.AsyncConnection, action: str, client_id: str, actor: str) -> None:
    await conn.execute(
        "SELECT kh.audit_put(%s, %s, NULL, jsonb_build_object('by', %s::text))",
        (action, f"client:{client_id}", actor),
    )


async def _create(args: argparse.Namespace, settings) -> int:
    if not args.name.strip() or len(args.name) > NAME_MAX:
        return _fail(f"client: name {args.name!r} is not valid")
    problem = redirect_problem(args.redirect_uri)
    if problem:
        return _fail(f"client: redirect uri {problem}")
    fd = open_secret_file(args.out)
    if fd is None:
        return _fail(f"client: {args.out} exists")
    client_id = f"khc_{secrets.token_hex(8)}"
    secret, digest = new_secret()
    actor = _actor(args)
    try:
        async with await psycopg.AsyncConnection.connect(settings.dsn("migrator")) as conn:
            async with conn.transaction():
                await conn.execute(
                    "INSERT INTO kh.oauth_clients (client_id, info, zone, registered_by, secret_sha256)"
                    " VALUES (%s, %s, %s, %s, %s)",
                    (
                        client_id,
                        Jsonb(client_info(client_id, args.name, args.redirect_uri)),
                        ZONE,
                        actor,
                        digest,
                    ),
                )
                await _audit(conn, "client_create", client_id, actor)
    except BaseException:
        os.close(fd)
        Path(args.out).unlink(missing_ok=True)
        raise
    _write(fd, client_id, secret)
    print(f"created client {client_id}")
    print(f"secret written to {args.out}")
    print("shown once: store it as a secret")
    return 0


_LIST_SQL = (
    "SELECT client_id, info, registered_by, created_at, last_used_at FROM kh.oauth_clients"
    " WHERE registered_by IS NOT NULL ORDER BY created_at, client_id"
)


async def _list(args: argparse.Namespace, settings) -> int:
    async with await psycopg.AsyncConnection.connect(settings.dsn("migrator"), autocommit=True) as conn:
        rows = await (await conn.execute(_LIST_SQL)).fetchall()
    items = [
        {
            "id": r[0],
            "name": r[1].get("client_name", ""),
            "redirect_uri": (r[1].get("redirect_uris") or [""])[0],
            "registered_by": r[2],
            "created": r[3].isoformat(),
            "last_used": r[4].isoformat() if r[4] is not None else None,
            "status": "active",
        }
        for r in rows
    ]
    if args.json:
        print(json.dumps(items))
        return 0
    print(HEADER)
    for i in items:
        print("\t".join(str(i[k] or "") for k in HEADER.split("\t")))
    return 0


async def _end_tokens(conn: psycopg.AsyncConnection, client_id: str) -> int:
    cur = await conn.execute("DELETE FROM kh.oauth_tokens WHERE client_id = %s", (client_id,))
    await conn.execute("DELETE FROM kh.oauth_codes WHERE client_id = %s", (client_id,))
    await conn.execute("DELETE FROM kh.oauth_pending WHERE client_id = %s", (client_id,))
    return cur.rowcount


async def _exists(conn: psycopg.AsyncConnection, client_id: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM kh.oauth_clients WHERE client_id = %s AND registered_by IS NOT NULL FOR UPDATE",
        (client_id,),
    )
    return await cur.fetchone() is not None


async def _rotate(args: argparse.Namespace, settings) -> int:
    fd = open_secret_file(args.out)
    if fd is None:
        return _fail(f"client: {args.out} exists")
    secret, digest = new_secret()
    try:
        async with await psycopg.AsyncConnection.connect(settings.dsn("migrator")) as conn:
            async with conn.transaction():
                if not await _exists(conn, args.id):
                    raise _NotFound
                await conn.execute(
                    "UPDATE kh.oauth_clients SET secret_sha256 = %s WHERE client_id = %s", (digest, args.id)
                )
                await _end_tokens(conn, args.id)
                await _audit(conn, "client_rotate", args.id, _actor(args))
    except _NotFound:
        os.close(fd)
        Path(args.out).unlink(missing_ok=True)
        return _fail(f"client: {args.id} not found")
    except BaseException:
        os.close(fd)
        Path(args.out).unlink(missing_ok=True)
        raise
    _write(fd, args.id, secret)
    print(f"rotated client {args.id}")
    print(f"secret written to {args.out}")
    print("shown once: store it as a secret")
    return 0


async def _revoke(args: argparse.Namespace, settings) -> int:
    async with await psycopg.AsyncConnection.connect(settings.dsn("migrator")) as conn:
        async with conn.transaction():
            if not await _exists(conn, args.id):
                return _fail(f"client: {args.id} not found")
            await _end_tokens(conn, args.id)
            await conn.execute("DELETE FROM kh.oauth_clients WHERE client_id = %s", (args.id,))
            await _audit(conn, "client_revoke", args.id, _actor(args))
    print(f"revoked {args.id}")
    return 0


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = load_settings()
        load_config(args.config or settings.config_file)
    except (ValidationError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    handler = {"create": _create, "list": _list, "rotate": _rotate, "revoke": _revoke}[args.action]
    return asyncio.run(handler(args, settings))
