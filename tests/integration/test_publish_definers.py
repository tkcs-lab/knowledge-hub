"""Migration 0013: the publish, decide and reviewer definers (plan 109, 3.6, 3.7 and 3.14)."""

from __future__ import annotations

import hashlib
import json
import uuid

import psycopg
import pytest
from psycopg import errors

from tests.support.pg import FRESH_DB
from tests.support.processed import add_ready_build
from tests.support.seed import add_chunk

pytestmark = pytest.mark.integration

KEY_SUB = "n8n-token:feed"
BOSS = "u:boss@example.test"
NOT_FOUND = ("P0K13", "revision not found")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def add_policy(conn, name: str, audience: str = "all", **over) -> None:
    row = dict(name=name, audience=audience, kind="document", sources=["drive"], scope=[],
               content_types=["text/markdown"], authority="unverified", max_authority="reference",
               labels=[], operations=["create", "update", "withdraw"], publish="approval",
               on_update="approval", reduced_authority=None, on_source_delete="withdraw",
               approver_group="mgmt")
    row.update(over)
    cols = list(row)
    conn.execute(f"INSERT INTO kh.policies ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
                 list(row.values()))


@pytest.fixture
def admin(seeded_db, fresh_db):
    """Superuser connection to the seeded database (RLS does not apply): fixtures and checks.

    Policy ``slow`` waits for approval on create and update; ``careful`` publishes the first revision and
    waits on updates. Both are of the group ``all`` and approved by the group ``mgmt``.
    """
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        add_policy(conn, "slow")
        add_policy(conn, "careful", publish="auto")
        conn.execute("INSERT INTO kh.approvers (audience, email) VALUES ('mgmt', 'boss@example.test'),"
                     " ('all', 'peer@example.test')")
        yield conn


def _conn(cluster, role: str, sub: str, ptype: str, audiences: str = "all", policy: str = ""):
    conn = psycopg.connect(cluster.dsn(role, FRESH_DB), autocommit=True)
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false), set_config('kh.principal_type', %s, false),"
        " set_config('kh.sub', %s, false), set_config('kh.policy', %s, false)",
        (audiences, ptype, sub, policy),
    )
    return conn


def key_conn(cluster, policy: str = "slow"):
    """kh_app as a hub key bound to ``policy``."""
    return _conn(cluster, "kh_app", KEY_SUB, "n8n_workflow", policy=policy)


def review_conn(cluster, sub: str = BOSS):
    """kh_review as the review page connects for the signed-in person ``sub``."""
    return _conn(cluster, "kh_review", sub, "reviewer", audiences="all,mgmt")


def submit(cluster, ref: str = "drive:specs/a", body: str = "v1", policy: str = "slow", **rev) -> dict:
    doc_id = str(uuid.uuid4())
    rev_id = str(uuid.uuid4())
    fields = dict(id=rev_id, policy=policy, blob_key=f"docs/{doc_id}/{rev_id}/{sha(body)}",
                  sha256=sha(body), size=len(body), content_type="text/markdown", title=f"Spec {body}",
                  labels=[], review_by="2027-01-01", supersedes=[], derived_from=[], authority="",
                  source_revision="r1", source_url="", summary="")
    fields.update(rev)
    with key_conn(cluster, policy) as key:
        return key.execute(
            "SELECT kh.submit_revision(%s::jsonb, %s::jsonb)",
            (json.dumps({"id": doc_id, "source": "drive", "source_ref": ref}), json.dumps(fields)),
        ).fetchone()[0]


def digest(admin, rev: str) -> str:
    return admin.execute("SELECT digest FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone()[0]


def publish(conn, rev: str, dig: str | None, authority: str = "") -> dict:
    return conn.execute("SELECT kh.publish_revision(%s, %s, %s)", (rev, dig, authority)).fetchone()[0]


def decide(conn, rev: str, dig: str | None, decision: str, note: str = "") -> None:
    conn.execute("SELECT kh.decide_revision(%s, %s, %s, %s)", (rev, dig, decision, note))


def error_of(fn):
    with pytest.raises(errors.Error) as exc:
        fn()
    return exc.value.sqlstate, exc.value.diag.message_primary


def state(admin, rev: str) -> str:
    return admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone()[0]


def document(admin, doc: str) -> tuple:
    return admin.execute("SELECT state, published_revision, authority, title FROM kh.documents WHERE id = %s",
                         (doc,)).fetchone()


def jobs(admin) -> list:
    return [p for (p,) in admin.execute(
        "SELECT payload FROM kh.index_jobs WHERE kind = 'index_document' ORDER BY id").fetchall()]


def snapshot(admin) -> tuple:
    """Everything a refused decision must leave untouched."""
    return (
        admin.execute("SELECT id, state, decided_by, decision_note, published_authority"
                      " FROM kh.document_revisions ORDER BY id").fetchall(),
        admin.execute("SELECT id, state, published_revision, authority, title FROM kh.documents"
                      " ORDER BY id").fetchall(),
        admin.execute("SELECT count(*) FROM kh.audit_events").fetchone(),
        admin.execute("SELECT count(*) FROM kh.index_jobs").fetchone(),
    )


def test_approval_with_stale_base_refused(admin, fresh_db):
    first = submit(fresh_db, policy="careful", body="v1")
    doc = first["document_id"]
    older = submit(fresh_db, policy="careful", body="v2")
    newer = submit(fresh_db, policy="careful", body="v3")
    assert older["state"] == newer["state"] == "pending"
    with review_conn(fresh_db) as review:
        publish(review, newer["revision_id"], digest(admin, newer["revision_id"]))
        # another revision of the document was published: the older proposal is stale and refused
        assert state(admin, older["revision_id"]) == "stale"
        before = snapshot(admin)
        got = error_of(lambda: publish(review, older["revision_id"], digest(admin, older["revision_id"])))
        assert got[0] == "P0K12"
        assert snapshot(admin) == before
        assert document(admin, doc)[1] == uuid.UUID(newer["revision_id"])

        # a pending revision whose base is no longer the published revision is refused the same way
        latest = submit(fresh_db, policy="careful", body="v4")
        admin.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s",
                      (first["revision_id"], doc))
        before = snapshot(admin)
        stale_base = error_of(lambda: publish(review, latest["revision_id"],
                                              digest(admin, latest["revision_id"])))
        assert stale_base == ("P0K12", "the document changed since this proposal")
        assert snapshot(admin) == before


def test_approval_digest_mismatch_refused(admin, fresh_db):
    got = submit(fresh_db)
    other = submit(fresh_db, ref="drive:specs/b", body="other")
    rev = got["revision_id"]
    right = digest(admin, rev)
    before = snapshot(admin)
    with review_conn(fresh_db) as review:
        flipped = right[:-1] + ("1" if right.endswith("0") else "0")
        for wrong in (digest(admin, other["revision_id"]), right.upper(), flipped, "", None):
            assert error_of(lambda w=wrong: publish(review, rev, w)) == (
                "P0K12", "the proposal does not match its digest"), wrong
            assert error_of(lambda w=wrong: decide(review, rev, w, "rejected"))[0] == "P0K12", wrong
    assert snapshot(admin) == before
    assert state(admin, rev) == "pending"
    assert document(admin, got["document_id"])[:2] == ("draft", None)
    assert jobs(admin) == []


def test_approval_records_submitter_and_approver(admin, fresh_db):
    got = submit(fresh_db)
    rev, doc = got["revision_id"], got["document_id"]
    assert got["state"] == "pending"
    with review_conn(fresh_db, sub="u:Boss@Example.test") as review:
        done = publish(review, rev, digest(admin, rev))
    assert done == {"document_id": doc, "revision_id": rev, "number": 1, "state": "published",
                    "authority": "unverified", "previous_revision": None, "stale": 0}
    assert document(admin, doc) == ("published", uuid.UUID(rev), "unverified", "Spec v1")
    assert admin.execute("SELECT state, decided_by, published_authority FROM kh.document_revisions"
                         " WHERE id = %s", (rev,)).fetchone() == ("published", "u:Boss@Example.test",
                                                                  "unverified")
    event = admin.execute("SELECT actor_sub, actor_type, target, policy, detail FROM kh.audit_events"
                          " WHERE action = 'published'").fetchall()
    assert event == [("u:Boss@Example.test", "reviewer", f"doc:{doc}", "slow",
                      {"revision": rev, "number": 1, "authority": "unverified", "submitter": KEY_SUB,
                       "approver": "u:Boss@Example.test"})]
    # readers see the approver and the publication
    with key_conn(fresh_db) as app:
        pub = app.execute("SELECT kh.published_revision(%s)", (doc,)).fetchone()[0]
    assert pub["id"] == rev and pub["approved_by"] == "Boss@Example.test" and pub["submitted_by_type"] \
        == "n8n_workflow"


def test_authority_up_to_policy_maximum(admin, fresh_db):
    first = submit(fresh_db, body="a")
    second = submit(fresh_db, ref="drive:specs/b", body="b")
    with review_conn(fresh_db) as review:
        before = snapshot(admin)
        for authority in ("authoritative", "nonsense"):
            refused = error_of(lambda a=authority: publish(review, first["revision_id"],
                                                           digest(admin, first["revision_id"]), a))
            assert refused[0] == "P0K10", authority
        assert snapshot(admin) == before
        # the approver may publish at the maximum, above the requested authority
        publish(review, first["revision_id"], digest(admin, first["revision_id"]), "reference")
        publish(review, second["revision_id"], digest(admin, second["revision_id"]))
    assert document(admin, first["document_id"])[2] == "reference"
    assert document(admin, second["document_id"])[2] == "unverified"


def test_non_approver_cannot_publish(admin, fresh_db):
    got = submit(fresh_db)
    rev = got["revision_id"]
    dig = digest(admin, rev)
    before = snapshot(admin)
    # an approver of the document's own group (not the approver group), a member, the submitting key,
    # the approver's email without the person prefix, and nobody
    for sub in ("u:peer@example.test", "u:a@example.test", KEY_SUB, "boss@example.test",
                "n8n-token:boss@example.test", ""):
        with review_conn(fresh_db, sub=sub) as review:
            assert error_of(lambda: publish(review, rev, dig)) == NOT_FOUND, sub
            assert error_of(lambda: decide(review, rev, dig, "rejected")) == NOT_FOUND, sub
            assert review.execute("SELECT count(*) FROM kh.pending_for_reviewer()").fetchone() == (0,), sub
    # the same answer as for a revision that does not exist
    with review_conn(fresh_db) as review:
        assert error_of(lambda: publish(review, str(uuid.uuid4()), dig)) == NOT_FOUND
        assert error_of(lambda: decide(review, str(uuid.uuid4()), dig, "rejected")) == NOT_FOUND
    assert snapshot(admin) == before
    # removing the approver takes effect at the next call
    admin.execute("DELETE FROM kh.approvers WHERE email = 'boss@example.test'")
    with review_conn(fresh_db) as review:
        assert error_of(lambda: publish(review, rev, dig)) == NOT_FOUND
    assert snapshot(admin) == before


def test_previous_revision_stays_published(admin, fresh_db):
    first = submit(fresh_db, policy="careful", body="v1")
    doc = first["document_id"]
    second = submit(fresh_db, policy="careful", body="v2")
    assert first["state"] == "published" and second["state"] == "pending"
    with key_conn(fresh_db, "careful") as app:
        pub = app.execute("SELECT kh.published_revision(%s)", (doc,)).fetchone()[0]
        assert pub["id"] == first["revision_id"] and pub["sha256"] == sha("v1")
        assert app.execute("SELECT title, state FROM kh.documents WHERE id = %s", (doc,)).fetchone() == (
            "Spec v1", "published")
    with review_conn(fresh_db) as review:
        done = publish(review, second["revision_id"], digest(admin, second["revision_id"]))
    assert done["previous_revision"] == first["revision_id"]
    assert state(admin, first["revision_id"]) == "retired"
    with key_conn(fresh_db, "careful") as app:
        pub = app.execute("SELECT kh.published_revision(%s)", (doc,)).fetchone()[0]
        assert pub["id"] == second["revision_id"] and pub["sha256"] == sha("v2") and pub["number"] == 2
        assert app.execute("SELECT title FROM kh.documents WHERE id = %s", (doc,)).fetchone() == ("Spec v2",)


def test_withdrawn_document_disappears(admin, fresh_db):
    first = submit(fresh_db, policy="careful", body="v1")
    doc = first["document_id"]
    pending = submit(fresh_db, policy="careful", body="v2")
    add_chunk(admin, document_id=doc, text="published text", revision_id=first["revision_id"])
    with psycopg.connect(fresh_db.dsn("kh_app", FRESH_DB)) as app:   # one transaction
        app.execute("SELECT set_config('kh.audiences', 'all', true), set_config('kh.principal_type',"
                    " 'n8n_workflow', true), set_config('kh.sub', %s, true),"
                    " set_config('kh.policy', 'careful', true)", (KEY_SUB,))
        assert app.execute("SELECT count(*) FROM kh.chunks WHERE document_id = %s", (doc,)).fetchone() == (1,)
        assert app.execute("SELECT kh.withdraw_source_documents('drive', ARRAY['drive:specs/a'])"
                           ).fetchone() == (1,)
        # from the same transaction on: no row, no text, no chunk
        assert app.execute("SELECT count(*) FROM kh.documents WHERE id = %s", (doc,)).fetchone() == (0,)
        assert app.execute("SELECT kh.published_revision(%s)", (doc,)).fetchone() == (None,)
        assert app.execute("SELECT count(*) FROM kh.chunks WHERE document_id = %s", (doc,)).fetchone() == (0,)
    assert document(admin, doc)[0] == "withdrawn"
    # the pending revision was retired with it and cannot be approved any more
    assert state(admin, pending["revision_id"]) == "retired"
    before = snapshot(admin)
    with review_conn(fresh_db) as review:
        assert review.execute("SELECT count(*) FROM kh.pending_for_reviewer()").fetchone() == (0,)
        assert error_of(lambda: publish(review, pending["revision_id"],
                                        digest(admin, pending["revision_id"])))[0] == "P0K12"
    assert snapshot(admin) == before


def test_other_pending_become_stale(admin, fresh_db):
    first = submit(fresh_db, policy="careful", body="v1")
    a = submit(fresh_db, policy="careful", body="v2")
    b = submit(fresh_db, policy="careful", body="v3")
    other_doc = submit(fresh_db, ref="drive:specs/other", body="x")
    with review_conn(fresh_db) as review:
        publish(review, b["revision_id"], digest(admin, b["revision_id"]))
        assert state(admin, a["revision_id"]) == "stale"
        assert state(admin, first["revision_id"]) == "retired"
        # a pending revision of another document is untouched
        assert state(admin, other_doc["revision_id"]) == "pending"
        assert error_of(lambda: decide(review, a["revision_id"], digest(admin, a["revision_id"]),
                                       "rejected"))[0] == "P0K12"
        assert [r["id"] for (r,) in review.execute("SELECT * FROM kh.pending_for_reviewer()").fetchall()] \
            == [other_doc["revision_id"]]


def test_pending_for_reviewer_lists_own_groups(admin, fresh_db):
    add_policy(admin, "peers", sources=["wiki"], approver_group="all")
    mine = submit(fresh_db, body="mine")
    with _conn(fresh_db, "kh_app", KEY_SUB, "n8n_workflow", policy="peers") as key:
        theirs = key.execute(
            "SELECT kh.submit_revision(%s::jsonb, %s::jsonb)",
            (json.dumps({"source": "wiki", "source_ref": "wiki:p"}),
             json.dumps({"policy": "peers", "blob_key": "docs/p", "sha256": sha("p"), "size": 1,
                         "content_type": "text/markdown", "title": "Peer doc", "summary": "why"})),
        ).fetchone()[0]
    with review_conn(fresh_db) as review:
        rows = [r for (r,) in review.execute("SELECT * FROM kh.pending_for_reviewer()").fetchall()]
    assert [r["id"] for r in rows] == [mine["revision_id"]]
    assert rows[0]["approver_group"] == "mgmt" and rows[0]["policy"] == "slow"
    assert rows[0]["submitted_by_sub"] == KEY_SUB and rows[0]["source_ref"] == "drive:specs/a"
    with review_conn(fresh_db, sub="u:PEER@example.test") as review:
        rows = [r for (r,) in review.execute("SELECT * FROM kh.pending_for_reviewer()").fetchall()]
    assert [(r["id"], r["title"], r["summary"]) for r in rows] == [(theirs["revision_id"], "Peer doc", "why")]


def test_audit_actor(admin, fresh_db):
    rejected = submit(fresh_db, body="no")
    changes = submit(fresh_db, ref="drive:specs/b", body="almost")
    with review_conn(fresh_db) as review:
        assert error_of(lambda: decide(review, rejected["revision_id"],
                                       digest(admin, rejected["revision_id"]), "published"))[0] == "22023"
        decide(review, rejected["revision_id"], digest(admin, rejected["revision_id"]), "rejected",
               "secret reason")
        decide(review, changes["revision_id"], digest(admin, changes["revision_id"]), "changes_requested",
               "fix the title")
        # decided: a second decision is refused
        assert error_of(lambda: decide(review, changes["revision_id"], digest(admin, changes["revision_id"]),
                                       "rejected"))[0] == "P0K12"
    assert admin.execute(
        "SELECT state, decided_by, decision_note, published_authority FROM kh.document_revisions"
        " WHERE id IN (%s, %s) ORDER BY number, document_id = %s",
        (rejected["revision_id"], changes["revision_id"], changes["document_id"])).fetchall() == [
        ("rejected", BOSS, "secret reason", None), ("changes_requested", BOSS, "fix the title", None)]
    events = admin.execute(
        "SELECT actor_sub, actor_type, action, target, policy, detail FROM kh.audit_events"
        " WHERE action IN ('rejected', 'changes_requested') ORDER BY id").fetchall()
    assert events == [
        (BOSS, "reviewer", "rejected", f"doc:{rejected['document_id']}", "slow",
         {"revision": rejected["revision_id"], "number": 1, "submitter": KEY_SUB, "approver": BOSS}),
        (BOSS, "reviewer", "changes_requested", f"doc:{changes['document_id']}", "slow",
         {"revision": changes["revision_id"], "number": 1, "submitter": KEY_SUB, "approver": BOSS}),
    ]
    # the submission events name the key, the decisions the person; no note in any detail
    submitted = admin.execute("SELECT DISTINCT actor_sub, actor_type FROM kh.audit_events"
                              " WHERE action = 'submitted'").fetchall()
    assert submitted == [(KEY_SUB, "n8n_workflow")]
    assert admin.execute("SELECT count(*) FROM kh.audit_events WHERE detail::text LIKE '%reason%'"
                         " OR detail::text LIKE '%title%'").fetchone() == (0,)
    # documents stay drafts
    assert document(admin, rejected["document_id"])[:2] == ("draft", None)


def test_publish_queues_index_document(admin, fresh_db):
    approved = submit(fresh_db)
    assert jobs(admin) == []
    with review_conn(fresh_db) as review:
        publish(review, approved["revision_id"], digest(admin, approved["revision_id"]))
    assert jobs(admin) == [{"revision_id": approved["revision_id"]}]
    # automatic publication queues the same job
    auto = submit(fresh_db, ref="drive:specs/auto", policy="careful")
    add_policy(admin, "reduced", authority="reference", publish="auto", on_update="publish_reduced",
               reduced_authority="unverified")
    submit(fresh_db, ref="drive:specs/r", policy="reduced", body="r1")
    reduced = submit(fresh_db, ref="drive:specs/r", policy="reduced", body="r2")
    assert reduced["state"] == "published" and reduced["restore_revision_id"] is not None
    got = [j["revision_id"] for j in jobs(admin)]
    assert got[:2] == [approved["revision_id"], auto["revision_id"]]
    assert got[3] == reduced["revision_id"] and len(got) == 4   # the restore revision waits: no job
    # a pending submission queues nothing
    submit(fresh_db, ref="drive:specs/wait", body="w")
    assert len(jobs(admin)) == 4
    assert admin.execute("SELECT DISTINCT state FROM kh.index_jobs WHERE kind = 'index_document'"
                         ).fetchall() == [("queued",)]


PDF = "application/pdf"
UNUSABLE = ("P0K15", "the extraction is not usable")


def pdf_revision(admin, fresh_db, ref: str = "drive:specs/pdf", data: bytes = b"%PDF-1.7 pending") -> dict:
    """A pending processed revision under an approval policy (the process job has not run)."""
    from tests.support.processed import make_upload

    if admin.execute("SELECT 1 FROM kh.policies WHERE name = 'slowpdf'").fetchone() is None:
        add_policy(admin, "slowpdf", content_types=["application/pdf", "text/markdown"])
    upload = make_upload(admin, key_sub=KEY_SUB, policy="slowpdf", audience="all", content_type=PDF,
                         data=data)
    return submit(fresh_db, ref=ref, policy="slowpdf", upload=str(upload), blob_key="",
                  sha256=sha_bytes(data), size=len(data), content_type=PDF)


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def add_rendition(admin, doc: str, data: bytes, state: str, checked: bool = True) -> str:
    rid = str(uuid.uuid4())
    quality = {"metrics": {"text_integrity": {"gate": 1}}} if checked else {}
    admin.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, quality,"
        " finished_at) VALUES (%s, %s, %s, %s, 'docling', %s, %s, now())",
        (rid, doc, sha_bytes(data), rid, state, json.dumps(quality)))
    if state in ("passed", "degraded"):
        add_ready_build(admin, doc, rid, texts=(f"text of {rid}",))  # the worker builds first (plan 163, 3.7)
    return rid


def indexed(admin, doc: str) -> list[tuple[str, str]]:
    """The (revision, rendition) of the document's chunks, written by the publication itself (plan 163)."""
    return [(str(r), str(n)) for r, n in admin.execute(
        "SELECT DISTINCT revision_id, rendition_id FROM kh.chunks WHERE document_id = %s", (doc,)).fetchall()]


def publish5(conn, rev: str, dig: str | None, rendition, accept: bool = False) -> dict:
    return conn.execute("SELECT kh.publish_revision(%s, %s, '', %s, %s)",
                        (rev, dig, rendition, accept)).fetchone()[0]


def test_approval_of_processed_revision_without_usable_rendition_is_refused(admin, fresh_db):
    data = b"%PDF-1.7 pending"
    got = pdf_revision(admin, fresh_db, data=data)
    other = pdf_revision(admin, fresh_db, ref="drive:specs/other", data=b"%PDF-1.7 other")
    rev, doc = got["revision_id"], got["document_id"]
    dig = digest(admin, rev)
    candidates = [
        None,                                                         # no rendition at all
        str(uuid.uuid4()),                                            # a rendition that does not exist
        add_rendition(admin, doc, data, "queued"),
        add_rendition(admin, doc, data, "running"),
        add_rendition(admin, doc, data, "failed"),
        add_rendition(admin, doc, data, "degraded"),                  # not accepted
        add_rendition(admin, doc, b"%PDF-1.7 another content", "passed"),   # another content
        add_rendition(admin, other["document_id"], data, "passed"),         # another document
    ]
    before = snapshot(admin)
    with review_conn(fresh_db) as review:
        for rendition in candidates:
            assert error_of(lambda r=rendition: publish5(review, rev, dig, r)) == UNUSABLE, rendition
        assert snapshot(admin) == before
        # a usable rendition lets the same approval through
        usable = add_rendition(admin, doc, data, "passed")
        assert publish5(review, rev, dig, usable)["state"] == "published"
    assert document(admin, doc)[1] == uuid.UUID(rev)
    assert admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s", (doc,)).fetchone() == (
        uuid.UUID(usable),)
    assert indexed(admin, doc) == [(rev, usable)]
    (event,) = admin.execute("SELECT detail FROM kh.audit_events WHERE action = 'published'").fetchone()[:1]
    assert event["rendition"] == usable and event["accepted_degraded"] is False


def test_approver_accepts_degraded_rendition(admin, fresh_db):
    data = b"%PDF-1.7 pending"
    got = pdf_revision(admin, fresh_db, data=data)
    rev, doc = got["revision_id"], got["document_id"]
    degraded = add_rendition(admin, doc, data, "degraded")
    with review_conn(fresh_db) as review:
        done = publish5(review, rev, digest(admin, rev), degraded, accept=True)
    assert done["state"] == "published" and done["revision_id"] == rev
    assert admin.execute("SELECT state, accepted_by FROM kh.renditions WHERE id = %s", (degraded,)
                         ).fetchone() == ("degraded", "boss@example.test")
    assert admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s", (doc,)).fetchone() == (
        uuid.UUID(degraded),)
    assert indexed(admin, doc) == [(rev, degraded)]
    (detail,) = admin.execute("SELECT detail FROM kh.audit_events WHERE action = 'published'").fetchone()[:1]
    assert detail["rendition"] == degraded and detail["accepted_degraded"] is True
    assert detail["approver"] == BOSS and detail["submitter"] == KEY_SUB
    with key_conn(fresh_db, "slowpdf") as app:
        pub = app.execute("SELECT kh.published_revision(%s)", (doc,)).fetchone()[0]
    assert pub["content_type"] == PDF
    assert pub["rendition"]["id"] == degraded and pub["rendition"]["state"] == "degraded"
    assert pub["rendition"]["accepted_by"] == "boss@example.test"
    with review_conn(fresh_db) as review:
        view = review.execute("SELECT kh.revision_view(%s)", (rev,)).fetchone()[0]
    assert view["processing"]["rendition"] == degraded and view["content_type"] == PDF


def test_three_argument_publish_refuses_processed_revision(admin, fresh_db):
    data = b"%PDF-1.7 pending"
    got = pdf_revision(admin, fresh_db, data=data)
    add_rendition(admin, got["document_id"], data, "passed")
    before = snapshot(admin)
    with review_conn(fresh_db) as review:
        dig = digest(admin, got["revision_id"])
        assert error_of(lambda: publish(review, got["revision_id"], dig)) == UNUSABLE
    assert snapshot(admin) == before


def test_unchecked_extraction_is_refused_also_when_a_newer_checked_one_exists(admin, fresh_db):
    """0028: a rendition without the figures of the text check cannot publish (P0K15), checked or not."""
    data = b"%PDF-1.7 unchecked"
    got = pdf_revision(admin, fresh_db, data=data)
    rev, doc = got["revision_id"], got["document_id"]
    dig = digest(admin, rev)
    old_passed = add_rendition(admin, doc, data, "passed", checked=False)
    old_degraded = add_rendition(admin, doc, data, "degraded", checked=False)
    before = snapshot(admin)
    with review_conn(fresh_db) as review:
        assert error_of(lambda: publish5(review, rev, dig, old_passed)) == UNUSABLE
        assert error_of(lambda: publish5(review, rev, dig, old_degraded, accept=True)) == UNUSABLE
        assert snapshot(admin) == before
        newer = add_rendition(admin, doc, data, "passed")
        # a page left open with the older id still refuses; the newer checked one publishes
        assert error_of(lambda: publish5(review, rev, dig, old_passed)) == UNUSABLE
        assert error_of(lambda: publish5(review, rev, dig, old_degraded, accept=True)) == UNUSABLE
        assert publish5(review, rev, dig, newer)["state"] == "published"
    assert admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s", (doc,)).fetchone() == (
        uuid.UUID(newer),)


def test_checked_degraded_rendition_is_accepted_on_purpose(admin, fresh_db):
    data = b"%PDF-1.7 checked degraded"
    got = pdf_revision(admin, fresh_db, data=data)
    rev, doc = got["revision_id"], got["document_id"]
    degraded = add_rendition(admin, doc, data, "degraded")
    with review_conn(fresh_db) as review:
        assert publish5(review, rev, digest(admin, rev), degraded, accept=True)["state"] == "published"
