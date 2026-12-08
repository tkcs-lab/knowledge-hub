"""``kh reprocess``: queue ``process_revision`` jobs for documents with an outdated rendition (plan 111).

A rendition is identified by the original's content hash and the configuration hash (settings plus the
converter's ``/v1/info``). After an upgrade or a changed setting no rendition has the current hash, so the
command queues one conversion per document; a passed result becomes active without a new approval
(``kh.rendition_ready``). Documents that already have a rendition with the current hash queue nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from typing import Any

import psycopg

from knowledge_hub.admin.cli import add_common
from knowledge_hub.config import load_config
from knowledge_hub.deps import make_converter_client
from knowledge_hub.processing.client import ConverterRejected, ConverterUnavailable
from knowledge_hub.processing.config import ProcessingConfig, config_hash
from knowledge_hub.settings import Settings, load_settings
from knowledge_hub.tools.docs import parse_id

DEFAULT_LIMIT = 1000

# The processed revision a document is about: the published one, or the newest pending one of a document
# that has none yet.
_TARGETS = """
SELECT d.id, r.id, r.sha256
  FROM kh.documents d
  JOIN LATERAL (
        SELECT r.id, r.sha256, r.content_type FROM kh.document_revisions r
         WHERE r.document_id = d.id
           AND ((d.published_revision IS NOT NULL AND r.id = d.published_revision)
                OR (d.published_revision IS NULL AND r.state = 'pending'))
         ORDER BY r.created_at DESC, r.id DESC LIMIT 1
       ) r ON true
 WHERE d.state <> 'withdrawn' AND kh.is_processed_type(r.content_type)
   AND (%(doc)s::uuid IS NULL OR d.id = %(doc)s::uuid)
   AND (%(ctype)s::text IS NULL OR r.content_type = %(ctype)s::text)
   AND NOT EXISTS (
        SELECT 1 FROM kh.renditions n
         WHERE n.document_id = d.id AND n.sha256 = r.sha256 AND n.config_hash = %(hash)s
           AND NOT (%(retry)s::boolean AND n.state = 'failed'))
   AND NOT EXISTS (
        SELECT 1 FROM kh.index_jobs j
         WHERE j.kind = 'process_revision' AND j.state = 'queued'
           AND j.payload ->> 'revision_id' = r.id::text)
 ORDER BY d.id
 LIMIT %(limit)s
"""

_DELETE_FAILED = (
    "DELETE FROM kh.renditions"
    " WHERE document_id = %s AND sha256 = %s AND config_hash = %s AND state = 'failed'"
)


async def reprocess(
    settings: Settings,
    client: Any,
    *,
    doc: uuid.UUID | None = None,
    content_type: str | None = None,
    limit: int = DEFAULT_LIMIT,
    dry_run: bool = False,
    retry_failed: bool = False,
) -> int:
    """Queue the conversions (returns the number queued, or that would be queued with ``dry_run``)."""
    h = config_hash(ProcessingConfig.from_settings(settings), (await client.info()).model_dump())
    params = {
        "doc": None if doc is None else str(doc),
        "ctype": content_type,
        "hash": h,
        "retry": retry_failed,
        "limit": limit,
    }
    async with await psycopg.AsyncConnection.connect(settings.dsn("indexer")) as conn, conn.transaction():
        cur = await conn.execute(_TARGETS, params)
        targets = await cur.fetchall()
        if dry_run:
            return len(targets)
        for doc_id, rev_id, sha in targets:
            if retry_failed:
                await conn.execute(_DELETE_FAILED, (doc_id, sha, h))
            await conn.execute(
                "INSERT INTO kh.index_jobs (kind, payload)"
                " VALUES ('process_revision', jsonb_build_object('revision_id', %s::uuid))",
                (str(rev_id),),
            )
        return len(targets)


async def cancel_queued(settings: Settings) -> int:
    """Delete the queued ``process_revision`` jobs; return how many went."""
    async with await psycopg.AsyncConnection.connect(settings.dsn("indexer")) as conn, conn.transaction():
        cur = await conn.execute(
            "DELETE FROM kh.index_jobs WHERE kind = 'process_revision' AND state = 'queued'"
        )
        return cur.rowcount


def _selection(args: argparse.Namespace) -> tuple[uuid.UUID | None, str | None] | None:
    """The document and content type filters, or ``None`` after printing why the selection is invalid."""
    chosen = [args.doc is not None, args.content_type is not None, args.all]
    if sum(chosen) != 1:
        print("reprocess: give exactly one of --doc, --content-type or --all")
        return None
    if args.doc is None:
        return None, args.content_type
    parsed = parse_id(args.doc)
    if parsed is None or parsed[0] != "doc":
        print("reprocess: --doc needs doc:<uuid>")
        return None
    return parsed[1], None


async def _run(args: argparse.Namespace) -> int:
    try:
        settings = load_settings()
        load_config(args.config)
    except ValueError as exc:
        print(exc)
        return 2
    if args.limit < 1:
        print("reprocess: --limit must be at least 1")
        return 2
    try:
        if args.cancel_queued:
            print(f"cancelled {await cancel_queued(settings)}")
            return 0
        selection = _selection(args)
        if selection is None:
            return 2
        try:
            client = make_converter_client(settings)
        except ValueError as exc:
            print(f"reprocess: {exc}")
            return 2
        if client is None:
            print("reprocess: KH_CONVERTER_URL is not set; the configuration hash needs the converter's info")
            return 2
        queued = await reprocess(
            settings,
            client,
            doc=selection[0],
            content_type=selection[1],
            limit=args.limit,
            dry_run=args.dry_run,
            retry_failed=args.retry_failed,
        )
    except (ConverterUnavailable, ConverterRejected) as exc:
        print(f"reprocess: converter: {' '.join(str(exc).split())}")
        return 2
    except (psycopg.Error, OSError) as exc:
        print(f"reprocess: {' '.join(str(exc).split())}")
        return 2
    print(f"queued {queued}" if not args.dry_run else f"would queue {queued}")
    return 0


def _reprocess(args: argparse.Namespace) -> int:
    return asyncio.run(_run(args))


def register(sub: Any) -> None:
    parser = sub.add_parser("reprocess", help="queue the conversion of processed originals again")
    parser.add_argument("--doc", help="only this document, doc:<uuid>")
    parser.add_argument("--content-type", help="only documents of this content type")
    parser.add_argument("--all", action="store_true", help="every processed document")
    parser.add_argument(
        "--limit", type=int, default=DEFAULT_LIMIT, help=f"queue at most N (default {DEFAULT_LIMIT})"
    )
    parser.add_argument("--cancel-queued", action="store_true", help="delete the queued conversion jobs")
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="delete failed renditions of the selection and queue them again",
    )
    add_common(parser, mutating=False)
    parser.add_argument("--dry-run", action="store_true", help="count what would be queued, queue nothing")
    parser.set_defaults(func=_reprocess)
