"""What two people with different groups see through MCP, and how changes reach the next call.

Plan 116, 3.10.
"""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from knowledge_hub.auth.claims import Caller
from knowledge_hub.db.caller_tx import caller_tx
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.mcp.errors import NOT_FOUND, ToolCall
from knowledge_hub.tools.search import search as direct_search
from tests.support.bearer import rpc_body
from tests.support.blobs import MemoryBlobStore
from tests.support.mcp_client import HOST, PROTOCOL_VERSION
from tests.support.pg import FRESH_DB
from tests.support.principals import KH_CONFIG, alice_all, carol_hr
from tests.support.seed import add_chunk, add_chunked_doc, add_policy

pytestmark = pytest.mark.integration

SOURCE = "git:docs"
TRACE_MARKS = ("Traceback", 'File "', "psycopg", "Error executing tool search: (")

# A workflow key of group all bound to an auto-publishing document policy; the second one also holds hr,
# so reading the hr document alone would not stop a supersede link: the document's own group does.
docs_all = Caller(sub="key:docs-all", principal_type="n8n_workflow", email=None,
                  audiences=frozenset({"all"}), token_id=None, policy="docs-all")
docs_all_hr = Caller(sub="key:docs-all-hr", principal_type="n8n_workflow", email=None,
                     audiences=frozenset({"all", "hr"}), token_id=None, policy="docs-all")
docs_hr = Caller(sub="key:docs-hr", principal_type="n8n_workflow", email=None,
                 audiences=frozenset({"hr"}), token_id=None, policy="docs-hr")


@pytest.fixture
def app_settings(db_settings, tmp_path):
    key = tmp_path / "cursor.key"
    key.write_bytes(b"k" * 32)
    return db_settings.model_copy(update={"env": "test", "allowed_hosts": HOST, "cursor_key_file": key})


@pytest.fixture
def kh_config():
    """A copy of the shared config, so a test may change memberships."""
    return KH_CONFIG.model_copy(deep=True)


@pytest.fixture
def deps(deps):
    deps.embedder = FakeEmbedder()
    deps.blobs = MemoryBlobStore()
    return deps


@pytest.fixture
def admin(seeded_db, fresh_db):
    """Superuser connection to the seeded database (RLS does not apply): fixtures and checks."""
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        common = dict(kind="document", sources=[SOURCE], content_types=["text/markdown"],
                      authority="unverified", max_authority="reference", publish="auto", on_update="publish")
        add_policy(conn, "docs-all", "all", **common)
        add_policy(conn, "docs-hr", "hr", **common)
        yield conn


def _ids(res) -> list[str]:
    assert not res.is_error, res.text
    return [h["id"] for h in res.data["hits"]]


async def _sync(mcp_client, key: Caller, ref: str, body: str, **extra) -> dict:
    args = {"source": SOURCE, "source_ref": ref, "title": f"Spec {ref}", "body": body, **extra}
    res = await mcp_client.call(key, "sync_document", args)
    assert not res.is_error, res.text
    return res.data


# --- two people, two groups -------------------------------------------------------------------------------


async def test_alice_and_carol_see_different_hits(mcp_client, seeded_db):
    docs = seeded_db["documents"]
    alice = _ids(await mcp_client.call(alice_all, "search", {"query": "chunk"}))
    carol = _ids(await mcp_client.call(carol_hr, "search", {"query": "chunk"}))
    assert f"doc:{docs['all']}" in alice and f"doc:{docs['hr']}" not in alice
    assert f"doc:{docs['hr']}" in carol and f"doc:{docs['all']}" not in carol
    assert set(alice).isdisjoint(carol)


async def test_foreign_document_by_id_reads_as_unknown(mcp_client, seeded_db):
    hr_doc = f"doc:{seeded_db['documents']['hr']}"
    foreign = await mcp_client.call(alice_all, "get_doc", {"id": hr_doc})
    unknown = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{uuid.uuid4()}"})
    assert foreign.is_error and unknown.is_error
    assert foreign.text.endswith(NOT_FOUND)
    assert foreign.text == unknown.text
    assert seeded_db["documents"]["hr"] not in foreign.text
    by_audience = await mcp_client.call(alice_all, "search", {"query": "chunk", "audience": "hr"})
    assert _ids(by_audience) == []


# --- ranking ----------------------------------------------------------------------------------------------


async def test_ranking_matches_a_direct_search_call(mcp_client, deps, seeded_db, fresh_db):
    text = "zephyr quokka handbook"
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        made = {
            authority: add_chunked_doc(conn, text, authority=authority, title=f"Q {authority}")
            for authority in ("unverified", "authoritative", "reference")
        }
    via_mcp = _ids(await mcp_client.call(alice_all, "search", {"query": text}))
    async with caller_tx(deps.app_pool, alice_all) as conn:
        direct = await direct_search(ToolCall(conn=conn, caller=alice_all, deps=deps), text)
    assert via_mcp == [h["id"] for h in direct["hits"]]
    expected = [f"doc:{made[a]}" for a in ("authoritative", "reference", "unverified")]
    assert [i for i in via_mcp if i in expected] == expected


# --- changes reach the next call --------------------------------------------------------------------------


async def test_withdrawn_document_disappears(mcp_client, admin):
    made = await _sync(mcp_client, docs_all, "specs/gone.md", "# Gone\n\nvanishing kumquat\n")
    doc = made["id"]
    add_chunk(admin, document_id=doc.removeprefix("doc:"), text="vanishing kumquat")
    assert not (await mcp_client.call(alice_all, "get_doc", {"id": doc})).is_error
    assert doc in _ids(await mcp_client.call(alice_all, "search", {"query": "vanishing kumquat"}))

    res = await mcp_client.call(
        docs_all, "withdraw_documents", {"source": SOURCE, "source_refs": ["specs/gone.md"]}
    )
    assert not res.is_error and res.data["withdrawn"] == 1, res.text

    gone = await mcp_client.call(alice_all, "get_doc", {"id": doc})
    assert gone.is_error and gone.text.endswith(NOT_FOUND)
    assert doc not in _ids(await mcp_client.call(alice_all, "search", {"query": "vanishing kumquat"}))


async def test_new_revision_reaches_the_next_get_doc(mcp_client, admin):
    first = await _sync(mcp_client, docs_all, "specs/rev.md", "# R\n\nfirst\n")
    got = await mcp_client.call(alice_all, "get_doc", {"id": first["id"]})
    assert not got.is_error and got.data["revision"] == 1, got.text
    second = await _sync(mcp_client, docs_all, "specs/rev.md", "# R\n\nsecond\n")
    assert second["id"] == first["id"]
    got = await mcp_client.call(alice_all, "get_doc", {"id": first["id"]})
    assert not got.is_error, got.text
    assert got.data["revision"] == 2 and "second" in got.data["body"]


async def test_membership_change_reaches_the_next_search(mcp_client, kh_config, seeded_db):
    all_doc = f"doc:{seeded_db['documents']['all']}"
    assert all_doc in _ids(await mcp_client.call(alice_all, "search", {"query": "chunk"}))
    kh_config.groups["all"].members.remove("alice")
    after = _ids(await mcp_client.call(alice_all, "search", {"query": "chunk"}))
    assert all_doc not in after and after == []


# --- invalid requests -------------------------------------------------------------------------------------


def _no_trace(text: str) -> None:
    for mark in TRACE_MARKS:
        assert mark not in text, text


async def _handshake(mcp_client, token: str) -> None:
    init = rpc_body("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                   "clientInfo": {"name": "test", "version": "0"}}, id=0)
    assert (await mcp_client.post(init, token)).status_code == 200
    note = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode()
    await mcp_client.post(note, token)


async def test_invalid_requests_are_refused_without_a_trace(mcp_client, app_settings):
    token = mcp_client.resolver.register(alice_all)
    await _handshake(mcp_client, token)

    empty = await mcp_client.post(b"[]", token)
    assert empty.status_code == 401, empty.text
    _no_trace(empty.text)

    nameless = await mcp_client.post(rpc_body("tools/call", {"arguments": {}}, id=3), token)
    assert nameless.status_code == 401, nameless.text  # the caller middleware's "bad_body" refusal
    _no_trace(nameless.text)

    big = await mcp_client.post(b"x" * (app_settings.max_body_bytes + 1), token)
    assert big.status_code == 413, big.text
    _no_trace(big.text)

    unknown = await mcp_client.post(rpc_body("tools/list", {}, id=4), "test:nobody")
    assert unknown.status_code == 401
    assert unknown.headers["www-authenticate"].startswith("Bearer")
    _no_trace(unknown.text)


async def test_error_answers_name_no_hidden_title(mcp_client, admin):
    secret_title = f"Layoffs {uuid.uuid4()}"
    with_title = add_chunked_doc(admin, "payroll plan", audience="hr", title=secret_title)
    answers = [
        await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{with_title}"}),
        await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{with_title}", "section": "Intro"}),
        await mcp_client.call(alice_all, "get_doc", {"id": "doc:not-a-uuid"}),
        await mcp_client.call(alice_all, "search", {"query": "payroll plan", "min_authority": "nope"}),
        await mcp_client.call(alice_all, "search", {"query": "payroll plan", "audience": "hr"}),
        await mcp_client.call(alice_all, "list_groups"),
    ]
    for res in answers:
        assert secret_title not in res.text and with_title not in res.text, res.text
        assert secret_title not in json.dumps(res.data or {})
        _no_trace(res.text)
    assert all(a.is_error for a in answers[:4])


# --- supersede links ----------------------------------------------------------------------------------------


async def test_supersede_link_across_groups_cannot_be_made(mcp_client, admin, seeded_db):
    hr_doc = (await _sync(mcp_client, docs_hr, "specs/hr.md", "# HR\n\nhr text\n"))["id"]
    old = (await _sync(mcp_client, docs_all, "specs/old.md", "# Old\n\nold text\n"))["id"]
    for key in (docs_all, docs_all_hr):
        refused = await mcp_client.call(key, "sync_document", {
            "source": SOURCE, "source_ref": "specs/cross.md", "title": "Cross", "body": "# C\n\ncross\n",
            "supersedes": [hr_doc]})
        assert refused.is_error, refused.text
        _no_trace(refused.text)
    refused = await mcp_client.call(docs_hr, "sync_document", {
        "source": SOURCE, "source_ref": "specs/cross-hr.md", "title": "Cross", "body": "# C\n\ncross\n",
        "supersedes": [old]})
    assert refused.is_error, refused.text
    assert admin.execute(
        "SELECT count(*) FROM kh.documents WHERE superseded_by IS NOT NULL"
    ).fetchone() == (0,)

    # within one policy the link is made, and both ends are readable to whoever sees one
    new = (await _sync(mcp_client, docs_all, "specs/new.md", "# New\n\nnew text\n", supersedes=[old]))["id"]
    got_old = await mcp_client.call(alice_all, "get_doc", {"id": old})
    assert got_old.data["superseded_by"] == new and got_old.data["lifecycle"] == "superseded"

    for caller in (alice_all, carol_hr):
        for ident in (old, new, hr_doc, *(f"doc:{d}" for d in seeded_db["documents"].values())):
            got = await mcp_client.call(caller, "get_doc", {"id": ident})
            if got.is_error:
                continue
            named = [x for x in [got.data["superseded_by"], *got.data["supersedes"]] if x.startswith("doc:")]
            for link in named:
                linked = await mcp_client.call(caller, "get_doc", {"id": link})
                assert not linked.is_error, (caller.sub, ident, link)
