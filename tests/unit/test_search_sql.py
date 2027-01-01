"""The similarity floor of the search query: the distance bound and its bind parameter."""

from __future__ import annotations

import datetime as dt

import pytest

from knowledge_hub.search.sql import (
    ASSESSED_SQL,
    PROVISIONAL_SQL,
    SearchFilters,
    build_search_query,
    overdue_weight,
)


def _filters(**kw) -> SearchFilters:
    return SearchFilters(query="q", query_vector=[0.0], embedding_model="fake", **kw)


def test_max_distance_is_the_whole_range_when_the_floor_is_off():
    assert _filters().max_distance() == 2.0


def test_max_distance_follows_the_floor():
    assert _filters(min_similarity=0.4).max_distance() == pytest.approx(0.6)


def test_build_search_query_binds_max_dist():
    sql, params = build_search_query(_filters())
    assert params["max_dist"] == 2.0
    assert sql.count("v.dist <= %(max_dist)s::float8") == 2
    _, params = build_search_query(_filters(min_similarity=0.4))
    assert params["max_dist"] == pytest.approx(0.6)


def test_null_query_vector_binds_null_and_guards_both_vector_lists():
    sql, params = build_search_query(
        SearchFilters(query="q", query_vector=None, embedding_model="fake")
    )
    assert params["qvec"] is None
    assert sql.count("%(qvec)s::vector IS NOT NULL") == 2


def test_query_vector_is_bound_as_a_bracketed_string():
    _, params = build_search_query(_filters())
    assert params["qvec"].startswith("[")


def test_overdue_weight_is_one_when_not_overdue_or_off():
    assert overdue_weight(0, 180, 0.5) == 1.0
    assert overdue_weight(-5, 180, 0.5) == 1.0
    assert overdue_weight(400, 0, 0.5) == 1.0


def test_overdue_weight_values():
    assert overdue_weight(1, 180, 0.5) == pytest.approx(0.99808, abs=1e-5)
    assert overdue_weight(180, 180, 0.5) == pytest.approx(0.75)
    assert overdue_weight(400, 180, 0.5) == pytest.approx(0.60716, abs=1e-5)


def test_overdue_weight_never_below_the_floor():
    assert overdue_weight(10**6, 1, 0.3) >= 0.3
    assert overdue_weight(10**6, 1, 0.3) == pytest.approx(0.3)


def test_build_search_query_binds_overdue_params():
    sql, params = build_search_query(_filters())
    assert params["half_life"] == 0
    assert params["overdue_floor"] == 0.5
    assert isinstance(params["as_of"], dt.date)
    day = dt.date(2026, 6, 1)
    _, params = build_search_query(_filters(overdue_half_life_days=180, overdue_floor=0.2, as_of=day))
    assert (params["half_life"], params["overdue_floor"], params["as_of"]) == (180, 0.2, day)
    assert "LEFT JOIN kh.documents od ON od.id = c.document_id" in sql
    assert "WHEN %(half_life)s::int > 0 AND c.document_id IS NOT NULL AND od.review_by IS NOT NULL" in sql


def test_build_search_query_takes_the_weight_from_the_authority_table():
    sql, params = build_search_query(
        _filters(authorities=["authoritative", "reference"], low_authorities=["unverified"])
    )
    assert "m.rrf * a.weight" in sql and "JOIN kh.authority a ON a.name = c.authority" in sql
    assert "tier" not in sql.replace("authority", "")
    assert params["authorities"] == ["authoritative", "reference"]
    assert params["low_authorities"] == ["unverified"]
    assert "tier_weights" not in params


def test_statement_selects_citation_fields_without_content_type():
    sql, _ = build_search_query(SearchFilters(query="x", query_vector=None, embedding_model="m"))
    for column in ("c.heading_path", "c.page_from", "c.page_to", "c.rendition_id", "rn.state"):
        assert column in sql
    assert "LEFT JOIN kh.renditions rn ON rn.id = c.rendition_id" in sql
    assert "content_type" not in sql


# --- the chunk source and the assessment join (plan 163, 3.9 and 3.11) ---------------------------------

BUILD = "00000000-0000-4000-8000-000000000001"


def test_normal_search_names_kh_chunks_and_never_staged_rows():
    sql, params = build_search_query(_filters())
    assert "kh.chunks" in sql and "kh.staged_chunks" not in sql and "chunk_src" not in sql
    assert "builds" not in params
    sql, _ = build_search_query(_filters(), builds=None)
    assert "kh.staged_chunks" not in sql


def test_builds_replace_the_chunks_of_their_documents_by_the_staged_rows_of_those_builds_only():
    sql, params = build_search_query(_filters(), builds=[BUILD])
    assert params["builds"] == [BUILD]
    assert sql.count("s.build_id = ANY(%(builds)s::uuid[])") == 2  # the exclusion and the staged rows
    assert sql.count("FROM chunk_src c") >= 5  # lists, scoring and the counts all read one source
    assert "FROM kh.chunks c" in sql  # the chunks of every other document
    assert "true AS staged" in sql or "s.locator, true" in sql


def test_an_empty_builds_list_still_replaces_the_source_and_matches_no_staged_row():
    sql, params = build_search_query(_filters(), builds=[])
    assert params["builds"] == [] and "chunk_src" in sql


def test_the_search_statement_names_no_table_of_the_processing_stages():
    """The statement runs on a database of the release before the stages (the 0.13.1 upgrade test reads it
    there); what an assessment adds is read by the tool in a second statement of the same transaction."""
    sql, _ = build_search_query(_filters())
    for table in ("kh.assessments", "kh.recognitions", "kh.staged_chunks", "kh.provisional"):
        assert table not in sql, table
    for column in ("c.ordinal", "c.locator", "c.rendition_id"):
        assert column in sql


def test_the_assessment_statement_reads_the_shown_derivation_newest_first_and_cuts_the_passes():
    assert "x.derivation_id = rn.derivation_id" in ASSESSED_SQL
    assert "ORDER BY x.quality_version DESC, x.created_at DESC, x.id DESC" in ASSESSED_SQL
    assert "k.v - 'locators'" in ASSESSED_SQL
    assert "coalesce(rc.kind, 'legacy')" in ASSESSED_SQL and "%(renditions)s" in ASSESSED_SQL
    assert "kh.provisional(d.id)" in PROVISIONAL_SQL
