"""Decisions on the review page (plan 109, 3.9): approve, reject, request changes, and the POST rules.

Uses the stack of ``test_review_page.py``: ``ann`` approves ``sales``, ``carl`` approves ``hr``. Every POST
is sent like a browser on the hub's own page would: ``Origin`` of ``KH_PUBLIC_URL``,
``Sec-Fetch-Site: same-origin``, a form body with the ``csrf`` and ``digest`` read from the detail page.
"""

from __future__ import annotations

import re
import time
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from knowledge_hub.review.actions import STALE, logout_token, public_origin
from knowledge_hub.review.auth import SECURITY_HEADERS, SESSION_COOKIE, Reviewer, csrf_token
from knowledge_hub.websession import Signer
from tests.integration.test_review_page import (  # noqa: F401  (stack is a fixture)
    ANN,
    CARL,
    PUBLIC_URL,
    ReviewStack,
    stack,
)

pytestmark = pytest.mark.integration

KEY = b"r" * 48  # the review key the stack writes
BROWSER = {"origin": PUBLIC_URL, "sec-fetch-site": "same-origin"}


async def form_of(st: ReviewStack, rev: str) -> dict[str, str]:
    page = await st.hub.get(f"/review/{rev}")
    assert page.status_code == 200, page.text
    decision = page.text[page.text.index('<form class="decision"'):]
    digest = re.search(r'name="digest" value="([0-9a-f]+)"', decision)
    csrf = re.search(r'name="csrf" value="([0-9a-f]{64})"', decision)
    assert digest and csrf
    return {"digest": digest.group(1), "csrf": csrf.group(1)}


async def processed_form(st: ReviewStack, rev: str) -> dict[str, str]:
    fields = await form_of(st, rev)
    page = await st.hub.get(f"/review/{rev}")
    fields["rendition"] = re.search(r'name="rendition" value="([0-9a-f-]+)"', page.text).group(1)
    return fields


async def decide(st: ReviewStack, rev: str, fields: dict[str, str], headers: dict[str, str] | None = None,
                 **kw: Any):
    return await st.hub.post(f"/review/{rev}/decision", data=fields,
                             headers=BROWSER if headers is None else headers, **kw)


def revision(st: ReviewStack, rev: str) -> dict[str, Any]:
    with st.admin() as conn:
        cur = conn.execute(
            "SELECT r.state, r.decided_by, r.decision_note, r.authority, r.published_authority,"
            " d.state, d.published_revision::text, d.authority"
            " FROM kh.document_revisions r JOIN kh.documents d ON d.id = r.document_id WHERE r.id = %s",
            (rev,),
        )
        row = cur.fetchone()
    keys = ("state", "decided_by", "note", "authority", "published_authority", "doc_state",
            "doc_published", "doc_authority")
    return dict(zip(keys, row, strict=True))


def audit(st: ReviewStack, doc: str) -> list[tuple[str, str, Any]]:
    with st.admin() as conn:
        return conn.execute(
            "SELECT action, actor_sub, detail FROM kh.audit_events WHERE target = %s ORDER BY id",
            (f"doc:{doc}",),
        ).fetchall()


def jobs(st: ReviewStack, rev: str) -> int:
    with st.admin() as conn:
        return conn.execute(
            "SELECT count(*) FROM kh.index_jobs WHERE kind = 'index_document'"
            " AND payload ->> 'revision_id' = %s", (rev,),
        ).fetchone()[0]


def session_iat(st: ReviewStack) -> int:
    data = Signer(KEY).verify("review-session", st.hub.cookies[SESSION_COOKIE], time.time())
    assert data is not None
    return int(data["iat"])


def test_public_origin():
    assert public_origin("https://hub.test.example") == "https://hub.test.example"
    assert public_origin("https://Hub.Test.Example:443/") == "https://hub.test.example"
    assert public_origin("https://hub.test.example:8443/x") == "https://hub.test.example:8443"


async def test_cross_site_approval_refused(stack):  # noqa: F811
    pending = await stack.submit("sales-docs", "sales", b"proposal body", title="Plan")
    other = await stack.submit("sales-docs", "sales", b"another body", title="Other")
    rev = pending["revision_id"]
    assert (await stack.sign_in(ANN)).status_code == 200
    good = {**await form_of(stack, rev), "decision": "approve", "authority": "reference", "note": ""}
    other_form = await form_of(stack, other["revision_id"])
    before = revision(stack, rev), audit(stack, pending["document_id"])

    refused = [
        # wrong or missing Origin
        await decide(stack, rev, good, {"origin": "https://evil.example", "sec-fetch-site": "same-origin"}),
        await decide(stack, rev, good, {"origin": "http://hub.test.example"}),
        await decide(stack, rev, good, {"origin": "null"}),
        await decide(stack, rev, good, {"sec-fetch-site": "same-origin"}),
        # wrong Sec-Fetch-Site
        await decide(stack, rev, good, {"origin": PUBLIC_URL, "sec-fetch-site": "cross-site"}),
        await decide(stack, rev, good, {"origin": PUBLIC_URL, "sec-fetch-site": "same-site"}),
        await decide(stack, rev, good, {"origin": PUBLIC_URL, "sec-fetch-site": "none"}),
        # wrong csrf: absent, garbage, another revision's, another digest's
        await decide(stack, rev, {**good, "csrf": ""}),
        await decide(stack, rev, {k: v for k, v in good.items() if k != "csrf"}),
        await decide(stack, rev, {**good, "csrf": "0" * 64}),
        await decide(stack, rev, {**good, "csrf": other_form["csrf"]}),
        await decide(stack, rev, {**good, "digest": other_form["digest"]}),
        # not a form post
        await stack.hub.post(f"/review/{rev}/decision", json=good, headers=BROWSER),
        await stack.hub.post(f"/review/{rev}/decision", files={"x": b"y"}, data=good, headers=BROWSER),
        # duplicated or unknown fields
        await stack.hub.post(f"/review/{rev}/decision", headers={**BROWSER, "content-type":
                             "application/x-www-form-urlencoded"},
                             content=f"csrf={good['csrf']}&digest={good['digest']}&decision=approve"
                                     "&decision=reject"),
        await decide(stack, rev, {**good, "extra": "1"}),
    ]
    # a csrf valid for a session that is not sent: no session, no decision
    cookies = dict(stack.hub.cookies)
    stack.hub.cookies.clear()
    refused.append(await decide(stack, rev, good))
    for name, value in cookies.items():
        stack.hub.cookies.set(name, value)

    for resp in refused:
        assert resp.status_code == 403, (resp.request.headers, resp.text)
        assert resp.content == b""
        for name, value in SECURITY_HEADERS.items():
            assert resp.headers.get(name) == value
    assert (revision(stack, rev), audit(stack, pending["document_id"])) == before
    assert revision(stack, rev)["state"] == "pending" and jobs(stack, rev) == 0

    # an approver of another group with a valid token of their own: 404 like a missing revision
    assert (await stack.sign_in(CARL)).status_code == 200
    token = csrf_token(KEY, session_iat(stack), CARL, rev, good["digest"])
    foreign = await decide(stack, rev, {**good, "csrf": token})
    assert foreign.status_code == 404 and "Plan" not in foreign.text and "proposal body" not in foreign.text
    assert revision(stack, rev)["state"] == "pending"

    # the same request from the hub's page goes through (Sec-Fetch-Site may be absent)
    assert (await stack.sign_in(ANN)).status_code == 200
    good = {**await form_of(stack, rev), "decision": "approve", "authority": "reference", "note": ""}
    done = await decide(stack, rev, good, {"origin": PUBLIC_URL})
    assert done.status_code == 200, done.text
    assert revision(stack, rev)["state"] == "published"


async def test_approve_publishes(stack):  # noqa: F811
    pending = await stack.submit("sales-docs", "sales", b"the first text", title="Handbook")
    rev, doc = pending["revision_id"], pending["document_id"]
    assert pending["state"] == "pending"
    assert (await stack.sign_in(ANN)).status_code == 200
    fields = {**await form_of(stack, rev), "decision": "approve", "authority": "reference", "note": "ok"}
    resp = await decide(stack, rev, fields)
    assert resp.status_code == 200, resp.text
    assert "Published" in resp.text and "reference" in resp.text
    for name, value in SECURITY_HEADERS.items():
        assert resp.headers.get(name) == value
    row = revision(stack, rev)
    assert row["state"] == "published" and row["decided_by"] == f"u:{ANN}"
    assert row["doc_state"] == "published" and row["doc_published"] == rev
    assert row["doc_authority"] == "reference"
    assert jobs(stack, rev) == 1
    events = audit(stack, doc)
    assert [e[0] for e in events] == ["submitted", "published"]
    assert events[-1][1] == f"u:{ANN}"
    assert events[-1][2]["approver"] == f"u:{ANN}" and events[-1][2]["submitter"] == "n8n-token:feed"
    # gone from the list; a second post of the same form changes nothing
    assert rev not in (await stack.hub.get("/review")).text
    again = await decide(stack, rev, fields)
    assert again.status_code == 409 and len(audit(stack, doc)) == 2

    # an authority above the policy's maximum is refused and nothing changes
    second = await stack.submit("sales-docs", "sales", b"the second text", title="Handbook",
                                ref=f"drive:{rev}", doc_id=doc)
    assert second["state"] == "pending"
    high = {**await form_of(stack, second["revision_id"]), "decision": "approve",
            "authority": "authoritative", "note": ""}
    refused = await decide(stack, second["revision_id"], high)
    assert refused.status_code == 400
    assert revision(stack, second["revision_id"])["state"] == "pending"
    assert revision(stack, rev)["doc_published"] == rev


async def test_reject(stack):  # noqa: F811
    pending = await stack.submit("sales-docs", "sales", b"not good", title="Draft")
    rev, doc = pending["revision_id"], pending["document_id"]
    assert (await stack.sign_in(ANN)).status_code == 200
    fields = {**await form_of(stack, rev), "decision": "reject", "authority": "", "note": "<b>no</b>"}
    resp = await decide(stack, rev, fields)
    assert resp.status_code == 200, resp.text
    assert "Rejected" in resp.text
    row = revision(stack, rev)
    assert row["state"] == "rejected" and row["decided_by"] == f"u:{ANN}" and row["note"] == "<b>no</b>"
    assert row["doc_state"] == "draft" and row["doc_published"] is None
    assert jobs(stack, rev) == 0
    assert [e[0] for e in audit(stack, doc)] == ["submitted", "rejected"]
    shown = await stack.hub.get(f"/review/{rev}")
    assert "This proposal is rejected; nothing to decide." in shown.text


async def test_request_changes(stack):  # noqa: F811
    pending = await stack.submit("sales-docs", "sales", b"almost", title="Policy")
    rev, doc = pending["revision_id"], pending["document_id"]
    assert (await stack.sign_in(ANN)).status_code == 200
    form = await form_of(stack, rev)
    bad = await decide(stack, rev, {**form, "decision": "maybe", "authority": "", "note": ""})
    assert bad.status_code == 400 and revision(stack, rev)["state"] == "pending"
    long = await decide(stack, rev, {**form, "decision": "changes", "authority": "", "note": "x" * 2001})
    assert long.status_code == 400 and revision(stack, rev)["state"] == "pending"
    resp = await decide(stack, rev, {**form, "decision": "changes", "authority": "", "note": "add a date"})
    assert resp.status_code == 200, resp.text
    assert "Changes requested" in resp.text
    row = revision(stack, rev)
    assert row["state"] == "changes_requested" and row["note"] == "add a date"
    assert row["doc_state"] == "draft"
    assert [e[0] for e in audit(stack, doc)] == ["submitted", "changes_requested"]
    assert rev not in (await stack.hub.get("/review")).text


async def test_stale_digest_reloads(stack):  # noqa: F811
    first = await stack.submit("careful", "sales", b"v1\n", ref="drive:s", title="Doc")
    assert first["state"] == "published"
    doc = first["document_id"]
    older = await stack.submit("careful", "sales", b"v2\n", ref="drive:s", title="Doc", doc_id=doc)
    newer = await stack.submit("careful", "sales", b"v3\n", ref="drive:s", title="Doc", doc_id=doc)
    assert older["state"] == newer["state"] == "pending"
    assert (await stack.sign_in(ANN)).status_code == 200
    old_form = {**await form_of(stack, older["revision_id"]), "decision": "approve", "authority": "",
                "note": ""}
    new_form = {**await form_of(stack, newer["revision_id"]), "decision": "approve", "authority": "",
                "note": ""}

    # a digest that is not the revision's (the csrf matches it): the proposal does not match, nothing changes
    wrong = "f" * 64
    token = csrf_token(KEY, session_iat(stack), ANN, older["revision_id"], wrong)
    resp = await decide(stack, older["revision_id"], {**old_form, "digest": wrong, "csrf": token})
    assert resp.status_code == 409 and STALE in resp.text
    assert revision(stack, older["revision_id"])["state"] == "pending"

    # the newer one is published first; the page opened earlier for the older one is now stale
    assert (await decide(stack, newer["revision_id"], new_form)).status_code == 200
    before = audit(stack, doc)
    resp = await decide(stack, older["revision_id"], old_form)
    assert resp.status_code == 409
    assert STALE in resp.text
    assert f'href="/review/{older["revision_id"]}"' in resp.text  # the way back to reload the proposal
    row = revision(stack, older["revision_id"])
    assert row["state"] == "stale" and row["doc_published"] == newer["revision_id"]
    assert audit(stack, doc) == before and jobs(stack, older["revision_id"]) == 0
    # reloading shows the proposal without a decision form
    reloaded = await stack.hub.get(f"/review/{older['revision_id']}")
    assert reloaded.status_code == 200
    assert "This proposal is stale; nothing to decide." in reloaded.text
    assert 'class="decision"' not in reloaded.text


async def test_logout(stack):  # noqa: F811
    assert (await stack.sign_in(ANN)).status_code == 200
    iat = session_iat(stack)
    token = csrf_token(KEY, iat, ANN, "logout", "")
    # the POST rules apply: a cross-site sign-out is refused and the session stays
    for headers, fields in (
        ({"origin": "https://evil.example"}, {"csrf": token}),
        ({"origin": PUBLIC_URL, "sec-fetch-site": "cross-site"}, {"csrf": token}),
        (BROWSER, {"csrf": "0" * 64}),
        (BROWSER, {}),
    ):
        resp = await stack.hub.post("/review/logout", data=fields, headers=headers)
        assert resp.status_code == 403 and resp.content == b""
    assert (await stack.hub.get("/review")).status_code == 200

    who = Reviewer(ANN, iat, frozenset({"sales"}), frozenset({"sales"}))
    assert logout_token(SimpleNamespace(key=KEY), who) == token
    # every signed-in page carries the sign-out form with that token; posting it signs out
    pending = await stack.submit("sales-docs", "sales", b"body", title="Plan")
    form = re.compile(
        r'<form class="logout" method="post" action="/review/logout">'
        r'<input type="hidden" name="csrf" value="([0-9a-f]{64})">'
    )
    pages = [await stack.hub.get("/review"), await stack.hub.get(f"/review/{pending['revision_id']}"),
             await stack.hub.get(f"/review/{uuid.uuid4()}")]
    rev_form = await form_of(stack, pending["revision_id"])
    pages.append(await decide(stack, pending["revision_id"], {**rev_form, "decision": "maybe"}))
    for page in pages:
        found = form.search(page.text)
        assert found and found.group(1) == token, page.request.url
    resp = await stack.hub.post("/review/logout", data={"csrf": form.search(pages[0].text).group(1)},
                                headers=BROWSER)
    assert resp.status_code == 200 and "Signed out" in resp.text
    cleared = next(c for c in resp.headers.get_list("set-cookie") if c.startswith(f"{SESSION_COOKIE}="))
    assert "max-age=0" in cleared.lower() and "secure" in cleared.lower() and "path=/" in cleared.lower()
    for name, value in SECURITY_HEADERS.items():
        assert resp.headers.get(name) == value
    after = await stack.hub.get("/review")
    assert after.status_code in (302, 303) and after.headers["location"] == "/review/login"
    assert not form.search(resp.text)  # the signed-out page offers no sign-out


async def test_approve_processed_revision_passes_rendition(stack):  # noqa: F811
    data = b"%PDF-1.7 good"
    pending = await stack.submit_pdf(data, title="Good")
    rev, doc = pending["revision_id"], pending["document_id"]
    rendition = await stack.add_rendition(pending, data, "Good text")
    assert (await stack.sign_in(ANN)).status_code == 200
    form = await processed_form(stack, rev)
    assert form["rendition"] == rendition
    resp = await decide(stack, rev, {**form, "decision": "approve", "authority": "", "note": ""})
    assert resp.status_code == 200, resp.text
    assert "Published" in resp.text
    assert revision(stack, rev)["state"] == "published"
    with stack.admin() as conn:
        active = conn.execute("SELECT active_rendition::text FROM kh.documents WHERE id = %s",
                              (doc,)).fetchone()[0]
        accepted = conn.execute("SELECT accepted_by FROM kh.renditions WHERE id = %s",
                                (rendition,)).fetchone()[0]
    assert active == rendition and accepted is None


async def test_accept_degraded_publishes_with_rendition(stack):  # noqa: F811
    data = b"%PDF-1.7 thin"
    pending = await stack.submit_pdf(data, title="Thin")
    rev = pending["revision_id"]
    rendition = await stack.add_rendition(pending, data, "Thin text", "degraded", ["little_text"])
    assert (await stack.sign_in(ANN)).status_code == 200
    form = await processed_form(stack, rev)
    # plain approve of a degraded extraction is refused by the database
    refused = await decide(stack, rev, {**form, "decision": "approve", "authority": "", "note": ""})
    assert refused.status_code == 409 and "The extraction is not usable." in refused.text
    assert revision(stack, rev)["state"] == "pending"
    resp = await decide(stack, rev, {**form, "decision": "accept_degraded", "authority": "", "note": ""})
    assert resp.status_code == 200, resp.text
    assert revision(stack, rev)["state"] == "published"
    with stack.admin() as conn:
        accepted = conn.execute("SELECT accepted_by FROM kh.renditions WHERE id = %s",
                                (rendition,)).fetchone()[0]
    assert accepted == ANN


async def test_unusable_extraction_message(stack):  # noqa: F811
    data = b"%PDF-1.7 bad"
    pending = await stack.submit_pdf(data, title="Bad")
    rev = pending["revision_id"]
    await stack.add_rendition(pending, data, "", "failed", ["corrupt"])
    assert (await stack.sign_in(ANN)).status_code == 200
    form = await processed_form(stack, rev)
    resp = await decide(stack, rev, {**form, "decision": "approve", "authority": "", "note": ""})
    assert resp.status_code == 409 and "The extraction is not usable." in resp.text
    assert revision(stack, rev)["state"] == "pending"
    # a decision on a native revision cannot be accept_degraded
    native = await stack.submit("sales-docs", "sales", b"plain", title="Plain")
    nform = await form_of(stack, native["revision_id"])
    bad = await decide(stack, native["revision_id"],
                       {**nform, "rendition": "", "decision": "accept_degraded", "authority": "", "note": ""})
    assert bad.status_code == 400
