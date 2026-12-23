"""get_doc with section: one heading path or page of the published revision (plan 116, p6)."""

from __future__ import annotations

import psycopg
import pytest

from knowledge_hub.mcp.errors import BAD_ARG, NO_SECTION, NOT_FOUND
from tests.support.blobs import MemoryBlobStore
from tests.support.pg import FRESH_DB
from tests.support.principals import alice_all, dave_none
from tests.support.processed import add_processed_doc
from tests.support.seed import add_chunk, add_doc

pytestmark = pytest.mark.integration


@pytest.fixture
def deps(deps):
    deps.blobs = MemoryBlobStore()
    return deps


def _revision(conn, doc: str) -> str:
    row = conn.execute("SELECT published_revision FROM kh.documents WHERE id = %s", (doc,)).fetchone()
    return str(row[0])


@pytest.fixture
def md_doc(fresh_db, seeded_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        doc = add_doc(conn, title="Guide", body="# Intro\n\n# Setup\n")
        rev = _revision(conn, doc)
        for n, (path, text) in enumerate(
            [("Intro", "intro text"), ("Setup", "setup text"), ("Setup > Install", "install text")]
        ):
            add_chunk(conn, document_id=doc, revision_id=rev, ordinal=n, text=text, heading_path=path)
        other = conn.execute(
            "INSERT INTO kh.document_revisions (document_id, number, blob_key, sha256, size, content_type,"
            " title, labels, supersedes, derived_from, authority, policy, digest, state, published_authority)"
            " SELECT document_id, 2, blob_key || 'x', sha256, size, content_type, title, labels, supersedes,"
            " derived_from, authority, policy, digest, 'retired', published_authority"
            " FROM kh.document_revisions WHERE id = %s RETURNING id",
            (rev,),
        ).fetchone()[0]
        add_chunk(
            conn, document_id=doc, revision_id=other, ordinal=9, text="stale text", heading_path="Setup"
        )
    return doc


async def _get(mcp_client, who, doc, section):
    return await mcp_client.call(who, "get_doc", {"id": f"doc:{doc}", "section": section})


async def test_section_by_exact_heading_path(mcp_client, md_doc):
    res = await _get(mcp_client, alice_all, md_doc, "Intro")
    assert not res.is_error, res.text
    assert res.data["body"] == "intro text"
    assert res.data["section"] == "Intro" and res.data["pages"] == []
    assert res.data["citation"].startswith("Guide (rev 1, Intro)")
    assert "rendition" not in res.data and "original_sha256" not in res.data


async def test_section_does_not_read_the_whole_body(mcp_client, md_doc, deps):
    class NoReads(MemoryBlobStore):
        async def get(self, key: str) -> bytes:
            raise AssertionError("a section read must not fetch the body")

    deps.blobs = NoReads()
    res = await _get(mcp_client, alice_all, md_doc, "Intro")
    assert not res.is_error, res.text
    assert res.data["body"] == "intro text" and "truncated" not in res.data
    assert res.data["content_type"]


async def test_section_by_prefix_includes_nested_and_ignores_other_revisions(mcp_client, md_doc):
    res = await _get(mcp_client, alice_all, md_doc, "Setup")
    assert res.data["body"] == "setup text\n\ninstall text"
    res = await _get(mcp_client, alice_all, md_doc, "Setup > Install")
    assert res.data["body"] == "install text"
    assert "stale text" not in (await _get(mcp_client, alice_all, md_doc, "Setup")).data["body"]


async def test_missing_section(mcp_client, md_doc):
    res = await _get(mcp_client, alice_all, md_doc, "Nope")
    assert res.is_error and res.text.endswith(NO_SECTION)
    res = await _get(mcp_client, alice_all, md_doc, "Set%")
    assert res.is_error and res.text.endswith(NO_SECTION)


async def test_section_by_page(mcp_client, fresh_db, seeded_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        doc, rendition = add_processed_doc(conn, heading_path="Heading", page_from=1, page_to=1)
        rev = _revision(conn, doc)
        conn.execute("UPDATE kh.chunks SET revision_id = %s WHERE document_id = %s", (rev, doc))
        add_chunk(
            conn, document_id=doc, revision_id=rev, ordinal=1, text="page two", heading_path="Next",
            rendition_id=rendition, page_from=2, page_to=3,
        )
    res = await _get(mcp_client, alice_all, doc, "page:2")
    assert not res.is_error, res.text
    assert res.data["body"] == "page two"
    assert res.data["pages"] == [2, 3]
    assert res.data["citation"].startswith("Scan (rev 1, pp. 2-3)")
    assert "rendition" not in res.data and "original_size" not in res.data
    for bad in ("page:0", "page:x", "page:100001"):
        res = await _get(mcp_client, alice_all, doc, bad)
        assert res.is_error and res.text.endswith(BAD_ARG.format(name="section"))
    res = await _get(mcp_client, alice_all, doc, "page:9")
    assert res.is_error and res.text.endswith(NO_SECTION)


async def test_section_for_a_record_is_invalid(mcp_client, seeded_db):
    key = seeded_db["records"]["all"]
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"rec:{key}", "section": "x"})
    assert res.is_error and res.text.endswith(BAD_ARG.format(name="section"))


async def test_hidden_document_is_not_found(mcp_client, md_doc):
    res = await _get(mcp_client, dave_none, md_doc, "Intro")
    assert res.is_error and res.text.endswith(NOT_FOUND)


async def test_section_says_whether_it_holds_an_ai_description(mcp_client, fresh_db, seeded_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        doc, rendition = add_processed_doc(conn, heading_path="Native", page_from=1, page_to=1)
        rev = _revision(conn, doc)
        conn.execute("UPDATE kh.chunks SET revision_id = %s WHERE document_id = %s", (rev, doc))
        add_chunk(
            conn, document_id=doc, revision_id=rev, ordinal=1, text="[AI-generated picture description, "
            "unverified] a valve", heading_path="Pictures", rendition_id=rendition, page_from=2, page_to=2,
        )
        conn.execute(
            "UPDATE kh.chunks SET locator = '{\"ai\": true}'::jsonb WHERE document_id = %s AND ordinal = 1",
            (doc,),
        )
    with_ai = await _get(mcp_client, alice_all, doc, "Pictures")
    assert not with_ai.is_error, with_ai.text
    assert with_ai.data["ai_generated_content"] is True
    by_page = await _get(mcp_client, alice_all, doc, "page:2")
    assert by_page.data["ai_generated_content"] is True
    without = await _get(mcp_client, alice_all, doc, "Native")
    assert without.data["ai_generated_content"] is False


async def test_section_of_a_native_document_has_no_ai_flag(mcp_client, md_doc):
    res = await _get(mcp_client, alice_all, md_doc, "Setup")
    assert not res.is_error, res.text
    assert "ai_generated_content" not in res.data
