"""Listing, preview and digest of the administrator's document operations (plan 157, 3.2 and 3.4).

Reads ``documents``, ``document_revisions``, ``renditions``, ``chunks``, ``index_jobs`` and ``enhancements``
only (the listing needs no more), so the indexer role can run it too; :func:`store_if_alive` also writes
``object_deletions``. It imports nothing from ``admin``, ``mcp`` or ``panel``.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from psycopg.rows import dict_row

DOC_ID = re.compile(r"doc:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")
STATES = ("published", "draft", "withdrawn")
DIGEST_VERSION = 1
DIGEST_KEYS = (
    "id", "state", "audience", "published_revision", "latest_revision", "revisions", "pending", "renditions",
    "purged",
)


class BadDocumentId(ValueError):
    """The text is not ``doc:<uuid>``."""


def doc_id(value: uuid.UUID | str) -> str:
    return f"doc:{value}"


def parse_id(value: str) -> uuid.UUID:
    """``doc:<uuid>`` (lower case) as a UUID."""
    match = DOC_ID.fullmatch(value)
    if match is None:
        raise BadDocumentId(value)
    return uuid.UUID(match.group(1))


def parse_ids(values: Iterable[str]) -> list[uuid.UUID]:
    """The ids in the order given, each once."""
    seen: dict[uuid.UUID, None] = {}
    for value in values:
        seen.setdefault(parse_id(value), None)
    return list(seen)


_COUNTS = """
  LEFT JOIN LATERAL (
        SELECT count(*) AS revisions, count(*) FILTER (WHERE state = 'pending') AS pending,
               max(number) AS latest, max(number) FILTER (WHERE id = d.published_revision) AS published
          FROM kh.document_revisions WHERE document_id = d.id) r ON true
  LEFT JOIN LATERAL (SELECT count(*) AS n FROM kh.renditions WHERE document_id = d.id) n ON true
"""


def _iso(value: Any) -> str | None:
    return None if value is None else value.isoformat()


def _item(row: dict[str, Any], local_groups: frozenset[str]) -> dict[str, Any]:
    return {
        "id": doc_id(row["id"]),
        "audience": row["audience"],
        "local_only": row["audience"] in local_groups,
        "state": row["state"],
        "source": row["source"],
        "source_ref": row["source_ref"],
        "source_url": row["source_url"],
        "title": row["title"],
        "policy": row["policy"],
        "authority": row["authority"],
        "published_revision": row["published"],
        "latest_revision": row["latest"],
        "revisions": row["revisions"],
        "pending": row["pending"],
        "renditions": row["renditions"],
        "superseded_by": None if row["superseded_by"] is None else doc_id(row["superseded_by"]),
        "updated_at": _iso(row["updated_at"]),
        "withdrawn_at": _iso(row["withdrawn_at"]),
        "purged_at": _iso(row["purged_at"]),
    }


async def list_documents(
    conn: Any,
    *,
    local_groups: frozenset[str] = frozenset(),
    audience: str | None = None,
    source: str | None = None,
    policy: str | None = None,
    states: Sequence[str] = ("published",),
    limit: int = 100,
    after: uuid.UUID | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """One page ordered by id: ``(items, next)``; ``next`` is the last id when more follow, else None.

    No body, excerpt or chunk text is read.
    """
    sql = (
        "SELECT d.id, d.audience, d.state, coalesce(d.source, '') AS source,"
        " coalesce(d.source_ref, '') AS source_ref, coalesce(d.source_url, '') AS source_url, d.title,"
        " coalesce(d.policy, '') AS policy, d.authority, r.published, r.latest,"
        " coalesce(r.revisions, 0) AS revisions, coalesce(r.pending, 0) AS pending,"
        " coalesce(n.n, 0) AS renditions, d.superseded_by, d.updated_at, d.withdrawn_at,"
        " d.purged_at"
        f" FROM kh.documents d {_COUNTS}"
        " WHERE d.state = ANY(%s) AND (%s::text IS NULL OR d.audience = %s)"
        " AND (%s::text IS NULL OR d.source = %s) AND (%s::text IS NULL OR d.policy = %s)"
        " AND (%s::uuid IS NULL OR d.id > %s)"
        " ORDER BY d.id LIMIT %s"
    )
    params = [list(states), audience, audience, source, source, policy, policy, after, after, limit + 1]
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(sql, params)
        rows = await cur.fetchall()
    page = rows[:limit]
    items = [_item(row, local_groups) for row in page]
    return items, (doc_id(page[-1]["id"]) if len(rows) > limit and page else None)


async def preview(conn: Any, operation: str, ids: Sequence[uuid.UUID], lock: bool) -> list[dict[str, Any]]:
    """What ``operation`` would touch: one item per existing id, ordered by id.

    With ``lock`` the document rows are locked ``FOR UPDATE`` in id order (the order of the definers).
    Items hold ``id``, ``audience``, ``state``, ``published_revision``, ``latest_revision``, ``revisions``,
    ``pending``, ``renditions``, ``chunks``, ``purged`` and ``withdrawn_at`` (the last is not in the digest);
    ids that do not exist are left out.
    """
    sql = (
        "SELECT d.id, d.audience, d.state, r.published, r.latest, coalesce(r.revisions, 0) AS revisions,"
        " coalesce(r.pending, 0) AS pending, coalesce(n.n, 0) AS renditions,"
        " (SELECT count(*) FROM kh.chunks c WHERE c.document_id = d.id) AS chunks,"
        " d.purged_at IS NOT NULL AS purged, d.withdrawn_at"
        f" FROM kh.documents d {_COUNTS}"
        " WHERE d.id = ANY(%s) ORDER BY d.id" + (" FOR UPDATE OF d" if lock else "")
    )
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(sql, [list(ids)])
        rows = await cur.fetchall()
    return [
        {
            "id": doc_id(row["id"]),
            "audience": row["audience"],
            "state": row["state"],
            "published_revision": row["published"],
            "latest_revision": row["latest"],
            "revisions": row["revisions"],
            "pending": row["pending"],
            "renditions": row["renditions"],
            "chunks": row["chunks"],
            "purged": row["purged"],
            "withdrawn_at": row["withdrawn_at"],
        }
        for row in rows
    ]


def digest_of(operation: str, items: Sequence[dict[str, Any]]) -> str:
    """SHA-256 hex of the compact, key-sorted JSON of the operation and its items by id.

    Chunk and job counts are left out (indexing changes them), titles and source references too.
    """
    body = {
        "version": DIGEST_VERSION,
        "operation": operation,
        "items": [{k: item[k] for k in DIGEST_KEYS} for item in sorted(items, key=lambda i: i["id"])],
    }
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()


async def converting(conn: Any, ids: Sequence[uuid.UUID]) -> list[str]:
    """The ids (``doc:<uuid>``, ordered) among ``ids`` that a conversion job or an enhancement holds with a
    live lease.

    The definer of the purge refuses the same documents (SQLSTATE P0K16); this names them first.
    """
    sql = (
        "SELECT d.id FROM kh.documents d WHERE d.id = ANY(%s) AND (EXISTS ("
        " SELECT 1 FROM kh.index_jobs j"
        " JOIN kh.document_revisions r ON r.id::text = j.payload ->> 'revision_id'"
        "  WHERE r.document_id = d.id AND j.kind = 'process_revision' AND j.state = 'running'"
        "   AND j.lease_until > now())"
        " OR EXISTS (SELECT 1 FROM kh.enhancements e WHERE e.document_id = d.id AND e.lease_until > now()))"
        " ORDER BY d.id"
    )
    async with conn.cursor() as cur:
        await cur.execute(sql, [list(ids)])
        return [doc_id(row[0]) for row in await cur.fetchall()]


_ALIVE = "SELECT state = 'withdrawn' OR purged_at IS NOT NULL FROM kh.documents WHERE id = %s FOR UPDATE"
_QUEUE_KEY = (
    "INSERT INTO kh.object_deletions (kind, value, document_id) VALUES ('key', %s, %s) ON CONFLICT DO NOTHING"
)


async def store_if_alive(conn: Any, document_id: uuid.UUID | str, key: str) -> bool:
    """After an artifact of the document was written to ``key``: True when the document may keep it.

    Call it inside the transaction that records the key in a row (a recognition or a rendition). It takes
    the document's advisory lock and then its row (the order of the definers), so a withdrawal or a purge
    waits for that transaction or has finished before it. When the document is gone, withdrawn or purged the
    key is queued for deletion in this transaction and False is returned: the caller records nothing.
    """
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"doc:{document_id}",))
    cur = await conn.execute(_ALIVE, (str(document_id),))
    row = await cur.fetchone()
    if row is not None and not row[0]:
        return True
    await conn.execute(_QUEUE_KEY, (key, str(document_id)))
    return False
