"""kh.document_history and kh.reader_revision: the reader's revision history (plan 115, 3.9)."""

from __future__ import annotations

import hashlib
import json

import psycopg
import pytest
from psycopg import errors

from tests.support.pg import FRESH_DB
from tests.support.seed import add_doc

pytestmark = pytest.mark.integration


@pytest.fixture
def admin(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        yield conn


def _app(cluster, audiences: str = "all"):
    conn = psycopg.connect(cluster.dsn("kh_app", FRESH_DB), autocommit=True)
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false), set_config('kh.principal_type', 'person', false),"
        " set_config('kh.sub', 'u:a@example.test', false)", (audiences,))
    return conn


def _doc(admin, ref="guide", state="published") -> str:
    return add_doc(admin, source="drive", source_ref=ref, policy="slow", state=state, revision=False)


def _rev(admin, doc, number, state, created="2026-01-01", decided=True,
         never_published=False) -> str:
    sha = hashlib.sha256(f"{doc}{number}".encode()).hexdigest()
    return admin.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, sha256, size, content_type, title,"
        " policy, digest, state, published_authority, decided_by, decided_at, created_at, summary)"
        " VALUES (%s, %s, %s, %s, 1, 'text/markdown', %s, 'slow', 'd', %s,"
        " CASE WHEN %s THEN NULL ELSE 'reference' END, CASE WHEN %s THEN NULL ELSE 'u:boss@example.test' END,"
        " CASE WHEN %s THEN %s::timestamptz END, %s::timestamptz, 's')  RETURNING id",
        (doc, number, f"docs/{doc}/r/{sha}", sha, f"T{number}", state, never_published, never_published,
         decided, created, created),
    ).fetchone()[0]


def _numbers(conn, doc) -> list[int]:
    return [r[0]["number"] for r in conn.execute("SELECT kh.document_history(%s)", (doc,)).fetchall()]


def test_pending_revision_not_shown(admin, fresh_db):
    doc = _doc(admin)
    _rev(admin, doc, 1, "published")
    _rev(admin, doc, 2, "pending", decided=False)
    with _app(fresh_db) as app:
        assert _numbers(app, doc) == [1]
        assert app.execute("SELECT kh.reader_revision(%s, 2)", (doc,)).fetchone() == (None,)
        row = app.execute("SELECT kh.document_history(%s)", (doc,)).fetchone()[0]
        assert set(row) == {"number", "title", "authority", "published_authority", "state", "approved_by",
                            "published_at", "summary", "source_revision", "sha256", "content_type", "size"}


def test_rejected_stale_and_changes_requested_hidden(admin, fresh_db):
    doc = _doc(admin)
    _rev(admin, doc, 1, "published")
    _rev(admin, doc, 2, "rejected")
    _rev(admin, doc, 3, "stale")
    _rev(admin, doc, 4, "changes_requested")
    _rev(admin, doc, 5, "retired")
    with _app(fresh_db) as app:
        assert _numbers(app, doc) == [5, 1]                   # retired once was published, newest first
        for n in (2, 3, 4):
            assert app.execute("SELECT kh.reader_revision(%s, %s)", (doc, n)).fetchone() == (None,)
        got = app.execute("SELECT kh.reader_revision(%s, 5)", (doc,)).fetchone()[0]
        assert set(got) == {"blob_key", "sha256", "content_type", "size", "number", "revision_id"}


def test_pending_retired_by_key_revoke_is_not_history(admin, fresh_db):
    doc = _doc(admin)
    _rev(admin, doc, 1, "published")
    _rev(admin, doc, 2, "pending", decided=False, never_published=True)
    admin.execute("ALTER TABLE kh.document_revisions DISABLE TRIGGER document_revisions_immutable")
    admin.execute("UPDATE kh.document_revisions SET submitted_by_sub = 'k:gone' WHERE document_id = %s"
                  " AND number = 2", (doc,))
    admin.execute("ALTER TABLE kh.document_revisions ENABLE TRIGGER document_revisions_immutable")
    assert admin.execute("SELECT kh.retire_pending('k:gone')").fetchone() == (1,)
    assert admin.execute("SELECT state, decided_at IS NOT NULL FROM kh.document_revisions"
                         " WHERE document_id = %s AND number = 2", (doc,)).fetchone() == ("retired", True)
    with _app(fresh_db) as app:
        assert _numbers(app, doc) == [1]
        assert app.execute("SELECT kh.reader_revision(%s, 2)", (doc,)).fetchone() == (None,)


def test_approved_by_is_an_email_for_people_only(admin, fresh_db):
    doc = _doc(admin)
    _rev(admin, doc, 1, "published")
    _rev(admin, doc, 2, "published")
    admin.execute("UPDATE kh.document_revisions SET decided_by = 'k:a-key' WHERE document_id = %s"
                  " AND number = 1", (doc,))
    with _app(fresh_db) as app:
        rows = {r[0]["number"]: r[0]["approved_by"]
                for r in app.execute("SELECT kh.document_history(%s)", (doc,)).fetchall()}
    assert rows == {1: "", 2: "boss@example.test"}


def test_decided_at_required(admin, fresh_db):
    doc = _doc(admin)
    _rev(admin, doc, 1, "published", decided=False)
    with _app(fresh_db) as app:
        assert _numbers(app, doc) == []


def test_hidden_document_returns_nothing(admin, fresh_db):
    doc = _doc(admin)
    _rev(admin, doc, 1, "published")
    admin.execute("UPDATE kh.documents SET audience = 'mgmt' WHERE id = %s", (doc,))
    with _app(fresh_db, "all") as app:
        assert _numbers(app, doc) == []
        assert app.execute("SELECT kh.reader_revision(%s, 1)", (doc,)).fetchone() == (None,)
    with _app(fresh_db, "all,mgmt") as app:
        assert _numbers(app, doc) == [1]
    with _app(fresh_db, "") as app:
        assert _numbers(app, doc) == []


def test_unpublished_document_returns_nothing(admin, fresh_db):
    doc = _doc(admin)
    _rev(admin, doc, 1, "published")
    admin.execute("UPDATE kh.documents SET state = 'withdrawn' WHERE id = %s", (doc,))
    with _app(fresh_db) as app:
        assert _numbers(app, doc) == []
        assert app.execute("SELECT kh.reader_revision(%s, 1)", (doc,)).fetchone() == (None,)


def test_moved_document_returns_only_revisions_after_the_move(admin, fresh_db):
    doc = _doc(admin)
    _rev(admin, doc, 1, "retired", created="2026-01-01")
    _rev(admin, doc, 2, "published", created="2026-01-02")
    admin.execute("UPDATE kh.documents SET audience = 'mgmt' WHERE id = %s", (doc,))
    admin.execute(
        "INSERT INTO kh.audit_events (at, action, target, detail) VALUES ('2026-02-01', 'moved', %s, %s)",
        (f"doc:{doc}", json.dumps({"from": "all", "to": "mgmt"})))
    with _app(fresh_db, "mgmt") as app:
        assert _numbers(app, doc) == []                        # everything predates the move
        assert app.execute("SELECT kh.reader_revision(%s, 2)", (doc,)).fetchone() == (None,)
    _rev(admin, doc, 3, "published", created="2026-03-01")
    with _app(fresh_db, "mgmt") as app:
        assert _numbers(app, doc) == [3]
        assert app.execute("SELECT kh.reader_revision(%s, 1)", (doc,)).fetchone() == (None,)
        assert app.execute("SELECT kh.reader_revision(%s, 3)", (doc,)).fetchone()[0]["number"] == 3


def test_a_move_of_another_document_does_not_matter(admin, fresh_db):
    doc, other = _doc(admin), _doc(admin, "other")
    _rev(admin, doc, 1, "published")
    admin.execute("INSERT INTO kh.audit_events (at, action, target) VALUES ('2026-02-01', 'moved', %s)",
                  (f"doc:{other}",))
    with _app(fresh_db) as app:
        assert _numbers(app, doc) == [1]


def test_kh_app_cannot_select_revisions(admin, fresh_db):
    doc = _doc(admin)
    _rev(admin, doc, 1, "published")
    with _app(fresh_db) as app:
        for table in ("document_revisions", "audit_events"):
            with pytest.raises(errors.InsufficientPrivilege):
                app.execute(f"SELECT count(*) FROM kh.{table}")
        for fn in ("document_history(uuid)", "reader_revision(uuid, int)"):
            assert app.execute("SELECT has_function_privilege('kh_app', %s, 'EXECUTE')",
                               (f"kh.{fn}",)).fetchone() == (True,)
            for role in ("kh_review", "kh_indexer"):
                assert app.execute("SELECT has_function_privilege(%s, %s, 'EXECUTE')",
                                   (role, f"kh.{fn}")).fetchone() == (False,)


def test_library_indexes_exist(admin):
    names = {r[0] for r in admin.execute(
        "SELECT indexname FROM pg_indexes WHERE schemaname = 'kh' AND tablename = 'documents'").fetchall()}
    assert {"documents_updated_idx", "documents_labels_idx"} <= names
