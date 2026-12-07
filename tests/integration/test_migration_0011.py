"""Migration 0011: document identity, states and kh.document_revisions (plan 109, 3.4, 3.6, 3.7)."""

from __future__ import annotations

import psycopg
import pytest
from psycopg import errors

from tests.support import legacy_seed
from tests.support.pg import FRESH_DB
from tests.support.seed import add_doc

pytestmark = pytest.mark.integration

DB = "kh_fresh"


@pytest.fixture
def mig(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB)) as conn:
        yield conn
        conn.rollback()


def _revision(conn, doc: str, number: int = 1) -> str:
    return conn.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest, title, state)"
        " VALUES (%s, %s, 'docs/k', 'docs', 'd', 'T', 'pending') RETURNING id",
        (doc, number),
    ).fetchone()[0]


def _app(fresh_db, audiences: str = "all"):
    conn = psycopg.connect(fresh_db.dsn("kh_app", DB))
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false), set_config('kh.principal_type', 'person', false),"
        " set_config('kh.sub', 'u:a@example.test', false)",
        (audiences,),
    )
    return conn


def test_revision_content_cannot_change(mig):
    rev = _revision(mig, add_doc(mig, revision=False))
    # decision fields may change
    mig.execute(
        "UPDATE kh.document_revisions SET state = 'published', decided_by = 'u:b@example.test',"
        " decided_at = now(), decision_note = 'ok', published_authority = 'reference' WHERE id = %s",
        (rev,),
    )
    for column, value in (("title", "'Other'"), ("blob_key", "'docs/other'"), ("digest", "'x'"),
                          ("number", "7"), ("policy", "'p2'"), ("summary", "'s'"), ("sha256", "'ab'")):
        with pytest.raises(errors.Error) as exc:
            with mig.transaction():
                mig.execute(f"UPDATE kh.document_revisions SET {column} = {value} WHERE id = %s", (rev,))
        assert exc.value.sqlstate == "P0K14", column
        assert "revision content cannot change" in str(exc.value)


def test_app_cannot_select_revisions(mig, fresh_db):
    _revision(mig, add_doc(mig, revision=False))
    mig.commit()
    try:
        with _app(fresh_db) as app:
            with pytest.raises(errors.InsufficientPrivilege):
                app.execute("SELECT count(*) FROM kh.document_revisions")
    finally:
        mig.execute("DELETE FROM kh.document_revisions")
        mig.commit()


def test_existing_documents_stay_visible(migrated_db):
    dsn = migrated_db.dsn("kh_migrator", "kh_upgrade_0011")
    admin = migrated_db.admin_dsn()
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute("DROP DATABASE IF EXISTS kh_upgrade_0011 WITH (FORCE)")
        conn.execute("CREATE DATABASE kh_upgrade_0011 OWNER kh_migrator")
    with psycopg.connect(migrated_db.admin_dsn("kh_upgrade_0011"), autocommit=True) as conn:
        conn.execute("CREATE EXTENSION vector")
    from knowledge_hub.db.migrate import migrate

    migrate(dsn, stop_after="0010_governance.sql")
    with psycopg.connect(migrated_db.admin_dsn("kh_upgrade_0011"), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.groups (name, repo) VALUES ('all', 'kb-all')")
        doc = legacy_seed.add_doc(conn)
    assert migrate(dsn, stop_after="0011_revisions.sql") == ["0011_revisions.sql"]
    with psycopg.connect(dsn) as conn:
        assert conn.execute(
            "SELECT source, source_ref, state FROM kh.documents WHERE id = %s", (doc,)
        ).fetchone() == ("legacy", doc, "published")
    app = psycopg.connect(migrated_db.dsn("kh_app", "kh_upgrade_0011"))
    app.execute(
        "SELECT set_config('kh.audiences', 'all', false), set_config('kh.principal_type', 'person', false)"
    )
    assert app.execute("SELECT count(*) FROM kh.documents WHERE id = %s", (doc,)).fetchone() == (1,)
    app.close()


def test_draft_document_hidden_from_app(mig, fresh_db):
    draft = add_doc(mig, state="draft")
    pub = add_doc(mig)
    mig.commit()
    try:
        with _app(fresh_db) as app:
            ids = {str(r[0]) for r in app.execute("SELECT id FROM kh.documents")}
        assert str(pub) in ids and str(draft) not in ids
    finally:
        mig.execute("DELETE FROM kh.documents WHERE id IN (%s, %s)", (draft, pub))
        mig.commit()


def test_state_has_no_default_after_0017(mig):
    with pytest.raises(errors.NotNullViolation):
        with mig.transaction():
            mig.execute(
                "INSERT INTO kh.documents (doc_key, audience, title, authority, source, source_ref, policy)"
                " VALUES ('k', 'all', 'T', 'authoritative', 's', 'r', 'p')"
            )
    with pytest.raises(errors.CheckViolation):
        with mig.transaction():
            add_doc(mig, state="gone")
