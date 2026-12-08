"""Grants of kh_app and kh_review on the governance objects of 0009-0013 (plan 109, 3.6 and 3.14)."""

from __future__ import annotations

import hashlib
import json
import uuid

import psycopg
import pytest
from psycopg import errors

from tests.support.pg import FRESH_DB

pytestmark = pytest.mark.integration

GOVERNANCE_TABLES = ("authority", "policies", "governance_state", "approvers", "audit_events",
                     "document_revisions")
WRITES = ("INSERT", "UPDATE", "DELETE", "TRUNCATE")
REVIEW_EXECUTES = ("caller_audiences()", "caller_sub()", "caller_type()", "caller_policy()", "can_read(text)",
                   "audit_put(text, text, text, jsonb)", "revision_view(uuid)")
REVIEW_ONLY = ("publish_revision(uuid, text, text)", "decide_revision(uuid, text, text, text)",
               "pending_for_reviewer()")
APP_ONLY = ("submit_revision(jsonb, jsonb)", "withdraw_source_documents(text, text[])",
            "published_revision(uuid)")


def _conn(cluster, role: str, audiences: str = "all", sub: str = "u:a@example.test", ptype: str = "person",
          policy: str = ""):
    conn = psycopg.connect(cluster.dsn(role, FRESH_DB), autocommit=True)
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false), set_config('kh.principal_type', %s, false),"
        " set_config('kh.sub', %s, false), set_config('kh.policy', %s, false)",
        (audiences, ptype, sub, policy),
    )
    return conn


@pytest.fixture
def admin(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO kh.policies (name, audience, kind, sources, content_types, authority, max_authority,"
            " operations, publish, on_update, on_source_delete, approver_group) VALUES"
            " ('docs', 'all', 'document', '{drive}', '{text/markdown}', 'unverified', 'reference',"
            "  '{create,update,withdraw}', 'approval', 'approval', 'withdraw', 'mgmt')")
        conn.execute("INSERT INTO kh.approvers (audience, email) VALUES ('mgmt', 'boss@example.test')")
        yield conn


def _pending(fresh_db, ref: str = "drive:a") -> dict:
    body = hashlib.sha256(ref.encode()).hexdigest()
    with _conn(fresh_db, "kh_app", sub="n8n-token:k", ptype="n8n_workflow", policy="docs") as key:
        return key.execute(
            "SELECT kh.submit_revision(%s::jsonb, %s::jsonb)",
            (json.dumps({"source": "drive", "source_ref": ref}),
             json.dumps({"policy": "docs", "blob_key": f"docs/x/{body}", "sha256": body, "size": 1,
                         "content_type": "text/markdown", "title": "T", "labels": [], "review_by": "",
                         "supersedes": [], "derived_from": [], "authority": ""})),
        ).fetchone()[0]


def test_review_role_reads_governance_and_writes_nothing(admin):
    q = "SELECT has_table_privilege('kh_review', %s, %s)"
    for (table,) in admin.execute("SELECT c.relname FROM pg_class c WHERE c.relnamespace = 'kh'::regnamespace"
                                  " AND c.relkind IN ('r', 'p')").fetchall():
        for priv in WRITES:
            assert admin.execute(q, (f"kh.{table}", priv)).fetchone() == (False,), (table, priv)
        want = table in ("authority", "policies", "approvers")
        assert admin.execute(q, (f"kh.{table}", "SELECT")).fetchone() == (want,), table


def test_review_role_executes_only_its_functions(admin):
    q = "SELECT has_function_privilege(%s, %s, 'EXECUTE')"
    for fn in (*REVIEW_EXECUTES, *REVIEW_ONLY):
        assert admin.execute(q, ("kh_review", f"kh.{fn}")).fetchone() == (True,), fn
    others = ("retire_pending(text)", "approvers_put(jsonb)",
              "mark_record_outdated(uuid, boolean, text, text)")
    for fn in (*APP_ONLY, *others):
        assert admin.execute(q, ("kh_review", f"kh.{fn}")).fetchone() == (False,), fn


def test_application_role_definers(admin):
    q = "SELECT has_function_privilege(%s, %s, 'EXECUTE')"
    for fn in APP_ONLY:
        assert admin.execute(q, ("kh_app", f"kh.{fn}")).fetchone() == (True,), fn
        assert admin.execute(q, ("kh_indexer", f"kh.{fn}")).fetchone() == (False,), fn
    for fn in ("revision_view(uuid)", "retire_pending(text)", *REVIEW_ONLY):
        assert admin.execute(q, ("kh_app", f"kh.{fn}")).fetchone() == (False,), fn
    assert admin.execute(q, ("kh_migrator", "kh.retire_pending(text)")).fetchone() == (True,)
    for fn in (*APP_ONLY, *REVIEW_ONLY, "revision_view(uuid)", "retire_pending(text)", "caller_policy()"):
        assert admin.execute(
            "SELECT count(*) FROM pg_proc p, aclexplode(p.proacl) a WHERE p.oid = %s::regprocedure"
            " AND a.grantee = 0", (f"kh.{fn}",)).fetchone() == (0,), fn


def test_review_role_cannot_write_tables(admin, fresh_db):
    with _conn(fresh_db, "kh_review", sub="u:boss@example.test", ptype="reviewer") as review:
        assert review.execute("SELECT count(*) FROM kh.authority").fetchone() == (3,)
        assert review.execute("SELECT count(*) FROM kh.policies").fetchone() == (4,)
        assert review.execute("SELECT count(*) FROM kh.approvers").fetchone() == (1,)
        for stmt in ("UPDATE kh.authority SET weight = 2", "DELETE FROM kh.approvers",
                     "INSERT INTO kh.approvers (audience, email) VALUES ('all', 'me@example.test')",
                     "UPDATE kh.policies SET max_authority = 'authoritative'",
                     "INSERT INTO kh.audit_events (action) VALUES ('forged')",
                     "UPDATE kh.document_revisions SET state = 'published'",
                     "UPDATE kh.documents SET state = 'published'",
                     "SELECT count(*) FROM kh.document_revisions", "SELECT count(*) FROM kh.documents"):
            with pytest.raises(errors.InsufficientPrivilege):
                review.execute(stmt)


def test_application_role_cannot_write_governance(admin, fresh_db):
    with _conn(fresh_db, "kh_app") as app:
        for stmt in ("SELECT count(*) FROM kh.document_revisions", "SELECT count(*) FROM kh.approvers",
                     "SELECT count(*) FROM kh.audit_events",
                     "INSERT INTO kh.policies (name) VALUES ('x')", "UPDATE kh.policies SET audience = 'hr'",
                     "DELETE FROM kh.policies", "UPDATE kh.authority SET weight = 2",
                     "INSERT INTO kh.authority (name, rank, weight) VALUES ('x', 9, 1)",
                     "INSERT INTO kh.audit_events (action) VALUES ('forged')",
                     "UPDATE kh.governance_state SET config_digest = 'x'",
                     "SELECT kh.retire_pending('n8n-token:k')", f"SELECT kh.revision_view('{uuid.uuid4()}')"):
            with pytest.raises(errors.InsufficientPrivilege):
                app.execute(stmt)


def test_application_role_sees_no_draft_or_withdrawn_document(admin, fresh_db):
    draft = _pending(fresh_db, "drive:draft")
    withdrawn = _pending(fresh_db, "drive:gone")
    admin.execute("UPDATE kh.documents SET state = 'withdrawn' WHERE id = %s", (withdrawn["document_id"],))
    with _conn(fresh_db, "kh_app") as app:
        ids = {str(r[0]) for r in app.execute("SELECT id FROM kh.documents").fetchall()}
        assert draft["document_id"] not in ids and withdrawn["document_id"] not in ids
        assert len(ids) == 1  # the seeded published document of the group
        assert app.execute("SELECT kh.published_revision(%s)", (draft["document_id"],)).fetchone() == (None,)


def test_revision_view_only_for_approvers_of_the_policy(admin, fresh_db):
    got = _pending(fresh_db)
    rev = got["revision_id"]
    with _conn(fresh_db, "kh_review", sub="u:Boss@Example.test", ptype="reviewer") as review:
        view = review.execute("SELECT kh.revision_view(%s)", (rev,)).fetchone()[0]
    assert view["id"] == rev and view["state"] == "pending" and view["approver_group"] == "mgmt"
    assert view["digest"] == admin.execute("SELECT digest FROM kh.document_revisions WHERE id = %s",
                                           (rev,)).fetchone()[0]
    # a member of the document's group who is not an approver of the approver group sees nothing
    for sub in ("u:a@example.test", "boss@example.test", "", "n8n-token:k"):
        with _conn(fresh_db, "kh_review", sub=sub, ptype="reviewer") as review:
            assert review.execute("SELECT kh.revision_view(%s)", (rev,)).fetchone() == (None,), sub
    with _conn(fresh_db, "kh_review", sub="u:boss@example.test", ptype="reviewer") as review:
        assert review.execute("SELECT kh.revision_view(%s)", (str(uuid.uuid4()),)).fetchone() == (None,)


def test_application_role_cannot_publish(admin, fresh_db):
    got = _pending(fresh_db)
    rev = got["revision_id"]
    digest = admin.execute("SELECT digest FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone()[0]
    q = "SELECT has_function_privilege(%s, %s, 'EXECUTE')"
    for role in ("kh_app", "kh_indexer", "kh_bi", "kh_migrator"):
        for fn in REVIEW_ONLY:
            want = role == "kh_migrator"   # the owner; no grant to anyone but kh_review
            assert admin.execute(q, (role, f"kh.{fn}")).fetchone() == (want,), (role, fn)
    # even as the approver's own subject, kh_app is refused by the database, and nothing changes
    for sub, ptype in (("u:boss@example.test", "person"), ("u:boss@example.test", "reviewer"),
                       ("n8n-token:k", "n8n_workflow")):
        with _conn(fresh_db, "kh_app", audiences="all,mgmt", sub=sub, ptype=ptype, policy="docs") as app:
            for stmt, args in (("SELECT kh.publish_revision(%s, %s, '')", (rev, digest)),
                               ("SELECT kh.decide_revision(%s, %s, 'rejected', '')", (rev, digest)),
                               ("SELECT * FROM kh.pending_for_reviewer()", ())):
                with pytest.raises(errors.InsufficientPrivilege):
                    app.execute(stmt, args)
    assert admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone() == (
        "pending",)
    assert admin.execute("SELECT state, published_revision FROM kh.documents WHERE id = %s",
                         (got["document_id"],)).fetchone() == ("draft", None)
    assert admin.execute("SELECT count(*) FROM kh.audit_events WHERE action = 'published'").fetchone() == (0,)


def test_kh_app_cannot_write_renditions(admin, fresh_db):
    doc = admin.execute("SELECT id FROM kh.documents LIMIT 1").fetchone()
    if doc is None:
        from tests.support.seed import add_doc
        doc = (add_doc(admin),)
    with _conn(fresh_db, "kh_app") as app:
        for stmt in ("INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor)"
                     f" VALUES ('{uuid.uuid4()}', '{doc[0]}', 's', 'c', 'docling')",
                     "UPDATE kh.renditions SET state = 'passed'", "DELETE FROM kh.renditions"):
            with pytest.raises(errors.InsufficientPrivilege):
                app.execute(stmt)


def test_kh_review_has_no_rendition_grant(admin):
    q = "SELECT has_table_privilege('kh_review', %s, %s)"
    for table in ("renditions", "uploads"):
        for priv in ("SELECT", *WRITES):
            assert admin.execute(q, (f"kh.{table}", priv)).fetchone() == (False,), (table, priv)
