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


async def test_get_doc_returns_a_seeded_document(mcp_client, seeded_db):
    key = seeded_db["documents"]["all"]
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{key}"})
    assert not res.is_error, res.text
    got = res.data
    assert (got["id"], got["authority"], got["state"], got["audience"]) == (
        f"doc:{key}", "authoritative", "published", "all")
    assert (got["title"], got["body"], got["review_by"], got["stale"]) == (
        "Doc all", "Body all", "2027-01-01", False)
    assert got["revision"] == 1 and got["revision_id"]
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
        "hub_url": "",
        "authority_rank": res.data["authority_rank"],
        "lifecycle": "current",
        "citation": "Rec all (record 2026-01-02)",
    }
    assert isinstance(res.data["authority_rank"], int)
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
        return add_doc(conn, authority="reference")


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


async def test_get_doc_of_a_processed_document_returns_extracted_text(mcp_client, seeded_db, fresh_db):
    from tests.support.processed import add_processed_doc

    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        doc, rendition = add_processed_doc(conn, markdown="# Pump\n\nÁrvíztűrő text", state="degraded",
                                           accepted_by="ann@x")
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc}"})
    assert not res.is_error, res.text
    got = res.data
    assert got["body"] == "# Pump\n\nÁrvíztűrő text" and "truncated" not in got
    assert got["content_type"] == "application/pdf"
    assert len(got["original_sha256"]) == 64 and got["original_size"] > 0
    assert got["rendition"]["id"] == rendition and got["rendition"]["state"] == "degraded"
    assert got["rendition"]["accepted_by"] == "ann@x" and got["rendition"]["versions"] == {"docling": "2.0"}
    assert got["rendition"]["quality"] == {"reasons": ["little_text"]} and got["rendition"]["created_at"]


async def test_get_doc_never_returns_original_bytes(mcp_client, seeded_db, fresh_db):
    from tests.support.processed import add_processed_doc

    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        doc, _ = add_processed_doc(conn)
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc}"})
    assert not res.is_error, res.text
    assert "%PDF" not in res.text and "original bytes" not in res.text


async def test_get_doc_cuts_long_extracted_text(mcp_client, seeded_db, fresh_db):
    from tests.support.processed import add_processed_doc

    # 3-byte characters: the cut at 1048576 bytes falls inside one, so it must back off to a boundary
    long = "€" * 400000
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        doc, _ = add_processed_doc(conn, markdown=long)
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc}"})
    assert not res.is_error, res.text
    assert res.data["truncated"] is True
    assert len(res.data["body"].encode()) == 1048575 and set(res.data["body"]) == {"€"}


async def test_native_get_doc_adds_content_type_only(mcp_client, seeded_db):
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{seeded_db['documents']['all']}"})
    assert res.data["content_type"] == "text/markdown"
    assert "rendition" not in res.data and "original_sha256" not in res.data


async def test_get_doc_carries_the_application_link(
    mcp_client, admin, fresh_db, blobs, app_settings, deps, tmp_path
):
    res = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nfirst")
    ident = f"doc:{res.document_id}"
    assert (await mcp_client.call(alice_all, "get_doc", {"id": ident})).data["url"] is None
    session, secret = tmp_path / "session.key", tmp_path / "oidc.secret"
    session.write_bytes(b"s" * 48)
    secret.write_text("s")
    deps.settings = deps.settings.model_copy(update={
        "public_url": "https://hub.example.test/", "oidc_issuer": "https://idp.example.test",
        "oidc_client_id": "cid", "oidc_client_secret_file": secret, "session_key_file": session,
        "web_app": True, "read_page": True})
    got = (await mcp_client.call(alice_all, "get_doc", {"id": ident})).data
    assert got["url"] == f"https://hub.example.test/doc/{res.document_id}"


async def test_get_doc_read_budget_is_per_person(mcp_client, seeded_db, deps, caplog):
    import json
    import logging

    from knowledge_hub.ratelimit import RateLimiter

    deps.opens_limiter = RateLimiter(2, 3600)
    ident = f"doc:{seeded_db['documents']['all']}"
    for _ in range(2):
        assert not (await mcp_client.call(alice_all, "get_doc", {"id": ident})).is_error
    with caplog.at_level(logging.INFO, logger="knowledge_hub.audit"):
        res = await mcp_client.call(alice_all, "get_doc", {"id": ident})
    assert res.is_error and "read budget exceeded; retry in" in res.text
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.name == "knowledge_hub.audit"]
    assert [(line["tool"], line["outcome"]) for line in lines] == [("get_doc", "budget")]
    other = f"doc:{seeded_db['documents']['mgmt']}"  # bob holds mgmt, so his own bucket is untouched
    assert not (await mcp_client.call(bob_mgmt, "get_doc", {"id": other})).is_error


async def test_get_doc_read_budget_also_charges_dataset_rows(mcp_client, deps):
    from knowledge_hub.ratelimit import RateLimiter

    deps.opens_limiter = RateLimiter(2, 3600)
    ident = "row:crm:00000000-0000-4000-8000-000000000001"
    for _ in range(2):
        res = await mcp_client.call(alice_all, "get_doc", {"id": ident})
        assert res.is_error and "read budget" not in res.text
    res = await mcp_client.call(alice_all, "get_doc", {"id": ident})
    assert res.is_error and "read budget exceeded; retry in" in res.text


async def test_get_doc_cuts_a_long_body_at_the_setting(mcp_client, seeded_db, blobs, fresh_db, deps):
    deps.settings = deps.settings.model_copy(update={"mcp_max_body_bytes": 1024})
    key = seeded_db["records"]["all"]
    blobs.objects[f"records/{key}"] = (b"x" * 5000, "text/plain")
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        conn.execute("UPDATE kh.records SET blob_key = %s WHERE id = %s", (f"records/{key}", key))
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"rec:{key}"})
    assert not res.is_error, res.text
    assert len(res.data["body"]) == 1024 and res.data["truncated"] is True


async def test_get_doc_answers_carry_the_citation_fields(mcp_client, seeded_db, blobs, deps, tmp_path):
    session, secret = tmp_path / "session.key", tmp_path / "oidc.secret"
    session.write_bytes(b"s" * 48)
    secret.write_text("s")
    deps.settings = deps.settings.model_copy(update={
        "public_url": "https://hub.example.test", "oidc_issuer": "https://idp.example.test",
        "oidc_client_id": "cid", "oidc_client_secret_file": secret, "session_key_file": session,
        "web_app": True, "read_page": True})
    key = seeded_db["documents"]["all"]
    got = (await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{key}"})).data
    assert got["hub_url"] == f"https://hub.example.test/read/doc:{key}"
    assert isinstance(got["authority_rank"], int) and got["lifecycle"] == "current" and got["updated_at"]
    assert got["citation"] == f"Doc all (rev 1) {got['hub_url']}"
    rec = seeded_db["records"]["all"]
    blobs.objects[f"records/{rec}"] = (b"body", "text/plain")
    got = (await mcp_client.call(alice_all, "get_doc", {"id": f"rec:{rec}"})).data
    assert got["hub_url"] == f"https://hub.example.test/read/rec:{rec}"
    assert isinstance(got["authority_rank"], int) and got["lifecycle"] == "current"
    assert "record 2026-01-02" in got["citation"] and "rev" not in got["citation"]


async def test_get_doc_of_another_group_still_answers_not_found(mcp_client, seeded_db):
    key = seeded_db["documents"]["mgmt"]
    res = await mcp_client.call(dave_none, "get_doc", {"id": f"doc:{key}"})
    assert res.is_error and NOT_FOUND in res.text


async def test_get_doc_rec_with_section_does_not_spend_the_budget(mcp_client, seeded_db, deps):
    from knowledge_hub.ratelimit import RateLimiter

    deps.opens_limiter = RateLimiter(1, 3600)
    args = {"id": "rec:00000000-0000-0000-0000-000000000000", "section": "x"}
    rec = await mcp_client.call(alice_all, "get_doc", args)
    assert rec.is_error and "section" in rec.text
    ident = f"doc:{seeded_db['documents']['all']}"
    assert not (await mcp_client.call(alice_all, "get_doc", {"id": ident})).is_error


async def test_get_doc_whole_says_whether_the_rendition_holds_ai_text(mcp_client, seeded_db, fresh_db):
    from tests.support.processed import add_processed_doc

    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        plain, _ = add_processed_doc(conn, title="Plain scan")
        described, rendition = add_processed_doc(conn, title="Described scan")
        conn.execute(
            "UPDATE kh.renditions SET quality = '{\"reasons\": [\"ai_descriptions\"]}'::jsonb WHERE id = %s",
            (rendition,),
        )
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{described}"})
    assert not res.is_error, res.text
    assert res.data["ai_generated_content"] is True
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{plain}"})
    assert res.data["ai_generated_content"] is False


async def test_native_get_doc_has_no_ai_flag(mcp_client, seeded_db):
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{seeded_db['documents']['all']}"})
    assert "ai_generated_content" not in res.data
