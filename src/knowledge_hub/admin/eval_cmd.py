"""``kh eval-search QUERIES.yaml --group G --out FILE``: recall and MRR of ``search`` (plan 111).

``QUERIES.yaml`` is a list of ``{query, expect: [doc ids], lang}``. Each query runs the search statement of
the ``search`` tool as a development caller that holds group ``G``, through ``caller_tx``, so row-level
security shows exactly what a member of ``G`` sees. Nothing is written to ``kh.usage_events``: the statement
is run directly and no usage event is built. The output holds ids and numbers only, no text.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

import psycopg
import yaml
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from knowledge_hub.auth.claims import Caller
from knowledge_hub.config import load_config
from knowledge_hub.db.caller_tx import caller_tx
from knowledge_hub.db.pool import make_app_pool
from knowledge_hub.embed.base import EmbeddingProvider
from knowledge_hub.embed.factory import make_embedder, read_applied_local_groups
from knowledge_hub.search.sql import SearchFilters, build_search_query
from knowledge_hub.settings import Settings, load_settings

EVAL_SUB = "u:eval@localhost"
KS = (5, 10)
DEPTH = max(KS)


class QueriesError(ValueError):
    pass


def _doc_id(value: Any) -> str:
    text = str(value).strip()
    text = text if text.startswith("doc:") else f"doc:{text}"
    try:
        return f"doc:{uuid.UUID(text[4:])}"
    except ValueError as exc:
        raise QueriesError("expect holds an id that is not a document id") from exc


def load_queries(path: Path) -> list[dict[str, Any]]:
    try:
        raw = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise QueriesError(f"cannot read the queries file: {type(exc).__name__}") from exc
    if not isinstance(raw, list) or not raw:
        raise QueriesError("the queries file must be a non-empty list")
    out = []
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict) or not isinstance(item.get("query"), str) or not item["query"].strip():
            raise QueriesError(f"item {i}: query must be a non-empty string")
        expect = item.get("expect")
        if not isinstance(expect, list) or not expect:
            raise QueriesError(f"item {i}: expect must be a non-empty list")
        out.append(
            {
                "query": item["query"],
                "expect": sorted({_doc_id(e) for e in expect}),
                "lang": str(item.get("lang") or "unknown"),
            }
        )
    return out


def score(ranked: list[str], expect: list[str]) -> dict[str, float]:
    """Recall at 5 and 10 (share of expected ids in the first k) and the reciprocal rank of the first."""
    wanted = set(expect)
    result: dict[str, float] = {f"recall@{k}": len(wanted & set(ranked[:k])) / len(wanted) for k in KS}
    first = next((i for i, r in enumerate(ranked, 1) if r in wanted), None)
    result["mrr"] = 1 / first if first else 0.0
    return result


def _mean(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    metrics = (*(f"recall@{k}" for k in KS), "mrr")
    return {"n": n, **{m: round(sum(r[m] for r in rows) / n, 4) for m in metrics}}


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    by_lang: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        by_lang.setdefault(r["lang"], []).append(r)
    return {
        "summary": True,
        "overall": _mean(results),
        "by_lang": {lang: _mean(rows) for lang, rows in sorted(by_lang.items())},
    }


async def _authorities(pool: AsyncConnectionPool, caller: Caller) -> list[str]:
    async with caller_tx(pool, caller) as conn:
        cur = await conn.execute("SELECT name FROM kh.authority")
        return [r[0] for r in await cur.fetchall()]


async def run_query(
    pool: AsyncConnectionPool,
    caller: Caller,
    embedder: EmbeddingProvider,
    settings: Settings,
    authorities: list[str],
    query: str,
) -> list[str]:
    """The owner ids of the first ``DEPTH`` hits, best first (documents and records)."""
    group = next(iter(caller.audiences))
    vector = (await embedder.embed([query]))[0] if embedder.may_embed(group) else None
    filters = SearchFilters(
        query=query,
        query_vector=vector,
        embedding_model=embedder.model,
        authorities=authorities,
        limit=DEPTH,
        pool=settings.search_pool,
        min_similarity=settings.search_min_similarity,
        rrf_k=settings.rrf_k,
        stale_weight=settings.stale_weight,
        overdue_half_life_days=settings.review_overdue_half_life_days,
        overdue_floor=settings.review_overdue_floor,
    )
    sql, params = build_search_query(filters)
    async with caller_tx(pool, caller) as conn, conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(sql, params)
        return [r["owner_key"] for r in await cur.fetchall() if r["id"] is not None]


async def evaluate(
    pool: AsyncConnectionPool,
    embedder: EmbeddingProvider,
    settings: Settings,
    queries: list[dict[str, Any]],
    group: str,
) -> list[dict[str, Any]]:
    """One record per query (index, lang, scores, the rank of each expected id) and the summary line."""
    caller = Caller(
        sub=EVAL_SUB, principal_type="claude_client", email=None, audiences=frozenset({group}), token_id=None,
        zone="local",
    )
    authorities = await _authorities(pool, caller)
    results = []
    for i, q in enumerate(queries, 1):
        ranked = await run_query(pool, caller, embedder, settings, authorities, q["query"])
        results.append(
            {
                "query": i,
                "lang": q["lang"],
                **score(ranked, q["expect"]),
                "ranks": {e: ranked.index(e) + 1 if e in ranked else None for e in q["expect"]},
            }
        )
    return [*results, summarize(results)]


async def _run(args: argparse.Namespace) -> int:
    try:
        settings = load_settings()
        queries = load_queries(args.queries)
        config = load_config(settings.config_file) if settings.config_file is not None else None
        applied_local = (
            read_applied_local_groups(settings) if settings.embed_provider == "http" else frozenset()
        )
        embedder = make_embedder(settings, config, applied_local)
    except ValueError as exc:  # QueriesError, ConfigError and pydantic's ValidationError
        print(f"eval-search: {exc}")
        return 2
    pool = make_app_pool(settings)
    try:
        await pool.open(wait=True)
        try:
            lines = await evaluate(pool, embedder, settings, queries, args.group)
        finally:
            await pool.close()
        args.out.write_text("".join(json.dumps(line, sort_keys=True) + "\n" for line in lines))
    except ValueError as exc:  # an invalid group name
        print(f"eval-search: {exc}")
        return 2
    except (psycopg.Error, OSError) as exc:
        print(f"eval-search: {' '.join(str(exc).split())}")
        return 2
    print(json.dumps(lines[-1], sort_keys=True))
    return 0


def _eval(args: argparse.Namespace) -> int:
    return asyncio.run(_run(args))


def register(sub: Any) -> None:
    parser = sub.add_parser("eval-search", help="recall@5, recall@10 and MRR of search for one group")
    parser.add_argument("queries", type=Path, help="YAML list of {query, expect: [doc ids], lang}")
    parser.add_argument("--group", required=True, help="the group the development caller holds")
    parser.add_argument("--out", type=Path, required=True, help="JSON lines file to write")
    parser.set_defaults(func=_eval)
