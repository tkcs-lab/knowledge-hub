"""Migration 0026: the database zone backstop and the move tombstones of documents (plan 128, 3.3, 3.4)."""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest
from psycopg import errors

from tests.support.pg import FRESH_DB
from tests.support.seed import add_doc

pytestmark = pytest.mark.integration

BOSS = "u:boss@example.test"
KEY_SUB = "n8n-token:feed"
SHA = "a" * 64


@pytest.fixture
def admin(seeded_db, fresh_db):
    """Superuser connection to the seeded database (groups all, mgmt, hr); ``hr`` is local-only."""
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        conn.execute("UPDATE kh.groups SET local_only = true WHERE name = 'hr'")
        conn.execute("INSERT INTO kh.approvers (audience, email) VALUES ('all', 'boss@example.test')")
        yield conn
        conn.execute("DELETE FROM kh.approvers WHERE email = 'boss@example.test'")


def _policy(conn, name: str, audience: str, approver_group: str = "all") -> None:
    conn.execute(
        "INSERT INTO kh.policies (name, audience, kind, sources, scope, content_types, authority,"
        " max_authority, labels, operations, publish, on_update, on_source_delete, approver_group)"
        " VALUES (%s, %s, 'document', ARRAY['drive'], '{}', ARRAY['text/markdown'], 'unverified',"
        " 'reference', '{}', ARRAY['create','update','withdraw'], 'approval', 'approval', 'withdraw', %s)",
        (name, audience, approver_group),
    )


def _pending(conn, doc: str, policy: str, n: int = 1) -> str:
    return str(conn.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, sha256, size, content_type, title,"
        " policy, digest, state) VALUES (%s, %s, %s, %s, 1, 'text/markdown', 'Doc', %s, 'dig', 'pending')"
        " RETURNING id", (doc, n, f"docs/{doc}/r{n}", SHA, policy)).fetchone()[0])


def _as(cluster, role: str, audiences: str = "all", sub: str = BOSS, zone: str | None = None,
        ptype: str = "person", policy: str = ""):
    conn = psycopg.connect(cluster.dsn(role, FRESH_DB), autocommit=True)
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false), set_config('kh.principal_type', %s, false),"
        " set_config('kh.sub', %s, false), set_config('kh.policy', %s, false)",
        (audiences, ptype, sub, policy),
    )
    if zone is not None:
        conn.execute("SELECT set_config('kh.zone', %s, false)", (zone,))
    return conn


# --- zone_audiences, zone_allows -------------------------------------------------------------------------


@pytest.mark.parametrize("zone, want", [
    ("public", "all,mgmt"), ("", "all,mgmt"), ("LOCAL", "all,mgmt"), ("local", "all,hr,mgmt")])
def test_zone_audiences(admin, zone, want):
    got = admin.execute("SELECT kh.zone_audiences('hr,mgmt,all,ghost', %s)", (zone,)).fetchone()[0]
    assert got == want


def test_zone_audiences_is_empty_never_null(admin):
    q = "SELECT kh.zone_audiences(%s, %s)"
    assert admin.execute(q, ("hr", "public")).fetchone() == ("",)
    assert admin.execute(q, ("ghost", "local")).fetchone() == ("",)
    assert admin.execute(q, ("", "local")).fetchone() == ("",)
    assert admin.execute(q, (None, "local")).fetchone() == ("",)


def test_zone_allows(admin, fresh_db):
    q = "SELECT kh.zone_allows(%s)"
    for zone, hr in ((None, False), ("public", False), ("LOCAL", False), ("local", True)):
        with _as(fresh_db, "kh_app", zone=zone) as conn:
            assert conn.execute(q, ("hr",)).fetchone() == (hr,), zone
            assert conn.execute(q, ("all",)).fetchone() == (True,), zone
            assert conn.execute(q, ("ghost",)).fetchone() == (False,), zone


def test_zone_functions_grants(admin):
    for fn in ("kh.zone_audiences(text, text)", "kh.zone_allows(text)"):
        for role, want in (("kh_app", True), ("kh_review", True), ("kh_indexer", False), ("kh_bi", False)):
            got = admin.execute("SELECT has_function_privilege(%s, %s::regprocedure, 'EXECUTE')",
                                (role, f"kh.{fn}" if not fn.startswith("kh.") else fn)).fetchone()[0]
            assert got is want, (fn, role)


# --- the review definers ---------------------------------------------------------------------------------


def _local_doc(admin):
    """A document of the local-only group hr, policy approved by the public group all."""
    _policy(admin, "secret", "hr", approver_group="all")
    doc = add_doc(admin, audience="hr", policy="secret", state="draft", source="drive", revision=False)
    return doc, _pending(admin, doc, "secret")


def test_review_definers_return_nothing_outside_zone_local(admin, fresh_db):
    doc, rev = _local_doc(admin)
    public_doc = add_doc(admin, audience="all", policy="open", state="draft", revision=False)
    _policy(admin, "open", "all")
    public_rev = _pending(admin, public_doc, "open")
    digest = "dig"
    for zone in (None, "public", "LOCAL"):
        with _as(fresh_db, "kh_review", audiences="all", zone=zone) as conn:
            pend = [r[0]["id"] for r in conn.execute("SELECT kh.pending_for_reviewer()").fetchall()]
            assert pend == [public_rev], zone
            assert conn.execute("SELECT kh.revision_view(%s)", (rev,)).fetchone() == (None,), zone
            view = conn.execute("SELECT kh.revision_view(%s)", (public_rev,)).fetchone()[0]
            assert view["id"] == public_rev
            with pytest.raises(errors.Error) as exc:
                conn.execute("SELECT kh.decide_revision(%s, %s, 'rejected', 'n')", (rev, digest))
            assert exc.value.sqlstate == "P0K13", zone
    with _as(fresh_db, "kh_review", audiences="all", zone="local") as conn:
        pend = {r[0]["id"] for r in conn.execute("SELECT kh.pending_for_reviewer()").fetchall()}
        assert pend == {rev, public_rev}
        assert conn.execute("SELECT kh.revision_view(%s)", (rev,)).fetchone()[0]["audience"] == "hr"
        conn.execute("SELECT kh.decide_revision(%s, %s, 'rejected', 'n')", (rev, digest))
    assert admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone() == (
        "rejected",)


# --- bi_group --------------------------------------------------------------------------------------------


def test_bi_group_is_null_for_a_local_only_group(admin):
    admin.execute("CREATE ROLE kh_bi_aaaaaaaaaa LOGIN IN ROLE kh_bi")
    admin.execute("CREATE ROLE kh_bi_bbbbbbbbbb LOGIN IN ROLE kh_bi")
    try:
        admin.execute("INSERT INTO kh.bi_roles (role_name, audience, created_by) VALUES"
                      " ('kh_bi_aaaaaaaaaa', 'all', 'x'), ('kh_bi_bbbbbbbbbb', 'hr', 'x')")
        got = {}
        for role in ("kh_bi_aaaaaaaaaa", "kh_bi_bbbbbbbbbb"):
            admin.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                got[role] = admin.execute("SELECT kh.bi_group()").fetchone()[0]
            finally:
                admin.execute("RESET SESSION AUTHORIZATION")
        assert got == {"kh_bi_aaaaaaaaaa": "all", "kh_bi_bbbbbbbbbb": None}
    finally:
        admin.execute("DELETE FROM kh.bi_roles WHERE role_name LIKE 'kh_bi_%'")
        admin.execute("DROP ROLE kh_bi_aaaaaaaaaa")
        admin.execute("DROP ROLE kh_bi_bbbbbbbbbb")


# --- document_moves and move_document --------------------------------------------------------------------


def test_document_moves_table_is_forced_rls_for_the_migrator_only(admin, fresh_db):
    assert admin.execute(
        "SELECT relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner) FROM pg_class"
        " WHERE oid = 'kh.document_moves'::regclass").fetchone() == (True, True, "kh_migrator")
    assert [r[0] for r in admin.execute(
        "SELECT roles::text FROM pg_policies WHERE tablename = 'document_moves'").fetchall()] == [
        "{kh_migrator}"]
    cols = [r[0] for r in admin.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'document_moves'"
        " ORDER BY ordinal_position").fetchall()]
    assert cols == ["audience", "source", "source_ref", "moved_at"]


def _move(fresh_db, doc: str, src: str, dst: str):
    with psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB), autocommit=True) as conn:
        conn.execute("SELECT set_config('kh.sub', 'u:admin@example.test', false)")
        return conn.execute("SELECT kh.move_document(%s, %s, %s)", (doc, src, dst)).fetchone()[0]


def _submit(fresh_db, policy: str, ref: str):
    doc_id, rev_id = str(uuid.uuid4()), str(uuid.uuid4())
    with _as(fresh_db, "kh_app", audiences="all", sub=KEY_SUB, ptype="n8n_workflow", policy=policy) as conn:
        return conn.execute(
            "SELECT kh.submit_revision(%s::jsonb, %s::jsonb)",
            (json.dumps({"id": doc_id, "source": "drive", "source_ref": ref}),
             json.dumps(dict(id=rev_id, policy=policy, blob_key=f"docs/{doc_id}/{rev_id}/{SHA}", sha256=SHA,
                             size=1, content_type="text/markdown", title="Spec", labels=[],
                             review_by="2027-01-01", supersedes=[], derived_from=[], authority="",
                             source_revision="r1", source_url="", summary=""))),
        ).fetchone()[0]


def _audit(admin, doc: str) -> dict:
    return admin.execute("SELECT detail FROM kh.audit_events WHERE action = 'moved' AND target = %s",
                         (f"doc:{doc}",)).fetchone()[0]


def test_move_into_a_local_only_group_blocks_the_old_policy_and_retires_pending(admin, fresh_db):
    _policy(admin, "feed", "all")
    first = _submit(fresh_db, "feed", "drive:a")
    doc = first["document_id"]
    assert first["state"] == "pending"
    assert _move(fresh_db, doc, "all", "hr") == "all"
    assert admin.execute("SELECT audience, source, source_ref FROM kh.document_moves").fetchall() == [
        ("all", "drive", "drive:a")]
    states = admin.execute("SELECT state FROM kh.document_revisions WHERE document_id = %s", (doc,))
    assert states.fetchall() == [("retired",)]
    detail = _audit(admin, doc)
    assert detail == {"from": "all", "to": "hr"}
    with pytest.raises(errors.Error) as exc:
        _submit(fresh_db, "feed", "drive:a")
    assert exc.value.sqlstate == "P0K12"
    assert "document was moved" in str(exc.value)
    # other references of the policy still work
    assert _submit(fresh_db, "feed", "drive:b")["state"] == "pending"


def test_move_out_records_declassify_and_clears_the_tombstone(admin, fresh_db):
    _policy(admin, "feed", "all")
    doc = _submit(fresh_db, "feed", "drive:a")["document_id"]
    _move(fresh_db, doc, "all", "hr")
    assert _move(fresh_db, doc, "hr", "mgmt") == "hr"
    assert _audit_all(admin, doc)[-1] == {"from": "hr", "to": "mgmt", "declassify": True}
    # moving back to the old group removes the tombstone of that group
    _move(fresh_db, doc, "mgmt", "all")
    assert admin.execute("SELECT count(*) FROM kh.document_moves").fetchone() == (0,)
    assert _audit_all(admin, doc)[-1] == {"from": "mgmt", "to": "all"}


def _audit_all(admin, doc: str) -> list[dict]:
    return [r[0] for r in admin.execute(
        "SELECT detail FROM kh.audit_events WHERE action = 'moved' AND target = %s ORDER BY id",
        (f"doc:{doc}",)).fetchall()]


def test_move_between_public_groups_leaves_no_tombstone(admin, fresh_db):
    _policy(admin, "feed", "all")
    doc = _submit(fresh_db, "feed", "drive:a")["document_id"]
    _move(fresh_db, doc, "all", "mgmt")
    assert admin.execute("SELECT count(*) FROM kh.document_moves").fetchone() == (0,)
    assert _audit(admin, doc) == {"from": "all", "to": "mgmt"}
