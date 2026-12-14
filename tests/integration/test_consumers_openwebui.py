"""Sign-in as Open WebUI does it, and the client limit by redirect host (plan 116, 3.10).

Open WebUI itself is not run here: its OAuth client is simulated step by step against the real app and
the fake identity provider of ``tests/support/fake_idp.py``.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest

from knowledge_hub.mcp.errors import NOT_FOUND
from knowledge_hub.settings import Settings
from tests.support.oauth_app import (
    CLAUDE_REDIRECT,
    PUBLIC_URL,
    SCOPE,
    OAuthStack,
    booted_stack,
    stack_config,
)

pytestmark = pytest.mark.integration

OWUI_HOST = "owui.test.example"
OWUI_REDIRECT = f"https://{OWUI_HOST}/oauth/clients/mcp:kh/callback"
ALLOWLIST = f"{CLAUDE_REDIRECT},{OWUI_REDIRECT}"
SRC = Path(__file__).resolve().parents[2] / "src"


async def _register_like_open_webui(s: OAuthStack, redirect_uri: str = OWUI_REDIRECT) -> str:
    """Dynamic client registration as Open WebUI sends it: a public client, no secret."""
    resp = await s.hub.post(
        "/register",
        json={
            "redirect_uris": [redirect_uri],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "client_name": "Open WebUI",
            "scope": SCOPE,
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["token_endpoint_auth_method"] == "none" and not body.get("client_secret")
    return body["client_id"]


async def _login(s: OAuthStack, email: str, redirect_uri: str) -> tuple[str, dict]:
    """Register, authorize with S256 and ``resource``, sign in upstream, consent and exchange the code."""
    client_id = await _register_like_open_webui(s, redirect_uri)
    signed = await s.sign_in(email, client_id=client_id, redirect_uri=redirect_uri)
    assert signed.code, signed.location
    assert signed.location.startswith(redirect_uri + "?")
    return client_id, await s.tokens(signed)


def _clients_config():
    config = stack_config()
    config.groups["mgmt"].clients = [OWUI_HOST]
    return config


@pytest.fixture
async def owui_stack(db_settings, fresh_db, seeded_db, tmp_path):
    """The read stack (the read page on) with the Open WebUI redirect in the allowlist."""
    async with booted_stack(
        db_settings, fresh_db, seeded_db, tmp_path, read=True,
        extra={"oauth_redirect_allowlist": ALLOWLIST},
    ) as stack:
        yield stack


@pytest.fixture
async def clients_stack(db_settings, fresh_db, seeded_db, tmp_path):
    """As ``owui_stack``, and group ``mgmt`` is limited to the client host of Open WebUI."""
    async with booted_stack(
        db_settings, fresh_db, seeded_db, tmp_path, read=True,
        extra={"oauth_redirect_allowlist": ALLOWLIST}, config=_clients_config(),
    ) as stack:
        yield stack


async def test_open_webui_sign_in_search_get_doc_and_refresh(owui_stack):
    s = owui_stack
    client_id, tokens = await _login(s, "alice@example.test", OWUI_REDIRECT)
    access = tokens["access_token"]
    assert tokens["token_type"].lower() == "bearer" and tokens["refresh_token"]

    found = await s.mcp_call(access, "search", {"query": "chunk"})
    assert not found.is_error, found.text
    hits = found.data["hits"]
    assert [h["id"] for h in hits if h["id"].startswith("doc:")] == [s.doc("all")]
    hit = next(h for h in hits if h["id"] == s.doc("all"))
    assert {"citation", "authority_rank", "lifecycle", "revision"} <= set(hit)
    assert hit["hub_url"] == f"{PUBLIC_URL}/read/{s.doc('all')}"
    assert hit["hub_url"].startswith("https://hub.test.example/read/doc:")
    assert hit["hub_url"] in hit["citation"]

    got = await s.mcp_call(access, "get_doc", {"id": s.doc("all")})
    assert not got.is_error, got.text
    assert got.data["hub_url"] == f"https://hub.test.example/read/{s.doc('all')}"
    assert got.data["revision"] == 1 and got.data["lifecycle"] == "current"
    assert got.data["citation"] == f"Doc all (rev 1) {got.data['hub_url']}"
    assert isinstance(got.data["authority_rank"], int)

    refreshed = await s.refresh(client_id, tokens["refresh_token"])
    assert refreshed.status_code == 200, refreshed.text
    new_access = refreshed.json()["access_token"]
    assert new_access != access
    assert await s.search_ids(new_access) == [s.doc("all")]


async def test_client_limit_follows_the_redirect_host(clients_stack):
    s = clients_stack
    mgmt = s.doc("mgmt")
    owui_client, owui = await _login(s, "bob@example.test", OWUI_REDIRECT)
    assert await s.search_ids(owui["access_token"]) == [mgmt]
    got = await s.mcp_call(owui["access_token"], "get_doc", {"id": mgmt})
    assert not got.is_error, got.text

    # the same person through the Claude redirect: the group is limited to the other client
    _, claude = await _login(s, "bob@example.test", CLAUDE_REDIRECT)
    assert await s.search_ids(claude["access_token"]) == []
    denied = await s.mcp_call(claude["access_token"], "get_doc", {"id": mgmt})
    unknown = await s.mcp_call(claude["access_token"], "get_doc", {"id": f"doc:{uuid.uuid4()}"})
    assert denied.is_error and denied.text.endswith(NOT_FOUND) and denied.text == unknown.text

    # a refresh keeps the host of the first sign-in
    refreshed = await s.refresh(owui_client, owui["refresh_token"])
    assert refreshed.status_code == 200, refreshed.text
    new_access = refreshed.json()["access_token"]
    assert await s.search_ids(new_access) == [mgmt]

    # a token without a host (as a migrator could leave it) fails closed
    s.sql("UPDATE kh.oauth_tokens SET client_host = NULL WHERE client_host = %s", (OWUI_HOST,))
    assert await s.search_ids(new_access) == []
    lost = await s.mcp_call(new_access, "get_doc", {"id": mgmt})
    assert lost.is_error and lost.text.endswith(NOT_FOUND)


def test_source_does_not_mention_open_webui():
    pattern = re.compile(r"open[-_ ]?webui", re.I)
    files = sorted(SRC.rglob("*.py"))
    assert files
    named = [str(f.relative_to(SRC)) for f in files if pattern.search(f.read_text(encoding="utf-8"))]
    assert named == []


def test_openwebui_redirect_is_not_in_the_default_allowlist():
    default = Settings.model_fields["oauth_redirect_allowlist"].default
    assert "owui" not in default.lower()
    assert "owui" not in Settings().oauth_redirect_allowlist.lower()
