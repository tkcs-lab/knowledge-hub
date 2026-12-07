"""get_doc: documents and records, hidden rows equal missing rows, bad ids."""

from __future__ import annotations

import hashlib
import uuid
from types import SimpleNamespace

import psycopg
import pytest

from knowledge_hub.mcp.errors import BAD_GET_ID, NOT_FOUND
from knowledge_hub.revisions.store import submit
from tests.support.blobs import MemoryBlobStore
from tests.support.pg import FRESH_DB
from tests.support.principals import alice_all, bob_mgmt, dave_none, wf_token
from tests.support.seed import WHEN, add_doc, add_record

pytestmark = pytest.mark.integration


@pytest.fixture
def blobs() -> MemoryBlobStore:
    return MemoryBlobStore()


@pytest.fixture
def deps(deps, blobs):
    deps.blobs = blobs
    return deps


async def test_get_doc_returns_a_legacy_document(mcp_client, seeded_db):
    key = seeded_db["documents"]["all"]
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{key}"})
    assert not res.is_error, res.text
    got = res.data
    assert (got["id"], got["authority"], got["state"], got["audience"]) == (
        f"doc:{key}", "authoritative", "published", "all")
    assert (got["title"], got["body"], got["review_by"], got["stale"]) == (
        "Doc all", "Body all", "2027-01-01", False)
    assert (got["revision"], got["revision_id"]) == (None, None)
    assert (got["superseded_by"], got["derived_from"]) == ("", [])
    for gone in ("tier", "repo", "path", "commit_sha", "blob_sha", "source_link", "outdated"):
        assert gone not in got


async def test_get_doc_returns_the_record_body_from_the_blob_store(mcp_client, seeded_db, blobs, fresh_db):
    key = seeded_db["records"]["all"]
    blobs.objects[f"records/{key}"] = (b"full record body", "text/plain")
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:  # point the row at the stored blob
        conn.execute("UPDATE kh.records SET blob_key = %s WHERE id = %s", (f"records/{key}", key))
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"rec:{key}"})
    assert not res.is_error, res.text
    assert res.data == {
        "id": f"rec:{key}",
        "authority": "unverified",
        "audience": "all",
        "labels": [],
        "title": "Rec all",
        "body": "full record body",
        "source": "seed",
        "source_ref": "ref-all",
        "source_url": "",
        "occurred_at": "2026-01-02T03:04:05+00:00",
        "written_by": "kh-bot",
        "outdated": False,
        "outdated_at": "",
        "replaced_by": "",
        "note": "",
        "row": "",
    }
    assert "outdated_by" not in res.data


async def test_record_body_falls_back_to_the_excerpt_without_a_blob(mcp_client, seeded_db):
    key = seeded_db["records"]["all"]
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"rec:{key}"})
    assert res.data["body"] == "excerpt"


@pytest.mark.parametrize("who", [bob_mgmt, dave_none, wf_token])
async def test_hidden_equals_missing(mcp_client, seeded_db, who):
    hr_doc = f"doc:{seeded_db['documents']['hr']}"
    hr_rec = f"rec:{seeded_db['records']['hr']}"
    for hidden, missing in ((hr_doc, f"doc:{uuid.uuid4()}"), (hr_rec, f"rec:{uuid.uuid4()}")):
        a = await mcp_client.call(who, "get_doc", {"id": hidden})
        b = await mcp_client.call(who, "get_doc", {"id": missing})
        assert a.is_error and b.is_error
        assert a.text == b.text
        assert a.text.endswith(NOT_FOUND)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "x",
        "doc:",
        "doc:not-a-uuid",
        "raw:" + str(uuid.uuid4()),
        str(uuid.uuid4()),
        "doc:" + str(uuid.uuid4()).upper(),
    ],
)
async def test_bad_ids(mcp_client, seeded_db, bad):
    res = await mcp_client.call(alice_all, "get_doc", {"id": bad})
    assert res.is_error and res.text.endswith(BAD_GET_ID)


async def test_get_doc_shows_the_supersede_marks_of_a_document(mcp_client, seeded_db, fresh_db):
    old, new = seeded_db["documents"]["all"], seeded_db["documents"]["mgmt"]
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        conn.execute("UPDATE kh.documents SET superseded_by = %s WHERE id = %s", (new, old))
        conn.execute("UPDATE kh.documents SET supersedes = %s WHERE id = %s", (["doc-all"], new))
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{old}"})
    assert (res.data["superseded_by"], res.data["supersedes"]) == (f"doc:{new}", [])
    res = await mcp_client.call(bob_mgmt, "get_doc", {"id": f"doc:{new}"})
    assert (res.data["superseded_by"], res.data["supersedes"]) == ("", ["doc-all"])


async def test_get_doc_shows_the_outdated_marks_of_a_record(mcp_client, seeded_db, fresh_db):
    key = seeded_db["records"]["all"]
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        conn.execute(
            "UPDATE kh.records SET outdated = true, outdated_at = %s, outdated_by = 'alice', "
            "outdated_note = 'old', replaced_by = 'doc:x' WHERE id = %s", (WHEN, key))
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"rec:{key}"})
    assert (res.data["outdated"], res.data["outdated_at"], res.data["replaced_by"], res.data["note"]) == (
        True, WHEN.isoformat(), "doc:x", "old")
    assert "outdated_by" not in res.data


@pytest.fixture
def reference_doc(fresh_db, seeded_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        return add_doc(conn, repo="ember-core", path="docs/a.md", authority="reference")


async def test_get_doc_of_a_reference_document_answers_its_authority(mcp_client, reference_doc):
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{reference_doc}"})
    assert not res.is_error, res.text
    assert res.data["authority"] == "reference"


KEY_SUB = "n8n-token:feed"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def add_policy(conn, name: str, **over) -> None:
    row = dict(name=name, audience="all", kind="document", sources=["drive"], scope=[],
               content_types=["text/markdown"], authority="reference", max_authority="authoritative",
               labels=[], operations=["create", "update", "withdraw"], publish="auto", on_update="publish",
               reduced_authority=None, on_source_delete="withdraw", approver_group="mgmt")
    row.update(over)
    cols = list(row)
    conn.execute(f"INSERT INTO kh.policies ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
                 list(row.values()))


async def key_call(cluster, blobs, policy: str, settings):
    """A tool call as a hub key bound to ``policy`` (kh_app, n8n_workflow)."""
    conn = await psycopg.AsyncConnection.connect(cluster.dsn("kh_app", FRESH_DB), autocommit=True)
    await conn.execute(
        "SELECT set_config('kh.audiences', 'all', false),"
        " set_config('kh.principal_type', 'n8n_workflow', false),"
        " set_config('kh.sub', %s, false), set_config('kh.policy', %s, false)", (KEY_SUB, policy))
    return conn, SimpleNamespace(conn=conn, deps=SimpleNamespace(blobs=blobs, settings=settings))


async def submit_doc(
    cluster, blobs, settings, body: bytes, policy: str = "auto", ref: str = "drive:a", **rev
):
    conn, call = await key_call(cluster, blobs, policy, settings)
    try:
        fields = dict(policy=policy, content_type="text/markdown", title="Spec", labels=[],
                      review_by="2027-01-01", supersedes=[], derived_from=[], authority="",
                      source_revision="r1", source_url="", summary="")
        fields.update(rev)
        return await submit(call, {"source": "drive", "source_ref": ref}, fields, body)
    finally:
        await conn.close()


@pytest.fixture
def admin(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        add_policy(conn, "auto")
        add_policy(conn, "slow", publish="approval", on_update="approval")
        yield conn


async def test_get_doc_returns_authority_and_revision(mcp_client, admin, fresh_db, blobs, app_settings):
    seed, gone = add_record(admin), add_record(admin)
    res = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nfirst", title="Spec", labels=[],
                           derived_from=[f"rec:{seed}", f"rec:{gone}"], source_url="https://x.test/a")
    admin.execute("DELETE FROM kh.records WHERE id = %s", (gone,))
    got = (await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{res.document_id}"})).data
    assert got["id"] == f"doc:{res.document_id}"
    assert (got["authority"], got["state"], got["audience"]) == ("reference", "published", "all")
    assert (got["title"], got["body"], got["revision"], got["revision_id"]) == (
        "Spec", "# Spec\n\nfirst", 1, res.revision_id)
    assert (got["source"], got["source_ref"], got["source_url"], got["policy"]) == (
        "drive", "drive:a", "https://x.test/a", "auto")
    assert (got["submitted_by_type"], got["approved_by"], got["superseded_by"]) == ("n8n_workflow", "", "")
    assert got["published_at"] and got["supersedes"] == []
    assert got["derived_from"] == [f"rec:{seed}"]  # a target the caller cannot read is not shown
    second = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nsecond")
    got = (await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{res.document_id}"})).data
    assert (got["body"], got["revision"], got["revision_id"]) == ("# Spec\n\nsecond", 2, second.revision_id)
    for gone in ("tier", "repo", "path", "commit_sha", "blob_sha", "source_link"):
        assert gone not in got


async def test_get_doc_of_a_pending_document_is_not_found(mcp_client, admin, fresh_db, blobs, app_settings):
    res = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nwaiting", policy="slow")
    got = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{res.document_id}"})
    assert got.is_error and got.text.endswith(NOT_FOUND)


async def test_get_doc_fails_closed_on_a_tampered_blob(mcp_client, admin, fresh_db, blobs, app_settings):
    res = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\ntrue")
    [key] = list(blobs.objects)
    blobs.tamper(key, b"# Spec\n\nforged")
    got = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{res.document_id}"})
    assert got.is_error and "forged" not in got.text
