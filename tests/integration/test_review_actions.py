"""Decision cases of the old review page, now against the REST endpoint (plan 115, 3.13 and 3.21).

The decision rules lived in the server-rendered page (plan 109, 3.9); the page is gone and the same cases run
through ``POST /api/v1/reviews/{rev}/decision`` with the rig of ``test_rest_reviews.py`` (``pat`` approves
``hr``): what a decision changes in the database, the jobs and audit events it leaves, the note limit, a
repeated decision, and processed originals (a good extraction passes its rendition, a degraded one needs
``accept_degraded``, an unusable one cannot be approved).
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.integration.conftest import PERSON
from tests.integration.test_rest_reviews import (  # noqa: F401  (rig is a fixture)
    approve_body,
    decide,
    detail,
    rig,
)

pytestmark = pytest.mark.integration


def state_of(rig, rev: str) -> dict[str, Any]:  # noqa: F811
    with rig.admin() as conn:
        row = conn.execute(
            "SELECT r.state, r.decided_by, r.decision_note, d.state, d.published_revision::text, d.authority"
            " FROM kh.document_revisions r JOIN kh.documents d ON d.id = r.document_id WHERE r.id = %s",
            (rev,),
        ).fetchone()
    keys = ("state", "decided_by", "note", "doc_state", "doc_published", "doc_authority")
    return dict(zip(keys, row, strict=True))


def jobs(rig, rev: str) -> int:  # noqa: F811
    with rig.admin() as conn:
        return conn.execute(
            "SELECT count(*) FROM kh.index_jobs WHERE kind = 'index_document'"
            " AND payload ->> 'revision_id' = %s", (rev,),
        ).fetchone()[0]


def audit_detail(rig, doc: str) -> list[tuple[str, str, Any]]:  # noqa: F811
    with rig.admin() as conn:
        return conn.execute(
            "SELECT action, actor_sub, detail FROM kh.audit_events WHERE target = %s ORDER BY id",
            (f"doc:{doc}",),
        ).fetchall()


async def test_approve_publishes(rig):  # noqa: F811
    pending = await rig.submit("hr-docs", "hr", b"the first text", title="Handbook")
    rev, doc = pending["revision_id"], pending["document_id"]
    assert pending["state"] == "pending"
    client = rig.client()
    d = await detail(client, rev)
    resp = await decide(client, rev, approve_body(d, note="ok"))
    assert resp.status_code == 200, resp.text
    row = state_of(rig, rev)
    assert row["state"] == "published" and row["decided_by"] == f"u:{PERSON}"
    assert row["doc_state"] == "published" and row["doc_published"] == rev
    assert row["doc_authority"] == "reference"
    assert jobs(rig, rev) == 1
    events = audit_detail(rig, doc)
    assert [e[0] for e in events] == ["submitted", "published"]
    assert events[-1][1] == f"u:{PERSON}"
    assert events[-1][2]["approver"] == f"u:{PERSON}" and events[-1][2]["submitter"] == "n8n-token:feed"
    # gone from the list; a second post of the same decision changes nothing
    assert (await client.get("/api/v1/reviews")).json() == {"items": []}
    again = await decide(client, rev, approve_body(d))
    assert again.status_code in (404, 409) and len(audit_detail(rig, doc)) == 2

    # an authority above the policy's maximum is refused and nothing changes
    second = await rig.submit("hr-docs", "hr", b"the second text", title="Handbook",
                              ref=f"drive:{rev}", doc_id=doc)
    assert second["state"] == "pending"
    high = approve_body(await detail(client, second["revision_id"]), authority="authoritative")
    assert (await decide(client, second["revision_id"], high)).status_code == 400
    assert state_of(rig, second["revision_id"])["state"] == "pending"
    assert state_of(rig, rev)["doc_published"] == rev


async def test_reject_leaves_document_unpublished(rig):  # noqa: F811
    pending = await rig.submit("hr-docs", "hr", b"not good", title="Draft")
    rev, doc = pending["revision_id"], pending["document_id"]
    client = rig.client()
    d = await detail(client, rev)
    resp = await decide(client, rev, {"decision": "reject", "digest": d["digest"], "note": "<b>no</b>"})
    assert resp.status_code == 200, resp.text
    row = state_of(rig, rev)
    assert row["state"] == "rejected" and row["decided_by"] == f"u:{PERSON}" and row["note"] == "<b>no</b>"
    assert row["doc_state"] == "draft" and row["doc_published"] is None
    assert jobs(rig, rev) == 0
    assert [e[0] for e in audit_detail(rig, doc)] == ["submitted", "rejected"]
    # a rejected proposal has nothing left to decide
    retry = await decide(client, rev, {"decision": "approve", "digest": d["digest"]})
    assert retry.status_code in (404, 409)


async def test_request_changes_validates_the_decision_and_note(rig):  # noqa: F811
    pending = await rig.submit("hr-docs", "hr", b"almost", title="Policy")
    rev, doc = pending["revision_id"], pending["document_id"]
    client = rig.client()
    d = await detail(client, rev)
    for body in (
        {"decision": "maybe", "digest": d["digest"], "note": ""},
        {"decision": "changes", "digest": d["digest"], "note": "x" * 2001},
    ):
        assert (await decide(client, rev, body)).status_code == 400
        assert state_of(rig, rev)["state"] == "pending"
    resp = await decide(client, rev, {"decision": "changes", "digest": d["digest"], "note": "x" * 2000})
    assert resp.status_code == 200, resp.text
    row = state_of(rig, rev)
    assert row["state"] == "changes_requested" and row["note"] == "x" * 2000 and row["doc_state"] == "draft"
    assert [e[0] for e in audit_detail(rig, doc)] == ["submitted", "changes_requested"]
    assert (await client.get("/api/v1/reviews")).json() == {"items": []}


async def test_stale_proposal_is_marked_and_changes_nothing(rig):  # noqa: F811
    first = await rig.submit("hr-docs", "hr", b"v1\n", ref="drive:s", title="Doc")
    doc = first["document_id"]
    older = await rig.submit("hr-docs", "hr", b"v2\n", ref="drive:s", title="Doc", doc_id=doc)
    newer = await rig.submit("hr-docs", "hr", b"v3\n", ref="drive:s", title="Doc", doc_id=doc)
    assert older["state"] == newer["state"] == "pending"
    client = rig.client()
    old = await detail(client, older["revision_id"])
    new = await detail(client, newer["revision_id"])
    # a digest that is not the revision's: the proposal does not match, nothing changes
    wrong = await decide(client, older["revision_id"], approve_body(old, digest="f" * 64))
    assert wrong.status_code == 409 and wrong.json()["error"] == "proposal_changed"
    assert state_of(rig, older["revision_id"])["state"] == "pending"
    # the newer one is published first; the older one is now stale and is not decided
    assert (await decide(client, newer["revision_id"], approve_body(new))).status_code == 200
    before = audit_detail(rig, doc)
    resp = await decide(client, older["revision_id"], approve_body(old))
    assert resp.status_code == 409 and resp.json()["error"] == "proposal_changed"
    row = state_of(rig, older["revision_id"])
    assert row["state"] == "stale" and row["doc_published"] == newer["revision_id"]
    assert audit_detail(rig, doc) == before and jobs(rig, older["revision_id"]) == 0
    # reloading shows the proposal without a decision
    reloaded = await detail(client, older["revision_id"])
    assert reloaded["state"] == "stale" and reloaded["decisions"] == []


async def test_approve_processed_revision_passes_rendition(rig):  # noqa: F811
    data = b"%PDF-1.7 good"
    pending = await rig.submit_pdf(data, "Good text", "passed")
    rev, doc, rendition = pending["revision_id"], pending["document_id"], pending["rendition"]
    client = rig.client()
    d = await detail(client, rev)
    assert d["decisions"] == ["approve", "reject", "changes"] and d["extraction"]["rendition"] == rendition
    resp = await decide(client, rev, approve_body(d, rendition=rendition, authority=None))
    assert resp.status_code == 200, resp.text
    assert state_of(rig, rev)["state"] == "published"
    with rig.admin() as conn:
        active = conn.execute("SELECT active_rendition::text FROM kh.documents WHERE id = %s",
                              (doc,)).fetchone()[0]
        accepted = conn.execute("SELECT accepted_by FROM kh.renditions WHERE id = %s",
                                (rendition,)).fetchone()[0]
    assert active == rendition and accepted is None


async def test_unusable_extraction_cannot_be_approved(rig):  # noqa: F811
    pending = await rig.submit_pdf(b"%PDF-1.7 bad", "", "failed")
    rev = pending["revision_id"]
    client = rig.client()
    d = await detail(client, rev)
    body = approve_body(d, rendition=pending["rendition"], authority=None)
    resp = await decide(client, rev, body)
    assert resp.status_code == 400 and resp.json()["message"] == "the extraction is not usable"
    assert state_of(rig, rev)["state"] == "pending"
    assert (await decide(client, rev, {**body, "decision": "accept_degraded"})).status_code == 400
    assert state_of(rig, rev)["state"] == "pending"


async def test_accept_degraded_is_for_processed_originals_only(rig):  # noqa: F811
    native = await rig.submit("hr-docs", "hr", b"plain", title="Plain")
    client = rig.client()
    d = await detail(client, native["revision_id"])
    assert d["extraction"] is None and "accept_degraded" not in d["decisions"]
    body = {"decision": "accept_degraded", "digest": d["digest"], "rendition": None, "authority": None,
            "note": ""}
    bad = await decide(client, native["revision_id"], body)
    assert bad.status_code == 400
    assert state_of(rig, native["revision_id"])["state"] == "pending"


async def test_unchecked_extraction_offers_only_reject_and_changes(rig):  # noqa: F811
    for state in ("passed", "degraded"):
        pending = await rig.submit_pdf(f"%PDF-1.7 old {state}".encode(), "Old text", state, checked=False)
        rev, rendition = pending["revision_id"], pending["rendition"]
        client = rig.client()
        d = await detail(client, rev)
        assert d["decisions"] == ["reject", "changes"]
        assert "not_checked" in d["extraction"]["reasons"]
        for choice in ("approve", "accept_degraded"):
            body = {**approve_body(d, rendition=rendition, authority=None), "decision": choice}
            resp = await decide(client, rev, body)
            assert resp.status_code == 400, resp.text
        assert state_of(rig, rev)["state"] == "pending"
