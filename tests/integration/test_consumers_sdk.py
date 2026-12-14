"""The hub driven by the MCP SDK's own client over the ASGI app (plan 116, 3.10)."""

from __future__ import annotations

import httpx2
import psycopg
import pytest
from mcp.client import ClientSession
from mcp.client.streamable_http import streamable_http_client

from knowledge_hub.auth.bearer import READ_TOOLS
from tests.support.oauth_app import PUBLIC_URL, RESOURCE
from tests.support.pg import FRESH_DB
from tests.support.seed import add_chunk, add_doc

pytestmark = pytest.mark.integration


def _guide(fresh_db) -> str:
    """A document of group ``all`` with two heading-path sections in its published revision."""
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        doc = add_doc(conn, title="Guide", body="# Intro\n\n# Setup\n")
        rev = conn.execute(
            "SELECT published_revision FROM kh.documents WHERE id = %s", (doc,)
        ).fetchone()[0]
        for n, (path, text) in enumerate([("Intro", "intro chunk"), ("Setup", "setup chunk")]):
            add_chunk(conn, document_id=doc, revision_id=str(rev), ordinal=n, text=text, heading_path=path)
    return doc


async def test_sdk_client_initialises_lists_and_calls(read_stack, fresh_db):
    s = read_stack
    guide = _guide(fresh_db)
    key = await s.create_key("all", tuple(sorted(READ_TOOLS)))
    http = httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=s.app),
        base_url=PUBLIC_URL,
        headers={"authorization": f"Bearer {key}"},
    )
    async with http, streamable_http_client(RESOURCE, http_client=http) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            assert init.instructions and "hub_url" in init.instructions

            listed = await session.list_tools()
            names = {t.name for t in listed.tools}
            assert {"search", "get_doc", "list_authority", "list_labels", "list_groups"} <= names
            for tool in listed.tools:
                assert tool.input_schema.get("type") == "object", tool.name

            found = await session.call_tool("search", {"query": "chunk"})
            assert not found.is_error, found.content
            hits = found.structured_content["hits"]
            assert hits
            for hit in hits:
                assert {"citation", "authority_rank", "lifecycle", "revision"} <= set(hit)
            ids = [h["id"] for h in hits]
            assert f"doc:{guide}" in ids and s.doc("all") in ids
            assert s.doc("hr") not in ids and s.doc("mgmt") not in ids
            by_id = {h["id"]: h for h in hits}
            assert by_id[s.doc("all")]["hub_url"] == f"{PUBLIC_URL}/read/{s.doc('all')}"

            section = await session.call_tool("get_doc", {"id": f"doc:{guide}", "section": "Setup"})
            assert not section.is_error, section.content
            assert section.structured_content["section"] == "Setup"
            assert section.structured_content["body"] == "setup chunk"
            assert section.structured_content["revision"] == 1
