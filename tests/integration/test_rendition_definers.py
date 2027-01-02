"""Migrations 0021 and 0022: kh.rendition_ready, publication and activation of renditions (plan 111, 3.4).

0022 re-checks the current policy and the submitting key before a passed rendition publishes.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta

import psycopg
import pytest

from tests.integration.test_publish_definers import BOSS, _conn, add_policy, error_of, key_conn, review_conn
from tests.integration.test_publish_definers import admin as _admin
from tests.integration.test_submit_definer import submit
from tests.support.pg import FRESH_DB
from tests.support.processed import add_api_key, add_ready_build, make_upload

pytestmark = pytest.mark.integration
admin = _admin  # the superuser connection fixture, with the policies of the publish tests

PDF = "application/pdf"
TYPES = ["application/pdf", "text/markdown"]


# One live hub key per policy submits the processed revisions: kh.rendition_ready holds a workflow
# revision whose subject is not a live key of its policy (0022, 0023).
POLICY_KEYS = {"auto": "autokey234", "manual": "manualk234", "reduced": "reducedk23"}


def key_sub(policy: str) -> str:
    return f"key:{POLICY_KEYS[policy]}"


def policy_key(cluster, policy: str):
    """kh_app as the live hub key of ``policy``."""
    return _conn(cluster, "kh_app", key_sub(policy), "n8n_workflow", policy=policy)


@pytest.fixture
def policies(admin):
    admin.execute("INSERT INTO kh.groups (name) VALUES ('all') ON CONFLICT DO NOTHING")
    add_policy(admin, "auto", content_types=TYPES, publish="auto", on_update="publish", approver_group="mgmt")
    add_policy(admin, "manual", content_types=TYPES, publish="approval", on_update="approval")
    add_policy(admin, "reduced", content_types=TYPES, publish="auto", authority="reference",
               on_update="publish_reduced", reduced_authority="unverified", approver_group="mgmt")
    for policy, key_id in POLICY_KEYS.items():
        add_api_key(admin, key_id, policy=policy)


def submit_pdf(admin, cluster, policy: str, data: bytes, ref: str = "drive:specs/p") -> dict:
    upload = make_upload(admin, key_sub=key_sub(policy), policy=policy, audience="all", content_type=PDF,
                         data=data)
    with policy_key(cluster, policy) as key:
        return submit(key, ref=ref, policy=policy, upload=str(upload), blob_key="",
                      sha256=hashlib.sha256(data).hexdigest(), size=len(data), content_type=PDF)


CHECKED = {"text_integrity": {"gate": 1}}


def add_rendition(admin, doc: str, data: bytes, state: str = "passed", checked: bool = True,
                  **quality) -> str:
    """A rendition made by hand; ``checked`` adds the figures of the text check, as a current worker does.

    A passed or degraded one gets a ready index build, as the worker builds one before kh.rendition_ready
    (plan 163, 3.7)."""
    if checked:
        quality.setdefault("metrics", dict(CHECKED))
    rid = str(uuid.uuid4())
    admin.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, quality,"
        " artifacts, finished_at) VALUES (%s, %s, %s, %s, 'docling', %s, %s, %s, now())",
        (rid, doc, hashlib.sha256(data).hexdigest(), uuid.uuid4().hex, state, json.dumps(quality),
         json.dumps({"markdown": {"key": f"docs/{rid}.md", "sha256": "0" * 64, "size": 3}})),
    )
    if state in ("passed", "degraded"):
        add_ready_build(admin, doc, rid, texts=(f"text of {rid}",))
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


def indexed(admin, doc: str) -> list[tuple[str, str]]:
    """The (revision, rendition) of the document's chunks: since plan 163, 3.7 they are written in the
    transaction that publishes or activates, not by a later index_document job."""
    return [(str(r), str(n)) for r, n in admin.execute(
        "SELECT DISTINCT revision_id, rendition_id FROM kh.chunks WHERE document_id = %s", (doc,)).fetchall()]


def audit(admin, action: str) -> list:
    return [d for (d,) in admin.execute("SELECT detail FROM kh.audit_events WHERE action = %s ORDER BY id",
                                        (action,)).fetchall()]


def u(value: str) -> uuid.UUID:
    return uuid.UUID(value)


def test_auto_policy_publishes_after_a_passed_rendition(admin, fresh_db, policies):
    data = b"%PDF-1.7 auto"
    got = submit_pdf(admin, fresh_db, "auto", data)
    rev, doc = got["revision_id"], got["document_id"]
    assert got["state"] == "pending" and indexed(admin, doc) == []
    rendition = add_rendition(admin, doc, data)
    assert ready(fresh_db, rendition) == {"action": "published", "revision": rev, "restore_revision_id": None}
    assert revision(admin, rev) == ("published", None, "unverified")
    assert doc_row(admin, doc) == ("published", u(rev), u(rendition), "unverified")
    assert indexed(admin, doc) == [(rev, rendition)]
    (event,) = audit(admin, "published")
    assert event["rendition"] == rendition and event["rule"] == "now" and event["revision"] == rev


def test_degraded_rendition_is_held(admin, fresh_db, policies):
    first = submit_pdf(admin, fresh_db, "auto", b"%PDF first")
    good = add_rendition(admin, first["document_id"], b"%PDF first")
    ready(fresh_db, good)
    second = submit_pdf(admin, fresh_db, "auto", b"%PDF second")
    bad = add_rendition(admin, second["document_id"], b"%PDF second", "degraded", reasons=["little_text"])
    before_jobs = indexed(admin, first["document_id"])
    assert ready(fresh_db, bad) == {"action": "held"}
    assert revision(admin, second["revision_id"])[0] == "pending"
    assert revision(admin, first["revision_id"])[0] == "published"
    assert doc_row(admin, first["document_id"])[1:3] == (u(first["revision_id"]), u(good))
    assert indexed(admin, first["document_id"]) == before_jobs
    assert audit(admin, "rendition_held") == [{"rendition": bad, "reasons": ["little_text"]}]


def test_failed_conversion_keeps_the_published_revision(admin, fresh_db, policies):
    first = submit_pdf(admin, fresh_db, "auto", b"%PDF first")
    good = add_rendition(admin, first["document_id"], b"%PDF first")
    ready(fresh_db, good)
    second = submit_pdf(admin, fresh_db, "auto", b"%PDF broken")
    bad = add_rendition(admin, second["document_id"], b"%PDF broken", "failed", reasons=["corrupt"])
    before_jobs = indexed(admin, first["document_id"])
    assert ready(fresh_db, bad) == {"action": "failed"}
    assert doc_row(admin, first["document_id"])[1:3] == (u(first["revision_id"]), u(good))
    assert revision(admin, first["revision_id"])[0] == "published"
    assert revision(admin, second["revision_id"])[0] == "pending"
    assert indexed(admin, first["document_id"]) == before_jobs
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
    assert indexed(admin, doc) == [(rev, new)]
    assert ready(fresh_db, new) == {"action": "none"}


def rendition_state(admin, rendition: str) -> str:
    return admin.execute("SELECT state FROM kh.renditions WHERE id = %s", (rendition,)).fetchone()[0]


def digest_of(admin, rev: str) -> str:
    return admin.execute("SELECT digest FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone()[0]


def test_auto_publication_of_a_new_revision_supersedes_the_previous_rendition(admin, fresh_db, policies):
    first = submit_pdf(admin, fresh_db, "auto", b"%PDF s1")
    old = add_rendition(admin, first["document_id"], b"%PDF s1")
    assert ready(fresh_db, old)["action"] == "published"
    second = submit_pdf(admin, fresh_db, "auto", b"%PDF s2")
    new = add_rendition(admin, second["document_id"], b"%PDF s2")
    assert ready(fresh_db, new)["action"] == "published"
    assert doc_row(admin, first["document_id"])[1:3] == (u(second["revision_id"]), u(new))
    assert (rendition_state(admin, old), rendition_state(admin, new)) == ("superseded", "passed")


def test_approver_publication_supersedes_an_accepted_degraded_rendition(admin, fresh_db, policies):
    first = submit_pdf(admin, fresh_db, "manual", b"%PDF d1")
    degraded = add_rendition(admin, first["document_id"], b"%PDF d1", "degraded", reasons=["little_text"])
    with review_conn(fresh_db) as review:
        review.execute("SELECT kh.publish_revision(%s, %s, '', %s, true)",
                       (first["revision_id"], digest_of(admin, first["revision_id"]), degraded))
    second = submit_pdf(admin, fresh_db, "manual", b"%PDF d2")
    new = add_rendition(admin, second["document_id"], b"%PDF d2")
    assert ready(fresh_db, new) == {"action": "none"}
    with review_conn(fresh_db) as review:
        review.execute("SELECT kh.publish_revision(%s, %s, '', %s, false)",
                       (second["revision_id"], digest_of(admin, second["revision_id"]), new))
    assert doc_row(admin, first["document_id"])[1:3] == (u(second["revision_id"]), u(new))
    assert (rendition_state(admin, degraded), rendition_state(admin, new)) == ("superseded", "passed")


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
    assert indexed(admin, got["document_id"]) == [(got["revision_id"], rendition)]
    # the restore revision waits for an approver and reuses the rendition: reprocessing changes nothing
    assert ready(fresh_db, rendition) == {"action": "none"}


def test_rendition_is_idempotent(admin, fresh_db, policies):
    data = b"%PDF idem"
    got = submit_pdf(admin, fresh_db, "auto", data)
    rendition = add_rendition(admin, got["document_id"], data)
    assert ready(fresh_db, rendition)["action"] == "published"
    assert ready(fresh_db, rendition) == {"action": "none"}
    assert indexed(admin, got["document_id"]) == [(got["revision_id"], rendition)]
    assert len(audit(admin, "published")) == 1


def test_withdrawn_document_is_not_published(admin, fresh_db, policies):
    data = b"%PDF withdrawn"
    got = submit_pdf(admin, fresh_db, "auto", data)
    admin.execute("UPDATE kh.documents SET state = 'withdrawn', withdrawn_at = now() WHERE id = %s",
                  (got["document_id"],))
    rendition = add_rendition(admin, got["document_id"], data)
    assert ready(fresh_db, rendition) == {"action": "none"}
    assert revision(admin, got["revision_id"])[0] == "pending"
    assert indexed(admin, got["document_id"]) == [] and audit(admin, "published") == []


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
    assert indexed(admin, doc) == [(r2["revision_id"], rend2)]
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
    assert indexed(admin, got["document_id"]) == []
    assert audit(admin, "rendition_held") == [
        {"rendition": rendition, "revision": got["revision_id"], "reason": "policy_changed"}]


def test_indexer_only_may_call_rendition_ready(admin, fresh_db, policies):
    query = "SELECT kh.rendition_ready(%s)"
    with key_conn(fresh_db, "auto") as key:
        assert error_of(lambda: key.execute(query, (str(uuid.uuid4()),)))[0] == "42501"
    with review_conn(fresh_db) as review:
        assert error_of(lambda: review.execute(query, (str(uuid.uuid4()),)))[0] == "42501"


# ---------------------------------------------------------------------------
# 0022: the current policy and the submitting key are re-checked (plan 111, fix-1)
# ---------------------------------------------------------------------------

KEY_ID = "abcdefgh23"


def submit_as(admin, cluster, policy: str, data: bytes, sub: str, ref: str = "drive:specs/k", **rev) -> dict:
    upload = make_upload(admin, key_sub=sub, policy=policy, audience="all", content_type=PDF, data=data)
    with _conn(cluster, "kh_app", sub, "n8n_workflow", policy=policy) as key:
        return submit(key, ref=ref, policy=policy, upload=str(upload), blob_key="",
                      sha256=hashlib.sha256(data).hexdigest(), size=len(data), content_type=PDF, **rev)


def assert_held(admin, cluster, got: dict, rendition: str, reason: str) -> None:
    assert ready(cluster, rendition) == {"action": "held"}
    assert revision(admin, got["revision_id"])[0] == "pending"
    assert doc_row(admin, got["document_id"])[1:3] == (None, None)
    assert indexed(admin, got["document_id"]) == [] and audit(admin, "published") == []
    assert audit(admin, "rendition_held") == [
        {"rendition": rendition, "revision": got["revision_id"], "reason": reason}]


@pytest.fixture
def live_key(admin, policies) -> str:
    return add_api_key(admin, KEY_ID, policy="auto")


def test_live_key_and_unchanged_policy_publish(admin, fresh_db, live_key):
    data = b"%PDF live"
    got = submit_as(admin, fresh_db, "auto", data, live_key)
    rendition = add_rendition(admin, got["document_id"], data)
    assert ready(fresh_db, rendition)["action"] == "published"
    assert revision(admin, got["revision_id"]) == ("published", None, "unverified")
    assert audit(admin, "rendition_held") == []


def test_policy_moved_to_review_after_submission_holds(admin, fresh_db, live_key):
    data = b"%PDF review"
    got = submit_as(admin, fresh_db, "auto", data, live_key)
    admin.execute("UPDATE kh.policies SET publish = 'approval' WHERE name = 'auto'")
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "policy_changed")


def test_on_update_moved_to_review_holds_an_update(admin, fresh_db, live_key):
    first = submit_as(admin, fresh_db, "auto", b"%PDF u1", live_key)
    ready(fresh_db, add_rendition(admin, first["document_id"], b"%PDF u1"))
    second = submit_as(admin, fresh_db, "auto", b"%PDF u2", live_key)
    admin.execute("UPDATE kh.policies SET on_update = 'approval' WHERE name = 'auto'")
    rendition = add_rendition(admin, second["document_id"], b"%PDF u2")
    assert ready(fresh_db, rendition) == {"action": "held"}
    assert revision(admin, second["revision_id"])[0] == "pending"
    assert doc_row(admin, first["document_id"])[1] == u(first["revision_id"])
    assert audit(admin, "rendition_held")[-1]["reason"] == "policy_changed"


def test_max_authority_lowered_below_publish_authority_holds(admin, fresh_db, live_key):
    data = b"%PDF authority"
    got = submit_as(admin, fresh_db, "auto", data, live_key, authority="reference")
    assert admin.execute("SELECT publish_authority FROM kh.document_revisions WHERE id = %s",
                         (got["revision_id"],)).fetchone() == ("reference",)
    admin.execute("UPDATE kh.policies SET max_authority = 'unverified' WHERE name = 'auto'")
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "policy_changed")


def test_content_type_removed_from_policy_holds(admin, fresh_db, live_key):
    data = b"%PDF ctype"
    got = submit_as(admin, fresh_db, "auto", data, live_key)
    admin.execute("UPDATE kh.policies SET content_types = ARRAY['text/markdown'] WHERE name = 'auto'")
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "policy_changed")


def test_source_removed_from_policy_holds(admin, fresh_db, live_key):
    data = b"%PDF source"
    got = submit_as(admin, fresh_db, "auto", data, live_key)
    admin.execute("UPDATE kh.policies SET sources = ARRAY['wiki'] WHERE name = 'auto'")
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "policy_changed")


def test_scope_narrowed_after_submission_holds(admin, fresh_db, live_key):
    data = b"%PDF scope"
    got = submit_as(admin, fresh_db, "auto", data, live_key)  # source_ref drive:specs/k
    admin.execute("UPDATE kh.policies SET scope = ARRAY['drive:other/'] WHERE name = 'auto'")
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "policy_changed")


def test_operation_removed_from_policy_holds(admin, fresh_db, live_key):
    data = b"%PDF operation"
    got = submit_as(admin, fresh_db, "auto", data, live_key)
    admin.execute("UPDATE kh.policies SET operations = ARRAY['update', 'withdraw'] WHERE name = 'auto'")
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "policy_changed")


def test_policy_kind_changed_holds(admin, fresh_db, live_key):
    data = b"%PDF kind"
    got = submit_as(admin, fresh_db, "auto", data, live_key)
    admin.execute("UPDATE kh.policies SET kind = 'record' WHERE name = 'auto'")
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "policy_changed")


def test_group_row_deleted_holds(admin, fresh_db, live_key):
    data = b"%PDF group"
    got = submit_as(admin, fresh_db, "auto", data, live_key)
    # the documents' foreign key keeps the group row; the trigger bypass reaches the defensive clause
    admin.execute("SET session_replication_role = replica")
    try:
        admin.execute("DELETE FROM kh.groups WHERE name = 'all'")
    finally:
        admin.execute("SET session_replication_role = origin")
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "policy_changed")


def _update_stored_now(admin, cluster, live_key: str) -> dict:
    """A published first revision and a pending update stored with rule now and authority reference."""
    first = submit_as(admin, cluster, "auto", b"%PDF r1", live_key)
    assert ready(cluster, add_rendition(admin, first["document_id"], b"%PDF r1"))["action"] == "published"
    second = submit_as(admin, cluster, "auto", b"%PDF r2", live_key, authority="reference")
    assert admin.execute("SELECT publish_rule, publish_authority FROM kh.document_revisions WHERE id = %s",
                         (second["revision_id"],)).fetchone() == ("now", "reference")
    return second


def test_on_update_moved_to_publish_reduced_holds_above_reduced_authority(admin, fresh_db, live_key):
    second = _update_stored_now(admin, fresh_db, live_key)
    admin.execute("UPDATE kh.policies SET on_update = 'publish_reduced', reduced_authority = 'unverified'"
                  " WHERE name = 'auto'")
    rendition = add_rendition(admin, second["document_id"], b"%PDF r2")
    assert ready(fresh_db, rendition) == {"action": "held"}
    assert revision(admin, second["revision_id"])[0] == "pending"
    assert audit(admin, "rendition_held")[-1] == {
        "rendition": rendition, "revision": second["revision_id"], "reason": "policy_changed"}


def test_on_update_moved_to_publish_reduced_publishes_within_reduced_authority(admin, fresh_db, live_key):
    second = _update_stored_now(admin, fresh_db, live_key)
    admin.execute("UPDATE kh.policies SET on_update = 'publish_reduced', reduced_authority = 'reference'"
                  " WHERE name = 'auto'")
    assert ready(fresh_db, add_rendition(admin, second["document_id"], b"%PDF r2"))["action"] == "published"
    assert revision(admin, second["revision_id"]) == ("published", None, "reference")


def test_reduced_authority_lowered_below_publish_authority_holds(admin, fresh_db, policies):
    with policy_key(fresh_db, "reduced") as key:
        assert submit(key, ref="drive:specs/l", policy="reduced", body="v1")["state"] == "published"
    data = b"%PDF lowered"
    got = submit_pdf(admin, fresh_db, "reduced", data, ref="drive:specs/l")
    assert admin.execute("SELECT publish_rule, publish_authority FROM kh.document_revisions WHERE id = %s",
                         (got["revision_id"],)).fetchone() == ("reduced", "unverified")
    admin.execute("INSERT INTO kh.authority (name, rank, weight) VALUES ('draft', 0, 0.1)")
    admin.execute("UPDATE kh.policies SET reduced_authority = 'draft' WHERE name = 'reduced'")
    rendition = add_rendition(admin, got["document_id"], data)
    assert ready(fresh_db, rendition) == {"action": "held"}
    assert revision(admin, got["revision_id"])[0] == "pending"
    assert audit(admin, "rendition_held")[-1] == {
        "rendition": rendition, "revision": got["revision_id"], "reason": "policy_changed"}


def test_revoked_submitter_key_holds(admin, fresh_db, live_key):
    data = b"%PDF revoked"
    got = submit_as(admin, fresh_db, "auto", data, live_key)
    admin.execute("UPDATE kh.api_keys SET revoked_at = now() WHERE id = %s", (KEY_ID,))
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "submitter_revoked")


def test_expired_submitter_key_holds(admin, fresh_db, live_key):
    data = b"%PDF expired"
    got = submit_as(admin, fresh_db, "auto", data, live_key)
    admin.execute("UPDATE kh.api_keys SET expires_at = now() - interval '1 minute' WHERE id = %s", (KEY_ID,))
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "submitter_revoked")


def test_deleted_submitter_key_holds(admin, fresh_db, live_key):
    data = b"%PDF deleted"
    got = submit_as(admin, fresh_db, "auto", data, live_key)
    admin.execute("DELETE FROM kh.api_keys WHERE id = %s", (KEY_ID,))
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "submitter_revoked")


def test_submitter_key_moved_to_another_policy_holds(admin, fresh_db, live_key):
    data = b"%PDF moved key"
    got = submit_as(admin, fresh_db, "auto", data, live_key)
    admin.execute("UPDATE kh.api_keys SET policy = 'manual' WHERE id = %s", (KEY_ID,))
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "submitter_revoked")


def test_workflow_revision_without_a_key_subject_holds(admin, fresh_db, live_key):
    data = b"%PDF no key"
    got = submit_as(admin, fresh_db, "auto", data, "n8n-token:feed")
    assert_held(admin, fresh_db, got, add_rendition(admin, got["document_id"], data), "submitter_revoked")


def test_key_expiring_later_still_publishes(admin, fresh_db, policies):
    sub = add_api_key(admin, "zyxwvuts76", policy="auto", expires_in=timedelta(days=1))
    data = b"%PDF later"
    got = submit_as(admin, fresh_db, "auto", data, sub)
    assert ready(fresh_db, add_rendition(admin, got["document_id"], data))["action"] == "published"


def test_person_submitted_revision_is_not_held_by_the_key_check(admin, fresh_db, live_key):
    data = b"%PDF person"
    got = submit_as(admin, fresh_db, "auto", data, live_key)
    # a pending revision of a person (no hub key behind it); the immutability trigger is bypassed to
    # build the fixture, since kh.submit_revision accepts hub keys only
    admin.execute("SET session_replication_role = replica")
    try:
        admin.execute("UPDATE kh.document_revisions SET submitted_by_sub = 'u:alice@example.test',"
                      " submitted_by_type = 'claude_client' WHERE id = %s", (got["revision_id"],))
    finally:
        admin.execute("SET session_replication_role = origin")
    admin.execute("DELETE FROM kh.api_keys WHERE id = %s", (KEY_ID,))
    rendition = add_rendition(admin, got["document_id"], data)
    assert ready(fresh_db, rendition)["action"] == "published"
    assert revision(admin, got["revision_id"])[0] == "published"
    assert audit(admin, "rendition_held") == []


def test_unchecked_passed_rendition_neither_publishes_nor_activates(admin, fresh_db, policies):
    """0028 (a): an extraction without the figures of the text check is held with the reason not_checked."""
    data = b"%PDF auto old"
    got = submit_pdf(admin, fresh_db, "auto", data)
    rev, doc = got["revision_id"], got["document_id"]
    old = add_rendition(admin, doc, data, checked=False)
    assert ready(fresh_db, old) == {"action": "held"}
    assert revision(admin, rev)[0] == "pending" and doc_row(admin, doc)[1:3] == (None, None)
    assert indexed(admin, doc) == []
    assert audit(admin, "rendition_held") == [{"rendition": old, "reason": "not_checked"}]
    # a checked rendition of the same content publishes
    new = add_rendition(admin, doc, data)
    assert ready(fresh_db, new) == {"action": "published", "revision": rev, "restore_revision_id": None}
    # an unchecked one of the published content activates nothing
    stale = add_rendition(admin, doc, data, checked=False)
    assert ready(fresh_db, stale) == {"action": "held"}
    assert doc_row(admin, doc)[2] == u(new)
    assert [e["reason"] for e in audit(admin, "rendition_held")] == ["not_checked", "not_checked"]


def test_pending_update_of_other_content_does_not_stop_the_activation_of_the_published_content(
    admin, fresh_db, policies
):
    """0028 (b): a repaired published text is activated while an update with the rule now is pending."""
    data = b"%PDF auto v1"
    first = submit_pdf(admin, fresh_db, "auto", data)
    doc = first["document_id"]
    old = add_rendition(admin, doc, data, checked=False)
    published = add_rendition(admin, doc, data)
    assert ready(fresh_db, published)["action"] == "published"
    update = submit_pdf(admin, fresh_db, "auto", b"%PDF auto v2")
    assert update["document_id"] == doc and update["state"] == "pending"
    assert admin.execute("SELECT publish_rule FROM kh.document_revisions WHERE id = %s",
                         (update["revision_id"],)).fetchone() == ("now",)
    new = add_rendition(admin, doc, data)
    assert ready(fresh_db, new) == {"action": "activated", "revision": first["revision_id"]}
    assert doc_row(admin, doc)[1:3] == (u(first["revision_id"]), u(new))
    assert revision(admin, update["revision_id"])[0] == "pending"
    assert rendition_state(admin, published) == "superseded"
    assert ready(fresh_db, new) == {"action": "none"}
    assert old  # the unchecked one stays untouched
    # a rendition of the update's content still publishes the update
    other = add_rendition(admin, doc, b"%PDF auto v2")
    assert ready(fresh_db, other)["action"] == "published"
    assert doc_row(admin, doc)[1:3] == (u(update["revision_id"]), u(other))
