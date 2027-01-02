"""``kh reprocess``: queue ``process_revision`` jobs for documents with an outdated rendition (plan 111).

A rendition is identified by the original's content hash and the configuration hash (settings plus the
converter's ``/v1/info``). After an upgrade or a changed setting no rendition has the current hash, so the
command queues one conversion per content that can be published: the published revision's, and that of each
pending update of other content (plan 142). A passed result of the published content becomes active without a
new approval (``kh.rendition_ready``); a pending update that passes may publish by itself when its policy says
so. A text extracted before the check for unreadable text cannot be approved until it is reprocessed. Content
that already has a rendition with the current hash queues nothing.
The hash is per document: the audience and the content type decide whether the converter's picture
description info is part of it (plan 130, 3.6).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from typing import Any

import psycopg

from knowledge_hub.admin.cli import add_common
from knowledge_hub.config import KhConfig, load_config
from knowledge_hub.deps import make_converter_client, make_stage_client
from knowledge_hub.processing import stages as staged
from knowledge_hub.processing.client import ConverterRejected, ConverterUnavailable
from knowledge_hub.processing.config import ProcessingConfig, config_hash, effective_info
from knowledge_hub.processing.profiles import known_profile
from knowledge_hub.processing.stage_client import StageRejected, StageUnavailable
from knowledge_hub.settings import Settings, load_settings
from knowledge_hub.tools.docs import parse_id

DEFAULT_LIMIT = 1000

# The revisions a document needs a rendition for, one per content that can be published: the published
# revision, and the newest revision of each other content among the pending ones that update the published
# revision (or, without a published one, that have no base). A pending revision of the published content
# shares its rendition. Ordered by document, then creation time; --limit counts conversions.
_TARGETS = """
SELECT d.id, r.id, r.sha256, d.audience, r.content_type,
       coalesce((SELECT g.local_only FROM kh.groups g WHERE g.name = d.audience), false),
       coalesce((SELECT jsonb_agg(jsonb_build_object(
                   'hash', n.config_hash,
                   'base', coalesce(n.config ->> 'base_hash', n.config_hash),
                   'state', n.state,
                   'attempt', coalesce((n.config ->> 'attempt')::int, 0),
                   'enrichment', n.quality #>> '{metrics,enrichment,status}'))
                   FROM kh.renditions n WHERE n.document_id = d.id AND n.sha256 = r.sha256),
                '[]'::jsonb),
       r.is_published
  FROM kh.documents d
  JOIN LATERAL (
        (SELECT p.id, p.sha256, p.content_type, p.created_at, true AS is_published
           FROM kh.document_revisions p WHERE p.id = d.published_revision)
        UNION ALL
        (SELECT x.id, x.sha256, x.content_type, x.created_at, false FROM (
            SELECT DISTINCT ON (q.sha256) q.id, q.sha256, q.content_type, q.created_at
              FROM kh.document_revisions q
             WHERE q.document_id = d.id AND q.state = 'pending'
               AND q.base_revision IS NOT DISTINCT FROM d.published_revision
               AND q.sha256 IS DISTINCT FROM
                   (SELECT p.sha256 FROM kh.document_revisions p WHERE p.id = d.published_revision)
             ORDER BY q.sha256, q.created_at DESC, q.id DESC) x)
       ) r ON true
 WHERE d.state <> 'withdrawn' AND kh.is_processed_type(r.content_type)
   AND (%(doc)s::uuid IS NULL OR d.id = %(doc)s::uuid)
   AND (%(ctype)s::text IS NULL OR r.content_type = %(ctype)s::text)
   AND NOT EXISTS (
        SELECT 1 FROM kh.index_jobs j
         WHERE j.kind = 'process_revision' AND j.state = 'queued'
           AND j.payload ->> 'revision_id' = r.id::text)
 ORDER BY d.id, r.created_at, r.id
"""

def _repeat_mark(is_published: bool, renditions: list[dict[str, Any]]) -> dict[str, bool]:
    """The payload mark of a job that repeats processing. Such a job never asks for an enhancement (plan 163,
    3.8): only the ingestion of a new revision does. A revision is that ingestion again only while it is
    pending and its content has no passed, degraded or superseded rendition, so its first run failed; a held
    pending revision whose native run succeeded is a repeat, like a published one."""
    done = any(x["state"] in ("passed", "degraded", "superseded") for x in renditions)
    return {"reprocess": True} if is_published or done else {}


async def _queue(conn: Any, rev_id: Any, payload: dict[str, Any]) -> None:
    """Queue one job. A repeat is an ordinary insert and never carries the ingestion mark; a job that may be
    the ingestion again goes through ``kh.queue_ingestion_retry`` (migration 0046), which decides from the
    database alone whether it carries the mark (pending, not withdrawn, no usable rendition of its original,
    an earlier marked job of it, so a submission after 0046) and marks it as a repeat otherwise. The worker
    role cannot write the mark itself."""
    if payload.get("reprocess") is True:
        await conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload) VALUES ('process_revision', %s::jsonb)",
            (json.dumps(payload),),
        )
        return
    await conn.execute(
        "SELECT kh.queue_ingestion_retry(%s::uuid, %s::jsonb)", (str(rev_id), json.dumps(payload))
    )


_DELETE_FAILED = (
    "DELETE FROM kh.renditions"
    " WHERE document_id = %s AND sha256 = %s AND state = 'failed'"
    " AND (config_hash = %s OR config ->> 'base_hash' = %s)"
)


def _wanted(
    renditions: list[dict[str, Any]], h: str, *, retry_failed: bool, retry_incomplete: bool
) -> int | None:
    """The attempt to queue for a document with these renditions, or ``None`` when it needs nothing.

    A rendition belongs to the document's hash by its ``config_hash`` or its ``config.base_hash`` (a retry
    has a derived ``config_hash``).
    """
    if retry_incomplete:
        mine = [x for x in renditions if x["base"] == h]
        if not mine:
            return None
        newest = max(mine, key=lambda x: x["attempt"])
        return newest["attempt"] + 1 if newest["enrichment"] == "failed" else None
    for x in renditions:
        if (x["hash"] == h or x["base"] == h) and x["state"] != "superseded" and not (
            retry_failed and x["state"] == "failed"
        ):
            return None
    return 0


async def reprocess(
    settings: Settings,
    client: Any,
    *,
    doc: uuid.UUID | None = None,
    content_type: str | None = None,
    limit: int = DEFAULT_LIMIT,
    dry_run: bool = False,
    retry_failed: bool = False,
    retry_incomplete: bool = False,
    new_attempt: bool = False,
    config: KhConfig | None = None,
    profile: str | None = None,
    stages: Any = None,
) -> int:
    """Queue the conversions (returns the number queued, or that would be queued with ``dry_run``).

    A group local-only in ``config`` (``kh.yaml``) or in the database is never described, as in the job.

    ``new_attempt`` (plan 163, 3.4) queues a new attempt of the named document, whatever results it has: a
    job with ``new_attempt`` runs its own recognition even when a succeeded one exists, so two complete
    results can exist side by side. It is for the documents named by ``doc`` only; ``legacy-v1`` has no
    attempts of this kind (``--retry-incomplete`` is its retry) and the job ignores the flag there.

    ``profile`` (plan 163, 3.6) queues one run of the documents with this profile instead of the one their
    policy selects: the job's payload names it, the result is a native one and nothing is enhanced. A profile
    that sends pages is refused (``staged.ProfileProblem``), as the job refuses it again. Without ``profile``
    nothing here changes.
    """
    if profile is not None:
        if retry_failed or retry_incomplete:
            raise ValueError("--profile excludes --retry-failed and --retry-incomplete")
        if new_attempt and doc is None:
            raise ValueError("a new attempt is queued for a named document only")
        return await _queue_profile(
            settings, config, stages, profile, doc=doc, content_type=content_type, limit=limit,
            dry_run=dry_run, new_attempt=new_attempt,
        )
    if new_attempt:
        if doc is None:
            raise ValueError("a new attempt is queued for a named document only")
        return await _queue_new_attempt(settings, doc, limit=limit, dry_run=dry_run)
    cfg = ProcessingConfig.from_settings(settings)
    info = (await client.info()).model_dump()
    groups = settings.converter_describe_groups_set
    marked = frozenset() if config is None else frozenset(n for n, g in config.groups.items() if g.local_only)
    hashes: dict[tuple[str, str, bool], str] = {}  # per document: audience, type and the mark decide the info
    params = {"doc": None if doc is None else str(doc), "ctype": content_type}
    async with await psycopg.AsyncConnection.connect(settings.dsn("indexer")) as conn, conn.transaction():
        cur = await conn.execute(_TARGETS, params)
        targets: list[tuple[Any, Any, str, str, int, bool, list[dict[str, Any]]]] = []
        for row in await cur.fetchall():
            doc_id, rev_id, sha, audience, ctype, applied_local, renditions, is_published = row
            key = (audience, ctype, bool(applied_local) or audience in marked)
            if key not in hashes:
                eff, _ = effective_info(
                    info, audience=audience, content_type=ctype, groups=groups, local_only=key[2]
                )
                hashes[key] = config_hash(cfg, eff)
            h = hashes[key]
            attempt = _wanted(renditions, h, retry_failed=retry_failed, retry_incomplete=retry_incomplete)
            if attempt is not None:
                targets.append((doc_id, rev_id, sha, h, attempt, bool(is_published), renditions))
            if len(targets) >= limit:
                break
        if dry_run:
            return len(targets)
        for doc_id, rev_id, sha, h, attempt, is_published, renditions in targets:
            if retry_failed:
                await conn.execute(_DELETE_FAILED, (doc_id, sha, h, h))
            payload = {"revision_id": str(rev_id), **({"attempt": attempt} if retry_incomplete else {}),
                       **_repeat_mark(is_published, renditions)}
            await _queue(conn, rev_id, payload)
        return len(targets)


async def _queue_profile(
    settings: Settings,
    config: KhConfig | None,
    stages: Any,
    profile: str,
    *,
    doc: uuid.UUID | None,
    content_type: str | None,
    limit: int,
    dry_run: bool,
    new_attempt: bool,
) -> int:
    """One job per target that names the profile. The resolver is asked for every content type first, so a
    profile that sends pages or does not resolve queues nothing."""
    processing = None if config is None else config.processing
    if not known_profile(profile, {} if processing is None else processing.profiles):
        raise ValueError(f"unknown profile {profile!r}")
    if stages is None:
        raise ValueError("no converter is configured to resolve the profile")
    params = {"doc": None if doc is None else str(doc), "ctype": content_type}
    async with await psycopg.AsyncConnection.connect(settings.dsn("indexer")) as conn, conn.transaction():
        cur = await conn.execute(_TARGETS, params)
        targets = [(row[1], row[4]) for row in await cur.fetchall()][:limit]
        for ctype in sorted({t for _, t in targets}):
            await staged.resolve(stages, profile, ctype, processing)
        if dry_run:
            return len(targets)
        for rev_id, _ctype in targets:
            payload: dict[str, Any] = {"revision_id": str(rev_id), "profile": profile}
            if new_attempt:
                payload["new_attempt"] = True
            await conn.execute(
                "INSERT INTO kh.index_jobs (kind, payload) VALUES ('process_revision', %s::jsonb)",
                (json.dumps(payload),),
            )
        return len(targets)


async def _queue_new_attempt(settings: Settings, doc: uuid.UUID, *, limit: int, dry_run: bool) -> int:
    params = {"doc": str(doc), "ctype": None}
    async with await psycopg.AsyncConnection.connect(settings.dsn("indexer")) as conn, conn.transaction():
        cur = await conn.execute(_TARGETS, params)
        targets = [(row[1], bool(row[7]), row[6]) for row in await cur.fetchall()][:limit]
        if dry_run:
            return len(targets)
        for rev_id, is_published, renditions in targets:
            payload = {"revision_id": str(rev_id), "new_attempt": True,
                       **_repeat_mark(is_published, renditions)}
            await _queue(conn, rev_id, payload)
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
        config = load_config(args.config)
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
        if args.retry_failed and args.retry_incomplete:
            print("reprocess: --retry-failed and --retry-incomplete exclude each other")
            return 2
        if args.new_attempt and (args.retry_failed or args.retry_incomplete or args.doc is None):
            print("reprocess: --new-attempt needs --doc and excludes --retry-failed and --retry-incomplete")
            return 2
        selection = _selection(args)
        if selection is None:
            return 2
        if args.profile is not None:
            return await _run_profile(args, settings, config, selection)
        try:
            client = None if args.new_attempt else make_converter_client(settings)
        except ValueError as exc:
            print(f"reprocess: {exc}")
            return 2
        if client is None and not args.new_attempt:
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
            retry_incomplete=args.retry_incomplete,
            new_attempt=args.new_attempt,
            config=config,
        )
    except (ConverterUnavailable, ConverterRejected) as exc:
        print(f"reprocess: converter: {' '.join(str(exc).split())}")
        return 2
    except (psycopg.Error, OSError) as exc:
        print(f"reprocess: {' '.join(str(exc).split())}")
        return 2
    print(f"queued {queued}" if not args.dry_run else f"would queue {queued}")
    return 0


async def _run_profile(
    args: argparse.Namespace, settings: Settings, config: KhConfig, selection: tuple[Any, Any]
) -> int:
    if args.retry_failed or args.retry_incomplete:
        print("reprocess: --profile excludes --retry-failed and --retry-incomplete")
        return 2
    if args.new_attempt and args.doc is None:
        print("reprocess: --new-attempt needs --doc and excludes --retry-failed and --retry-incomplete")
        return 2
    stages = make_stage_client(settings)
    if stages is None:
        print("reprocess: --profile needs the converter; KH_CONVERTER_URL is not set")
        return 2
    try:
        queued = await reprocess(
            settings, None, doc=selection[0], content_type=selection[1], limit=args.limit,
            dry_run=args.dry_run, new_attempt=args.new_attempt, config=config, profile=args.profile,
            stages=stages,
        )
    except staged.ProfileProblem as exc:
        print(f"reprocess: {exc}")
        for problem in exc.problems:
            print(f"{problem.get('path') or args.profile}: {problem.get('code')}: {problem.get('message')}")
        return 2
    except ValueError as exc:
        print(f"reprocess: {exc}")
        return 2
    except (StageRejected, StageUnavailable) as exc:
        print(f"reprocess: converter: {exc}")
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
    parser.add_argument(
        "--retry-incomplete",
        action="store_true",
        help="queue again the documents whose picture descriptions failed",
    )
    parser.add_argument(
        "--new-attempt",
        action="store_true",
        help="queue a new recognition attempt of the document named by --doc, next to its earlier results",
    )
    parser.add_argument(
        "--profile",
        help="run the selection once with this profile instead of its policy's (native result only)",
    )
    add_common(parser, mutating=False)
    parser.add_argument("--dry-run", action="store_true", help="count what would be queued, queue nothing")
    parser.set_defaults(func=_reprocess)
