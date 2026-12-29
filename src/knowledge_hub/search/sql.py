"""The search statement of plan 3.8: one query, exact vector order, RRF over two pool-limited lists.

Everything the caller controls travels as a bound parameter. The SQL text is assembled only from
the constant fragments below. Row-level security filters ``kh.chunks`` before the pool limit, so a
caller's pool holds only chunks that caller may see.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any

OVERDUE_MAX_HALF_LIVES = 64


def overdue_weight(days_overdue: int, half_life_days: int, floor: float) -> float:
    """The score multiplier of a document ``days_overdue`` days past review_by; the SQL computes the same."""
    if half_life_days <= 0 or days_overdue <= 0:
        return 1.0
    return floor + (1.0 - floor) * 0.5 ** min(days_overdue / half_life_days, OVERDUE_MAX_HALF_LIVES)


@dataclass(frozen=True)
class SearchFilters:
    query: str
    query_vector: list[float] | None
    embedding_model: str
    authorities: list[str] = field(default_factory=list)  # searched: at or above the minimum
    low_authorities: list[str] = field(default_factory=list)  # ranked below the minimum
    labels: list[str] = field(default_factory=list)
    audience: str = ""
    limit: int = 10
    offset: int = 0
    pool: int = 50
    min_similarity: float = 0.0
    rrf_k: int = 60
    stale_weight: float = 0.5
    overdue_half_life_days: int = 0
    overdue_floor: float = 0.5
    as_of: dt.date | None = None  # the reference date; None means today in UTC
    include_outdated: bool = False

    def max_distance(self) -> float:
        """Largest cosine distance a vector candidate may have; 2.0 (no limit) when the floor is off."""
        return 2.0 if self.min_similarity <= 0 else 1.0 - self.min_similarity


_FILTER = """
       c.authority = ANY(%({authorities})s::text[])
   AND c.labels @> %(labels)s::text[]
   AND (%(audience)s = '' OR c.audience = %(audience)s)
   AND (%(include_outdated)s OR NOT EXISTS (SELECT 1 FROM hidden h WHERE h.owner_key = c.owner_key))
"""


def _lists(prefix: str, authorities: str) -> str:
    """The vector and full-text lists for one authority set, then their fusion as ``<prefix>_fused``."""
    flt = _FILTER.format(authorities=authorities)
    return f"""
{prefix}_vec AS (
  SELECT id, row_number() OVER (ORDER BY dist, id) AS rnk
    FROM (SELECT c.id, c.embedding <=> %(qvec)s::vector AS dist
            FROM kh.chunks c
           WHERE c.embedding IS NOT NULL AND %(qvec)s::vector IS NOT NULL
             AND c.embedding_model = %(model)s AND {flt}
           ORDER BY dist, c.id
           LIMIT %(pool)s) v
   WHERE %(max_dist)s::float8 >= 2 OR v.dist <= %(max_dist)s::float8
),
{prefix}_fts AS (
  SELECT id, row_number() OVER (ORDER BY rank DESC, id) AS rnk
    FROM (SELECT c.id, ts_rank_cd(c.tsv, q.q) AS rank
            FROM kh.chunks c, websearch_to_tsquery('english', %(query)s) q
           WHERE c.tsv @@ q.q AND {flt}
           ORDER BY rank DESC, c.id
           LIMIT %(pool)s) f
),
{prefix}_fused AS (
  SELECT coalesce(v.id, f.id) AS id,
         coalesce(1.0 / (%(rrf_k)s + v.rnk), 0) + coalesce(1.0 / (%(rrf_k)s + f.rnk), 0) AS rrf
    FROM {prefix}_vec v FULL OUTER JOIN {prefix}_fts f ON f.id = v.id
)"""


_BODY = """
WITH hidden AS (
  SELECT 'doc:' || id::text AS owner_key FROM kh.documents WHERE superseded_by IS NOT NULL
  UNION ALL
  SELECT 'rec:' || id::text FROM kh.records WHERE outdated
),
{main_lists},
{low_lists},
scored AS (
  SELECT c.id, c.owner_key, c.authority, c.stale, c.text, c.document_id, c.record_id,
         c.heading_path, c.page_from, c.page_to, c.rendition_id, rn.state AS rendition_state,
         coalesce(c.locator @> jsonb_build_object('ai', true), false) AS ai_generated,
         (c.locator ->> 'table_uncertain')::boolean AS table_uncertain,
         (h.owner_key IS NOT NULL) AS outdated,
         m.rrf * a.weight
               * CASE WHEN h.owner_key IS NOT NULL THEN %(stale_weight)s
                      WHEN %(half_life)s::int > 0 AND c.document_id IS NOT NULL AND od.review_by IS NOT NULL
                      THEN %(overdue_floor)s::float8 + (1 - %(overdue_floor)s::float8)
                           * power(0.5::float8,
                                   least(greatest(%(as_of)s::date - od.review_by, 0)::float8
                                         / greatest(%(half_life)s::int, 1), 64))
                      WHEN c.stale THEN %(stale_weight)s
                      ELSE 1 END AS score,
         CASE WHEN c.embedding IS NOT NULL AND c.embedding_model = %(model)s
              THEN 1 - (c.embedding <=> %(qvec)s::vector) END AS similarity
    FROM main_fused m JOIN kh.chunks c ON c.id = m.id
    JOIN kh.authority a ON a.name = c.authority
    LEFT JOIN hidden h ON h.owner_key = c.owner_key
    LEFT JOIN kh.documents od ON od.id = c.document_id
    LEFT JOIN kh.renditions rn ON rn.id = c.rendition_id
),
best AS (
  SELECT DISTINCT ON (owner_key) * FROM scored ORDER BY owner_key, score DESC, id
),
page AS (
  SELECT * FROM best ORDER BY score DESC, id LIMIT %(limit)s OFFSET %(offset)s
),
low_owners AS (
  SELECT DISTINCT c.owner_key
    FROM low_fused l JOIN kh.chunks c ON c.id = l.id
),
meta AS (
  SELECT (SELECT count(*) FROM best) AS total,
         (SELECT count(*) FROM best WHERE authority = top.name) AS top_hits,
         (SELECT count(*) FROM low_owners) AS low_hits,
         (SELECT count(DISTINCT c.owner_key) FROM kh.chunks c, websearch_to_tsquery('english', %(query)s) q
           WHERE c.tsv @@ q.q AND c.authority = top.name) AS top_fts_hits,
         (SELECT count(DISTINCT c.owner_key) FROM kh.chunks c, websearch_to_tsquery('english', %(query)s) q
           WHERE c.tsv @@ q.q AND c.record_id IS NOT NULL) AS record_fts_hits
    FROM (SELECT name FROM kh.authority ORDER BY rank DESC LIMIT 1) top
)
SELECT p.id, p.owner_key, p.authority, p.stale, p.outdated, p.text, p.score, p.similarity,
       p.document_id, p.heading_path, p.page_from, p.page_to, p.rendition_id, p.rendition_state,
       p.ai_generated,
       p.table_uncertain,
       d.superseded_by AS doc_superseded_by, d.source AS doc_source, d.source_url AS doc_source_url,
       d.title AS doc_title, d.audience AS doc_audience, d.labels AS doc_labels,
       r.title AS rec_title, r.audience AS rec_audience, r.labels AS rec_labels,
       r.source AS rec_source, r.source_url AS rec_source_url, r.occurred_at AS rec_occurred_at,
       r.dataset_row AS rec_dataset_row, r.replaced_by AS rec_replaced_by,
       meta.total, meta.top_hits, meta.low_hits, meta.top_fts_hits, meta.record_fts_hits
  FROM meta
  LEFT JOIN page p ON true
  LEFT JOIN kh.documents d ON d.id = p.document_id
  LEFT JOIN kh.records r ON r.id = p.record_id
 ORDER BY p.score DESC NULLS LAST, p.id
"""


def build_search_query(filters: SearchFilters) -> tuple[str, dict[str, Any]]:
    """Return ``(sql, params)`` for ``cursor.execute``; ``params`` is a name-to-value mapping.

    One row per hit of the requested page, each carrying the aggregate columns. When the page is
    empty a single row with null hit columns still carries them.
    """
    sql = _BODY.format(main_lists=_lists("main", "authorities"), low_lists=_lists("low", "low_authorities"))
    params: dict[str, Any] = {
        "query": filters.query,
        "qvec": (
            None
            if filters.query_vector is None
            else "[" + ",".join(repr(float(x)) for x in filters.query_vector) + "]"
        ),
        "model": filters.embedding_model,
        "authorities": list(filters.authorities),
        "low_authorities": list(filters.low_authorities),
        "labels": list(filters.labels),
        "audience": filters.audience,
        "pool": filters.pool,
        "max_dist": filters.max_distance(),
        "rrf_k": filters.rrf_k,
        "limit": filters.limit,
        "offset": filters.offset,
        "stale_weight": filters.stale_weight,
        "half_life": filters.overdue_half_life_days,
        "overdue_floor": filters.overdue_floor,
        "as_of": filters.as_of or dt.datetime.now(dt.UTC).date(),
        "include_outdated": filters.include_outdated,
    }
    return sql, params
