"""The read page behind citation links, end to end: the real app, the fake IdP and a fake directory
(plan 116, 3.7)."""

from __future__ import annotations

import json
import logging
import uuid

import httpx

from knowledge_hub.app import build_app
from knowledge_hub.read.app import SESSION_COOKIE
from tests.support.oauth_app import OAuthStack, _boot

ALICE = "alice@example.test"  # group "all"


async def read_sign_in(s: OAuthStack, email: str, item: str | None) -> httpx.Response:
    """``/read/login?id=<item>``, the fake IdP as ``email``, then ``/read/callback``; returns the callback."""
    s.hub.cookies.clear()
    s.idp_state.claims["email"] = email
    start = await s.hub.get("/read/login", params={"id": item} if item else None)
    assert start.status_code == 302, start.text
    at_idp = await s.idp.get(start.headers["location"])
    assert at_idp.status_code == 302, at_idp.text
    return await s.hub.get(at_idp.headers["location"])


def session_set_cookie(resp: httpx.Response) -> str | None:
    for header in resp.headers.get_list("set-cookie"):
        if header.startswith(f"{SESSION_COOKIE}="):
            return header
    return None


async def signed_in(s: OAuthStack, email: str = ALICE, item: str | None = None) -> httpx.Response:
    called = await read_sign_in(s, email, item)
    assert called.status_code == 200, called.text
    assert session_set_cookie(called)
    return called


async def test_without_a_session_redirects_to_the_sign_in(read_stack):
    s = read_stack
    item = s.doc("all")
    resp = await s.hub.get(f"/read/{item}")
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/read/login?id={item}"
    assert resp.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in resp.headers["content-security-policy"]


async def test_sign_in_lands_on_the_document(read_stack):
    s = read_stack
    item = s.doc("all")
    called = await read_sign_in(s, ALICE, item)
    assert called.status_code == 200, called.text
    assert f'url=/read/{item}"' in called.text
    cookie = session_set_cookie(called)
    assert cookie is not None
    low = cookie.lower()
    assert "samesite=lax" in low and "httponly" in low and "secure" in low and "path=/" in low

    page = await s.hub.get(f"/read/{item}")
    assert page.status_code == 200, page.text
    assert "<h1>Doc all</h1>" in page.text
    assert "Body all" in page.text
    assert ALICE in page.text
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert page.headers["content-security-policy"] == (
        "default-src 'none'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    )
    assert "<script" not in page.text

    css = await s.hub.get("/read/static/read.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")


async def test_a_record_opens_too(read_stack):
    s = read_stack
    await signed_in(s)
    page = await s.hub.get(f"/read/rec:{s.ids['records']['all']}")
    assert page.status_code == 200, page.text
    assert "<h1>Rec all</h1>" in page.text


async def test_person_without_a_group_is_refused_at_the_callback(read_stack):
    s = read_stack
    called = await read_sign_in(s, "zed@example.test", s.doc("all"))
    assert called.status_code == 403
    assert "you hold no group" in called.text
    assert session_set_cookie(called) is None
    assert (await s.hub.get(f"/read/{s.doc('all')}")).status_code == 303


async def test_foreign_and_unknown_ids_answer_the_same_404(read_stack):
    s = read_stack
    await signed_in(s)
    foreign = await s.hub.get(f"/read/{s.doc('hr')}")
    unknown = await s.hub.get(f"/read/doc:{uuid.uuid4()}")
    malformed = await s.hub.get("/read/doc:not-a-uuid")
    assert foreign.status_code == unknown.status_code == malformed.status_code == 404
    assert foreign.text == unknown.text == malformed.text
    assert foreign.headers["cache-control"] == "no-store"


async def test_withdrawn_document_answers_404(read_stack):
    s = read_stack
    await signed_in(s)
    item = s.doc("all")
    assert (await s.hub.get(f"/read/{item}")).status_code == 200
    s.sql(
        "UPDATE kh.documents SET state = 'withdrawn', withdrawn_at = now() WHERE id = %s",
        (s.docs["all"],),
    )
    assert (await s.hub.get(f"/read/{item}")).status_code == 404


async def test_losing_the_group_makes_the_next_request_404(read_stack):
    s = read_stack
    await signed_in(s)
    item = s.doc("all")
    assert (await s.hub.get(f"/read/{item}")).status_code == 200
    s.provider.remove("all-g", ALICE)
    await s.sync()
    assert (await s.hub.get(f"/read/{item}")).status_code == 404


async def test_post_answers_405(read_stack):
    s = read_stack
    await signed_in(s)
    assert (await s.hub.post(f"/read/{s.doc('all')}")).status_code == 405


async def test_no_usage_event_is_written(read_stack):
    s = read_stack
    await signed_in(s)
    before = s.sql("SELECT count(*) FROM kh.usage_events")
    assert (await s.hub.get(f"/read/{s.doc('all')}")).status_code == 200
    assert s.sql("SELECT count(*) FROM kh.usage_events") == before


async def test_the_public_host_guard_passes_read_paths_on(read_stack):
    s = read_stack
    # The hub client talks to the public host: a hidden path answers an empty 404.
    assert (await s.hub.get("/readyz")).status_code == 404
    resp = await s.hub.get(f"/read/{s.doc('all')}")
    assert resp.status_code == 303
    login = await s.hub.get("/read/login")
    assert login.status_code == 302


async def test_more_requests_than_the_rate_limit_answer_429(db_settings, fresh_db, seeded_db, tmp_path):
    s, teardown = await _boot(
        db_settings, fresh_db, seeded_db, tmp_path, oauth=True, read=True, extra={"rate_limit_per_min": 3}
    )
    try:
        await s.sync()
        await signed_in(s)
        item = s.doc("all")
        codes = [(await s.hub.get(f"/read/{item}")).status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        last = await s.hub.get(f"/read/{item}")
        assert last.status_code == 429
        assert "Too many requests" in last.text
        assert last.headers["cache-control"] == "no-store"
    finally:
        await teardown()


async def test_read_page_off_has_no_route(db_settings, fresh_db, seeded_db, tmp_path):
    s, teardown = await _boot(
        db_settings, fresh_db, seeded_db, tmp_path, oauth=True, read=True, extra={"read_page": False}
    )
    try:
        assert s.settings.web_enabled and not s.settings.read_enabled
        assert s.deps.read is None
        inner = build_app(s.settings, s.deps).app  # the Starlette app inside the host guard
        assert not [r for r in inner.routes if getattr(r, "path", "").startswith("/read/")]
        assert (await s.hub.get(f"/read/{s.doc('all')}")).status_code == 404
        assert (await s.hub.get("/read/login")).status_code == 404
    finally:
        await teardown()


async def test_read_page_without_the_application(db_settings, fresh_db, seeded_db, tmp_path):
    """Scenario "Read page without the application" (and "Page without the application"): KH_READ_PAGE on,
    KH_WEB_APP off, built through ``build_deps``."""
    s, teardown = await _boot(
        db_settings, fresh_db, seeded_db, tmp_path, oauth=True, read=True, extra={"web_app": False}
    )
    try:
        assert s.settings.read_enabled and not s.settings.web_enabled
        assert s.deps.read is not None and s.deps.web is None
        await s.sync()
        item = s.doc("all")
        called = await read_sign_in(s, ALICE, item)
        assert called.status_code == 200, called.text
        page = await s.hub.get(f"/read/{item}")
        assert page.status_code == 200 and "Body all" in page.text
        for path in ("/", "/library", "/auth/login", "/assets/x", "/api/v1/me", "/api/v1/documents",
                     "/api/v1/search", "/reviews", f"/reviews/{uuid.uuid4()}"):
            assert (await s.hub.get(path)).status_code == 404, path
        old = await s.hub.get(f"/doc/{s.docs['all']}")
        assert old.status_code == 307 and old.headers["location"] == f"/read/{item}"
    finally:
        await teardown()


async def test_a_page_read_leaves_one_audit_line(read_stack, caplog):
    s = read_stack
    await signed_in(s)
    item = s.doc("all")
    with caplog.at_level(logging.INFO, logger="knowledge_hub.audit"):
        assert (await s.hub.get(f"/read/{item}")).status_code == 200
        assert (await s.hub.get(f"/read/{s.doc('hr')}")).status_code == 404
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.name == "knowledge_hub.audit"]
    assert [(line["tool"], line["outcome"], line["ids"]) for line in lines] == [
        ("read_page", "ok", [item]),
        ("read_page", "error", []),
    ]
    assert ALICE not in caplog.text and "Body all" not in caplog.text
