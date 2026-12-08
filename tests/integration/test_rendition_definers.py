"""Migration 0021: kh.rendition_ready, publication and activation of renditions (plan 111, 3.4)."""

from __future__ import annotations

import hashlib
import json
import uuid

import psycopg
import pytest

from tests.integration.test_publish_definers import BOSS, add_policy, error_of, key_conn, review_conn
from tests.integration.test_publish_definers import admin as _admin
from tests.integration.test_submit_definer import KEY_SUB, submit
from tests.support.pg import FRESH_DB
from tests.support.processed import make_upload

pytestmark = pytest.mark.integration
admin = _admin  # the superuser connection fixture, with the policies of the publish tests

PDF = "application/pdf"
TYPES = ["application/pdf", "text/markdown"]


@pytest.fixture
def policies(admin):
    admin.execute("INSERT INTO kh.groups (name) VALUES ('all') ON CONFLICT DO NOTHING")
    add_policy(admin, "auto", content_types=TYPES, publish="auto", on_update="publish", approver_group="mgmt")
    add_policy(admin, "manual", content_types=TYPES, publish="approval", on_update="approval")
    add_policy(admin, "reduced", content_types=TYPES, publish="auto", authority="reference",
               on_update="publish_reduced", reduced_authority="unverified", approver_group="mgmt")


def submit_pdf(admin, cluster, policy: str, data: bytes, ref: str = "drive:specs/p") -> dict:
    upload = make_upload(admin, key_sub=KEY_SUB, policy=policy, audience="all", content_type=PDF, data=data)
    with key_conn(cluster, policy) as key:
        return submit(key, ref=ref, policy=policy, upload=str(upload), blob_key="",
                      sha256=hashlib.sha256(data).hexdigest(), size=len(data), content_type=PDF)


def add_rendition(admin, doc: str, data: bytes, state: str = "passed", **quality) -> str:
    rid = str(uuid.uuid4())
    admin.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, quality,"
        " artifacts, finished_at) VALUES (%s, %s, %s, %s, 'docling', %s, %s, %s, now())",
        (rid, doc, hashlib.sha256(data).hexdigest(), uuid.uuid4().hex, state, json.dumps(quality),
         json.dumps({"markdown": {"key": f"docs/{rid}.md", "sha256": "0" * 64, "size": 3}})),
    )
    return rid


def ready(cluster, rendition: str) -> dict:
    with psycopg.connect(cluster.dsn("kh_indexer", FRESH_DB), autocommit=True) as conn:
        return conn.execute("SELECT kh.rendition_ready(%s)", (rendition,)).fetchone()[0]


def revision(admin, rev: str) -> tuple:
    return admin.execute("SELECT state, decided_by, published_authority FROM kh.document_revisions"
                         " WHERE id = %s", (rev,)).fetchone()


def doc_row(admin, doc: str) -> tuple:
    return admin.execute("SELECT state, published_revision, active_rendition, authority FROM kh.documents"
                         " WHERE id = %s", (doc,)).fetchone()


def jobs(admin) -> list:
    return [p for (p,) in admin.execute(
        "SELECT payload FROM kh.index_jobs WHERE kind = 'index_document' ORDER BY id").fetchall()]


def audit(admin, action: str) -> list:
    return [d for (d,) in admin.execute("SELECT detail FROM kh.audit_events WHERE action = %s ORDER BY id",
                                        (action,)).fetchall()]


def u(value: str) -> uuid.UUID:
    return uuid.UUID(value)


def test_auto_policy_publishes_after_a_passed_rendition(admin, fresh_db, policies):
    data = b"%PDF-1.7 auto"
    got = submit_pdf(admin, fresh_db, "auto", data)
    rev, doc = got["revision_id"], got["document_id"]
    assert got["state"] == "pending" and jobs(admin) == []
    rendition = add_rendition(admin, doc, data)
    assert ready(fresh_db, rendition) == {"action": "published", "revision": rev, "restore_revision_id": None}
    assert revision(admin, rev) == ("published", None, "unverified")
    assert doc_row(admin, doc) == ("published", u(rev), u(rendition), "unverified")
    assert jobs(admin) == [{"revision_id": rev, "rendition_id": rendition}]
    (event,) = audit(admin, "published")
    assert event["rendition"] == rendition and event["rule"] == "now" and event["revision"] == rev


def test_degraded_rendition_is_held(admin, fresh_db, policies):
    first = submit_pdf(admin, fresh_db, "auto", b"%PDF first")
    good = add_rendition(admin, first["document_id"], b"%PDF first")
    ready(fresh_db, good)
    second = submit_pdf(admin, fresh_db, "auto", b"%PDF second")
    bad = add_rendition(admin, second["document_id"], b"%PDF second", "degraded", reasons=["little_text"])
    before_jobs = jobs(admin)
    assert ready(fresh_db, bad) == {"action": "held"}
    assert revision(admin, second["revision_id"])[0] == "pending"
    assert revision(admin, first["revision_id"])[0] == "published"
    assert doc_row(admin, first["document_id"])[1:3] == (u(first["revision_id"]), u(good))
    assert jobs(admin) == before_jobs
    assert audit(admin, "rendition_held") == [{"rendition": bad, "reasons": ["little_text"]}]


def test_failed_conversion_keeps_the_published_revision(admin, fresh_db, policies):
    first = submit_pdf(admin, fresh_db, "auto", b"%PDF first")
    good = add_rendition(admin, first["document_id"], b"%PDF first")
    ready(fresh_db, good)
    second = submit_pdf(admin, fresh_db, "auto", b"%PDF broken")
    bad = add_rendition(admin, second["document_id"], b"%PDF broken", "failed", reasons=["corrupt"])
    before_jobs = jobs(admin)
    assert ready(fresh_db, bad) == {"action": "failed"}
    assert doc_row(admin, first["document_id"])[1:3] == (u(first["revision_id"]), u(good))
    assert revision(admin, first["revision_id"])[0] == "published"
    assert revision(admin, second["revision_id"])[0] == "pending"
    assert jobs(admin) == before_jobs
    assert audit(admin, "rendition_failed") == [{"rendition": bad, "reasons": ["corrupt"]}]


def test_reprocess_activation_keeps_revision_and_approver(admin, fresh_db, policies):
    data = b"%PDF manual"
    got = submit_pdf(admin, fresh_db, "manual", data)
    rev, doc = got["revision_id"], got["document_id"]
    old = add_rendition(admin, doc, data)
    assert ready(fresh_db, old) == {"action": "none"}      # publish_rule pending: waits for an approver
    assert revision(admin, rev)[0] == "pending"
    digest = admin.execute("SELECT digest FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone()[0]
    with review_conn(fresh_db) as review:
        review.execute("SELECT kh.publish_revision(%s, %s, '', %s, false)", (rev, digest, old))
    before = revision(admin, rev)
    assert before == ("published", BOSS, "unverified")
    new = add_rendition(admin, doc, data)
    assert ready(fresh_db, new) == {"action": "activated", "revision": rev}
    assert revision(admin, rev) == before
    assert doc_row(admin, doc)[1:3] == (u(rev), u(new))
    assert admin.execute("SELECT state FROM kh.renditions WHERE id = %s", (old,)).fetchone() == (
        "superseded",)
    assert audit(admin, "rendition_activated") == [{"rendition": new, "previous": old}]
    assert jobs(admin)[-1] == {"revision_id": rev, "rendition_id": new}
    assert ready(fresh_db, new) == {"action": "none"}


def test_reduced_rule_publishes_reduced_and_queues_restore(admin, fresh_db, policies):
    with key_conn(fresh_db, "reduced") as key:
        first = submit(key, ref="drive:specs/r", policy="reduced", body="v1")
    assert first["state"] == "published"
    data = b"%PDF reduced"
    got = submit_pdf(admin, fresh_db, "reduced", data, ref="drive:specs/r")
    assert admin.execute("SELECT publish_rule, publish_authority FROM kh.document_revisions WHERE id = %s",
                         (got["revision_id"],)).fetchone() == ("reduced", "unverified")
    rendition = add_rendition(admin, got["document_id"], data)
    done = ready(fresh_db, rendition)
    assert done["action"] == "published" and done["revision"] == got["revision_id"]
    assert revision(admin, got["revision_id"]) == ("published", None, "unverified")
    assert doc_row(admin, got["document_id"])[1:] == (u(got["revision_id"]), u(rendition), "unverified")
    restore = done["restore_revision_id"]
    assert admin.execute("SELECT state, authority, publish_rule, base_revision, sha256 FROM"
                         " kh.document_revisions WHERE id = %s", (restore,)).fetchone() == (
        "pending", "reference", "pending", u(got["revision_id"]), hashlib.sha256(data).hexdigest())
    assert jobs(admin)[-1] == {"revision_id": got["revision_id"], "rendition_id": rendition}
    assert not any(j["revision_id"] == restore for j in jobs(admin))
    # the restore revision waits for an approver and reuses the rendition: reprocessing changes nothing
    assert ready(fresh_db, rendition) == {"action": "none"}


def test_rendition_is_idempotent(admin, fresh_db, policies):
    data = b"%PDF idem"
    got = submit_pdf(admin, fresh_db, "auto", data)
    rendition = add_rendition(admin, got["document_id"], data)
    assert ready(fresh_db, rendition)["action"] == "published"
    assert ready(fresh_db, rendition) == {"action": "none"}
    assert len(jobs(admin)) == 1 and len(audit(admin, "published")) == 1


def test_withdrawn_document_is_not_published(admin, fresh_db, policies):
    data = b"%PDF withdrawn"
    got = submit_pdf(admin, fresh_db, "auto", data)
    admin.execute("UPDATE kh.documents SET state = 'withdrawn', withdrawn_at = now() WHERE id = %s",
                  (got["document_id"],))
    rendition = add_rendition(admin, got["document_id"], data)
    assert ready(fresh_db, rendition) == {"action": "none"}
    assert revision(admin, got["revision_id"])[0] == "pending"
    assert jobs(admin) == [] and audit(admin, "published") == []


def test_older_conversion_finishing_last_does_not_replace_newer_upload(admin, fresh_db, policies):
    one, two = b"%PDF one", b"%PDF two"
    r1 = submit_pdf(admin, fresh_db, "auto", one)
    r2 = submit_pdf(admin, fresh_db, "auto", two)
    assert r1["document_id"] == r2["document_id"]
    doc = r1["document_id"]
    rend1, rend2 = add_rendition(admin, doc, one), add_rendition(admin, doc, two)
    assert ready(fresh_db, rend2)["action"] == "published"
    assert ready(fresh_db, rend1) == {"action": "none"}
    assert revision(admin, r1["revision_id"])[0] == "stale"
    assert revision(admin, r2["revision_id"])[0] == "published"
    assert doc_row(admin, doc)[1:3] == (u(r2["revision_id"]), u(rend2))
    assert jobs(admin) == [{"revision_id": r2["revision_id"], "rendition_id": rend2}]
    # the other order: the older rendition finishes first and is marked stale, the newer one publishes
    a = submit_pdf(admin, fresh_db, "auto", b"%PDF a", ref="drive:specs/other")
    b = submit_pdf(admin, fresh_db, "auto", b"%PDF b", ref="drive:specs/other")
    rend_a = add_rendition(admin, a["document_id"], b"%PDF a")
    rend_b = add_rendition(admin, a["document_id"], b"%PDF b")
    assert ready(fresh_db, rend_a) == {"action": "none"}
    assert revision(admin, a["revision_id"])[0] == "stale"
    assert revision(admin, b["revision_id"])[0] == "pending"
    assert ready(fresh_db, rend_b)["action"] == "published"
    assert doc_row(admin, a["document_id"])[1:3] == (u(b["revision_id"]), u(rend_b))


def test_removed_policy_holds_revision(admin, fresh_db, policies):
    data = b"%PDF policy"
    got = submit_pdf(admin, fresh_db, "auto", data)
    rendition = add_rendition(admin, got["document_id"], data)
    admin.execute("DELETE FROM kh.policies WHERE name = 'auto'")
    assert ready(fresh_db, rendition) == {"action": "held"}
    assert revision(admin, got["revision_id"])[0] == "pending"
    assert doc_row(admin, got["document_id"])[1:3] == (None, None)
    assert jobs(admin) == []
    assert audit(admin, "rendition_held") == [
        {"rendition": rendition, "revision": got["revision_id"], "reason": "policy_changed"}]


def test_indexer_only_may_call_rendition_ready(admin, fresh_db, policies):
    query = "SELECT kh.rendition_ready(%s)"
    with key_conn(fresh_db, "auto") as key:
        assert error_of(lambda: key.execute(query, (str(uuid.uuid4()),)))[0] == "42501"
    with review_conn(fresh_db) as review:
        assert error_of(lambda: review.execute(query, (str(uuid.uuid4()),)))[0] == "42501"
