"""Two people in different groups, through OAuth as Open WebUI uses it (plan 118, 3.10 item 4).

Open WebUI itself is not run: its OAuth client is simulated against the real app and the fake identity
provider. The redirect ``https://chat.example.com/oauth/clients/hub/callback`` is in the allowlist.
"""

from __future__ import annotations

import json

import pytest

from knowledge_hub.mcp.errors import NOT_FOUND, TOOL_NOT_ALLOWED
from tests.support.bearer import rpc_body
from tests.support.mcp_client import PROTOCOL_VERSION
from tests.support.oauth_app import SCOPE, OAuthStack, booted_stack

pytestmark = pytest.mark.integration

WEBUI_REDIRECT = "https://chat.example.com/oauth/clients/hub/callback"


@pytest.fixture
async def webui_stack(db_settings, fresh_db, seeded_db, tmp_path):
    """The OAuth stack whose allowlist holds the Open WebUI callback."""
    async with booted_stack(
        db_settings, fresh_db, seeded_db, tmp_path, read=True,  # read=True: a blob store for get_doc
        extra={"oauth_redirect_allowlist": WEBUI_REDIRECT},
    ) as stack:
        yield stack


def _registration(**override) -> dict:
    body = {
        "redirect_uris": [WEBUI_REDIRECT],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "client_name": "Open WebUI",
        "scope": SCOPE,
    }
    body.update(override)
    return body


async def _login(s: OAuthStack, email: str) -> str:
    """Register as Open WebUI does, sign in with consent, exchange the code: the access token."""
    resp = await s.hub.post("/register", json=_registration())
    assert resp.status_code == 201, resp.text
    signed = await s.sign_in(email, client_id=resp.json()["client_id"], redirect_uri=WEBUI_REDIRECT)
    assert signed.code, signed.location
    return (await s.tokens(signed))["access_token"]


async def test_metadata_advertises_public_clients_only(webui_stack):
    resp = await webui_stack.hub.get("/.well-known/oauth-authorization-server")
    assert resp.status_code == 200, resp.text
    assert resp.json()["token_endpoint_auth_methods_supported"] == ["none"]


async def test_registration_accepts_public_client_and_refuses_a_secret(webui_stack):
    s = webui_stack
    ok = await s.hub.post("/register", json=_registration())
    assert ok.status_code == 201, ok.text
    assert ok.json()["token_endpoint_auth_method"] == "none"
    assert not ok.json().get("client_secret")

    secret = _registration(token_endpoint_auth_method="client_secret_post")
    refused = await s.hub.post("/register", json=secret)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == "invalid_client_metadata"


async def test_two_users_see_only_their_own_group(webui_stack):
    s = webui_stack
    alice = await _login(s, "alice@example.test")  # group all
    bob = await _login(s, "bob@example.test")  # group mgmt

    for token, mine in ((alice, s.doc("all")), (bob, s.doc("mgmt"))):
        res = await s.mcp_call(token, "search", {"query": "chunk"})
        assert not res.is_error, res.text
        hits = res.data["hits"]
        assert [h["id"] for h in hits if h["id"].startswith("doc:")] == [mine]
        assert hits and all(h["authority"] for h in hits)

    assert s.doc("all") != s.doc("mgmt")


async def test_get_doc_of_the_other_groups_item_is_refused(webui_stack):
    s = webui_stack
    alice = await _login(s, "alice@example.test")
    bob = await _login(s, "bob@example.test")

    own = await s.mcp_call(alice, "get_doc", {"id": s.doc("all")})
    assert not own.is_error, own.text

    for token, other in ((alice, s.doc("mgmt")), (bob, s.doc("all"))):
        denied = await s.mcp_call(token, "get_doc", {"id": other})
        assert denied.is_error and denied.text.endswith(NOT_FOUND), denied.text


def _dummy(schema: dict):
    """A value of the schema's type, so a call passes argument validation and reaches the tool gate."""
    kind = schema.get("type") or "string"
    if "enum" in schema:
        return schema["enum"][0]
    return {"string": "x", "integer": 1, "number": 1, "boolean": True, "array": [], "object": {}}[kind]


async def _call_with_required_args(s: OAuthStack, token: str, tool: str):
    init = rpc_body(
        "initialize",
        {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "0"},
        },
        id=0,
    )
    assert (await s.mcp_post(token, init)).status_code == 200
    await s.mcp_post(token, json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode())
    listed = (await s.mcp_post(token, rpc_body("tools/list", {}, id=1))).json()["result"]["tools"]
    schema = next(t["inputSchema"] for t in listed if t["name"] == tool)
    props = schema.get("properties", {})
    args = {name: _dummy(props[name]) for name in schema.get("required", [])}
    return await s.mcp_call(token, tool, args)


async def test_oauth_token_has_read_tools_and_no_write_tools(webui_stack):
    """The hub lists every tool to every caller and refuses at call time, so the check is the call."""
    s = webui_stack
    token = await _login(s, "alice@example.test")
    for tool, args in (("search", {"query": "chunk"}), ("get_doc", {"id": s.doc("all")})):
        res = await s.mcp_call(token, tool, args)
        assert not res.is_error, res.text
    for tool in ("ingest_record", "sync_document", "upsert_rows"):
        res = await _call_with_required_args(s, token, tool)
        assert res.is_error and res.text == f"Error executing tool {tool}: {TOOL_NOT_ALLOWED}", res.text
