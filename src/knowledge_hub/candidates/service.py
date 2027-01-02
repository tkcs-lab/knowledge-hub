"""Evaluate candidates as one person (plan 163, 3.9, Candidate evaluation).

A candidate is unapproved text. Nothing here widens who may read it: a search or a comparison runs in the
person's own ``caller_tx`` (principal type ``claude_client``, ``u:<address>``), with the groups of their
present membership and the zone of this process, and the row policy of ``kh.staged_chunks`` decides what
they see of a build. The groups and the zone are never arguments. Every statement that reaches staged rows
filters them on ``build_id = ANY(builds)``, because the policy runs its check once per staged row.

Nothing is written to ``kh.usage_events``; a search or a comparison writes the audit event
``candidate_evaluated`` for each build the person could see. Output holds ids, section headings, character
counts, numbers and reasons, never the text of a chunk.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from knowledge_hub.auth.claims import Caller
from knowledge_hub.config import KhConfig
from knowledge_hub.db.caller_tx import caller_tx
from knowledge_hub.directory.model import Membership
from knowledge_hub.directory.store import load_membership
from knowledge_hub.embed.base import EmbeddingProvider
from knowledge_hub.search.sql import ASSESSED_SQL, SearchFilters, build_search_query
from knowledge_hub.settings import Settings

DEPTH = 10
_ADDRESS = re.compile(r"^[^@:\s]+@[^@\s]+$")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
SURFACE_SEARCH = "cli_search"
SURFACE_COMPARE = "cli_compare"


class EvaluationRefused(ValueError):
    """The evaluation is refused; the message holds a reason and no content."""


@dataclass(frozen=True)
class BuildRef:
    build: uuid.UUID
    document: uuid.UUID
    rendition: uuid.UUID


async def present_membership(config: KhConfig, settings: Settings) -> Membership:
    """The membership that holds now: the directory snapshot when it is fresh, else the static one (the rule
    of every request, ``load_membership``)."""
    return (await load_membership(config, settings))[0]


def person_caller(config: KhConfig, settings: Settings, email: str, membership: Membership) -> Caller:
    """The caller for ``email``: a person of the present ``membership`` only (there is no static default).
    A hub key or an administrator identity never equals an address (their names hold a
    colon), and an address that is nobody's is refused. The groups are those of the person's
    present membership that this zone serves."""
    address = (email or "").strip().lower()
    if not _ADDRESS.match(address):
        raise EvaluationRefused("--as needs the e-mail address of a person")
    if address not in {e.lower() for e in membership.people.values()}:
        raise EvaluationRefused("that address belongs to no person of this hub")
    zone = settings.trust_zone
    groups = membership.audiences_for_email(address, lambda g: config.is_served(g, zone))
    return Caller(sub=f"u:{address}", principal_type="claude_client", email=address, audiences=groups,
                  token_id=None, zone=zone)


def _connect(settings: Settings) -> Any:
    return psycopg.AsyncConnection.connect(settings.dsn("migrator"))


async def _admin(settings: Settings, by: str) -> psycopg.AsyncConnection[Any]:
    conn = await _connect(settings)
    await conn.execute(
        "SELECT set_config('kh.sub', %s, false), set_config('kh.principal_type', 'admin', false)",
        (f"admin:{by}",),
    )
    await conn.commit()
    return conn


async def grant(settings: Settings, build: uuid.UUID, email: str, hours: int, by: str) -> dict[str, Any]:
    async with await _admin(settings, by) as conn:
        cur = await conn.execute("SELECT kh.candidate_grant_put(%s, %s, %s, %s)", (build, email, hours, by))
        row = await cur.fetchone()
        await conn.commit()
    return dict(row[0]) if row else {"ok": False, "code": "not_found"}


async def revoke(settings: Settings, build: uuid.UUID, email: str, by: str) -> dict[str, Any]:
    async with await _admin(settings, by) as conn:
        cur = await conn.execute("SELECT kh.candidate_grant_revoke(%s, %s, %s)", (build, email, by))
        row = await cur.fetchone()
        await conn.commit()
    return dict(row[0]) if row else {"ok": False, "code": "not_found"}


_LIST = """
SELECT b.id, b.document_id, b.rendition_id, b.state, b.chunks, b.created_at, rn.origin, rn.state,
       kh.is_candidate(rn.id),
       coalesce((SELECT jsonb_agg(jsonb_build_object('email', g.email, 'expires_at', g.expires_at)
                                  ORDER BY g.email)
                   FROM kh.candidate_grants g WHERE g.build_id = b.id AND g.expires_at > now()),
                '[]'::jsonb)
  FROM kh.index_builds b JOIN kh.renditions rn ON rn.id = b.rendition_id
 WHERE b.state = 'ready' AND kh.is_candidate(rn.id)
   AND (%(build)s::uuid IS NULL OR b.id = %(build)s::uuid)
   AND (%(doc)s::uuid IS NULL OR b.document_id = %(doc)s::uuid)
 ORDER BY b.created_at DESC, b.id
 LIMIT %(limit)s
"""


def _row(r: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "candidate": True,
        "build": str(r[0]),
        "document": f"doc:{r[1]}",
        "rendition": str(r[2]),
        "build_state": r[3],
        "chunks": r[4],
        "built_at": r[5].isoformat(),
        "origin": r[6],
        "rendition_state": r[7],
        "grants": r[9],
    }


async def list_candidates(
    settings: Settings, *, document: uuid.UUID | None = None, build: uuid.UUID | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    """Ready builds of candidates with their unexpired grants; ids, states and numbers only."""
    async with await _connect(settings) as conn:
        cur = await conn.execute(_LIST, {"doc": document, "build": build, "limit": limit})
        return [_row(r) for r in await cur.fetchall()]


async def refs_of(settings: Settings, builds: Iterable[uuid.UUID]) -> list[BuildRef]:
    ids = sorted({str(b) for b in builds})
    if not ids:
        return []
    async with await _connect(settings) as conn:
        cur = await conn.execute(
            "SELECT id, document_id, rendition_id FROM kh.index_builds"
            " WHERE id = ANY(%s::uuid[]) AND state = 'ready' ORDER BY id",
            (ids,),
        )
        return [BuildRef(*r) for r in await cur.fetchall()]


async def _authorities(conn: psycopg.AsyncConnection[Any]) -> list[str]:
    cur = await conn.execute("SELECT name FROM kh.authority")
    return [r[0] for r in await cur.fetchall()]


async def search_as(
    pool: AsyncConnectionPool,
    settings: Settings,
    config: KhConfig,
    embedder: EmbeddingProvider,
    email: str,
    query: str,
    builds: list[uuid.UUID],
    membership: Membership,
) -> list[dict[str, Any]]:
    """The normal search statement with the staged rows of ``builds``, as ``email`` (3.9). Hits of staged
    rows carry the findings of their candidate (``kh.candidate_findings``); the rest are ordinary hits."""
    if not query.strip():
        raise EvaluationRefused("the query is empty")
    if not builds:
        raise EvaluationRefused("name at least one build")
    caller = person_caller(config, settings, email, membership)
    named = await refs_of(settings, builds)
    ids = [str(r.build) for r in named]
    vector = None
    if caller.audiences and all(embedder.may_embed(g) for g in caller.audiences):
        vector = (await embedder.embed([query]))[0]
    async with caller_tx(pool, caller) as conn:
        filters = SearchFilters(
            query=query, query_vector=vector, embedding_model=embedder.model,
            authorities=await _authorities(conn), limit=DEPTH, pool=settings.search_pool,
            min_similarity=settings.search_min_similarity, rrf_k=settings.rrf_k,
            stale_weight=settings.stale_weight,
            overdue_half_life_days=settings.review_overdue_half_life_days,
            overdue_floor=settings.review_overdue_floor,
        )
        sql, params = build_search_query(filters, ids)
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql, params)
            hits = [r for r in await cur.fetchall() if r["id"] is not None]
        found: dict[str, Any] = {}
        for ref in named:
            cur2 = await conn.execute("SELECT kh.candidate_findings(%s)", (str(ref.rendition),))
            value = (await cur2.fetchone())[0]
            if value is not None:
                found[f"doc:{ref.document}"] = _slim(value)
        await conn.execute("SELECT kh.candidate_evaluated(%s::uuid[], %s)", (ids, SURFACE_SEARCH))
    rows = []
    for rank, h in enumerate(hits, 1):
        staged = bool(h.get("staged"))
        rows.append({
            "candidate": staged,
            "rank": rank,
            "id": h["owner_key"],
            "score": h.get("score"),
            "page_from": h.get("page_from"),
            "page_to": h.get("page_to"),
            "ordinal": h.get("ordinal"),
            "findings": found.get(h["owner_key"]) if staged else None,
            "assessment": "not_assessed" if staged else None,
        })
    return rows


def _slim(found: dict[str, Any]) -> dict[str, Any]:
    """The answer of ``kh.candidate_findings`` without the locators of passed checks."""
    return {
        "rendition": found.get("rendition"),
        "origin": found.get("origin"),
        "outcome": found.get("outcome"),
        "assessment": found.get("assessment"),
        "open_findings": found.get("open_findings") or [],
    }


def numbers_of(texts: Iterable[str]) -> list[str]:
    return sorted({m for t in texts for m in _NUMBER.findall(t)})


def _section(heading: str) -> str:
    return heading.strip() or "(no heading)"


def _by_section(rows: Iterable[tuple[str, str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for heading, text in rows:
        out.setdefault(_section(heading), []).append(text)
    return out


def diff_sections(active: dict[str, list[str]], candidate: dict[str, list[str]]) -> list[dict[str, Any]]:
    """Differences by section: the heading of each section, its status, character counts and the numbers
    that only one side holds. The text of a chunk is never copied out."""
    out = []
    for name in sorted({*active, *candidate}):
        a, c = active.get(name), candidate.get(name)
        a_nums, c_nums = numbers_of(a or []), numbers_of(c or [])
        if a is None:
            status = "only_candidate"
        elif c is None:
            status = "only_active"
        else:
            status = "same" if "\n".join(a) == "\n".join(c) else "changed"
        out.append({
            "section": name, "status": status,
            "active_chars": sum(map(len, a or [])), "candidate_chars": sum(map(len, c or [])),
            "numbers_only_active": sorted(set(a_nums) - set(c_nums)),
            "numbers_only_candidate": sorted(set(c_nums) - set(a_nums)),
        })
    return out


async def compare(
    pool: AsyncConnectionPool,
    settings: Settings,
    config: KhConfig,
    email: str,
    rendition: uuid.UUID,
    membership: Membership,
) -> dict[str, Any]:
    """The candidate ``rendition`` against the document's active text, as ``email``: differences by section
    (section headings, statuses, character counts), the findings of both and all numbers of each side (a
    number is a figure from the text, so it can be a value of the document; no chunk text is returned).
    Refused (without saying why) when the person sees no build of it."""
    caller = person_caller(config, settings, email, membership)
    async with await _connect(settings) as conn:
        cur = await conn.execute(
            "SELECT id, document_id, rendition_id FROM kh.index_builds"
            " WHERE rendition_id = %s AND state = 'ready' ORDER BY id", (str(rendition),))
        named = [BuildRef(*r) for r in await cur.fetchall()]
    ids = [str(r.build) for r in named]
    async with caller_tx(pool, caller) as conn:
        cur = await conn.execute(
            "SELECT build_id, heading_path, text FROM kh.staged_chunks WHERE build_id = ANY(%s::uuid[])"
            " ORDER BY build_id, ordinal", (ids,))
        staged = await cur.fetchall()
        if not staged:
            raise EvaluationRefused("no candidate of that id is open to this person")
        seen = sorted({str(r[0]) for r in staged})
        document = next(r.document for r in named if str(r.build) == seen[0])
        cur = await conn.execute("SELECT kh.candidate_findings(%s)", (str(rendition),))
        findings = (await cur.fetchone())[0]
        cur = await conn.execute(
            "SELECT rendition_id, heading_path, text FROM kh.chunks WHERE document_id = %s"
            " ORDER BY rendition_id, ordinal", (str(document),))
        active_rows = await cur.fetchall()
        active_rendition = active_rows[0][0] if active_rows else None
        active_findings = None
        if active_rendition is not None:
            cur = await conn.execute(ASSESSED_SQL, {"renditions": [str(active_rendition)]})
            got = await cur.fetchone()
            if got is not None:
                active_findings = {"rendition": str(active_rendition), "outcome": got[1],
                                   "checks": [c for c in (got[2] or []) if c.get("outcome") != "pass"]}
        await conn.execute("SELECT kh.candidate_evaluated(%s::uuid[], %s)", (seen, SURFACE_COMPARE))
    cand = _by_section((r[1], r[2]) for r in staged)
    act = _by_section((r[1], r[2]) for r in active_rows)
    sections = diff_sections(act, cand)
    return {
        "candidate": True,
        "document": f"doc:{document}",
        "rendition": str(rendition),
        "active_rendition": None if active_rendition is None else str(active_rendition),
        "sections": sections,
        "changed_sections": sum(1 for s in sections if s["status"] != "same"),
        "candidate_findings": None if findings is None else _slim(findings),
        "active_findings": active_findings,
        "numbers": {"candidate": numbers_of(t for v in cand.values() for t in v),
                    "active": numbers_of(t for v in act.values() for t in v)},
    }
