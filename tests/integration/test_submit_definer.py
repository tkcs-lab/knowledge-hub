"""Migration 0012: kh.submit_revision and kh.withdraw_source_documents (plan 109, 3.6, 3.7, 3.14)."""

from __future__ import annotations

import hashlib
import json
import uuid

import psycopg
import pytest
from psycopg import errors

from tests.support.pg import FRESH_DB
from tests.support.seed import add_chunk

pytestmark = pytest.mark.integration

KEY_SUB = "n8n-token:feed"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def add_policy(conn, name: str, audience: str = "all", **over) -> None:
    row = dict(name=name, audience=audience, kind="document", sources=["drive"], scope=[],
               content_types=["text/markdown"], authority="unverified", max_authority="reference",
               labels=[], operations=["create", "update", "withdraw"], publish="auto", on_update="publish",
               reduced_authority=None, on_source_delete="withdraw", approver_group=audience)
    row.update(over)
    cols = list(row)
    conn.execute(f"INSERT INTO kh.policies ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
                 list(row.values()))


@pytest.fixture
def admin(seeded_db, fresh_db):
    """Superuser connection to the seeded database (RLS does not apply): fixtures and checks."""
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        add_policy(conn, "docs")
        yield conn


def key_conn(cluster, policy: str = "docs", audiences: str = "all", sub: str = KEY_SUB,
             ptype: str = "n8n_workflow"):
    """kh_app as a hub key bound to ``policy`` (the GUCs the server sets from the key row)."""
    conn = psycopg.connect(cluster.dsn("kh_app", FRESH_DB), autocommit=True)
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false), set_config('kh.principal_type', %s, false),"
        " set_config('kh.sub', %s, false), set_config('kh.policy', %s, false)",
        (audiences, ptype, sub, policy),
    )
    return conn


def submit(conn, ref: str = "drive:specs/a", body: str = "v1", policy: str = "docs", source: str = "drive",
           **rev) -> dict:
    doc_id = str(uuid.uuid4())
    rev_id = str(uuid.uuid4())
    fields = dict(id=rev_id, policy=policy, blob_key=f"docs/{doc_id}/{rev_id}/{sha(body)}",
                  sha256=sha(body), size=len(body), content_type="text/markdown", title="Spec", labels=[],
                  review_by="2027-01-01", supersedes=[], derived_from=[], authority="",
                  source_revision="r1", source_url="", summary="")
    fields.update(rev)
    got = conn.execute(
        "SELECT kh.submit_revision(%s::jsonb, %s::jsonb)",
        (json.dumps({"id": doc_id, "source": source, "source_ref": ref}), json.dumps(fields)),
    ).fetchone()[0]
    return got


def withdraw(conn, source: str, refs: list[str]) -> int:
    return conn.execute("SELECT kh.withdraw_source_documents(%s, %s)", (source, refs)).fetchone()[0]


def one(conn, query: str, params=()):
    return conn.execute(query, params).fetchone()


def error_of(fn):
    with pytest.raises(errors.Error) as exc:
        fn()
    return exc.value.sqlstate, exc.value.diag.message_primary


def revisions(admin, doc: str) -> list[tuple]:
    return admin.execute(
        "SELECT number, state, authority, published_authority, base_revision IS NOT NULL"
        " FROM kh.document_revisions WHERE document_id = %s ORDER BY number", (doc,)
    ).fetchall()


def test_derived_from_other_group_refused(admin, fresh_db, seeded_db):
    other_record = f"rec:{seeded_db['records']['mgmt']}"
    other_doc = f"doc:{seeded_db['documents']['mgmt']}"
    missing = f"rec:{uuid.uuid4()}"
    # the key holds both groups, so "readable" alone would not stop it: the document's group does
    with key_conn(fresh_db, audiences="all,mgmt") as key:
        refused = error_of(lambda: submit(key, derived_from=[other_record]))
        assert refused == ("P0K11", "derived_from or supersedes is invalid")
        assert error_of(lambda: submit(key, derived_from=[missing])) == refused
        assert error_of(lambda: submit(key, derived_from=[other_doc])) == refused
        assert error_of(lambda: submit(key, derived_from=["not-an-id"])) == refused
        assert error_of(lambda: submit(key, supersedes=[other_doc])) == refused
        # a record cannot be superseded, and a legacy document of the group has no policy
        own_record = f"rec:{seeded_db['records']['all']}"
        assert error_of(lambda: submit(key, supersedes=[own_record])) == refused
        assert error_of(lambda: submit(key, supersedes=[f"doc:{seeded_db['documents']['all']}"])) == refused
        # a record of the document's own group is a valid source
        ok = submit(key, derived_from=[own_record])
    assert ok["state"] == "published"
    assert admin.execute("SELECT count(*) FROM kh.documents WHERE source = 'drive'").fetchone() == (1,)
    # a key that cannot read the group's record is refused the same way
    with key_conn(fresh_db, audiences="all") as key:
        assert error_of(lambda: submit(key, ref="drive:specs/b", derived_from=[other_record])) == refused


def test_supersedes_same_policy_links_on_publication(admin, fresh_db):
    with key_conn(fresh_db) as key:
        old = submit(key, ref="drive:specs/old", body="old")
        new = submit(key, ref="drive:specs/new", body="new", supersedes=[f"doc:{old['document_id']}"])
    assert new["state"] == "published"
    assert admin.execute("SELECT superseded_by FROM kh.documents WHERE id = %s",
                         (old["document_id"],)).fetchone() == (uuid.UUID(new["document_id"]),)


def test_key_policy_cannot_touch_other_policy_document(admin, fresh_db, seeded_db):
    add_policy(admin, "other", sources=["drive"], scope=["drive:hr/"], publish="approval",
               on_update="approval")
    add_policy(admin, "elsewhere", sources=["wiki"])
    with key_conn(fresh_db, policy="other") as key:
        owned = submit(key, ref="drive:hr/x", policy="other")
    assert owned["state"] == "pending"
    with key_conn(fresh_db, policy="docs") as key:
        # same group and source, but the document belongs to the other policy
        hijack = error_of(lambda: submit(key, ref="drive:hr/x"))
        assert hijack == ("P0K11", "document belongs to another policy")
        # naming the other policy in the revision does not help: the key's own policy is checked
        assert error_of(lambda: submit(key, ref="drive:hr/x", policy="other"))[0] == "P0K10"
        # nor can it withdraw it
        assert withdraw(key, "drive", ["drive:hr/x"]) == 0
        # a document of the Git path (no policy) is not taken over either
        admin.execute("UPDATE kh.documents SET source = 'drive', source_ref = 'drive:specs/git'"
                      " WHERE id = %s", (seeded_db["documents"]["all"],))
        assert error_of(lambda: submit(key, ref="drive:specs/git"))[0] == "P0K11"
    with key_conn(fresh_db, policy="elsewhere") as key:
        assert error_of(lambda: submit(key, ref="drive:hr/x", policy="elsewhere"))[0] == "P0K10"
    # a key of another type, without the group, or with a policy outside its source and scope is denied
    with key_conn(fresh_db, policy="other", ptype="claude_client") as key:
        assert error_of(lambda: submit(key, ref="drive:hr/y", policy="other"))[0] == "P0K10"
    with key_conn(fresh_db, policy="other", audiences="mgmt") as key:
        assert error_of(lambda: submit(key, ref="drive:hr/y", policy="other"))[0] == "P0K10"
    with key_conn(fresh_db, policy="other") as key:
        assert error_of(lambda: submit(key, ref="drive:specs/y", policy="other"))[0] == "P0K10"
        assert error_of(lambda: submit(key, ref="drive:hr/y", policy="other", source="wiki"))[0] == "P0K10"
        assert error_of(lambda: submit(key, ref="drive:hr/y", policy="other", content_type="text/html"))[0] \
            == "P0K10"
        assert error_of(lambda: submit(key, ref="drive:hr/y", policy="other", authority="authoritative"))[0] \
            == "P0K10"
    with key_conn(fresh_db, policy="") as key:
        assert error_of(lambda: submit(key, ref="drive:hr/y", policy="other"))[0] == "P0K10"
    assert admin.execute(
        "SELECT count(*) FROM kh.document_revisions WHERE policy = 'other'").fetchone() == (1,)
    assert one(admin, "SELECT policy FROM kh.documents WHERE source_ref = 'drive:hr/x'") == ("other",)


def test_unchanged_content(admin, fresh_db):
    with key_conn(fresh_db) as key:
        first = submit(key, body="same")
        again = submit(key, body="same")
        assert again == {"unchanged": True, "document_id": first["document_id"],
                         "revision_id": first["revision_id"], "number": 1, "state": "published"}
        # changed metadata is a new revision
        retitled = submit(key, body="same", title="Spec 2")
        assert retitled["unchanged"] is False and retitled["number"] == 2
    assert revisions(admin, first["document_id"]) == [
        (1, "retired", "unverified", "unverified", False), (2, "published", "unverified", "unverified", True)]
    # a waiting revision is not submitted twice either
    add_policy(admin, "slow", sources=["wiki"], publish="approval", on_update="approval")
    with key_conn(fresh_db, policy="slow") as key:
        pending = submit(key, ref="wiki:a", source="wiki", policy="slow", body="draft")
        assert submit(key, ref="wiki:a", source="wiki", policy="slow", body="draft")["unchanged"] is True
    assert revisions(admin, pending["document_id"]) == [(1, "pending", "unverified", None, False)]
    assert admin.execute("SELECT state FROM kh.documents WHERE id = %s",
                         (pending["document_id"],)).fetchone() == ("draft",)
    audit = admin.execute("SELECT action, actor_sub, actor_type, policy FROM kh.audit_events"
                          " WHERE target = %s ORDER BY id", (f"doc:{first['document_id']}",)).fetchall()
    by_key = [(action, KEY_SUB, "n8n_workflow", "docs") for action in ("submitted", "published")]
    assert audit == by_key * 2


def test_digest_binds_content_and_metadata(admin, fresh_db):
    add_policy(admin, "slow", sources=["wiki"], publish="approval", on_update="approval")
    with key_conn(fresh_db, policy="slow") as key:
        got = submit(key, ref="wiki:d", source="wiki", policy="slow", body="text", labels=["ember"])
    row = admin.execute("SELECT digest, document_id FROM kh.document_revisions WHERE id = %s",
                        (got["revision_id"],)).fetchone()
    canonical = admin.execute(
        "SELECT jsonb_build_object('sha256', %s::text, 'content_type', 'text/markdown',"
        " 'kind', 'document', 'title', 'Spec',"
        " 'labels', ARRAY['ember'], 'review_by', '2027-01-01'::date, 'supersedes', '{}'::text[],"
        " 'derived_from', '{}'::text[], 'authority', 'unverified', 'base_revision', NULL::uuid,"
        " 'policy', 'slow', 'document_id', %s::uuid)::text", (sha("text"), row[1])).fetchone()[0]
    assert row[0] == hashlib.sha256(canonical.encode()).hexdigest()


def test_publish_reduced_restore_revision(admin, fresh_db):
    add_policy(admin, "reduced", max_authority="reference", authority="reference", publish="auto",
               on_update="publish_reduced", reduced_authority="unverified")
    with key_conn(fresh_db, policy="reduced") as key:
        first = submit(key, body="v1", policy="reduced")
        doc = first["document_id"]
        assert first["state"] == "published" and first["restore_revision_id"] is None
        second = submit(key, body="v2", policy="reduced")
        assert second["state"] == "published" and second["number"] == 2
        restore = second["restore_revision_id"]
        assert restore is not None
        # the next sync of the same content creates nothing
        assert submit(key, body="v2", policy="reduced")["unchanged"] is True
        assert key.execute("SELECT authority FROM kh.documents WHERE id = %s", (doc,)).fetchone() == (
            "unverified",)
    assert revisions(admin, doc) == [
        (1, "retired", "reference", "reference", False),
        (2, "published", "reference", "unverified", True),
        (3, "pending", "reference", None, True),
    ]
    pub, rest = admin.execute(
        "SELECT r.id, r.sha256, r.blob_key, r.base_revision, r.summary FROM kh.document_revisions r"
        " WHERE r.document_id = %s AND r.number IN (2, 3) ORDER BY r.number", (doc,)).fetchall()
    assert str(rest[0]) == restore and rest[3] == pub[0]
    assert rest[1:3] == pub[1:3] and rest[4] == "restores authority reference"
    assert admin.execute("SELECT published_revision, authority, state FROM kh.documents WHERE id = %s",
                         (doc,)).fetchone() == (pub[0], "unverified", "published")


def test_update_waits_and_keeps_published_revision(admin, fresh_db):
    add_policy(admin, "careful", sources=["wiki"], publish="auto", on_update="approval")
    with key_conn(fresh_db, policy="careful") as key:
        first = submit(key, ref="wiki:c", source="wiki", policy="careful", body="v1")
        second = submit(key, ref="wiki:c", source="wiki", policy="careful", body="v2")
        assert second["state"] == "pending"
        got = key.execute("SELECT kh.published_revision(%s)", (first["document_id"],)).fetchone()[0]
        assert got["id"] == first["revision_id"] and got["number"] == 1 and got["sha256"] == sha("v1")
        assert got["approved_by"] == "" and got["authority"] == "unverified"
    with key_conn(fresh_db, policy="careful", audiences="mgmt") as other:
        assert one(other, "SELECT kh.published_revision(%s)", (first["document_id"],)) == (None,)


def test_withdrawn_document_takes_no_revision(admin, fresh_db):
    with key_conn(fresh_db) as key:
        submit(key, ref="drive:specs/w")
        assert withdraw(key, "drive", ["drive:specs/w"]) == 1
        assert error_of(lambda: submit(key, ref="drive:specs/w", body="v2"))[0] == "P0K12"


def test_withdraw_source_documents_own_policy_only(admin, fresh_db, seeded_db):
    add_policy(admin, "other", sources=["drive"], scope=["drive:hr/"])
    add_policy(admin, "keeper", sources=["wiki"], on_source_delete="keep")
    add_policy(admin, "mgmt-docs", audience="mgmt", sources=["drive"])
    with key_conn(fresh_db) as key:
        mine = submit(key, ref="drive:specs/a")
        submit(key, ref="drive:specs/keep")
    with key_conn(fresh_db, policy="other") as key:
        theirs = submit(key, ref="drive:hr/a", policy="other")
    with key_conn(fresh_db, policy="mgmt-docs", audiences="mgmt") as key:
        mgmt = submit(key, ref="drive:specs/a", policy="mgmt-docs")
    add_chunk(admin, document_id=mine["document_id"], text="chunk of mine")
    add_chunk(admin, document_id=theirs["document_id"], text="chunk of theirs")
    with key_conn(fresh_db) as key:
        n = key.execute("SELECT kh.withdraw_source_documents('drive',"
                        " ARRAY['drive:specs/a', 'drive:hr/a', 'drive:specs/missing'])").fetchone()
        assert n == (1,)
        # withdrawn from the same transaction on: no row, no published revision
        assert one(key, "SELECT count(*) FROM kh.documents WHERE id = %s", (mine["document_id"],)) == (0,)
        assert key.execute("SELECT kh.published_revision(%s)", (mine["document_id"],)).fetchone() == (None,)
        # a second call withdraws nothing more
        assert withdraw(key, "drive", ["drive:specs/a"]) == 0
        # a source outside the policy is refused
        assert error_of(lambda: key.execute("SELECT kh.withdraw_source_documents('wiki', ARRAY['x'])"))[0] \
            == "P0K10"
    state = dict(admin.execute("SELECT id::text, state FROM kh.documents WHERE source = 'drive'").fetchall())
    assert state[mine["document_id"]] == "withdrawn"
    assert state[theirs["document_id"]] == "published"
    assert state[mgmt["document_id"]] == "published"
    assert admin.execute("SELECT count(*) FROM kh.chunks WHERE document_id = %s",
                         (mine["document_id"],)).fetchone() == (0,)
    assert admin.execute("SELECT count(*) FROM kh.chunks WHERE document_id = %s",
                         (theirs["document_id"],)).fetchone() == (1,)
    assert revisions(admin, mine["document_id"]) == [(1, "retired", "unverified", "unverified", False)]
    withdrawn = admin.execute(
        "SELECT actor_sub, policy, detail FROM kh.audit_events WHERE action = 'withdrawn'").fetchall()
    assert withdrawn == [(KEY_SUB, "docs", {"source": "drive", "source_ref": "drive:specs/a"})]
    # a policy that keeps documents refuses; a key of another type is refused
    with key_conn(fresh_db, policy="keeper") as key:
        assert error_of(lambda: key.execute("SELECT kh.withdraw_source_documents('wiki', ARRAY['x'])")) == (
            "P0K10", "this policy keeps documents whose source was deleted")
    with key_conn(fresh_db, ptype="claude_client") as key:
        assert error_of(lambda: key.execute(
            "SELECT kh.withdraw_source_documents('drive', ARRAY['drive:specs/keep'])"))[0] == "P0K10"


def test_retire_pending_by_submitter(admin, fresh_db):
    add_policy(admin, "slow", sources=["wiki"], publish="approval", on_update="approval")
    with key_conn(fresh_db, policy="slow") as key:
        got = submit(key, ref="wiki:r", source="wiki", policy="slow")
    with psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB), autocommit=True) as mig:
        assert mig.execute("SELECT kh.retire_pending(%s)", ("n8n-token:other",)).fetchone() == (0,)
        assert mig.execute("SELECT kh.retire_pending(%s)", (KEY_SUB,)).fetchone() == (1,)
    assert revisions(admin, got["document_id"]) == [(1, "retired", "unverified", None, False)]
    retired = admin.execute("SELECT target, detail FROM kh.audit_events WHERE action = 'retired'"
                           " AND target <> 'reset-0017'").fetchall()
    assert retired == [(KEY_SUB, {"pending": 1})]


def test_inherited_authority_held_to_lowered_maximum(admin, fresh_db):
    add_policy(admin, "ref", authority="reference", max_authority="reference")
    with key_conn(fresh_db, policy="ref") as key:
        submit(key, body="v1", policy="ref")
    admin.execute("UPDATE kh.policies SET authority = 'unverified', max_authority = 'unverified'"
                  " WHERE name = 'ref'")
    with key_conn(fresh_db, policy="ref") as key:
        # no authority requested: the published revision's reference is above the new maximum
        assert error_of(lambda: submit(key, body="v2", policy="ref"))[0] == "P0K10"
        assert submit(key, body="v2", policy="ref", authority="unverified")["state"] == "published"


def test_existing_id_answers_like_a_refusal(admin, fresh_db, seeded_db):
    other_doc = seeded_db["documents"]["mgmt"]
    with key_conn(fresh_db) as key:
        first = submit(key, ref="drive:specs/one")
        doc_taken = error_of(lambda: key.execute(
            "SELECT kh.submit_revision(%s::jsonb, %s::jsonb)",
            (json.dumps({"id": other_doc, "source": "drive", "source_ref": "drive:specs/two"}),
             json.dumps({"policy": "docs", "blob_key": "docs/x", "sha256": sha("x"),
                         "content_type": "text/markdown", "title": "T"}))))
        rev_taken = error_of(lambda: submit(key, ref="drive:specs/three", id=first["revision_id"]))
    assert doc_taken == rev_taken == ("P0K10", "no ingestion policy permits this write")


def test_supersede_link_rechecked_at_publication(admin, fresh_db):
    add_policy(admin, "slow", sources=["wiki"], publish="auto", on_update="approval")
    with key_conn(fresh_db, policy="slow") as key:
        old = submit(key, ref="wiki:old", source="wiki", policy="slow")
        submit(key, ref="wiki:new", source="wiki", policy="slow", body="v1")
        link = [f"doc:{old['document_id']}"]
        new = submit(key, ref="wiki:new", source="wiki", policy="slow", body="v2", supersedes=link)
        assert new["state"] == "pending"
    # the target left the policy after the check; publishing the link must not touch it
    admin.execute("UPDATE kh.documents SET policy = 'docs' WHERE id = %s", (old["document_id"],))
    admin.execute("SELECT kh.revision_make_published(%s, 'unverified', NULL)", (new["revision_id"],))
    got = one(admin, "SELECT superseded_by FROM kh.documents WHERE id = %s", (old["document_id"],))
    assert got == (None,)
