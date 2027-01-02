"""Migration 0017: the cut-over reset and the removal of Git columns, tier and tables (plan 109, 3.4, 3.12).

The database is migrated to 0016, filled with pilot data (Git documents, ordinary records, tombstones,
jobs, a dataset mirror record, a document that came in through a revision) and then migrated to 0017.
"""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from knowledge_hub.db.migrate import migrate

pytestmark = pytest.mark.integration

PREVIOUS = "0016_admin_definers.sql"
LAST = "0017_drop_git.sql"
# later migrations run in the same migrate() call
AFTER = ["0018_job_lanes.sql", "0019_renditions.sql", "0020_submit_processing.sql",
         "0021_rendition_definers.sql", "0022_rendition_recheck.sql", "0023_rendition_hardening.sql",
         "0024_reader_views.sql", "0025_oauth_client_host.sql", "0026_trust_zone.sql",
         "0027_oauth_local_clients.sql", "0028_text_check.sql", "0029_object_deletions.sql",
         "0030_admin_withdraw.sql", "0031_admin_purge.sql", "0032_processing_stages.sql",
         "0033_stage_builds.sql", "0034_activation_functions.sql", "0035_build_activation.sql",
         "0036_stage_lifecycle.sql", "0037_enhancement_queue.sql",
         "0038_promotion_eligibility.sql", "0039_candidate_promotion.sql", "0040_publication_policy.sql",
         "0041_candidate_grants.sql", "0042_source_facts.sql",
         "0043_format_assessment.sql", "0044_expired_grants.sql", "0045_rollback_targets.sql",
         "0046_ingest_provenance.sql", "0047_publication_fixes.sql",
         "0048_form_facts_v2.sql"]
UPGRADE_DB = "kh_upgrade_0017"
SUB = "n8n-token:feed"


def uid() -> str:
    return str(uuid.uuid4())


def _record(conn, source, ref, audience="all", dataset_row="", **extra) -> str:
    rid = uid()
    cols = dict(
        id=rid, audience=audience, source=source, source_ref=ref, title="t", blob_key="records/x",
        excerpt="e", content_type="text/plain", written_by="kh-bot", created_by_sub=SUB,
        created_by_type="n8n_workflow", dataset_row=dataset_row,
    )
    cols.update(extra)
    conn.execute(
        f"INSERT INTO kh.records ({', '.join(cols)}, occurred_at)"
        f" VALUES ({', '.join(['%s'] * len(cols))}, now())",
        list(cols.values()),
    )
    return rid


def _git_document(conn, n: str) -> str:
    did = uid()
    conn.execute(
        "INSERT INTO kh.documents (id, repo, path, doc_key, audience, title, body, review_by, commit_sha,"
        " blob_sha, tier, authority) VALUES (%s, 'kb-all', %s, %s, 'all', 't', 'b', current_date, 'c', 'b',"
        " 'T0', 'authoritative')",
        (did, f"{n}.md", n),
    )
    return did


def _chunk(conn, **owner):
    conn.execute(
        "INSERT INTO kh.chunks (ordinal, text, content_sha, tier, audience, owner_key, owner_created_at,"
        f" authority, {', '.join(owner)}) VALUES (0, 'x', 's', 'T0', 'all', '', now(), 'unverified',"
        f" {', '.join(['%s'] * len(owner))})",
        list(owner.values()),
    )


@pytest.fixture
def upgrade(migrated_db):
    """``(world, dsn)``: an empty database migrated to 0016; the test fills it and migrates on."""
    with psycopg.connect(migrated_db.admin_dsn(), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {UPGRADE_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {UPGRADE_DB} OWNER kh_migrator")
    with psycopg.connect(migrated_db.admin_dsn(UPGRADE_DB), autocommit=True) as conn:
        conn.execute("CREATE EXTENSION vector")
    dsn = migrated_db.dsn("kh_migrator", UPGRADE_DB)
    migrate(dsn, stop_after=PREVIOUS)
    return migrated_db, dsn


def _pilot(world) -> dict[str, str]:
    """Pilot data in a database at 0016; returns the ids."""
    ids: dict[str, str] = {}
    with psycopg.connect(world.admin_dsn(UPGRADE_DB), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.groups (name, repo) VALUES ('all', 'kb-all'), ('mgmt', 'kb-mgmt')")
        ids["git_doc"] = _git_document(conn, "a")
        ids["git_doc2"] = _git_document(conn, "b")
        # a document that came in through a revision: it must survive
        ids["kept_doc"] = uid()
        conn.execute(
            "INSERT INTO kh.documents (id, doc_key, audience, title, body, review_by, authority, tier,"
            " source,"
            " source_ref, policy, state) VALUES (%s, 'drive:k', 'all', 'Kept', '', NULL, 'reference', 'T0a',"
            " 'drive', 'k', 'docs', 'published')",
            (ids["kept_doc"],),
        )
        ids["kept_rev"] = conn.execute(
            "INSERT INTO kh.document_revisions (document_id, number, blob_key, sha256, policy, digest, state)"
            " VALUES (%s, 1, 'docs/k', %s, 'docs', 'd', 'published') RETURNING id",
            (ids["kept_doc"], "a" * 64),
        ).fetchone()[0]
        conn.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s",
                     (ids["kept_rev"], ids["kept_doc"]))
        _chunk(conn, document_id=ids["git_doc"])
        _chunk(conn, document_id=ids["kept_doc"], revision_id=str(ids["kept_rev"]))
        # records: two ordinary ones (deleted) and a dataset mirror row (kept)
        ids["rec"], ids["rec2"] = _record(conn, "meet", "r1"), _record(conn, "meet", "r2", audience="mgmt")
        _chunk(conn, record_id=ids["rec"])
        ids["mirror"] = _record(
            conn, "dataset:deals", "row1", dataset_row="deals:1", outdated=True, outdated_at="2026-01-01",
            outdated_by="x", replaced_by=f"rec:{ids['rec']}",
        )
        ids["mirror2"] = _record(
            conn, "dataset:deals", "row2", dataset_row="deals:2", outdated=True, outdated_at="2026-01-01",
            outdated_by="x", replaced_by=f"doc:{ids['kept_doc']}",
        )
        ids["mirror3"] = _record(
            conn, "dataset:deals", "row3", dataset_row="deals:3", outdated=True, outdated_at="2026-01-01",
            outdated_by="x", replaced_by=f"doc:{ids['git_doc2']}",
        )
        _chunk(conn, record_id=ids["mirror"])
        conn.execute(
            "INSERT INTO kh.record_moves (audience, source, source_ref) VALUES ('all', 'meet', 'old')")
        # jobs: the record triggers queued embed jobs; add the rest
        conn.execute("DELETE FROM kh.index_jobs")
        conn.execute(
            "INSERT INTO kh.index_jobs (kind, repo, payload) VALUES ('git_push', 'kb-all', '{}'),"
            " ('git_push', 'kb-mgmt', '{}'), ('embed_record', NULL, %s), ('embed_record', NULL, %s),"
            " ('embed_record', NULL, %s), ('dataset_refresh', NULL, '{\"dataset\": \"deals\"}')",
            tuple(json.dumps({"id": ids[k]}) for k in ("rec", "rec2", "mirror")),
        )
        conn.execute("INSERT INTO kh.repo_state (repo, last_indexed_sha) VALUES ('kb-all', 'sha')")
    return ids


def _count(world, sql: str, *args):
    with psycopg.connect(world.admin_dsn(UPGRADE_DB), autocommit=True) as conn:
        return conn.execute(sql, args).fetchone()[0]


def test_applies_to_an_empty_database(upgrade):
    world, dsn = upgrade
    assert migrate(dsn) == [LAST, *AFTER]
    assert _count(world, "SELECT count(*) FROM kh.documents") == 0
    assert _count(world, "SELECT detail::text FROM kh.audit_events WHERE target = 'reset-0017'") in (
        '{"records": 0, "documents": 0}', '{"documents": 0, "records": 0}')


def test_reset_deletes_pilot_documents_and_records(upgrade):
    world, dsn = upgrade
    ids = _pilot(world)
    assert migrate(dsn) == [LAST, *AFTER]
    docs = {str(r[0]) for r in _rows(world, "SELECT id FROM kh.documents")}
    assert docs == {ids["kept_doc"]}                    # the Git documents are gone, the reviewed one stays
    assert _count(world, "SELECT count(*) FROM kh.document_revisions") == 1
    assert _count(world, "SELECT count(*) FROM kh.chunks WHERE document_id = %s", ids["kept_doc"]) == 1
    assert _count(world, "SELECT count(*) FROM kh.chunks WHERE document_id IS NOT NULL") == 1
    recs = {str(r[0]) for r in _rows(world, "SELECT id FROM kh.records")}
    assert recs == {ids["mirror"], ids["mirror2"], ids["mirror3"]}
    assert _count(world, "SELECT count(*) FROM kh.chunks WHERE record_id = %s", ids["rec"]) == 0
    row = _rows(world, "SELECT actor_sub, action, target, detail FROM kh.audit_events")
    assert row == [(None, "retired", "reset-0017", {"documents": 2, "records": 2})]
    # pointers to deleted ids are cleared, the one to a surviving document stays
    pointers = dict(_rows(world, "SELECT id::text, replaced_by FROM kh.records"))
    assert pointers[ids["mirror"]] == "" and pointers[ids["mirror3"]] == ""
    assert pointers[ids["mirror2"]] == f"doc:{ids['kept_doc']}"


def test_reset_keeps_datasets(upgrade):
    world, dsn = upgrade
    ids = _pilot(world)
    with psycopg.connect(world.admin_dsn(UPGRADE_DB), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO kh.datasets (name, title, audiences) VALUES ('deals', 'Deals', '{all}')")
        conn.execute("INSERT INTO kh.usage_events (id, kind, who, audiences, query, min_authority,"
                     " top_fts_hits, record_fts_hits, owner_keys) VALUES (%s, 'search', %s, '{all}', 'q',"
                     " 'unverified', 0, 0, '{}')", (uid(), "a" * 32))
    migrate(dsn)
    assert _count(world, "SELECT count(*) FROM kh.datasets") == 1
    assert _count(world, "SELECT count(*) FROM kh.usage_events") == 1
    mirrors = _rows(world, "SELECT dataset_row, policy FROM kh.records ORDER BY dataset_row")
    assert mirrors == [("deals:1", ""), ("deals:2", ""), ("deals:3", "")]
    assert _count(world, "SELECT count(*) FROM kh.chunks WHERE record_id = %s", ids["mirror"]) == 1


def test_reset_clears_jobs_and_moves(upgrade):
    world, dsn = upgrade
    ids = _pilot(world)
    migrate(dsn)
    assert _count(world, "SELECT count(*) FROM kh.record_moves") == 0
    jobs = _rows(world, "SELECT kind, payload FROM kh.index_jobs ORDER BY id")
    assert jobs == [("embed_record", {"id": ids["mirror"]}), ("dataset_refresh", {"dataset": "deals"})]


def test_columns_dropped(upgrade):
    world, dsn = upgrade
    _pilot(world)
    migrate(dsn)
    cols = {(t, c) for t, c in _rows(
        world, "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'kh'")}
    for gone in (("documents", "repo"), ("documents", "path"), ("documents", "body"),
                 ("documents", "commit_sha"), ("documents", "blob_sha"), ("documents", "tier"),
                 ("chunks", "tier"), ("groups", "repo"), ("index_jobs", "repo")):
        assert gone not in cols, gone
    tables = {r[0] for r in _rows(world, "SELECT table_name FROM information_schema.tables"
                                         " WHERE table_schema = 'kh'")}
    assert not {"repo_state", "index_alerts"} & tables and "record_moves" in tables
    assert _rows(world, "SELECT 1 FROM pg_trigger WHERE tgname = 'tier_authority_sync'") == []
    assert _rows(world, "SELECT 1 FROM pg_proc WHERE proname = 'tier_authority_sync'") == []
    # state has no default, the identity columns are NOT NULL, the job kinds are narrowed
    notnull = dict(_rows(
        world, "SELECT column_name, is_nullable FROM information_schema.columns"
               " WHERE table_schema = 'kh' AND table_name = 'documents'"))
    assert (notnull["source"], notnull["source_ref"], notnull["policy"]) == ("NO", "NO", "NO")
    assert _count(world, "SELECT column_default IS NULL FROM information_schema.columns"
                         " WHERE table_name = 'documents' AND column_name = 'state'")
    with psycopg.connect(world.admin_dsn(UPGRADE_DB), autocommit=True) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("INSERT INTO kh.index_jobs (kind) VALUES ('git_push')")
        conn.execute("INSERT INTO kh.index_jobs (kind) VALUES ('index_document')")
        # a record that is not a dataset mirror row needs a policy
        with pytest.raises(psycopg.errors.CheckViolation):
            _record(conn, "meet", "p")
        _record(conn, "meet", "p", policy="wf")


def _rows(world, sql: str):
    with psycopg.connect(world.admin_dsn(UPGRADE_DB), autocommit=True) as conn:
        return conn.execute(sql).fetchall()
