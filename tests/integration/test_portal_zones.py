"""The citation-only public instance and the portal keep the zones apart (plan 151, p7).

Two apps over one database, built with ``booted_stack`` and ``seed_vault`` of the confidential matrix:

- ``public``: ``web_app`` false, ``read_page`` true, ``mcp`` true, ``portal_url`` the local URL;
- ``local``: the local zone with the application, the read page and MCP all on.

The vault holds canary content in a local-only group. Every "nothing leaks" check has a twin that proves the
canary exists and is found on the local instance by the same call, so the assertion can fail.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

import pytest

from tests.integration.test_confidential_matrix import (
    LEAK,
    LOCAL_HOST,
    LOCAL_URL,
    OWUI_REDIRECT,
    PUBLIC_HOST,
    T_DOC_BODY,
    T_DOC_TITLE,
    VERA,
    VIC,
    Actor,
    Vault,
    _settings,
    matrix_config,
    public_actor,
    read_cookie,
    secrets_in,
    seed_vault,
)
from tests.support.blobs import MemoryBlobStore
from tests.support.oauth_app import OAuthStack, booted_stack

pytestmark = pytest.mark.integration


@dataclass
class Portal:
    vault: Vault
    public: OAuthStack
    local: OAuthStack
    client_id: str
    secret: str

    @property
    def shared(self) -> str:
        """The id of a document of the public group ``all``, as ``doc:<uuid>``."""
        return self.public.doc("all")

    @property
    def hidden(self) -> str:
        """The id of the canary document of the local-only group."""
        return f"doc:{self.vault.ids['document']}"


@pytest.fixture
async def portal(db_settings, fresh_db, seeded_db, tmp_path, monkeypatch):
    monkeypatch.setattr("knowledge_hub.deps.make_blob_store", lambda settings: MemoryBlobStore())
    vault = seed_vault(fresh_db)
    (tmp_path / "local").mkdir()
    async with booted_stack(
        db_settings,
        fresh_db,
        seeded_db,
        tmp_path,
        read=True,
        config=matrix_config(),
        extra=_settings(tmp_path, PUBLIC_HOST, web_app=False, read_page=True, mcp=True, portal_url=LOCAL_URL),
    ) as public:
        async with booted_stack(
            db_settings,
            fresh_db,
            seeded_db,
            tmp_path / "local",
            read=True,
            config=matrix_config(),
            public_url=LOCAL_URL,
            scope="kh:read",
            extra=_settings(
                tmp_path / "local",
                LOCAL_HOST,
                web_app=True,
                read_page=True,
                mcp=True,
                trust_zone="local",
                oauth_dcr=False,
                oauth_scopes="kh:read",
            ),
        ) as local:
            client_id, secret = local.insert_registered_client(OWUI_REDIRECT)
            yield Portal(vault, public, local, client_id, secret)


async def local_member(p: Portal, email: str) -> Actor:
    signed = await p.local.sign_in(email, client_id=p.client_id, redirect_uri=OWUI_REDIRECT)
    assert signed.code, signed.location
    tokens = await p.local.tokens(signed, secret=p.secret)
    return Actor(f"local:{email}", p.local, tokens["access_token"], email)


def _normal(text: str, *ids: str) -> str:
    for i in ids:
        text = text.replace(i, "<id>")
    return text


# --- the switches ------------------------------------------------------------------------------------------


def test_the_two_instances_run_the_switches_asked_for(portal):
    """The public instance has the read page and MCP, no application; the local one has all three."""
    pub, loc = portal.public.settings, portal.local.settings
    assert (pub.web_enabled, pub.read_enabled, pub.mcp) == (False, True, True)
    assert pub.portal_url == LOCAL_URL
    assert (loc.web_enabled, loc.read_enabled, loc.mcp) == (True, True, True)
    assert portal.public.deps.web is None and portal.public.deps.read is not None
    assert loc.trust_zone == "local" and pub.trust_zone != "local"


# --- Sign-in then document ---------------------------------------------------------------------------------


async def test_sign_in_then_document_shared_opens_on_the_public_read_page(portal):
    """Scenario "Sign-in then document" on the public read-only instance: a shared document opens."""
    s = portal.public
    cookie = await read_cookie(s, VIC)
    page = await s.hub.get(f"/read/{portal.shared}", headers=cookie)
    assert page.status_code == 200, page.text
    assert "<h1>Doc all</h1>" in page.text
    assert "Body all" in page.text
    assert page.headers["cache-control"] == "no-store"


async def test_sign_in_then_document_local_only_id_is_the_same_404_as_an_unknown_id_on_public(portal):
    """Scenario "Sign-in then document": a local-only id answers the 404 page of an unknown id, even for
    a person who holds the vault group (the public zone does not serve it)."""
    s = portal.public
    cookie = await read_cookie(s, VIC)
    unknown = f"doc:{uuid.uuid4()}"
    hidden = await s.hub.get(f"/read/{portal.hidden}", headers=cookie)
    missing = await s.hub.get(f"/read/{unknown}", headers=cookie)
    rec_hidden = await s.hub.get(f"/read/rec:{portal.vault.ids['record']}", headers=cookie)
    rec_missing = await s.hub.get(f"/read/rec:{uuid.uuid4()}", headers=cookie)
    assert hidden.status_code == missing.status_code == rec_hidden.status_code == 404
    assert rec_missing.status_code == 404
    assert hidden.text == missing.text == rec_hidden.text == rec_missing.text
    assert hidden.headers["cache-control"] == missing.headers["cache-control"] == "no-store"
    assert secrets_in(hidden.text + str(hidden.headers), [], portal.vault) == []


async def test_sign_in_then_document_local_only_id_opens_on_the_local_read_page(portal):
    """The twin of the 404 above: the same id opens on the local read page for a member of the vault."""
    s = portal.local
    cookie = await read_cookie(s, VERA)
    page = await s.hub.get(f"/read/{portal.hidden}", headers=cookie)
    assert page.status_code == 200, page.text
    assert T_DOC_TITLE in page.text
    assert T_DOC_BODY in page.text
    # and the local read page serves the shared document too
    shared = await s.hub.get(f"/read/{portal.shared}", headers=await read_cookie(s, VIC))
    assert shared.status_code == 200, shared.text


# --- Old link on an instance without the application -------------------------------------------------------


async def test_old_link_on_an_instance_without_the_application_is_one_307_for_every_id(portal):
    """Scenario "Old link on an instance without the application": ``/doc/<uuid>`` answers the same 307
    for a shared, a local-only and an unknown id, without a lookup."""
    shared = portal.shared.removeprefix("doc:")
    hidden = portal.hidden.removeprefix("doc:")
    unknown = str(uuid.uuid4())
    answers = [await portal.public.hub.get(f"/doc/{i}") for i in (shared, hidden, unknown)]
    for resp, ident in zip(answers, (shared, hidden, unknown), strict=True):
        assert resp.status_code == 307, resp.text
        assert resp.headers["location"] == f"/read/doc:{ident}"
        assert resp.headers["cache-control"] == "no-store"
        assert resp.headers["referrer-policy"] == "no-referrer"
    shapes = {
        (r.status_code, _normal(r.headers["location"], i), r.text, r.headers["cache-control"])
        for r, i in zip(answers, (shared, hidden, unknown), strict=True)
    }
    assert len(shapes) == 1
    # a malformed id is no link this instance gave out
    assert (await portal.public.hub.get("/doc/not-a-uuid")).status_code == 404
    assert (await portal.public.hub.get(f"/doc/{shared.upper()}")).status_code == 404


async def test_old_link_on_an_instance_without_the_application_lands_on_the_citation_page(portal):
    """Following the 307 ends on the read page: the shared document opens, the local-only id is a 404."""
    s = portal.public
    cookie = await read_cookie(s, VIC)
    for ident, status in ((portal.shared, 200), (portal.hidden, 404)):
        old = await s.hub.get(portal_path(ident), headers=cookie)
        assert old.status_code == 307
        page = await s.hub.get(old.headers["location"], headers=cookie)
        assert page.status_code == status, page.text
        if status == 200:
            assert "Body all" in page.text
        else:
            assert secrets_in(page.text, [], portal.vault) == []


def portal_path(ident: str) -> str:
    return "/doc/" + ident.removeprefix("doc:")


async def test_old_link_on_an_instance_without_the_application_every_portal_path_is_404(portal):
    """The application's routes do not exist on the public instance; the local one serves them."""
    cookie_pub = await read_cookie(portal.public, VIC)
    for path in ("/api/v1/me", "/library", "/auth/login", "/reviews", "/assets/x"):
        resp = await portal.public.hub.get(path, headers=cookie_pub)
        assert resp.status_code == 404, (path, resp.status_code)
        assert not any(r.path == path for r in portal.public.app.app.routes if hasattr(r, "path"))
    # the same paths are real on the local instance (the 404s above are not a dead app)
    me = await Actor("m", portal.local, None, VIC).get("/api/v1/me")
    assert me.status_code == 200, me.text
    assert me.json().get("zone") == "local"
    assert (await Actor("m", portal.local, None, VIC).get("/api/v1/reviews")).status_code == 200
    assert (await portal.local.hub.get("/auth/login")).status_code in (302, 303)


# --- Link from another site --------------------------------------------------------------------------------


async def test_link_from_another_site_read_session_of_one_app_is_not_accepted_by_the_other(portal):
    """Scenario "Link from another site": the read cookie (same name on both apps) is bound to its own app's
    session key; a cookie of the local instance does not open anything on the public one and vice versa."""
    pub_cookie = await read_cookie(portal.public, VIC)
    loc_cookie = await read_cookie(portal.local, VIC)
    assert pub_cookie != loc_cookie
    shared = portal.shared
    # each cookie opens its own app ...
    assert (await portal.public.hub.get(f"/read/{shared}", headers=pub_cookie)).status_code == 200
    assert (await portal.local.hub.get(f"/read/{shared}", headers=loc_cookie)).status_code == 200
    # ... and is a missing session on the other one
    on_public = await portal.public.hub.get(f"/read/{shared}", headers=loc_cookie)
    on_local = await portal.local.hub.get(f"/read/{shared}", headers=pub_cookie)
    assert on_public.status_code == 303
    assert on_public.headers["location"] == f"/read/login?id={shared}"
    assert on_local.status_code == 303
    assert on_local.headers["location"] == f"/read/login?id={shared}"
    # the local-only document does not open with the public session on the local app either
    assert (await portal.local.hub.get(f"/read/{portal.hidden}", headers=pub_cookie)).status_code == 303


async def test_link_from_another_site_session_of_the_portal_does_not_open_the_public_read_page(portal):
    """The portal's browser session (the application cookie) is no read session on the public instance."""
    web = Actor("m", portal.local, None, VIC).web()
    resp = await portal.public.hub.get(f"/read/{portal.shared}", headers=web)
    assert resp.status_code == 303
    assert (await portal.public.hub.get("/api/v1/me", headers=web)).status_code == 404


# --- No leak through any tool ------------------------------------------------------------------------------


def probes(p: Portal) -> list[tuple[str, dict]]:
    return [
        ("search", {"query": T_DOC_BODY}),
        ("search", {"query": "chunk"}),
        ("search", {"query": LEAK}),
        ("search", {"query": "chunk", "audience": "vault"}),
        ("get_doc", {"id": p.hidden}),
        ("get_doc", {"id": p.hidden, "section": "page:1"}),
        ("get_doc", {"id": f"rec:{p.vault.ids['record']}"}),
        ("get_doc", {"id": p.shared}),
        ("list_groups", {}),
    ]


async def test_no_leak_through_any_tool_search_and_get_doc_on_public_return_nothing_of_the_vault(portal):
    """Scenario "No leak through any tool": search and get_doc on the public instance, for a person who
    holds the vault group and for every hub key, hold nothing of the vault; the local instance finds it."""
    p = portal
    # the canary exists and is found on the local instance by the very same calls
    local = await local_member(p, VIC)
    found = await local.tool("search", {"query": T_DOC_BODY})
    assert found.status == 200 and not found.is_error, found.text
    assert any(h["id"] == p.hidden for h in found.data["hits"])
    opened = await local.tool("get_doc", {"id": p.hidden})
    assert not opened.is_error and T_DOC_BODY in opened.text
    assert secrets_in(found.text + opened.text, [], p.vault), "the canary must be visible locally"

    # none of it reaches the public instance
    keys = [await p.public.create_key("all", ("search", "get_doc", "list_groups"), name="k-all")]
    actors = [await public_actor(p, VIC), await public_actor(p, "nina@example.test")]
    actors += [Actor("public:key", p.public, key, None) for key in keys]
    seen = []
    for actor in actors:
        for tool, args in probes(p):
            res = await actor.tool(tool, args)
            seen.append((actor.name, tool, args, res))
            sent = [str(v) for v in args.values()]
            assert secrets_in(res.text, sent, p.vault) == [], (actor.name, tool, args)
    # the calls were real: the shared document is found and opened there
    shared_hit = [r for _, t, a, r in seen if t == "search" and a == {"query": "chunk"} and r.status == 200]
    assert shared_hit and any(h["id"] == p.shared for r in shared_hit for h in r.data["hits"])
    opened_shared = [r for _, t, a, r in seen if t == "get_doc" and a == {"id": p.shared}]
    assert opened_shared and all(not r.is_error and "Body all" in r.text for r in opened_shared)
    # and a hidden id answers what an unknown one does
    unknown = await actors[0].tool("get_doc", {"id": f"doc:{uuid.uuid4()}"})
    hidden = await actors[0].tool("get_doc", {"id": p.hidden})
    assert unknown.is_error and hidden.is_error
    assert re.sub(r"[0-9a-f-]{36}", "<id>", unknown.text) == re.sub(r"[0-9a-f-]{36}", "<id>", hidden.text)


async def test_no_leak_through_any_tool_public_answers_never_name_the_local_host_but_review_url_does(portal):
    """Scenario "No leak through any tool": no public answer of these calls holds the local host name; the
    review_url of sync_document, returned to a workflow key, is the one place that does."""
    p = portal
    key = await p.public.create_key("all", ("search", "get_doc", "sync_document"), name="wf-doc")
    p.public.sql(
        "UPDATE kh.api_keys SET policy = 'doc-all' WHERE id = %s",
        (key.split(".", 1)[0].removeprefix("khk_"),),
    )
    workflow = Actor("public:workflow", p.public, key, None)
    person = await public_actor(p, VIC)

    texts: list[str] = []
    for actor in (workflow, person):
        for tool, args in probes(p)[:-1]:
            if actor is workflow and tool not in ("search", "get_doc"):
                continue
            texts.append((await actor.tool(tool, args)).text)
    # the read page, its 404 and the old link redirect
    cookie = await read_cookie(p.public, VIC)
    for path in (f"/read/{p.shared}", f"/read/{p.hidden}", portal_path(p.shared), portal_path(p.hidden)):
        resp = await p.public.hub.get(path, headers=cookie)
        texts.append(resp.text + str(resp.headers))
    # a search hit links the public citation page, never the portal
    hits = (await person.tool("search", {"query": "chunk"})).data["hits"]
    assert hits and all(h["hub_url"].startswith(f"https://{PUBLIC_HOST}/read/") for h in hits)
    assert all(not h.get("url") for h in hits)  # no application: no /doc/ link is given out any more
    assert len(texts) > 10
    assert [t for t in texts if LOCAL_HOST in t] == []

    # the workflow key's answer to sync_document names the portal
    synced = await workflow.tool(
        "sync_document",
        {"source": "drive", "source_ref": "portal-zones.md", "title": "Portal zones", "body": "portal body"},
    )
    assert not synced.is_error, synced.text
    assert synced.data["state"] == "pending", synced.text
    review = synced.data["review_url"]
    assert review.startswith(f"{LOCAL_URL}/reviews/"), synced.text
    assert LOCAL_HOST in synced.text
    # the person's tools, which never see review_url, stay free of it
    assert LOCAL_HOST not in (await person.tool("search", {"query": "portal zones"})).text
