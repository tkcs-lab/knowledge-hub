"""REST reviews (plan 115, 3.6, 3.7 and 3.13): the list, one proposal and a decision (real database).

``pat`` (the signed-in person) approves ``hr``; ``finance`` is approved by someone else. Decisions are sent
like the application sends them: ``Origin`` of ``KH_PUBLIC_URL``, ``X-KH-CSRF`` from ``/api/v1/me``, JSON.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import time
import uuid
from typing import Any

import httpx
import psycopg
import pytest

from knowledge_hub.app import build_app
from knowledge_hub.db.pool import make_review_pool
from tests.integration.conftest import PERSON, PUBLIC_URL, session_cookie, web_config
from tests.support.blobs import MemoryBlobStore
from tests.support.pg import FRESH_DB
from tests.support.processed import add_ready_build, make_upload

pytestmark = pytest.mark.integration

BROWSER = {"origin": PUBLIC_URL, "sec-fetch-site": "same-origin"}
SUBMITTER = "n8n-token:feed"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def add_policy(conn: psycopg.Connection, name: str, audience: str, approver_group: str) -> None:
    row = dict(name=name, audience=audience, kind="document", sources=["drive"], scope=[],
               content_types=["text/markdown"], authority="unverified", max_authority="reference",
               labels=[], operations=["create", "update", "withdraw"], publish="approval",
               on_update="approval", reduced_authority=None, on_source_delete="withdraw",
               approver_group=approver_group)
    cols = list(row)
    conn.execute(f"INSERT INTO kh.policies ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
                 list(row.values()))


class Rig:
    def __init__(self, make, cluster, blobs):
        self.client, self.cluster, self.blobs = make, cluster, blobs

    def admin(self) -> psycopg.Connection:
        return psycopg.connect(self.cluster.admin_dsn(FRESH_DB), autocommit=True)

    async def submit(self, policy: str, audience: str, body: bytes, *, title: str = "Spec",
                     doc_id: str | None = None, ref: str = "") -> dict[str, Any]:
        doc_id = doc_id or str(uuid.uuid4())
        rev_id = str(uuid.uuid4())
        key = f"docs/{doc_id}/{rev_id}/{sha(body)}"
        await self.blobs.put_new(key, body, "text/markdown")
        rev = dict(id=rev_id, policy=policy, blob_key=key, sha256=sha(body), size=len(body),
                   content_type="text/markdown", title=title, labels=[], review_by="2027-01-01",
                   supersedes=[], derived_from=[], authority="", source_revision="r1", source_url="",
                   summary="")
        doc = {"id": doc_id, "source": "drive", "source_ref": ref or f"drive:{rev_id}"}
        with psycopg.connect(self.cluster.dsn("kh_app", FRESH_DB), autocommit=True) as conn:
            conn.execute(
                "SELECT set_config('kh.audiences', %s, false),"
                " set_config('kh.principal_type', 'n8n_workflow', false),"
                " set_config('kh.sub', %s, false), set_config('kh.policy', %s, false)",
                (audience, SUBMITTER, policy),
            )
            return conn.execute("SELECT kh.submit_revision(%s::jsonb, %s::jsonb)",
                                (json.dumps(doc), json.dumps(rev))).fetchone()[0]

    async def submit_pdf(
        self, data: bytes, markdown: str, state: str, checked: bool = True,
        metrics: dict[str, Any] | None = None, built: bool = True,
    ) -> dict[str, Any]:
        """A pending PDF revision of ``hr`` with a finished rendition; adds ``rendition`` to the answer.

        A passed or degraded rendition gets a ready index build unless ``built`` is false (plan 163, 3.7)."""
        with self.admin() as conn:
            upload = make_upload(conn, key_sub=SUBMITTER, policy="pdf-docs", audience="hr",
                                 content_type="application/pdf", data=data)
        rev_id, doc_id = str(uuid.uuid4()), str(uuid.uuid4())
        rev = dict(id=rev_id, policy="pdf-docs", upload=str(upload), blob_key="", sha256=sha(data),
                   size=len(data), content_type="application/pdf", title="Scan", labels=[],
                   review_by="2027-01-01", supersedes=[], derived_from=[], authority="",
                   source_revision="r1", source_url="", summary="")
        doc = {"id": doc_id, "source": "drive", "source_ref": f"drive:{rev_id}"}
        with psycopg.connect(self.cluster.dsn("kh_app", FRESH_DB), autocommit=True) as conn:
            conn.execute(
                "SELECT set_config('kh.audiences', 'hr', false),"
                " set_config('kh.principal_type', 'n8n_workflow', false),"
                " set_config('kh.sub', %s, false), set_config('kh.policy', 'pdf-docs', false)", (SUBMITTER,))
            pending = conn.execute("SELECT kh.submit_revision(%s::jsonb, %s::jsonb)",
                                   (json.dumps(doc), json.dumps(rev))).fetchone()[0]
        rid = str(uuid.uuid4())
        text = markdown.encode()
        key = f"derived/{doc_id}/{rid}/document.md"
        await self.blobs.put_new(key, text, "text/markdown")
        art = {"markdown": {"key": key, "sha256": sha(text), "size": len(text)}}
        with self.admin() as conn:
            conn.execute(
                "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, quality,"
                " artifacts) VALUES (%s, %s, %s, %s, 'docling', %s, %s, %s)",
                (rid, doc_id, sha(data), uuid.uuid4().hex, state,
                 json.dumps({"reasons": ["little_text"] if state == "degraded" else [],
                             "metrics": (metrics or {"text_integrity": {"gate": 1}}) if checked else {}}),
                 json.dumps(art)))
            if built and state in ("passed", "degraded"):
                add_ready_build(conn, doc_id, rid, texts=(markdown or "text",))
        return {**pending, "rendition": rid}

    def revision(self, rev: str) -> tuple[Any, ...]:
        with self.admin() as conn:
            return conn.execute(
                "SELECT state, decided_by, decision_note FROM kh.document_revisions WHERE id = %s", (rev,)
            ).fetchone()

    def audit(self, doc: str) -> list[tuple[str, str]]:
        with self.admin() as conn:
            return conn.execute(
                "SELECT action, actor_sub FROM kh.audit_events WHERE target = %s ORDER BY id", (f"doc:{doc}",)
            ).fetchall()


@pytest.fixture
async def rig(web_settings, web_deps, fresh_db, tmp_path):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        for group in ("all", "mgmt", "hr", "finance"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (group,))
        add_policy(conn, "hr-docs", "hr", "hr")
        add_policy(conn, "fin-docs", "finance", "finance")
        add_policy(conn, "pdf-docs", "hr", "hr")
        conn.execute("UPDATE kh.policies SET content_types = ARRAY['application/pdf','text/markdown']"
                     " WHERE name = 'pdf-docs'")
        conn.execute("INSERT INTO kh.approvers (audience, email) VALUES ('hr', %s), ('finance', %s)",
                     (PERSON, "boss@example.test"))
    pw = tmp_path / "review.pw"
    pw.write_text("unused-with-trust-auth")
    settings = web_settings.model_copy(update={"db_review_password_file": pw})
    assert settings.review_enabled
    pool = make_review_pool(settings)
    await pool.open(wait=True)
    blobs = MemoryBlobStore()
    clients: list[httpx.AsyncClient] = []

    def make(groups=("hr",), approver_groups=("hr",), *, iat: int | None = None, signed_in: bool = True):
        deps, web = web_deps(web_config(groups, approver_groups, False))
        deps.settings = settings
        deps.blobs = blobs
        deps.web = dataclasses.replace(web, settings=settings, review_pool=pool, blobs=blobs)
        headers = {"Cookie": session_cookie(iat=iat)} if signed_in else {}
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=build_app(settings, deps)),
                                   base_url=PUBLIC_URL, headers=headers)
        clients.append(client)
        return client

    try:
        yield Rig(make, fresh_db, blobs)
    finally:
        for client in clients:
            await client.aclose()
        await pool.close()


async def csrf_of(client: httpx.AsyncClient) -> str:
    me = await client.get("/api/v1/me")
    assert me.status_code == 200, me.text
    return me.json()["csrf"]


async def decide(client, rev: str, body: dict[str, Any], *, headers: dict[str, str] | None = None,
                 token: str | None = None, **kw: Any) -> httpx.Response:
    sent = dict(BROWSER if headers is None else headers)
    sent["x-kh-csrf"] = await csrf_of(client) if token is None else token
    return await client.post(f"/api/v1/reviews/{rev}/decision", json=body, headers=sent, **kw)


async def detail(client, rev: str) -> dict[str, Any]:
    resp = await client.get(f"/api/v1/reviews/{rev}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def approve_body(d: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"decision": "approve", "digest": d["digest"], "rendition": None, "authority": "reference",
            "note": "", **extra}


async def test_review_page_requires_sign_in(rig):
    pending = await rig.submit("hr-docs", "hr", b"Secret proposal text", title="Hidden title")
    rev = pending["revision_id"]
    out = rig.client(signed_in=False)
    for resp in (
        await out.get("/api/v1/reviews"),
        await out.get(f"/api/v1/reviews/{rev}"),
        await out.post(f"/api/v1/reviews/{rev}/decision", json={}, headers=BROWSER),
    ):
        assert resp.status_code == 401
        assert resp.json()["error"] == "unauthorized"
        assert "Hidden title" not in resp.text and "Secret proposal" not in resp.text
    # a forged cookie and an Authorization header are no session either
    forged = rig.client(signed_in=False)
    assert (await forged.get("/api/v1/reviews", headers={"cookie": "__Host-kh_session=garbage"})
            ).status_code == 401
    signed = rig.client()
    assert (await signed.get("/api/v1/reviews", headers={"authorization": "Bearer kha_x"})).status_code == 401
    listed = await signed.get("/api/v1/reviews")
    assert listed.status_code == 200 and "Hidden title" in listed.text
    assert listed.headers["cache-control"] == "no-store"


async def test_approver_sees_only_own_groups(rig):
    hr = await rig.submit("hr-docs", "hr", b"hr body", title="HR plan")
    fin = await rig.submit("fin-docs", "finance", b"finance body", title="Finance plan")
    client = rig.client(["hr"], ["hr"])
    listed = (await client.get("/api/v1/reviews")).json()
    assert [i["revision"] for i in listed["items"]] == [hr["revision_id"]]
    row = listed["items"][0]
    assert row["title"] == "HR plan" and row["group"] == "hr" and row["approver_group"] == "hr"
    assert row["policy"] == "hr-docs" and row["number"] == 1 and row["submitter"] == SUBMITTER
    shown = await detail(client, hr["revision_id"])
    assert shown["decisions"] == ["approve", "reject", "changes"] and shown["authorities"][0] == "reference"
    assert shown["digest"] and shown["state"] == "pending"
    other = await client.get(f"/api/v1/reviews/{fin['revision_id']}")
    assert other.status_code == 404 and other.json()["error"] == "not_found"
    assert "finance body" not in other.text
    assert (await client.get(f"/api/v1/reviews/{uuid.uuid4()}")).status_code == 404
    assert (await client.get("/api/v1/reviews/not-a-uuid")).status_code == 400
    # a decision on another group's proposal is a 404 as well, and changes nothing
    d = {"decision": "reject", "digest": "0" * 64, "rendition": None, "authority": None, "note": ""}
    assert (await decide(client, fin["revision_id"], d)).status_code == 404
    assert rig.revision(fin["revision_id"])[0] == "pending"


async def test_oversized_decision_body_is_413(rig):
    pending = await rig.submit("hr-docs", "hr", b"proposal body", title="Plan")
    rev = pending["revision_id"]
    client = rig.client()
    good = approve_body(await detail(client, rev))
    big = await decide(client, rev, {**good, "note": "x" * 20000})
    assert big.status_code == 413 and big.json()["error"] == "too_large"
    assert rig.revision(rev)[0] == "pending"
    assert (await decide(client, rev, good)).status_code == 200


async def test_cross_site_approval_is_refused(rig):
    pending = await rig.submit("hr-docs", "hr", b"proposal body", title="Plan")
    rev = pending["revision_id"]
    client = rig.client()
    good = approve_body(await detail(client, rev))
    token = await csrf_of(client)
    other = await rig.submit("hr-docs", "hr", b"another body", title="Other")
    foreign = "0" * 64
    before = rig.revision(rev), rig.audit(pending["document_id"])
    ok = {"origin": PUBLIC_URL, "sec-fetch-site": "same-origin"}
    attempts = [
        await decide(client, rev, good, headers={"origin": "https://evil.example",
                                                 "sec-fetch-site": "same-origin"}),
        await decide(client, rev, good, headers={"origin": "http://hub.test.example"}),
        await decide(client, rev, good, headers={"origin": "null"}),
        await decide(client, rev, good, headers={"sec-fetch-site": "same-origin"}),
        await decide(client, rev, good, headers={**ok, "sec-fetch-site": "cross-site"}),
        await decide(client, rev, good, headers={**ok, "sec-fetch-site": "same-site"}),
        await decide(client, rev, good, token=""),
        await decide(client, rev, good, token=foreign),
        await decide(client, rev, good, token=token[:-1] + ("0" if token[-1] != "0" else "1")),
        # not JSON
        await client.post(f"/api/v1/reviews/{rev}/decision", data=good, headers={**ok, "x-kh-csrf": token}),
        await client.post(f"/api/v1/reviews/{rev}/decision", content=json.dumps(good),
                          headers={**ok, "x-kh-csrf": token, "content-type": "text/plain"}),
    ]
    for resp in attempts:
        assert resp.status_code == 403 and resp.json()["error"] == "csrf", resp.text
        assert resp.headers["cache-control"] == "no-store"
    # another person's token (same key, other email) does not fit this session
    from knowledge_hub.web.csrf import csrf_token
    from tests.integration.conftest import WEB_KEY
    wrong = csrf_token(WEB_KEY, int(time.time()), "boss@example.test")
    assert (await decide(client, rev, good, token=wrong)).status_code == 403
    assert (rig.revision(rev), rig.audit(pending["document_id"])) == before
    assert rig.revision(other["revision_id"])[0] == "pending"
    # the same request from the application itself goes through
    done = await decide(client, rev, good)
    assert done.status_code == 200, done.text
    assert done.json() == {"state": "published", "revision": rev, "number": 1}


async def test_review_body_shown_as_text(rig):
    first = await rig.submit("hr-docs", "hr", b"line one\nline two\nline three\n", title="Doc", ref="drive:t")
    client = rig.client()
    body = approve_body(await detail(client, first["revision_id"]))
    assert (await decide(client, first["revision_id"], body)).status_code == 200
    evil = "line one\nline <script>alert(1)</script> ‮ two\n<img src=x onerror=alert(1)>\nline three\n"
    second = await rig.submit("hr-docs", "hr", evil.encode(), title="Doc", ref="drive:t",
                              doc_id=first["document_id"])
    resp = await client.get(f"/api/v1/reviews/{second['revision_id']}")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("application/json")
    d = resp.json()
    lines = d["diff"]["lines"]
    assert {ln["kind"] for ln in lines} <= {"context", "add", "del", "hunk"}
    added = [ln["text"] for ln in lines if ln["kind"] == "add"]
    assert any(t.startswith("line <script>alert(1)</script> ⟨U+202E⟩ two") for t in added)
    assert "<img src=x onerror=alert(1)>" in added
    assert [ln["text"] for ln in lines if ln["kind"] == "del"] == ["line two"]
    assert any(ln["kind"] == "context" and ln["text"] == "line one" for ln in lines)
    assert any(ln["kind"] == "hunk" and ln["text"].startswith("@@") for ln in lines)
    assert "‮" not in resp.text.replace("\\u202e", "") and "\\u202e" not in resp.text
    assert d["diff"]["truncated"] is False
    assert all(isinstance(m["changed"], bool) for m in d["meta"])


async def test_reader_without_review_rights(rig):
    pending = await rig.submit("hr-docs", "hr", b"secret hr text", title="HR plan")
    rev = pending["revision_id"]
    reader = rig.client(["hr"], [])
    for resp in (
        await reader.get("/api/v1/reviews"),
        await reader.get(f"/api/v1/reviews/{rev}"),
        await decide(reader, rev, {"decision": "approve", "digest": "0" * 64, "rendition": None,
                                   "authority": None, "note": ""}),
    ):
        assert resp.status_code == 403 and resp.json()["error"] == "forbidden", resp.text
        assert "secret hr text" not in resp.text
    assert rig.revision(rev)[0] == "pending"


async def test_decision_needs_a_recent_sign_in(rig):
    pending = await rig.submit("hr-docs", "hr", b"proposal body", title="Plan")
    rev = pending["revision_id"]
    d = await detail(rig.client(), rev)
    old = rig.client(iat=int(time.time()) - 3700)  # 60 minutes is the limit; reads still work
    assert (await old.get("/api/v1/reviews")).status_code == 200
    resp = await decide(old, rev, approve_body(d))
    assert resp.status_code == 401 and resp.json()["error"] == "reauth", resp.text
    assert rig.revision(rev)[0] == "pending" and len(rig.audit(pending["document_id"])) == 1
    # CSRF is checked before the age: a bad token on an old session is still 403
    assert (await decide(old, rev, approve_body(d), token="0" * 64)).status_code == 403
    fresh = rig.client(iat=int(time.time()) - 3000)
    assert (await decide(fresh, rev, approve_body(d))).status_code == 200


async def test_approval_of_a_changed_proposal(rig):
    first = await rig.submit("hr-docs", "hr", b"v1\n", title="Doc", ref="drive:c")
    client = rig.client()
    old = await detail(client, first["revision_id"])
    # a wrong digest is a changed proposal
    resp = await decide(client, first["revision_id"], approve_body(old, digest="f" * 64))
    assert resp.status_code == 409 and resp.json()["error"] == "proposal_changed"
    assert resp.json()["message"] == (
        "This proposal changed since you opened it. Reload to see the new version."
    )
    # a newer revision of the same document published first makes the older one stale
    newer = await rig.submit("hr-docs", "hr", b"v2\n", title="Doc", ref="drive:c",
                             doc_id=first["document_id"])
    body = approve_body(await detail(client, newer["revision_id"]))
    assert (await decide(client, newer["revision_id"], body)).status_code == 200
    before = rig.audit(first["document_id"])
    stale = await decide(client, first["revision_id"], approve_body(old))
    assert stale.status_code == 409 and stale.json()["error"] == "proposal_changed"
    assert rig.audit(first["document_id"]) == before


async def test_approve_stores_audit_and_checks_authority(rig):
    pending = await rig.submit("hr-docs", "hr", b"body\n", title="Doc")
    rev, doc = pending["revision_id"], pending["document_id"]
    client = rig.client()
    d = await detail(client, rev)
    high = await decide(client, rev, approve_body(d, authority="canonical"))
    assert high.status_code == 400 and high.json() == {"error": "bad_request",
                                                       "message": "authority above the policy maximum"}
    bad = await decide(client, rev, approve_body(d, rendition="nope"))
    assert bad.status_code == 400 and bad.json()["error"] == "bad_request"
    assert (await decide(client, rev, {**approve_body(d), "extra": 1})).status_code == 400
    assert (await decide(client, rev, {"decision": "bogus", "digest": d["digest"]})).status_code == 400
    assert rig.revision(rev)[0] == "pending"
    done = await decide(client, rev, approve_body(d))
    assert done.status_code == 200 and done.json() == {"state": "published", "revision": rev, "number": 1}
    assert rig.audit(doc) == [("submitted", SUBMITTER), ("published", f"u:{PERSON}")]
    assert rig.revision(rev)[:2] == ("published", f"u:{PERSON}")
    assert (await client.get("/api/v1/reviews")).json() == {"items": []}


async def test_reject_and_changes_store_audit(rig):
    client = rig.client()
    one = await rig.submit("hr-docs", "hr", b"no\n", title="One")
    d = await detail(client, one["revision_id"])
    resp = await decide(client, one["revision_id"],
                        {"decision": "reject", "digest": d["digest"], "note": "wrong"})
    assert resp.status_code == 200 and resp.json()["state"] == "rejected"
    assert rig.audit(one["document_id"])[-1] == ("rejected", f"u:{PERSON}")
    assert rig.revision(one["revision_id"]) == ("rejected", f"u:{PERSON}", "wrong")
    two = await rig.submit("hr-docs", "hr", b"almost\n", title="Two")
    d = await detail(client, two["revision_id"])
    resp = await decide(client, two["revision_id"],
                        {"decision": "changes", "digest": d["digest"], "note": "add a date"})
    assert resp.status_code == 200 and resp.json()["state"] == "changes_requested"
    assert rig.audit(two["document_id"])[-1] == ("changes_requested", f"u:{PERSON}")
    assert rig.revision(two["revision_id"]) == ("changes_requested", f"u:{PERSON}", "add a date")
    # a decided proposal cannot be decided again
    again = await decide(client, two["revision_id"], {"decision": "reject", "digest": d["digest"]})
    assert again.status_code in (404, 409)
    assert (await client.get("/api/v1/reviews")).json() == {"items": []}


async def test_detail_carries_only_the_figure_keys(rig):
    figures = {
        "text_integrity": {"by_text": {"markdown": {"replacement_chars": 2, "private_use_chars": 0}},
                           "unreadable_pages": [3]},
        "text_repair": {"symbols": 1, "hyphens": 0, "soft_hyphens": 0},
        "table_structure": {"unclear": 1, "marks": 4, "unclear_pages": [3], "unclear_page_count": 1},
    }
    metrics = {**figures, "converter_document_chars": {"replacement_chars": 0, "private_use_chars": 4},
               "other_metric": {"x": 1}}
    pending = await rig.submit_pdf(b"%PDF-1.7 figs", "Figures", "degraded", metrics=metrics)
    d = await detail(rig.client(), pending["revision_id"])
    assert d["extraction"]["figures"] == {
        **figures, "converter_document_chars": {"replacement_chars": 0, "private_use_chars": 4}}


async def test_accept_degraded_publishes_with_rendition(rig):
    data = b"%PDF-1.7 thin"
    pending = await rig.submit_pdf(data, "Thin text", "degraded")
    rev, doc, rendition = pending["revision_id"], pending["document_id"], pending["rendition"]
    client = rig.client()
    d = await detail(client, rev)
    assert d["decisions"] == ["accept_degraded", "reject", "changes"]
    assert d["extraction"] == {"rendition": rendition, "state": "degraded", "reasons": ["little_text"],
                               "figures": {"text_integrity": {"gate": 1}}}
    body = {"decision": "accept_degraded", "digest": d["digest"], "rendition": rendition,
            "authority": None, "note": ""}
    refused = await decide(client, rev, {**body, "decision": "approve"})
    assert refused.status_code == 400 and refused.json()["message"] == "the extraction is not usable"
    assert (await decide(client, rev, {**body, "rendition": None})).status_code == 400
    assert rig.revision(rev)[0] == "pending"
    done = await decide(client, rev, body)
    assert done.status_code == 200 and done.json()["state"] == "published"
    assert rig.audit(doc)[-1] == ("published", f"u:{PERSON}")
    with rig.admin() as conn:
        accepted = conn.execute(
            "SELECT accepted_by FROM kh.renditions WHERE id = %s", (rendition,)
        ).fetchone()[0]
    assert accepted == PERSON


async def test_approval_waits_for_the_index(rig):
    """Plan 163, 3.7: an approval of a converted text whose index is not built yet publishes nothing,
    asks for the build once and answers index_not_ready; with the build ready the same decision succeeds."""
    data = b"%PDF-1.7 not indexed yet"
    pending = await rig.submit_pdf(data, "Waiting text", "passed", built=False)
    rev, doc, rendition = pending["revision_id"], pending["document_id"], pending["rendition"]
    client = rig.client()
    d = await detail(client, rev)
    body = approve_body(d, rendition=rendition, authority=None)
    for _ in range(2):
        resp = await decide(client, rev, body)
        assert resp.status_code == 409 and resp.headers["retry-after"] == "5"
        assert resp.json() == {"error": "index_not_ready",
                               "message": "The index of this text is being prepared. Try again in a moment."}
        assert rig.revision(rev)[0] == "pending"
    with rig.admin() as conn:
        jobs = conn.execute("SELECT payload FROM kh.index_jobs WHERE kind = 'build_index'").fetchall()
        assert jobs == [({"document_id": doc, "rendition_id": rendition},)]
        count = conn.execute("SELECT count(*) FROM kh.chunks WHERE document_id = %s", (doc,)).fetchone()
        assert count == (0,)
        add_ready_build(conn, doc, rendition, texts=("Waiting text",))
    done = await decide(client, rev, body)
    assert done.status_code == 200 and done.json()["state"] == "published"
    with rig.admin() as conn:
        assert conn.execute("SELECT text, revision_id::text FROM kh.chunks WHERE document_id = %s",
                            (doc,)).fetchall() == [("Waiting text", rev)]
