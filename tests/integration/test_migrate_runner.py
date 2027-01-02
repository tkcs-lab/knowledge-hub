import hashlib
from importlib import resources

import psycopg
import pytest

from knowledge_hub.db import migrate as migrate_mod
from knowledge_hub.db.migrate import MigrationError, migrate

BASELINE = "0001_baseline.sql"
USAGE = "0002_usage_events.sql"
SUPERSEDE = "0003_supersede.sql"
TECH_TIER = "0004_tech_tier.sql"
MOVE = "0005_move_record.sql"
IDENTITY = "0006_identity.sql"
DATASETS = "0007_datasets.sql"
RECORD_DELETE = "0008_record_delete.sql"
AUTHORITY = "0009_authority.sql"
GOVERNANCE = "0010_governance.sql"
REVISIONS = "0011_revisions.sql"
SUBMIT = "0012_submit_definers.sql"
PUBLISH = "0013_publish_definers.sql"
USAGE_AUTHORITY = "0014_usage_authority.sql"
KEY_POLICY = "0015_key_policy.sql"
ADMIN_DEFINERS = "0016_admin_definers.sql"
DROP_GIT = "0017_drop_git.sql"
JOB_LANES = "0018_job_lanes.sql"
RENDITIONS = "0019_renditions.sql"
SUBMIT_PROCESSING = "0020_submit_processing.sql"
RENDITION_DEFINERS = "0021_rendition_definers.sql"
RENDITION_RECHECK = "0022_rendition_recheck.sql"
RENDITION_HARDENING = "0023_rendition_hardening.sql"
READER_VIEWS = "0024_reader_views.sql"
CLIENT_HOST = "0025_oauth_client_host.sql"
TRUST_ZONE = "0026_trust_zone.sql"
LOCAL_CLIENTS = "0027_oauth_local_clients.sql"
TEXT_CHECK = "0028_text_check.sql"
OBJECT_DELETIONS = "0029_object_deletions.sql"
ADMIN_WITHDRAW = "0030_admin_withdraw.sql"
ADMIN_PURGE = "0031_admin_purge.sql"
PROCESSING_STAGES = "0032_processing_stages.sql"
STAGE_BUILDS = "0033_stage_builds.sql"
ACTIVATION_FUNCTIONS = "0034_activation_functions.sql"
BUILD_ACTIVATION = "0035_build_activation.sql"
STAGE_LIFECYCLE = "0036_stage_lifecycle.sql"
ENHANCEMENT_QUEUE = "0037_enhancement_queue.sql"
PROMOTION_ELIGIBILITY = "0038_promotion_eligibility.sql"
CANDIDATE_PROMOTION = "0039_candidate_promotion.sql"
PUBLICATION_POLICY = "0040_publication_policy.sql"
CANDIDATE_GRANTS = "0041_candidate_grants.sql"
SOURCE_FACTS = "0042_source_facts.sql"
FORMAT_ASSESSMENT = "0043_format_assessment.sql"
EXPIRED_GRANTS = "0044_expired_grants.sql"
ROLLBACK_TARGETS = "0045_rollback_targets.sql"
INGEST_PROVENANCE = "0046_ingest_provenance.sql"
PUBLICATION_FIXES = "0047_publication_fixes.sql"
FORM_FACTS_V2 = "0048_form_facts_v2.sql"


def _empty_db(cluster, name: str) -> str:
    with psycopg.connect(cluster.admin_dsn(), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {name} OWNER kh_migrator")
    with psycopg.connect(cluster.admin_dsn(name), autocommit=True) as conn:
        conn.execute("CREATE EXTENSION vector")
    return cluster.dsn("kh_migrator", name)


def test_eight_migrations_are_shipped():
    names = [n for n, _ in migrate_mod._migration_files()]
    assert names == [BASELINE, USAGE, SUPERSEDE, TECH_TIER, MOVE, IDENTITY, DATASETS, RECORD_DELETE,
             AUTHORITY, GOVERNANCE, REVISIONS, SUBMIT, PUBLISH, USAGE_AUTHORITY, KEY_POLICY, ADMIN_DEFINERS,
            DROP_GIT, JOB_LANES, RENDITIONS, SUBMIT_PROCESSING, RENDITION_DEFINERS,
            RENDITION_RECHECK, RENDITION_HARDENING, READER_VIEWS, CLIENT_HOST, TRUST_ZONE, LOCAL_CLIENTS,
            TEXT_CHECK, OBJECT_DELETIONS, ADMIN_WITHDRAW, ADMIN_PURGE, PROCESSING_STAGES,
            STAGE_BUILDS, ACTIVATION_FUNCTIONS, BUILD_ACTIVATION, STAGE_LIFECYCLE,
            ENHANCEMENT_QUEUE, PROMOTION_ELIGIBILITY, CANDIDATE_PROMOTION, PUBLICATION_POLICY,
            CANDIDATE_GRANTS, SOURCE_FACTS, FORMAT_ASSESSMENT, EXPIRED_GRANTS, ROLLBACK_TARGETS,
            INGEST_PROVENANCE, PUBLICATION_FIXES, FORM_FACTS_V2]


def test_apply_twice_is_noop(fresh_db):
    dsn = fresh_db.dsn("kh_migrator", "kh_fresh")
    assert migrate(dsn) == []
    assert migrate(dsn) == []


def test_schema_migrations_lists_all_migrations(fresh_db):
    with psycopg.connect(fresh_db.dsn("kh_migrator", "kh_fresh")) as conn:
        rows = conn.execute("SELECT name, sha256 FROM kh.schema_migrations ORDER BY name").fetchall()
    want = []
    for name in (BASELINE, USAGE, SUPERSEDE, TECH_TIER, MOVE, IDENTITY, DATASETS, RECORD_DELETE, AUTHORITY,
                 GOVERNANCE, REVISIONS, SUBMIT, PUBLISH, USAGE_AUTHORITY, KEY_POLICY, ADMIN_DEFINERS,
                 DROP_GIT, JOB_LANES, RENDITIONS, SUBMIT_PROCESSING, RENDITION_DEFINERS,
                 RENDITION_RECHECK, RENDITION_HARDENING, READER_VIEWS, CLIENT_HOST, TRUST_ZONE,
                 LOCAL_CLIENTS, TEXT_CHECK, OBJECT_DELETIONS, ADMIN_WITHDRAW, ADMIN_PURGE,
                 PROCESSING_STAGES, STAGE_BUILDS, ACTIVATION_FUNCTIONS,
                 BUILD_ACTIVATION, STAGE_LIFECYCLE, ENHANCEMENT_QUEUE,
                 PROMOTION_ELIGIBILITY, CANDIDATE_PROMOTION, PUBLICATION_POLICY,
                 CANDIDATE_GRANTS, SOURCE_FACTS, FORMAT_ASSESSMENT, EXPIRED_GRANTS, ROLLBACK_TARGETS,
                 INGEST_PROVENANCE, PUBLICATION_FIXES, FORM_FACTS_V2):
        text = resources.files("knowledge_hub").joinpath(f"migrations/{name}").read_text()
        want.append((name, hashlib.sha256(text.encode()).hexdigest()))
    assert rows == want


def test_modified_applied_file_raises(fresh_db, monkeypatch):
    real = migrate_mod._migration_files()
    changed = [(n, t + "\n-- edited") for n, t in real]
    monkeypatch.setattr(migrate_mod, "_migration_files", lambda: changed)
    with pytest.raises(MigrationError, match=BASELINE):
        migrate(fresh_db.dsn("kh_migrator", "kh_fresh"))


def test_missing_schema_migrations_means_nothing_applied(migrated_db):
    dsn = _empty_db(migrated_db, "kh_empty")
    assert migrate(dsn) == [BASELINE, USAGE, SUPERSEDE, TECH_TIER, MOVE, IDENTITY, DATASETS, RECORD_DELETE,
             AUTHORITY, GOVERNANCE, REVISIONS, SUBMIT, PUBLISH, USAGE_AUTHORITY, KEY_POLICY, ADMIN_DEFINERS,
            DROP_GIT, JOB_LANES, RENDITIONS, SUBMIT_PROCESSING, RENDITION_DEFINERS,
            RENDITION_RECHECK, RENDITION_HARDENING, READER_VIEWS, CLIENT_HOST, TRUST_ZONE, LOCAL_CLIENTS,
            TEXT_CHECK, OBJECT_DELETIONS, ADMIN_WITHDRAW, ADMIN_PURGE, PROCESSING_STAGES,
            STAGE_BUILDS, ACTIVATION_FUNCTIONS, BUILD_ACTIVATION, STAGE_LIFECYCLE,
            ENHANCEMENT_QUEUE, PROMOTION_ELIGIBILITY, CANDIDATE_PROMOTION, PUBLICATION_POLICY,
            CANDIDATE_GRANTS, SOURCE_FACTS, FORMAT_ASSESSMENT, EXPIRED_GRANTS, ROLLBACK_TARGETS,
            INGEST_PROVENANCE, PUBLICATION_FIXES, FORM_FACTS_V2]


def test_foreign_schema_migrations_name_is_refused(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn("kh_fresh"), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.schema_migrations (name, sha256) VALUES ('0002_tables.sql', 'x')")
    with pytest.raises(MigrationError, match="database predates the baseline; a fresh install is required"):
        migrate(fresh_db.dsn("kh_migrator", "kh_fresh"))


def test_an_old_database_is_refused_before_anything_runs(migrated_db):
    dsn = _empty_db(migrated_db, "kh_old")
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("CREATE SCHEMA kh")
        conn.execute("CREATE TABLE kh.schema_migrations (name text PRIMARY KEY, sha256 text NOT NULL,"
                     " applied_at timestamptz NOT NULL DEFAULT now())")
        conn.execute("INSERT INTO kh.schema_migrations (name, sha256) VALUES ('0001_schema_grants.sql', 'x')")
    with pytest.raises(MigrationError, match="fresh install is required"):
        migrate(dsn)
    with psycopg.connect(migrated_db.admin_dsn("kh_old")) as conn:
        assert conn.execute("SELECT to_regclass('kh.documents')").fetchone() == (None,)


def test_kh_app_has_no_superuser_or_bypassrls(fresh_db):
    with psycopg.connect(fresh_db.dsn("kh_app", "kh_fresh")) as conn:
        row = conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
    assert row == (False, False)
