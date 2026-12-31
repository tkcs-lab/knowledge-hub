"""``kh reindex [--doc ID] [--check]``: queue the indexing of published documents, or list the bare ones.

Replaces ``kh rebuild`` and ``kh check`` (plan 109, 3.11). An authored text gets an ``index_document`` job
that chunks and embeds its published revision (``indexer/index_document.py``); a converted document gets
``build_index`` for its active rendition (plan 163, 3.7), which converts nothing. The worker of ``kh serve``
runs them.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from typing import Any

import psycopg

from knowledge_hub.admin.cli import add_common
from knowledge_hub.config import load_config
from knowledge_hub.jobs.requeue import queue_documents
from knowledge_hub.settings import Settings, load_settings
from knowledge_hub.tools.docs import parse_id

_PUBLISHED = (
    "FROM kh.documents d WHERE d.state = 'published' AND d.published_revision IS NOT NULL"
    " AND (%(doc)s::uuid IS NULL OR d.id = %(doc)s::uuid)"
)

_MISSING = (
    "SELECT d.id " + _PUBLISHED + " AND NOT EXISTS (SELECT 1 FROM kh.chunks c"
    " WHERE c.document_id = d.id AND c.revision_id = d.published_revision) ORDER BY d.id"
)


async def reindex(settings: Settings, doc: uuid.UUID | None, check: bool) -> tuple[int, list[str]]:
    """Queue the jobs (returns the number queued) or, with ``check``, list the documents without chunks.

    Raises ``LookupError`` when ``doc`` names no published document.
    """
    params = {"doc": None if doc is None else str(doc)}
    async with await psycopg.AsyncConnection.connect(settings.dsn("indexer")) as conn, conn.transaction():
        if doc is not None:
            cur = await conn.execute("SELECT 1 " + _PUBLISHED, params)
            if await cur.fetchone() is None:
                raise LookupError(f"no published document doc:{doc}")
        if check:
            cur = await conn.execute(_MISSING, params)
            return 0, [f"doc:{row[0]}: no chunks of its published revision" for row in await cur.fetchall()]
        return await queue_documents(conn, "(%(doc)s::uuid IS NULL OR d.id = %(doc)s::uuid)", params), []


async def _run(args: argparse.Namespace) -> int:
    try:
        settings = load_settings()
        load_config(args.config)
    except ValueError as exc:  # ConfigError and pydantic's ValidationError are ValueErrors
        print(exc)
        return 2
    doc = None
    if args.doc is not None:
        parsed = parse_id(args.doc)
        if parsed is None or parsed[0] != "doc":
            print("reindex: --doc needs doc:<uuid>")
            return 2
        doc = parsed[1]
    try:
        queued, lines = await reindex(settings, doc, args.check)
    except LookupError as exc:
        print(f"reindex: {exc}")
        return 1
    except (psycopg.Error, OSError) as exc:
        print(f"reindex: {' '.join(str(exc).split())}")
        return 2
    if args.check:
        for line in lines:
            print(line)
        return 1 if lines else 0
    print(f"queued {queued}")
    return 0


def _reindex(args: argparse.Namespace) -> int:
    return asyncio.run(_run(args))


def register(sub: Any) -> None:
    parser = sub.add_parser("reindex", help="queue the indexing of published documents")
    parser.add_argument("--doc", help="only this document, doc:<uuid>")
    parser.add_argument("--check", action="store_true", help="list documents without chunks, queue nothing")
    add_common(parser, mutating=False)
    parser.set_defaults(func=_reindex)
