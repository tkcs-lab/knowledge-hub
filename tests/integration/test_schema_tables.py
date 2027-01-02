"""Baseline schema: tables, columns and constraints (plan 3.5)."""

import psycopg
import pytest

from tests.support.seed import add_chunk, add_doc, add_record

EXPECTED = {
    "record_moves": ["audience", "source", "source_ref", "moved_at"],
    "document_moves": ["audience", "source", "source_ref", "moved_at"],
    "usage_events": ["id", "at", "kind", "who", "audiences", "query", "query_norm", "min_authority",
                     "top_fts_hits", "record_fts_hits", "owner_keys"],
    "schema_migrations": ["name", "sha256", "applied_at"],
    "api_keys": ["id", "secret_sha256", "name", "audience", "tools", "created_by", "created_at",
                 "expires_at", "revoked_at", "last_used_at", "policy"],
    "oauth_clients": ["client_id", "info", "created_at", "last_used_at", "authorized_at", "zone",
                       "registered_by", "secret_sha256"],
    "oauth_pending": ["state_sha256", "kind", "client_id", "params", "nonce", "verifier", "expires_at"],
    "oauth_codes": ["code_sha256", "client_id", "email", "params", "expires_at"],
    "oauth_tokens": ["token_sha256", "kind", "family_id", "family_started_at", "client_id", "email",
                     "scopes", "resource", "expires_at", "used_at", "revoked_at", "client_host"],
    "oauth_consents": ["email", "client_id", "granted_at"],
    "directory_snapshot": ["id", "data", "fetched_at"],
    "groups": ["name", "local_only"],
    "labels": ["name", "description", "created_at"],
    "documents": ["id", "doc_key", "audience", "title", "labels", "review_by",
                  "stale", "indexed_at", "updated_at", "supersedes",
                  "superseded_by", "authority", "source", "source_ref", "policy",
                  "published_revision", "source_url", "withdrawn_at", "state", "active_rendition",
                  "purged_at"],
    "records": ["id", "audience", "source", "source_ref", "source_url", "title", "blob_key", "excerpt",
                "content_type", "occurred_at", "labels", "written_by", "created_by_sub",
                "created_by_type", "ingested_at", "outdated", "outdated_at", "outdated_by", "outdated_note",
                "replaced_by", "dataset_row", "outdated_reason", "authority", "policy"],
    "chunks": ["id", "document_id", "record_id", "owner_key", "owner_created_at", "ordinal",
               "heading_path", "text", "content_sha", "embedding", "embedding_model", "tsv",
               "audience", "labels", "stale", "authority", "revision_id", "rendition_id", "page_from",
               "page_to", "locator"],
    "index_jobs": ["id", "kind", "payload", "state", "attempts", "last_error", "created_at",
                   "run_after", "claimed_at", "lease_until", "ingest_revision_id"],
    "datasets": ["name", "title", "description", "audiences", "title_column", "history",
                 "max_outdated_percent", "created_at", "updated_at"],
    "columns": ["dataset", "name", "ordinal", "type", "label", "choices", "ref_dataset", "source_name",
                "filterable", "embed", "sensitive", "indexed"],
    "saved_queries": ["audience", "name", "dataset", "spec", "created_by_sub", "updated_at"],
    "dataset_syncs": ["dataset", "audience", "sync_id", "started_at", "finished_at", "rows_seen",
                      "outdated", "watermark"],
    "bi_roles": ["role_name", "audience", "created_by", "created_at"],
    "authority": ["name", "rank", "weight", "description"],
    "policies": ["name", "audience", "kind", "sources", "scope", "content_types", "authority",
                 "max_authority", "labels", "operations", "publish", "on_update", "reduced_authority",
                 "on_source_delete", "approver_group", "processing", "enhancement", "enhancement_profile",
                 "provisional", "verification", "override_approvers", "promotion", "auto_requires"],
    "governance_state": ["id", "config_digest", "applied_at"],
    "approvers": ["audience", "email"],
    "document_revisions": ["id", "document_id", "number", "blob_key", "sha256", "size", "content_type",
                           "title", "labels", "review_by", "supersedes", "derived_from", "authority",
                           "base_revision", "source_revision", "source_url", "policy", "digest",
                           "submitted_by_sub", "submitted_by_type", "summary", "created_at", "state",
                           "decided_by", "decided_at", "decision_note", "published_authority", "publish_rule",
                           "publish_authority"],
    "renditions": ["id", "document_id", "sha256", "config_hash", "processor", "versions", "config", "state",
                   "accepted_by", "job_id", "quality", "diagnostics", "artifacts", "created_at",
                   "finished_at", "recognition_id", "derived_fingerprint", "derivation_id", "first_active_at",
                   "origin"],
    "recognitions": ["id", "document_id", "sha256", "fingerprint", "attempt", "job_id", "kind", "profile",
                     "effective", "versions", "state", "pages", "diagnostics", "artifacts", "native_sha256",
                     "result_id", "created_at", "finished_at"],
    "assessments": ["id", "rendition_id", "recognition_id", "result_id", "derivation_id", "chunks_sha256",
                    "compared_result_id", "quality_version", "applicable", "outcome", "checks", "created_at"],
    "required_checks": ["quality_version", "content_type", "pipeline", "checks", "not_applicable"],
    "index_builds": ["id", "document_id", "rendition_id", "fingerprint", "audience", "embedded",
                     "embedding_model", "dimension", "chunks", "chunks_sha256", "state", "job_id",
                     "created_at", "activated_at"],
    "staged_chunks": ["id", "build_id", "document_id", "ordinal", "heading_path", "text", "content_sha",
                      "embedding", "embedding_model", "embed_sha256", "tsv", "page_from", "page_to",
                      "locator"],
    "index_identity": ["id", "provider", "model", "dimension", "schema_version", "updated_at"],
    "enhancements": ["id", "document_id", "sha256", "fingerprint", "state", "attempts", "not_before",
                     "lease_until", "lease_token", "reason", "requested_by", "upstream", "converter_child",
                     "created_at", "updated_at", "upstream_at", "away_after_contact"],
    "enhancement_control": ["id", "admission", "paused", "note", "updated_by", "probe", "updated_at",
                            "draining", "acknowledged_at", "acknowledged_by"],
    "promotions": ["id", "document_id", "action", "from_rendition", "to_rendition", "from_build",
                   "to_build", "assessment_id", "sha256", "fingerprint", "derivation_id", "rule", "person",
                   "reason", "evidence", "created_at"],
    "verifications": ["id", "document_id", "rendition_id", "derivation_id", "assessment_id", "sha256",
                      "fingerprint", "revision_digest", "person", "accepted_findings", "note", "created_at"],
    "candidate_grants": ["id", "build_id", "email", "granted_by", "expires_at", "created_at"],
    "source_facts": ["id", "document_id", "recognition_id", "result_id", "sha256", "fact", "version", "state",
                     "reason", "pages", "numbers", "created_at"],
    "fact_versions": ["fact", "version"],
    "profile_state": ["kind", "profile", "content_type", "converter", "problems", "effective",
                      "recognition_fingerprint", "derived_fingerprint", "catalog", "updated_at"],
    "uploads": ["id", "key_sub", "policy", "audience", "blob_key", "sha256", "size", "content_type",
                "created_at", "expires_at", "consumed_at", "revision_id"],
    "object_deletions": ["id", "kind", "value", "document_id", "queued_at", "attempts", "last_error"],
    "audit_events": ["id", "at", "actor_sub", "actor_type", "action", "target", "policy", "detail"],
}


@pytest.fixture
def conn(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn("kh_fresh"), autocommit=True) as c:
        c.execute("INSERT INTO kh.groups (name) VALUES ('all'), ('mgmt')")
        c.execute("INSERT INTO kh.labels (name) VALUES ('ember')")
        yield c


def test_tables_and_columns(conn):
    rows = conn.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'kh' ORDER BY table_name, ordinal_position"
    ).fetchall()
    actual: dict[str, list[str]] = {}
    for t, c in rows:
        actual.setdefault(t, []).append(c)
    assert {k: sorted(v) for k, v in actual.items()} == {k: sorted(v) for k, v in EXPECTED.items()}


def test_embedding_is_nullable_vector_1024(conn):
    row = conn.execute(
        "SELECT is_nullable, format_type(a.atttypid, a.atttypmod) FROM information_schema.columns c "
        "JOIN pg_attribute a ON a.attrelid = 'kh.chunks'::regclass AND a.attname = c.column_name "
        "WHERE c.table_schema = 'kh' AND c.table_name = 'chunks' AND c.column_name = 'embedding'"
    ).fetchone()
    assert row == ("YES", "vector(1024)")


def test_every_table_is_owned_by_the_migrator(conn):
    rows = conn.execute(
        "SELECT c.relname, pg_get_userbyid(c.relowner) FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'kh' AND c.relkind = 'r'"
    ).fetchall()
    assert {owner for _, owner in rows} == {"kh_migrator"}
    assert {name for name, _ in rows} == set(EXPECTED)


@pytest.mark.parametrize("bad", ["", "A", "-a", "a b", "a/b", "a" * 64])
def test_group_name_check(conn, bad):
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO kh.groups (name) VALUES (%s)", [bad])


@pytest.mark.parametrize("name", ["product:ember", "a.b-c_d", "x"])
def test_label_name_accepts_legal_names(conn, name):
    conn.execute("INSERT INTO kh.labels (name) VALUES (%s)", [name])


@pytest.mark.parametrize("bad", ["", "A", ":a", "a b"])
def test_label_name_check(conn, bad):
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO kh.labels (name) VALUES (%s)", [bad])


def test_documents_audience_must_be_a_group(conn):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        add_doc(conn, audience="nope")


def test_documents_unique_keys(conn):
    add_doc(conn, source="s", source_ref="a", doc_key="a")
    with pytest.raises(psycopg.errors.UniqueViolation):  # same audience and doc_key
        add_doc(conn, source="s", source_ref="b", doc_key="a")
    with pytest.raises(psycopg.errors.UniqueViolation):  # same audience, source and source_ref
        add_doc(conn, source="s", source_ref="a", doc_key="b")
    add_doc(conn, source="s", source_ref="a", doc_key="a", audience="mgmt")


def test_records_audience_must_be_a_group(conn):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        add_record(conn, audience="nope")


def test_records_unique_key_is_audience_source_ref(conn):
    add_record(conn, audience="all", source="s", source_ref="r")
    with pytest.raises(psycopg.errors.UniqueViolation):
        add_record(conn, audience="all", source="s", source_ref="r")
    add_record(conn, audience="mgmt", source="s", source_ref="r")
    add_record(conn, audience="all", source="s2", source_ref="r")


def test_chunk_owner_check(conn):
    d, r = add_doc(conn), add_record(conn)
    add_chunk(conn, document_id=d)
    add_chunk(conn, record_id=r)
    for owners in ({}, {"document_id": d, "record_id": r}):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            add_chunk(conn, authority="unverified", **owners)
        assert exc.value.diag.constraint_name == "chunks_one_owner"


def test_chunks_cascade_on_owner_delete(conn):
    d, r = add_doc(conn), add_record(conn)
    add_chunk(conn, document_id=d)
    add_chunk(conn, record_id=r)
    conn.execute("DELETE FROM kh.documents WHERE id = %s", [d])
    assert conn.execute("SELECT count(*) FROM kh.chunks").fetchone() == (1,)
    conn.execute("DELETE FROM kh.records WHERE id = %s", [r])
    assert conn.execute("SELECT count(*) FROM kh.chunks").fetchone() == (0,)


def test_index_job_kinds(conn):
    conn.execute(
        "INSERT INTO kh.index_jobs (kind) VALUES ('embed_record'), ('dataset_refresh'), ('index_document'),"
        " ('process_revision'), ('build_index'), ('validate_profiles')"
    )
    for kind in ("embed_raw", "pr_event", "git_push"):
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("INSERT INTO kh.index_jobs (kind) VALUES (%s)", [kind])


def test_tsv_generated(conn):
    d = add_doc(conn)
    add_chunk(conn, document_id=d, heading_path="Intro", text="running quickly")
    row = conn.execute(
        "SELECT tsv::text, tsv @@ to_tsquery('english', 'run & quick') FROM kh.chunks"
    ).fetchone()
    assert row[1] is True
    assert "intro" in row[0]
    with pytest.raises(psycopg.errors.GeneratedAlways):
        conn.execute("UPDATE kh.chunks SET tsv = NULL")
