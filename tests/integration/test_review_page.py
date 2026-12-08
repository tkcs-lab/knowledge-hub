"""The review page over the migrated database, the fake IdP and the real app (plan 109, 3.9 and 3.14).

The app is built by ``build_deps``/``build_app`` with the review page on. ``ann`` approves the group
``sales``, ``carl`` approves ``hr`` (and ``all``, which has no policy); ``bob`` is a member of ``sales``
and approves nothing. Revisions are submitted through ``kh.submit_revision`` as a hub key, their bodies
stored in a memory blob store.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import uuid
from typing import Any

import httpx
import psycopg
import pytest

from knowledge_hub.app import build_app
from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.deps import build_deps, close_deps
from knowledge_hub.review.auth import SECURITY_HEADERS, SESSION_COOKIE
from tests.support.blobs import MemoryBlobStore
from tests.support.fake_idp import make_fake_idp
from tests.support.pg import FRESH_DB
from tests.support.processed import make_upload

pytestmark = pytest.mark.integration

PUBLIC_HOST = "hub.test.example"
PUBLIC_URL = f"https://{PUBLIC_HOST}"
ISSUER = "https://idp.test.example"
CLIENT_ID = "kh-hub"
CLIENT_SECRET = "idp-secret"
ANN = "ann@example.test"
BOB = "bob@example.test"
CARL = "carl@example.test"


def review_config() -> KhConfig:
    return KhConfig(
        people={"ann": ANN, "bob": BOB, "carl": CARL},
        groups={
            "all": GroupConfig(members=["ann", "bob", "carl"], approvers=["carl"]),
            "sales": GroupConfig(members=["ann", "bob"], approvers=["ann"]),
            "hr": GroupConfig(members=["carl"], approvers=["carl"]),
        },
    )


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class ReviewStack:
    def __init__(self, hub: httpx.AsyncClient, idp: httpx.AsyncClient, idp_state: Any, cluster: Any,
                 blobs: MemoryBlobStore) -> None:
        self.hub, self.idp, self.idp_state, self.cluster, self.blobs = hub, idp, idp_state, cluster, blobs

    def admin(self) -> psycopg.Connection:
        return psycopg.connect(self.cluster.admin_dsn(FRESH_DB), autocommit=True)

    async def submit(self, policy: str, audience: str, body: bytes, *, ref: str = "", title: str = "Spec",
                     doc_id: str | None = None) -> dict[str, Any]:
        """One revision through kh.submit_revision as a hub key bound to ``policy``."""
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
                " set_config('kh.sub', 'n8n-token:feed', false), set_config('kh.policy', %s, false)",
                (audience, policy),
            )
            return conn.execute("SELECT kh.submit_revision(%s::jsonb, %s::jsonb)",
                                (json.dumps(doc), json.dumps(rev))).fetchone()[0]

    async def submit_pdf(self, data: bytes, *, ref: str = "", title: str = "Scan") -> dict[str, Any]:
        """A pending PDF revision of ``sales`` (policy ``pdf-docs``) submitted from an upload."""
        sub = "n8n-token:feed"
        with self.admin() as conn:
            upload = make_upload(conn, key_sub=sub, policy="pdf-docs", audience="sales",
                                 content_type="application/pdf", data=data)
        rev_id, doc_id = str(uuid.uuid4()), str(uuid.uuid4())
        rev = dict(id=rev_id, policy="pdf-docs", upload=str(upload), blob_key="", sha256=sha(data),
                   size=len(data), content_type="application/pdf", title=title, labels=[],
                   review_by="2027-01-01", supersedes=[], derived_from=[], authority="",
                   source_revision="r1", source_url="", summary="")
        doc = {"id": doc_id, "source": "drive", "source_ref": ref or f"drive:{rev_id}"}
        with psycopg.connect(self.cluster.dsn("kh_app", FRESH_DB), autocommit=True) as conn:
            conn.execute(
                "SELECT set_config('kh.audiences', 'sales', false),"
                " set_config('kh.principal_type', 'n8n_workflow', false),"
                " set_config('kh.sub', %s, false), set_config('kh.policy', 'pdf-docs', false)", (sub,))
            return conn.execute("SELECT kh.submit_revision(%s::jsonb, %s::jsonb)",
                                (json.dumps(doc), json.dumps(rev))).fetchone()[0]

    async def add_rendition(self, pending: dict[str, Any], data: bytes, markdown: str, state: str = "passed",
                            reasons: list[str] | None = None) -> str:
        """A finished rendition of the PDF ``data`` of ``pending`` with ``markdown`` as its extracted text."""
        rid = str(uuid.uuid4())
        text = markdown.encode()
        key = f"derived/{pending['document_id']}/{rid}/document.md"
        await self.blobs.put_new(key, text, "text/markdown")
        art = {"markdown": {"key": key, "sha256": sha(text), "size": len(text)}} if markdown else {}
        with self.admin() as conn:
            conn.execute(
                "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, quality,"
                " artifacts) VALUES (%s, %s, %s, %s, 'docling', %s, %s, %s)",
                (rid, pending["document_id"], sha(data), uuid.uuid4().hex, state,
                 json.dumps({"reasons": reasons or [], "metrics": {}}), json.dumps(art)))
        return rid

    async def sign_in(self, email: str) -> httpx.Response:
        """/review/login, the fake IdP as ``email``, /review/callback; the session cookie stays in ``hub``."""
        self.hub.cookies.clear()
        login = await self.hub.get("/review/login")
        assert login.status_code == 302, login.text
        self.idp_state.claims["email"] = email
        at_idp = await self.idp.get(login.headers["location"])
        assert at_idp.status_code == 302, at_idp.text
        target = at_idp.headers["location"]
        assert target.startswith(f"{PUBLIC_URL}/review/callback?")
        return await self.hub.get(target)


def add_policy(conn: psycopg.Connection, name: str, audience: str, approver_group: str) -> None:
    row = dict(name=name, audience=audience, kind="document", sources=["drive"], scope=[],
               content_types=["text/markdown"], authority="unverified", max_authority="reference",
               labels=[], operations=["create", "update", "withdraw"], publish="approval",
               on_update="approval", reduced_authority=None, on_source_delete="withdraw",
               approver_group=approver_group)
    cols = list(row)
    conn.execute(f"INSERT INTO kh.policies ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
                 list(row.values()))


@pytest.fixture
async def stack(db_settings, fresh_db, tmp_path):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.groups (name) VALUES ('sales'), ('hr')"
                     " ON CONFLICT DO NOTHING")
        add_policy(conn, "sales-docs", "sales", "sales")
        add_policy(conn, "hr-docs", "hr", "hr")
        add_policy(conn, "careful", "sales", "sales")
        add_policy(conn, "pdf-docs", "sales", "sales")
        conn.execute("UPDATE kh.policies SET content_types = ARRAY['application/pdf','text/markdown']"
                     " WHERE name = 'pdf-docs'")
        conn.execute("UPDATE kh.policies SET publish = 'auto' WHERE name = 'careful'")
        conn.execute("INSERT INTO kh.approvers (audience, email) VALUES ('sales', %s), ('hr', %s)",
                     (ANN, CARL))
    secret = tmp_path / "oidc.secret"
    secret.write_text(CLIENT_SECRET)
    review_key = tmp_path / "review.key"
    review_key.write_bytes(b"r" * 48)
    review_pw = tmp_path / "review.pw"
    review_pw.write_text("unused-with-trust-auth")
    cursor_key = tmp_path / "cursor.key"
    cursor_key.write_bytes(b"k" * 32)
    settings = db_settings.model_copy(update={
        "env": "test", "allowed_hosts": PUBLIC_HOST, "embed_provider": "fake", "cursor_key_file": cursor_key,
        "public_url": PUBLIC_URL, "oidc_issuer": ISSUER, "oidc_client_id": CLIENT_ID,
        "oidc_client_secret_file": secret, "oidc_allowed_domains": "example.test",
        "review_key_file": review_key, "db_review_password_file": review_pw,
    })
    assert settings.review_enabled
    idp_app = make_fake_idp(ISSUER, CLIENT_ID, CLIENT_SECRET)
    idp = httpx.AsyncClient(transport=httpx.ASGITransport(app=idp_app))
    deps = await build_deps(settings, review_config(), upstream_http=idp)
    blobs = MemoryBlobStore()
    deps.blobs = blobs
    deps.oauth["review"].blobs = blobs
    app = build_app(settings, deps)
    inner = getattr(app, "app", app)
    started, stop = asyncio.Event(), asyncio.Event()

    async def lifespan() -> None:
        async with inner.router.lifespan_context(inner):
            started.set()
            await stop.wait()

    task = asyncio.create_task(lifespan())
    await asyncio.wait_for(started.wait(), 10)
    hub = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=PUBLIC_URL)
    try:
        yield ReviewStack(hub, idp, idp_app.state.idp, fresh_db, blobs)
    finally:
        stop.set()
        await task
        await hub.aclose()
        await close_deps(deps)
        await idp.aclose()


def review_links(page: str) -> set[str]:
    return set(re.findall(r'href="/review/([0-9a-f-]{36})"', page))


async def test_review_page_requires_sign_in(stack):
    pending = await stack.submit("sales-docs", "sales", b"Secret proposal text", title="Hidden title")
    rev = pending["revision_id"]
    for path in ("/review", f"/review/{rev}"):
        resp = await stack.hub.get(path)
        assert resp.status_code in (302, 303), path
        assert resp.headers["location"] == "/review/login"
        assert "Hidden title" not in resp.text and "Secret proposal" not in resp.text
    # a forged or foreign cookie is no session either
    for token in ("garbage", "e30.AAAA"):
        stack.hub.cookies.clear()
        resp = await stack.hub.get("/review", headers={"cookie": f"{SESSION_COOKIE}={token}"})
        assert resp.status_code in (302, 303)
    # the sign-in sends the browser to the hub's provider with the review callback, PKCE and a flow cookie
    login = await stack.hub.get("/review/login")
    assert login.status_code == 302
    location = login.headers["location"]
    assert location.startswith(f"{ISSUER}/authorize?")
    assert "redirect_uri=https%3A%2F%2Fhub.test.example%2Freview%2Fcallback" in location
    assert "code_challenge_method=S256" in location and "nonce=" in location
    flow = login.headers["set-cookie"]
    assert flow.startswith("__Host-kh_review_flow=")
    for part in ("HttpOnly", "Secure", "SameSite=lax", "Path=/", "Max-Age=600"):
        assert part.lower() in flow.lower(), part
    # after sign-in the same pages show the proposal
    done = await stack.sign_in(ANN)
    assert done.status_code == 200 and 'url=/review"' in done.text
    cookie = next(c for c in done.headers.get_list("set-cookie") if c.startswith(f"{SESSION_COOKIE}="))
    for part in ("HttpOnly", "Secure", "SameSite=strict", "Path=/", "Max-Age=3600"):
        assert part.lower() in cookie.lower(), part
    listed = await stack.hub.get("/review")
    assert listed.status_code == 200 and "Hidden title" in listed.text
    shown = await stack.hub.get(f"/review/{rev}")
    assert shown.status_code == 200 and "Secret proposal text" in shown.text


async def test_callback_refuses_bad_state_and_non_approvers(stack):
    stack.hub.cookies.clear()
    resp = await stack.hub.get("/review/callback?code=fixed-code&state=nope")
    assert resp.status_code == 400
    assert not any(c.startswith(f"{SESSION_COOKIE}=") for c in resp.headers.get_list("set-cookie"))
    refused = await stack.sign_in(BOB)  # a member of sales who approves nothing
    assert refused.status_code == 403
    assert not any(c.startswith(f"{SESSION_COOKIE}=") for c in refused.headers.get_list("set-cookie"))


async def test_approver_sees_only_own_groups(stack):
    sales = await stack.submit("sales-docs", "sales", b"sales body", title="Sales plan")
    hr = await stack.submit("hr-docs", "hr", b"hr body", title="HR plan")
    published = await stack.submit("careful", "sales", b"already out", title="Published one")
    assert sales["state"] == hr["state"] == "pending" and published["state"] == "published"

    assert (await stack.sign_in(ANN)).status_code == 200
    page = (await stack.hub.get("/review")).text
    assert review_links(page) == {sales["revision_id"]}
    assert "Sales plan" in page and "HR plan" not in page and "Published one" not in page
    other = await stack.hub.get(f"/review/{hr['revision_id']}")
    assert other.status_code == 404 and "HR plan" not in other.text and "hr body" not in other.text
    missing = await stack.hub.get(f"/review/{uuid.uuid4()}")
    assert missing.status_code == 404 and missing.text.replace(
        "Not found", "") == other.text.replace("Not found", "")
    assert (await stack.hub.get("/review/not-a-uuid")).status_code == 404

    assert (await stack.sign_in(CARL)).status_code == 200
    page = (await stack.hub.get("/review")).text
    assert review_links(page) == {hr["revision_id"]}
    assert (await stack.hub.get(f"/review/{sales['revision_id']}")).status_code == 404


async def test_rights_are_rechecked_on_every_request(stack):
    """A database approver row alone is not enough: today's membership must also name the person."""
    sales = await stack.submit("sales-docs", "sales", b"body", title="Sales plan")
    assert (await stack.sign_in(ANN)).status_code == 200
    assert (await stack.hub.get(f"/review/{sales['revision_id']}")).status_code == 200
    with stack.admin() as conn:  # removed from kh.approvers: the database refuses
        conn.execute("DELETE FROM kh.approvers WHERE email = %s", (ANN,))
    assert review_links((await stack.hub.get("/review")).text) == set()
    assert (await stack.hub.get(f"/review/{sales['revision_id']}")).status_code == 404
    with stack.admin() as conn:  # an approver row of a group the person does not approve today
        conn.execute("INSERT INTO kh.approvers (audience, email) VALUES ('sales', %s), ('hr', %s)",
                     (ANN, ANN))
    hr = await stack.submit("hr-docs", "hr", b"hr body", title="HR plan")
    assert review_links((await stack.hub.get("/review")).text) == {sales["revision_id"]}
    assert (await stack.hub.get(f"/review/{hr['revision_id']}")).status_code == 404


async def test_review_body_shown_as_text(stack):
    first = await stack.submit("careful", "sales", b"Intro\nkept line\n", ref="drive:x", title="Doc")
    body = (
        "Intro\nkept line\n<script>alert('x')</script>\n<img src=x onerror=alert(1)>\n"
        "pay ‮evil‬ here\nzero​width\n<!-- hidden -->\n"
    ).encode()
    second = await stack.submit("careful", "sales", body, ref="drive:x", title="<b>Doc</b>",
                                doc_id=first["document_id"])
    assert second["state"] == "pending"
    assert (await stack.sign_in(ANN)).status_code == 200
    resp = await stack.hub.get(f"/review/{second['revision_id']}")
    assert resp.status_code == 200
    page = resp.text
    assert "<script" not in page.lower() and "<img" not in page and "<!--" not in page
    assert "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;" in page
    assert "&lt;img src=x onerror=alert(1)&gt;" in page
    assert "pay ⟨U+202E⟩evil⟨U+202C⟩ here" in page and "zero⟨U+200B⟩width" in page
    assert "‮" not in page and "​" not in page
    assert "&lt;b&gt;Doc&lt;/b&gt;" in page and "<b>Doc</b>" not in page
    # the diff is against the published revision: the shared lines are context, the new ones added
    assert '<span class="ctx"> kept line</span>' in page
    assert '<span class="add">+&lt;!-- hidden --&gt;</span>' in page
    # the decision form is bound to the digest and carries a csrf field
    with stack.admin() as conn:
        digest = conn.execute("SELECT digest FROM kh.document_revisions WHERE id = %s",
                              (second["revision_id"],)).fetchone()[0]
    assert f'name="digest" value="{digest}"' in page
    assert re.search(r'name="csrf" value="[0-9a-f]{64}"', page)
    assert f'action="/review/{second["revision_id"]}/decision"' in page


async def test_tampered_blob_is_not_shown(stack):
    pending = await stack.submit("sales-docs", "sales", b"the real text", title="T")
    key = f"docs/{pending['document_id']}/{pending['revision_id']}/{sha(b'the real text')}"
    stack.blobs.tamper(key, b"swapped text")
    assert (await stack.sign_in(ANN)).status_code == 200
    resp = await stack.hub.get(f"/review/{pending['revision_id']}")
    assert resp.status_code == 500 and "swapped text" not in resp.text


async def test_review_headers(stack):
    pending = await stack.submit("sales-docs", "sales", b"body")
    answers = [await stack.hub.get("/review"), await stack.hub.get("/review/login"),
               await stack.hub.get("/review/callback")]
    await stack.sign_in(ANN)
    answers += [await stack.hub.get("/review"), await stack.hub.get(f"/review/{pending['revision_id']}"),
                await stack.hub.get(f"/review/{uuid.uuid4()}"),
                await stack.hub.get("/review/static/review.css")]
    for resp in answers:
        for name, value in SECURITY_HEADERS.items():
            assert resp.headers.get(name) == value, (resp.request.url, name)
    assert SECURITY_HEADERS["Content-Security-Policy"] == (
        "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    )
    css = answers[-1]
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css") and css.content
    page = answers[4].text
    assert "<script" not in page.lower()
    assert '<link rel="stylesheet" href="/review/static/review.css">' in page


async def test_guard_does_not_admit_reviewx(stack):
    for path in ("/reviewx", "/reviewx/abc", "/review-x", "/review/../healthz", "/healthz", "/metrics"):
        resp = await stack.hub.get(path)
        assert resp.status_code == 404, path
        assert resp.content == b"", path
    assert (await stack.hub.get("/review")).status_code in (302, 303)
    assert (await stack.hub.get("/review/login")).status_code == 302
    # the internal name is not guarded
    internal = await stack.hub.get("/healthz", headers={"host": "kh-internal"})
    assert internal.status_code == 200


async def test_processed_revision_shows_extracted_text(stack):
    data = b"%PDF-1.7 scan"
    pending = await stack.submit_pdf(data, title="Scanned")
    rendition = await stack.add_rendition(pending, data, "# Heading\n\n<script>alert(1)</script> body",
                                          "degraded", ["little_text"])
    assert (await stack.sign_in(ANN)).status_code == 200
    page = await stack.hub.get(f"/review/{pending['revision_id']}")
    assert page.status_code == 200, page.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt; body" in page.text and "<script>" not in page.text
    assert "application/pdf" in page.text and rendition in page.text and "degraded" in page.text
    assert "little_text" in page.text
    assert f'name="rendition" value="{rendition}"' in page.text
    assert 'value="accept_degraded"' in page.text and "Accept degraded extraction" in page.text
    assert 'value="approve"' not in page.text


async def test_running_extraction_has_no_approve_form(stack):
    data = b"%PDF-1.7 slow"
    running = await stack.submit_pdf(data, title="Slow")
    await stack.add_rendition(running, data, "", "running")
    assert (await stack.sign_in(ANN)).status_code == 200
    page = await stack.hub.get(f"/review/{running['revision_id']}")
    assert page.status_code == 200
    assert "The extraction is still running." in page.text and 'class="decision"' not in page.text

    bad = b"%PDF-1.7 broken"
    failed = await stack.submit_pdf(bad, title="Broken")
    await stack.add_rendition(failed, bad, "", "failed", ["corrupt"])
    page = await stack.hub.get(f"/review/{failed['revision_id']}")
    assert "The extraction failed: corrupt." in page.text
    assert 'value="reject"' in page.text and 'value="changes"' in page.text
    assert 'value="approve"' not in page.text and 'value="accept_degraded"' not in page.text


async def test_csrf_binds_rendition(stack):
    data = b"%PDF-1.7 bound"
    pending = await stack.submit_pdf(data, title="Bound")
    rendition = await stack.add_rendition(pending, data, "Extracted")
    other = await stack.add_rendition(pending, data, "Other extraction")
    assert (await stack.sign_in(ANN)).status_code == 200
    rev = pending["revision_id"]
    page = await stack.hub.get(f"/review/{rev}")
    shown = re.search(r'name="rendition" value="([0-9a-f-]+)"', page.text).group(1)
    assert shown == other  # the newest rendition is the one shown
    digest = re.search(r'name="digest" value="([0-9a-f]+)"', page.text).group(1)
    csrf = re.search(r'name="csrf" value="([0-9a-f]{64})"', page.text).group(1)
    assert rendition != shown
    resp = await stack.hub.post(
        f"/review/{rev}/decision",
        data={"digest": digest, "csrf": csrf, "rendition": rendition, "decision": "approve",
              "authority": "", "note": ""},
        headers={"origin": PUBLIC_URL, "sec-fetch-site": "same-origin"})
    assert resp.status_code == 403 and resp.content == b""
