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
from knowledge_hub.directory.model import Membership
from knowledge_hub.processing import fingerprints
from tests.integration import test_candidate_promotion as cp
from tests.integration.conftest import PERSON, PUBLIC_URL, _Holder, session_cookie, web_config
from tests.support.blobs import MemoryBlobStore
from tests.support.pg import FRESH_DB
from tests.support.processed import add_ready_build, ensure_index_identity, make_upload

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

    def make(groups=("hr",), approver_groups=("hr",), *, iat: int | None = None, signed_in: bool = True,
             holder: Any = None):
        deps, web = web_deps(web_config(groups, approver_groups, False))
        deps.settings = settings
        deps.blobs = blobs
        deps.web = dataclasses.replace(web, settings=settings, review_pool=pool, blobs=blobs,
                                       membership=web.membership if holder is None else holder)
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


# --------------------------------------------------------------------------- candidates (plan 163, 3.8, 3.9)

CANARY = "canary-candidate-text"
CANDIDATE_VALUES = (
    "promote_candidate", "reject_candidate", "rollback", "verify", "override", "accept_native")


class World:
    """A published PDF of ``hr`` whose active text is native, with an enhanced candidate beside it."""

    def __init__(self, rig: Rig, w: dict[str, Any], enh: dict[str, Any]):
        self.rig, self.w, self.enh = rig, w, enh
        self.rev, self.doc, self.digest = w["revision"], w["doc"], w["digest"]

    def ids(self, **kw: Any) -> dict[str, Any]:
        """The body of a decision on the candidate with the ids the page showed."""
        return {"decision": "promote_candidate", "digest": self.digest, "rendition": self.enh["rendition"],
                "build": self.enh["build"], "assessment": self.enh["assessment"], **kw}

    def active(self) -> str:
        with self.rig.admin() as conn:
            return conn.execute("SELECT active_rendition::text FROM kh.documents WHERE id = %s",
                                (self.doc,)).fetchone()[0]

    def promotions(self) -> list[str]:
        with self.rig.admin() as conn:
            return [a for (a,) in conn.execute("SELECT action FROM kh.promotions WHERE document_id = %s"
                                               " ORDER BY created_at", (self.doc,)).fetchall()]


async def candidate_world(rig: Rig, *, findings: list[dict[str, Any]] | None = None,
                          **policy: Any) -> World:
    """``policy``: fields of the policy of the document (verification, promotion, override_approvers);
    ``findings``: the checks of the candidate's assessment (default: every check passes)."""
    with rig.admin() as conn:
        ensure_index_identity(conn)
        fields = dict(promotion="review", provisional="allow") | policy
        cp.policy(conn, "enh-hr", "hr", **fields)
        w = cp.world(conn, rig.cluster, audience="hr")
        rec = cp.add_recognition(conn, w, kind="enhanced", fingerprint="fp-vlm")
        enh = cp.add_text(conn, w, "enh", rec=rec, assess=False)
        for text, body in ((w["native"], "one\ntwo\n"), (enh, f"one\nthree {CANARY}\n")):
            data = body.encode()
            key = f"m/{text['rendition']}"
            await rig.blobs.put_new(key, data, "text/markdown")
            chunks = conn.execute("SELECT chunks_sha256 FROM kh.index_builds WHERE id = %s",
                                  (text["build"],)).fetchone()[0]
            # the derivation names the hash of the Markdown, so it is derived again from the stored text
            text["derivation"] = fingerprints.derivation_id(
                result=text["rec"]["result"], derived_fingerprint="dfp", markdown_hash=sha(data),
                chunks_hash=chunks)
            conn.execute(
                "UPDATE kh.renditions SET derivation_id = %s,"
                " artifacts = jsonb_set(artifacts, '{markdown}', %s::jsonb) WHERE id = %s",
                (text["derivation"], json.dumps({"key": key, "sha256": sha(data)}), text["rendition"]))
        enh["assessment"] = cp.add_assessment(
            conn, enh, compared=w["native_result"], checks=findings,
            outcome="clear" if findings is None else "uncertain")
    return World(rig, w, enh)


async def test_the_approver_sees_the_candidate_and_nobody_else_does(rig):
    cw = await candidate_world(rig)
    client = rig.client()
    d = await detail(client, cw.rev)
    assert d["state"] == "published" and d["hold_reason"] is None and d["index_ready"] is True
    c = d["candidate"]
    assert c["rendition"] == cw.enh["rendition"] and c["origin"] == "enhanced" and c["state"] == "passed"
    assert c["build"] == cw.enh["build"] and c["index_ready"] is True and c["hold_reasons"] == []
    assert c["assessment"]["id"] == cw.enh["assessment"] and c["assessment"]["outcome"] == "clear"
    assert c["assessment"]["open_findings"] == []
    assert c["allowed_decisions"] == ["promote_candidate", "reject_candidate"]
    changes = [(ln["kind"], ln["text"]) for ln in c["differences"]["lines"] if ln["kind"] in ("add", "del")]
    assert changes == [("del", "two"), ("add", f"three {CANARY}")]
    # a member without the approver right, a reader of another group and a signed-out client get no sign of it
    for who in (rig.client(["hr"], []), rig.client(["finance"], []), rig.client(["finance"], ["finance"])):
        for resp in (await who.get(f"/api/v1/reviews/{cw.rev}"), await who.get("/api/v1/reviews")):
            assert CANARY not in resp.text and "candidate" not in resp.text.replace('"items"', "")
    assert (await rig.client(signed_in=False).get(f"/api/v1/reviews/{cw.rev}")).status_code == 401


async def test_promote_candidate_with_the_ids_the_person_saw(rig):
    cw = await candidate_world(rig)
    client = rig.client()
    done = await decide(client, cw.rev, cw.ids())
    assert done.status_code == 200, done.text
    assert done.json() == {"state": "promoted", "revision": cw.rev, "number": 1}
    assert cw.active() == cw.enh["rendition"] and cw.promotions() == ["promote"]
    assert [a for a, _ in rig.audit(cw.doc)][-1:] != ["submitted"]
    # the candidate is now the shown text: no candidate is left beside it
    assert (await detail(client, cw.rev))["candidate"] is None


async def test_a_stale_id_answers_409_and_changes_nothing(rig):
    cw = await candidate_world(rig)
    client = rig.client()
    other = str(uuid.uuid4())
    for kw in ({"digest": "f" * 64}, {"build": other}, {"assessment": other}):
        resp = await decide(client, cw.rev, cw.ids(**kw))
        assert resp.status_code == 409 and resp.json()["error"] == "proposal_changed", (kw, resp.text)
    # the assessment that counts changed after the page was shown: the person's id is stale
    with rig.admin() as conn:
        cp.add_assessment(conn, cw.enh, outcome="uncertain", compared="a-later-native-result",
                          checks=[{"check": "table_header", "version": 1, "outcome": "finding",
                                   "reason": "r", "locators": []}])
    resp = await decide(client, cw.rev, cw.ids())
    assert resp.status_code == 409 and resp.json()["error"] == "proposal_changed"
    assert cw.active() == cw.w["native"]["rendition"] and cw.promotions() == []
    # a malformed id is a bad request, a missing one as well
    assert (await decide(client, cw.rev, cw.ids(build="nope"))).status_code == 400
    assert (await decide(client, cw.rev, cw.ids(build=None))).status_code == 400
    assert (await decide(client, cw.rev, cw.ids(rendition=None))).status_code == 400
    assert cw.promotions() == []


@pytest.mark.parametrize("value", CANDIDATE_VALUES)
async def test_each_candidate_decision_needs_the_csrf_check(rig, value):
    cw = await candidate_world(rig, override_approvers="hr")
    client = rig.client()
    body = cw.ids(decision=value, unmet=["verification_required"], derivation="x",
                  note="a long enough reason")
    token = await csrf_of(client)
    ok = {"origin": PUBLIC_URL, "sec-fetch-site": "same-origin"}
    attempts = [
        await decide(client, cw.rev, body, token=""),
        await decide(client, cw.rev, body, token="0" * 64),
        await decide(client, cw.rev, body, headers={"origin": "https://evil.example",
                                                    "sec-fetch-site": "same-origin"}),
        await decide(client, cw.rev, body, headers={**ok, "sec-fetch-site": "cross-site"}),
        await client.post(f"/api/v1/reviews/{cw.rev}/decision", content=json.dumps(body),
                          headers={**ok, "x-kh-csrf": token, "content-type": "text/plain"}),
    ]
    for resp in attempts:
        assert resp.status_code == 403 and resp.json()["error"] == "csrf", resp.text
    assert cw.active() == cw.w["native"]["rendition"] and cw.promotions() == []


@pytest.mark.parametrize("value", CANDIDATE_VALUES)
async def test_a_member_who_is_no_approver_cannot_decide_on_a_candidate(rig, value):
    cw = await candidate_world(rig, override_approvers="hr")
    reader = rig.client(["hr"], [])
    body = cw.ids(decision=value, unmet=["verification_required"], derivation="x",
                  note="a long enough reason")
    resp = await decide(reader, cw.rev, body)
    assert resp.status_code == 403 and resp.json()["error"] == "forbidden"
    assert CANARY not in resp.text
    # an approver of another group is told nothing either
    other = await decide(rig.client(["finance"], ["finance"]), cw.rev, body)
    assert other.status_code == 404 and cw.promotions() == []
    assert cw.active() == cw.w["native"]["rendition"]


async def test_a_person_who_loses_the_approver_right_between_two_requests(rig):
    """The right is read again on every request, from the present membership and then by the database."""
    cw = await candidate_world(rig)
    holder = _Holder(web_config(["hr"], ["hr"], False))
    client = rig.client(holder=holder)
    shown = await detail(client, cw.rev)
    assert shown["candidate"]["allowed_decisions"][0] == "promote_candidate"
    holder.m = Membership.from_config(web_config(["hr"], [], False))  # the directory dropped the right
    for resp in (await client.get(f"/api/v1/reviews/{cw.rev}"), await client.get("/api/v1/reviews"),
                 await decide(client, cw.rev, cw.ids())):
        assert resp.status_code == 403 and resp.json()["error"] == "forbidden", resp.text
        assert CANARY not in resp.text and cw.enh["rendition"] not in resp.text
    assert cw.active() == cw.w["native"]["rendition"] and cw.promotions() == []
    # with the right back, the same ids promote
    holder.m = Membership.from_config(web_config(["hr"], ["hr"], False))
    assert (await decide(client, cw.rev, cw.ids())).status_code == 200


async def test_the_database_refuses_a_person_the_membership_still_names(rig):
    cw = await candidate_world(rig)
    client = rig.client()
    assert (await client.get(f"/api/v1/reviews/{cw.rev}")).status_code == 200
    with rig.admin() as conn:
        conn.execute("DELETE FROM kh.approvers WHERE audience = 'hr' AND email = %s", (PERSON,))
    for resp in (await client.get(f"/api/v1/reviews/{cw.rev}"), await decide(client, cw.rev, cw.ids())):
        assert resp.status_code == 404 and resp.json()["error"] == "not_found"
        assert CANARY not in resp.text
    assert cw.active() == cw.w["native"]["rendition"] and cw.promotions() == []


async def test_reject_candidate_then_nothing_is_left_to_promote(rig):
    cw = await candidate_world(rig)
    client = rig.client()
    done = await decide(client, cw.rev, cw.ids(decision="reject_candidate", note="wrong table"))
    assert done.status_code == 200 and done.json()["state"] == "rejected"
    assert cw.promotions() == ["reject"] and cw.active() == cw.w["native"]["rendition"]
    assert (await detail(client, cw.rev))["candidate"] is None
    again = await decide(client, cw.rev, cw.ids())
    assert again.status_code in (400, 409)
    assert cw.active() == cw.w["native"]["rendition"]


async def test_roll_back_with_the_ids_the_answer_lists(rig):
    cw = await candidate_world(rig)
    client = rig.client()
    assert (await detail(client, cw.rev))["rollback_targets"] == []  # nothing earlier yet
    assert (await decide(client, cw.rev, cw.ids())).status_code == 200
    d = await detail(client, cw.rev)
    native = cw.w["native"]
    assert d["decisions"] == ["rollback"]
    [target] = d["rollback_targets"]
    assert {k: target[k] for k in ("rendition", "build", "assessment", "origin")} == {
        "rendition": native["rendition"], "build": native["build"], "assessment": None, "origin": "native"}
    assert set(target) == {"rendition", "build", "assessment", "origin", "first_active_at", "hold_reasons"}
    assert target["hold_reasons"] == []
    body = {"decision": "rollback", "digest": cw.digest, "rendition": target["rendition"],
            "build": target["build"], "assessment": target["assessment"], "note": "back"}
    stale = await decide(client, cw.rev, {**body, "build": str(uuid.uuid4())})
    assert stale.status_code == 409 and stale.json()["error"] == "proposal_changed"
    assert cw.active() == cw.enh["rendition"]
    done = await decide(client, cw.rev, body)
    assert done.status_code == 200 and done.json()["state"] == "rolled_back", done.text
    assert cw.active() == native["rendition"] and cw.promotions() == ["promote", "rollback"]
    # the promoted text is now the earlier one
    assert [t["rendition"] for t in (await detail(client, cw.rev))["rollback_targets"]] == [
        cw.enh["rendition"]]


async def test_a_held_earlier_text_is_rolled_back_to_by_an_override_only(rig):
    """Review finding F35: the detail lists the held text with its rules; an ordinary rollback is not offered
    for it, an override with those rules by a permitted person rolls back to it."""
    cw = await candidate_world(rig, override_approvers="hr")
    client = rig.client()
    assert (await decide(client, cw.rev, cw.ids())).status_code == 200  # the enhanced text is promoted
    with rig.admin() as conn:
        conn.execute("UPDATE kh.policies SET verification = 'required' WHERE name = 'enh-hr'")
    d = await detail(client, cw.rev)
    native = cw.w["native"]
    [target] = d["rollback_targets"]
    assert target["rendition"] == native["rendition"] and target["hold_reasons"] == ["verification_required"]
    assert "rollback" not in d["decisions"]
    body = {"decision": "override", "digest": cw.digest, "rendition": target["rendition"],
            "build": target["build"], "assessment": target["assessment"], "unmet": target["hold_reasons"],
            "note": "the enhanced text lost a column"}
    done = await decide(client, cw.rev, body)
    assert done.status_code == 200, done.text
    assert cw.active() == native["rendition"] and cw.promotions()[-1:] == ["override"]


def targets_as(rig, rev: str, *, role: str = "kh_review", sub: str = f"u:{PERSON}", zone: str = "public",
               audiences: str = "hr", kind: str = "reviewer") -> Any:
    with psycopg.connect(rig.cluster.dsn(role, FRESH_DB), autocommit=True) as conn:
        conn.execute(
            "SELECT set_config('kh.audiences', %s, false), set_config('kh.zone', %s, false),"
            " set_config('kh.principal_type', %s, false), set_config('kh.sub', %s, false),"
            " set_config('kh.policy', '', false)", (audiences, zone, kind, sub, ))
        return conn.execute("SELECT kh.rollback_targets(%s)", (rev,)).fetchone()[0]


async def test_rollback_targets_are_answered_to_an_approver_only(rig):
    cw = await candidate_world(rig)
    assert (await decide(rig.client(), cw.rev, cw.ids())).status_code == 200
    native = cw.w["native"]["rendition"]
    got = targets_as(rig, cw.rev)
    assert [t["rendition"] for t in got] == [native]
    # nothing at all (null, as for an unknown revision) for anyone else
    nothing = [
        targets_as(rig, cw.rev, sub="u:boss@example.test"),          # not an approver of the policy
        targets_as(rig, cw.rev, sub="n8n-token:feed"),                # not a person
        targets_as(rig, cw.rev, kind="claude_client"),                # another principal type
        targets_as(rig, str(uuid.uuid4())),                           # unknown revision
    ]
    assert nothing == [None] * len(nothing)
    # a zone that does not serve the group (the same check as the rollback itself)
    with rig.admin() as conn:
        conn.execute("UPDATE kh.groups SET local_only = true WHERE name = 'hr'")
    assert targets_as(rig, cw.rev, zone="public") is None
    assert len(targets_as(rig, cw.rev, zone="local")) == 1
    with rig.admin() as conn:
        conn.execute("UPDATE kh.groups SET local_only = false WHERE name = 'hr'")
    # another database role may not call it
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        targets_as(rig, cw.rev, role="kh_app")
    # a person who lost the right sees nothing
    with rig.admin() as conn:
        conn.execute("DELETE FROM kh.approvers WHERE audience = 'hr' AND email = %s", (PERSON,))
    assert targets_as(rig, cw.rev) is None
    # an administrator's connection without a person is no approver either
    with rig.admin() as conn:
        conn.execute("SELECT set_config('kh.sub', 'admin', false)")
        assert conn.execute("SELECT kh.rollback_targets(%s)", (cw.rev,)).fetchone()[0] is None


async def test_a_text_without_a_fitting_build_is_no_rollback_target(rig):
    cw = await candidate_world(rig)
    assert (await decide(rig.client(), cw.rev, cw.ids())).status_code == 200
    assert len(targets_as(rig, cw.rev)) == 1
    with rig.admin() as conn:
        conn.execute("DELETE FROM kh.index_builds WHERE id = %s", (cw.w["native"]["build"],))
    assert targets_as(rig, cw.rev) == []


async def test_rollback_targets_leave_out_what_a_rollback_would_refuse(rig):
    """A held text is listed with its hold_reasons (only an override rolls back to it); the rest is not."""
    cw = await candidate_world(rig)
    assert (await decide(rig.client(), cw.rev, cw.ids())).status_code == 200
    native = cw.w["native"]
    assert [t["rendition"] for t in targets_as(rig, cw.rev)] == [native["rendition"]]
    with rig.admin() as conn:
        # a text without the figures of the text check
        conn.execute("UPDATE kh.renditions SET quality = quality #- '{metrics,text_integrity}' WHERE id = %s",
                     (native["rendition"],))
        assert targets_as(rig, cw.rev) == []
        conn.execute("UPDATE kh.renditions SET quality = jsonb_set(quality, '{metrics,text_integrity}',"
                     " '{\"gate\": 1}') WHERE id = %s", (native["rendition"],))
        assert len(targets_as(rig, cw.rev)) == 1
        # a text held by a strict rule is listed with the rules an override must name (review finding F35)
        conn.execute("UPDATE kh.policies SET verification = 'required' WHERE name = 'enh-hr'")
        [held] = targets_as(rig, cw.rev)
        assert held["rendition"] == native["rendition"] and held["hold_reasons"] == ["verification_required"]
        conn.execute("UPDATE kh.policies SET verification = 'none' WHERE name = 'enh-hr'")
        assert targets_as(rig, cw.rev)[0]["hold_reasons"] == []
        assert len(targets_as(rig, cw.rev)) == 1
        # a rejected text
        conn.execute("INSERT INTO kh.promotions (document_id, action, to_rendition, sha256, person)"
                     " SELECT %s, 'reject', %s, sha256, 'x@example.test' FROM kh.renditions WHERE id = %s",
                     (cw.doc, native["rendition"], native["rendition"]))
    assert targets_as(rig, cw.rev) == []
    # a withdrawn document and a revision that is not the published one list nothing
    with rig.admin() as conn:
        conn.execute("UPDATE kh.documents SET state = 'withdrawn' WHERE id = %s", (cw.doc,))
    assert targets_as(rig, cw.rev) is None


async def test_a_held_text_answers_409_with_the_reason_and_verify_opens_it(rig):
    cw = await candidate_world(rig, verification="required")
    client = rig.client()
    d = await detail(client, cw.rev)
    assert d["hold_reason"] == "verification_required"
    assert d["candidate"]["hold_reasons"] == ["verification_required"]
    assert d["candidate"]["allowed_decisions"] == ["verify", "reject_candidate"]
    held = await decide(client, cw.rev, cw.ids())
    assert held.status_code == 409 and held.json()["error"] == "publication_held", held.text
    assert held.json()["reason"] == "verification_required" and "compare" in held.json()["message"]
    # review finding F9: the answer is one of the contract's error answers, reason fields included
    from knowledge_hub.api.models import ErrorAnswer

    assert ErrorAnswer.model_validate(held.json()).reasons == ["verification_required"]
    assert cw.active() == cw.w["native"]["rendition"]
    verify = cw.ids(decision="verify", derivation=cw.enh["derivation"], accepted_findings=[],
                    note="compared with the original")
    assert (await decide(client, cw.rev, {**verify, "derivation": None})).status_code == 400
    ok = await decide(client, cw.rev, verify)
    assert ok.status_code == 200 and ok.json()["state"] == "verified", ok.text
    assert (await decide(client, cw.rev, cw.ids())).status_code == 200
    assert cw.active() == cw.enh["rendition"]


async def test_an_open_finding_must_be_accepted_one_by_one(rig):
    cw = await candidate_world(rig, verification="required", findings=[
        {"check": "table_header", "version": 1, "outcome": "finding", "reason": "header_is_data",
         "locators": [{"page": 2, "box": [1, 2, 3, 4], "reason": "header_is_data"}]}])
    client = rig.client()
    c = (await detail(client, cw.rev))["candidate"]
    assert c["assessment"]["outcome"] == "uncertain"
    assert c["assessment"]["open_findings"] == [{"check": "table_header", "reason": "header_is_data",
                                                 "page": 2, "box": [1.0, 2.0, 3.0, 4.0]}]
    body = {"decision": "verify", "digest": cw.digest, "rendition": c["rendition"], "build": c["build"],
            "assessment": c["assessment"]["id"], "derivation": c["derivation"], "note": "compared"}
    refused = await decide(client, cw.rev, {**body, "accepted_findings": []})
    assert refused.status_code == 409 and refused.json()["error"] == "proposal_changed"
    ok = await decide(client, cw.rev, {**body, "accepted_findings": c["assessment"]["open_findings"]})
    assert ok.status_code == 200 and ok.json()["state"] == "verified", ok.text


async def test_override_is_refused_for_a_person_who_may_not_and_publishes_for_one_who_may(rig):
    cw = await candidate_world(rig, verification="required")  # no override_approvers
    client = rig.client()
    body = cw.ids(decision="override", unmet=["verification_required"], note="the director asked for it")
    refused = await decide(client, cw.rev, body)
    assert refused.status_code == 403 and refused.json() == {
        "error": "override_refused", "message": "You may not set the rule of this policy aside."}
    assert "override" not in (await detail(client, cw.rev))["candidate"]["allowed_decisions"]
    assert cw.active() == cw.w["native"]["rendition"] and cw.promotions() == []
    with rig.admin() as conn:
        conn.execute("UPDATE kh.policies SET override_approvers = 'hr' WHERE name = 'enh-hr'")
    assert (await detail(client, cw.rev))["candidate"]["allowed_decisions"] == [
        "verify", "override", "reject_candidate"]
    assert (await decide(client, cw.rev, {**body, "note": "short"})).status_code == 400
    assert (await decide(client, cw.rev, {**body, "unmet": []})).status_code == 400
    done = await decide(client, cw.rev, body)
    assert done.status_code == 200 and done.json()["state"] == "overridden", done.text
    assert cw.active() == cw.enh["rendition"] and cw.promotions()[-1:] == ["override"]


async def test_accept_native_ends_a_provisional_text(rig):
    cw = await candidate_world(rig, override_approvers="hr")
    client = rig.client()
    d = await detail(client, cw.rev)
    assert d["decisions"] == ["accept_native"]
    body = {"decision": "accept_native", "digest": cw.digest, "rendition": d["extraction"]["rendition"],
            "note": "the enhancement will not come"}
    assert (await decide(client, cw.rev, {**body, "note": "no"})).status_code == 400
    assert (await decide(rig.client(["hr"], []), cw.rev, body)).status_code == 403
    done = await decide(client, cw.rev, body)
    assert done.status_code == 200 and done.json()["state"] == "accepted_native", done.text
    assert cw.promotions() == ["accept_native"]
    assert (await detail(client, cw.rev))["decisions"] == []


async def test_a_held_approval_of_a_pending_text_is_409_not_500(rig):
    with rig.admin() as conn:
        conn.execute("UPDATE kh.policies SET verification = 'required' WHERE name = 'pdf-docs'")
    pending = await rig.submit_pdf(b"%PDF-1.7 held", "Held text", "passed")
    rev, rendition = pending["revision_id"], pending["rendition"]
    client = rig.client()
    d = await detail(client, rev)
    assert d["hold_reason"] == "verification_required" and "approve" not in d["decisions"]
    assert d["decisions"] == ["reject", "changes", "verify"] and d["index_ready"] is True
    held = await decide(client, rev, approve_body(d, rendition=rendition, authority=None))
    assert held.status_code == 409 and held.json()["error"] == "publication_held", held.text
    assert held.json()["reasons"] == ["verification_required"]
    assert rig.revision(rev)[0] == "pending"
