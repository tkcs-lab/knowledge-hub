"""sync_document, withdraw_documents and list_source_documents under a key's document policy (plan 109)."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from knowledge_hub.auth.claims import Caller
from knowledge_hub.mcp.errors import BAD_ARG, BAD_LABEL, BAD_TEXT, TOO_LARGE
from knowledge_hub.policy.engine import AUTHORITY_ABOVE_MAX, DENIED
from tests.support.blobs import MemoryBlobStore
from tests.support.pg import FRESH_DB
from tests.support.principals import alice_all
from tests.support.seed import add_chunk, add_policy

pytestmark = pytest.mark.integration

SOURCE = "git:docs"


def _key(name: str, policy: str | None, *groups: str) -> Caller:
    return Caller(sub=f"key:{name}", principal_type="n8n_workflow", email=None,
                  audiences=frozenset(groups or ("all",)), token_id=None, policy=policy)


# Policies (group all, source git:docs): ``auto`` publishes new text and updates, ``reduced`` publishes
# updates one rank lower, ``approval`` publishes new text and holds updates, ``manual`` holds everything,
# ``keeper`` keeps documents whose source was deleted. ``other`` belongs to group mgmt and another source.
auto = _key("auto", "docs-auto")
reduced = _key("reduced", "docs-reduced")
approval = _key("approval", "docs-approval")
manual = _key("manual", "docs-manual")
keeper = _key("keeper", "docs-keeper")
other = _key("other", "docs-other", "mgmt")
no_policy = _key("nopolicy", None)
record_key = _key("rec", "wf-all")
pdf = _key("pdf", "docs-pdf")


def _args(ref: str = "specs/a.md", body: str = "# A\n\nfirst text\n", **over) -> dict:
    return {"source": SOURCE, "source_ref": ref, "title": "Spec A", "body": body, **over}


@pytest.fixture
def blobs() -> MemoryBlobStore:
    return MemoryBlobStore()


@pytest.fixture
def deps(deps, blobs):
    deps.blobs = blobs
    return deps


@pytest.fixture
def admin(seeded_db, fresh_db):
    """Superuser connection to the seeded database (RLS does not apply): policies, fixtures and checks."""
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        common = dict(kind="document", sources=[SOURCE], content_types=["text/markdown"],
                      authority="unverified", max_authority="reference", publish="auto")
        add_policy(conn, "docs-auto", "all", on_update="publish", **common)
        add_policy(conn, "docs-reduced", "all", authority="reference", on_update="publish_reduced",
                   reduced_authority="unverified", **{k: v for k, v in common.items() if k != "authority"})
        add_policy(conn, "docs-approval", "all", on_update="approval", **common)
        add_policy(conn, "docs-manual", "all", on_update="approval",
                   **{**common, "publish": "approval"})
        add_policy(conn, "docs-keeper", "all", on_update="publish", on_source_delete="keep", **common)
        add_policy(conn, "docs-colon", "all", on_update="publish", **{**common, "sources": ["a:b", "a"]})
        add_policy(conn, "docs-other", "mgmt", on_update="publish",
                   **{**common, "sources": ["wiki"]})
        add_policy(conn, "docs-pdf", "all", on_update="publish",
                   **{**common, "content_types": ["text/markdown", "application/pdf"]})
        yield conn


def _one(admin, sql: str, *params):
    return admin.execute(sql, params).fetchone()


def _revisions(admin, ref: str = "specs/a.md") -> list[tuple]:
    return admin.execute(
        "SELECT r.number, r.state, r.authority, r.published_authority FROM kh.document_revisions r"
        " JOIN kh.documents d ON d.id = r.document_id WHERE d.source_ref = %s ORDER BY r.number", (ref,)
    ).fetchall()


async def _sync(mcp_client, caller, **over):
    res = await mcp_client.call(caller, "sync_document", _args(**over))
    assert not res.is_error, res.text
    return res.data


async def test_sync_unchanged_creates_no_revision(mcp_client, admin, blobs):
    first = await _sync(mcp_client, auto)
    assert first["state"] == "published" and first["number"] == 1 and first["unchanged"] is False
    assert first["id"].startswith("doc:") and first["review_url"] == ""
    again = await _sync(mcp_client, auto)
    assert again["unchanged"] is True and again["revision"] == first["revision"]
    assert again["id"] == first["id"] and again["number"] == 1
    assert _revisions(admin) == [(1, "published", "unverified", "unverified")]
    assert len(blobs.objects) == 1  # the second blob was dropped again


async def test_history_after_a_published_update_lists_both_revisions(mcp_client, admin, fresh_db):
    """The reader's History (kh.document_history) after revision 1 and 2 went through the real flow."""
    first = await _sync(mcp_client, auto, body="old text")
    second = await _sync(mcp_client, auto, body="new text")
    assert (first["number"], second["number"]) == (1, 2)
    assert [r[:2] for r in _revisions(admin)] == [(1, "retired"), (2, "published")]
    doc_id = first["id"].removeprefix("doc:")
    with psycopg.connect(fresh_db.dsn("kh_app", FRESH_DB), autocommit=True) as app:
        app.execute(
            "SELECT set_config('kh.audiences', 'all', false),"
            " set_config('kh.principal_type', 'person', false),"
            " set_config('kh.sub', 'u:a@example.test', false)"
        )
        rows = [r[0] for r in app.execute("SELECT kh.document_history(%s)", (doc_id,)).fetchall()]
    assert [(r["number"], r["state"]) for r in rows] == [(2, "published"), (1, "retired")]


async def test_key_lists_only_own_source_documents(mcp_client, admin):
    first = await _sync(mcp_client, auto, source_revision="r1")
    await _sync(mcp_client, auto, ref="specs/b.md", body="b", source_revision="r2")
    listed = await mcp_client.call(auto, "list_source_documents", {"source": SOURCE})
    assert not listed.is_error, listed.text
    assert [i["source_ref"] for i in listed.data["items"]] == ["specs/a.md", "specs/b.md"]
    head = listed.data["items"][0]
    assert head["id"] == first["id"] and head["state"] == "published" and head["source_revision"] == "r1"
    assert len(head["sha256"]) == 64 and listed.data["cursor"] == ""
    page = await mcp_client.call(auto, "list_source_documents", {"source": SOURCE, "limit": 1})
    assert [i["source_ref"] for i in page.data["items"]] == ["specs/a.md"]
    assert page.data["cursor"] == "specs/a.md"
    rest = await mcp_client.call(
        auto, "list_source_documents", {"source": SOURCE, "limit": 1, "cursor": page.data["cursor"]}
    )
    assert [i["source_ref"] for i in rest.data["items"]] == ["specs/b.md"] and rest.data["cursor"] == ""
    # a source of another policy answers empty, and so does a key of another policy for this source
    wiki = await mcp_client.call(other, "list_source_documents", {"source": SOURCE})
    assert wiki.data == {"items": [], "cursor": ""}
    foreign = await mcp_client.call(auto, "list_source_documents", {"source": "wiki"})
    assert foreign.data == {"items": [], "cursor": ""}
    same_source_other_policy = await mcp_client.call(keeper, "list_source_documents", {"source": SOURCE})
    assert same_source_other_policy.data == {"items": [], "cursor": ""}


async def test_update_blob_key_uses_the_document_id(mcp_client, admin, blobs):
    first = await _sync(mcp_client, auto, body="old text")
    second = await _sync(mcp_client, auto, body="new text")
    doc_id = first["id"].removeprefix("doc:")
    assert second["id"] == first["id"]
    keys = [r[0] for r in admin.execute(
        "SELECT blob_key FROM kh.document_revisions WHERE document_id = %s ORDER BY number", (doc_id,)
    ).fetchall()]
    assert len(keys) == 2 and all(k.startswith(f"docs/{doc_id}/") for k in keys)
    assert second["revision"] in keys[1]


async def test_update_published_automatically(mcp_client, admin):
    first = await _sync(mcp_client, auto, body="old text")
    second = await _sync(mcp_client, auto, body="new text")
    assert second["state"] == "published" and second["number"] == 2 and second["review_url"] == ""
    assert second["id"] == first["id"]
    assert _revisions(admin) == [(1, "retired", "unverified", "unverified"),
                                 (2, "published", "unverified", "unverified")]
    got = await mcp_client.call(alice_all, "get_doc", {"id": first["id"]})
    assert got.data["body"] == "new text"


async def test_update_published_with_reduced_authority(mcp_client, admin):
    first = await _sync(mcp_client, reduced, body="old text")
    assert first["state"] == "published"
    assert _revisions(admin) == [(1, "published", "reference", "reference")]
    second = await _sync(mcp_client, reduced, body="changed text")
    assert second["state"] == "published" and second["number"] == 2
    assert _revisions(admin) == [
        (1, "retired", "reference", "reference"),
        (2, "published", "reference", "unverified"),
        (3, "pending", "reference", None),  # restores the requested authority once approved
    ]
    doc = first["id"].removeprefix("doc:")
    assert _one(admin, "SELECT authority FROM kh.documents WHERE id = %s", doc) == ("unverified",)


async def test_update_waits_for_approval(mcp_client, admin):
    first = await _sync(mcp_client, approval, body="old text")
    assert first["state"] == "published"
    second = await _sync(mcp_client, approval, body="new text")
    assert second["state"] == "pending" and second["number"] == 2 and second["unchanged"] is False
    assert second["review_url"] == ""  # the review page is off in this deployment
    assert _revisions(admin) == [(1, "published", "unverified", "unverified"),
                                 (2, "pending", "unverified", None)]
    got = await mcp_client.call(alice_all, "get_doc", {"id": first["id"]})
    assert got.data["body"] == "old text"
    # sending the waiting text again changes nothing
    again = await _sync(mcp_client, approval, body="new text")
    assert again["unchanged"] is True and again["revision"] == second["revision"]


async def test_review_url_names_the_review_page_when_it_is_on(mcp_client, admin, deps, tmp_path):
    key_file = tmp_path / "review-db-password"
    key_file.write_text("x")
    secret = tmp_path / "oidc.secret"
    secret.write_text("s")
    on = {
        "public_url": "https://hub.example.test", "oidc_issuer": "https://idp.example.test",
        "oidc_client_id": "cid", "oidc_client_secret_file": secret,
    }
    # the state `kh setup` leaves: password file set, session key not yet -> no page, no url
    deps.settings = deps.settings.model_copy(update={**on, "db_review_password_file": key_file})
    assert (await _sync(mcp_client, manual, ref="specs/q.md"))["review_url"] == ""
    # with the web application on, the link is the application's review page
    session = tmp_path / "session.key"
    session.write_bytes(b"s" * 48)
    deps.settings = deps.settings.model_copy(update={"session_key_file": session, "web_app": True})
    web = await _sync(mcp_client, manual)
    assert web["state"] == "pending"
    assert web["review_url"] == f"https://hub.example.test/reviews/{web['revision']}"
    assert (await _sync(mcp_client, auto, ref="specs/p.md"))["review_url"] == ""


async def test_source_deletion_withdraws_document(mcp_client, admin):
    keep = await _sync(mcp_client, auto, ref="specs/keep.md", body="keep")
    gone = await _sync(mcp_client, auto, ref="specs/gone.md", body="gone")
    add_chunk(admin, document_id=gone["id"].removeprefix("doc:"), text="chunk of gone")
    res = await mcp_client.call(auto, "withdraw_documents",
                                {"source": SOURCE, "source_refs": ["specs/gone.md", "specs/never.md"]})
    assert not res.is_error, res.text
    assert res.data == {"withdrawn": 1, "not_found": ["specs/never.md"]}
    assert _one(admin, "SELECT state FROM kh.documents WHERE id = %s", gone["id"].removeprefix("doc:")) == (
        "withdrawn",
    )
    assert _one(admin, "SELECT count(*) FROM kh.chunks WHERE document_id = %s",
                gone["id"].removeprefix("doc:")) == (0,)
    assert _one(admin, "SELECT state FROM kh.documents WHERE id = %s", keep["id"].removeprefix("doc:")) == (
        "published",
    )
    assert _one(admin, "SELECT count(*) FROM kh.audit_events WHERE action = 'withdrawn'") == (1,)
    assert (await mcp_client.call(alice_all, "get_doc", {"id": gone["id"]})).is_error
    # a withdrawn document cannot be synced again, and a second withdrawal finds nothing
    again = await mcp_client.call(auto, "sync_document", _args(ref="specs/gone.md", body="gone"))
    assert again.is_error and "withdrawn" in again.text
    twice = await mcp_client.call(
        auto, "withdraw_documents", {"source": SOURCE, "source_refs": ["specs/gone.md"]}
    )
    assert twice.data == {"withdrawn": 0, "not_found": ["specs/gone.md"]}


async def test_withdraw_follows_policy(mcp_client, admin):
    await _sync(mcp_client, keeper)
    kept = await mcp_client.call(
        keeper, "withdraw_documents", {"source": SOURCE, "source_refs": ["specs/a.md"]}
    )
    assert kept.is_error and kept.text.endswith("this policy keeps documents whose source was deleted")
    # a key of another policy cannot withdraw the document, and a too long list is refused
    own = await _sync(mcp_client, auto, ref="specs/own.md")
    foreign = await mcp_client.call(
        manual, "withdraw_documents", {"source": SOURCE, "source_refs": ["specs/own.md"]}
    )
    assert foreign.data == {"withdrawn": 0, "not_found": ["specs/own.md"]}
    assert _one(admin, "SELECT state FROM kh.documents WHERE id = %s", own["id"].removeprefix("doc:")) == (
        "published",
    )
    many = await mcp_client.call(auto, "withdraw_documents",
                                 {"source": SOURCE, "source_refs": [f"r{i}" for i in range(501)]})
    assert many.is_error and "at most 500" in many.text


async def test_sync_source_outside_scope_refused(mcp_client, admin):
    res = await mcp_client.call(auto, "sync_document", _args() | {"source": "wiki"})
    assert res.is_error and res.text.endswith(DENIED)
    assert _one(admin, "SELECT count(*) FROM kh.documents WHERE source_ref = 'specs/a.md'") == (0,)
    bad_type = await mcp_client.call(auto, "sync_document", _args(content_type="text/html"))
    assert bad_type.is_error and bad_type.text.endswith(DENIED)
    too_high = await mcp_client.call(auto, "sync_document", _args(authority="authoritative"))
    assert too_high.is_error and too_high.text.endswith(AUTHORITY_ABOVE_MAX)
    for caller in (no_policy, record_key):
        res = await mcp_client.call(caller, "sync_document", _args())
        assert res.is_error and res.text.endswith(DENIED)
    rows = admin.execute(
        "SELECT policy, detail->>'reason', detail->>'tool' FROM kh.audit_events"
        " WHERE action = 'policy_denied' ORDER BY id"
    ).fetchall()
    assert rows == [("docs-auto", "source", "sync_document"), ("docs-auto", "content_type", "sync_document"),
                    ("docs-auto", "authority_above_max", "sync_document"),
                    (None, "no_policy", "sync_document"), ("wf-all", "no_policy", "sync_document")]
    assert _one(admin, "SELECT count(*) FROM kh.document_revisions WHERE policy NOT LIKE 'wf-%%'") == (0,)


async def test_synced_document_with_control_characters_refused(mcp_client, admin, blobs):
    for body in ("text ‮ hidden", "a\x07b", "<!-- note -->", "<script>x</script>", "a⁦b"):
        res = await mcp_client.call(auto, "sync_document", _args(body=body))
        assert res.is_error and res.text.endswith(BAD_TEXT), body
    res = await mcp_client.call(auto, "sync_document", _args(title="bad ‮ title"))
    assert res.is_error and res.text.endswith(BAD_TEXT)
    for title in ("", "  ", "two\nlines"):
        res = await mcp_client.call(auto, "sync_document", _args(title=title))
        assert res.is_error and res.text.endswith(BAD_ARG.format(name="title"))
    nul = await mcp_client.call(auto, "sync_document", _args(body="a\x00b"))
    assert nul.is_error and nul.text.endswith(BAD_ARG.format(name="body"))
    assert _one(admin, "SELECT count(*) FROM kh.documents WHERE source = %s", SOURCE) == (0,)
    assert _one(admin, "SELECT count(*) FROM kh.document_revisions WHERE policy NOT LIKE 'wf-%%'") == (0,)
    assert blobs.objects == {}
    ok = await mcp_client.call(auto, "sync_document", _args(body="tab\there\nand a newline"))
    assert not ok.is_error, ok.text


async def test_sync_argument_rules(mcp_client, admin, deps, blobs):
    unknown = await mcp_client.call(auto, "sync_document", _args(labels=["nope"]))
    assert unknown.is_error and unknown.text.endswith(BAD_LABEL)
    date = await mcp_client.call(auto, "sync_document", _args(review_by="2027-13-40"))
    assert date.is_error and date.text.endswith(BAD_ARG.format(name="review_by"))
    for url in ("javascript:alert(1)", "data:text/html,x", "ftp://h/x", "/relative"):
        bad = await mcp_client.call(auto, "sync_document", _args(source_url=url))
        assert bad.is_error and bad.text.endswith(BAD_ARG.format(name="source_url")), url
    deps.settings = deps.settings.model_copy(update={"max_record_bytes": 10})
    big = await mcp_client.call(auto, "sync_document", _args(body="x" * 11))
    assert big.is_error and big.text.endswith(TOO_LARGE)
    human = await mcp_client.call(alice_all, "sync_document", _args())
    assert human.is_error
    assert _one(admin, "SELECT count(*) FROM kh.documents WHERE source = %s", SOURCE) == (0,)
    assert blobs.objects == {}
    web = await mcp_client.call(auto, "sync_document",
                                _args(body="fine", source_url="https://example.test/a"))
    assert not web.is_error, web.text


async def test_sync_links_are_checked(mcp_client, admin):
    res = await mcp_client.call(auto, "sync_document",
                                _args(derived_from=["rec:00000000-0000-0000-0000-000000000000"]))
    assert res.is_error and res.text.endswith("derived_from or supersedes is invalid")
    assert _one(admin, "SELECT count(*) FROM kh.document_revisions WHERE policy NOT LIKE 'wf-%%'") == (0,)



async def test_colons_in_source_and_ref_never_collide_on_doc_key(mcp_client, admin):
    colon = _key("colon", "docs-colon")
    one = await _sync(mcp_client, colon, source="a:b", source_ref="c")
    two = await _sync(mcp_client, colon, source="a", source_ref="b:c")
    assert one["id"] != two["id"]
    keys = admin.execute("SELECT doc_key FROM kh.documents WHERE source IN ('a:b', 'a')").fetchall()
    assert len({k[0] for k in keys}) == 2


async def test_sync_with_upload_and_body_is_refused(mcp_client, admin, blobs):
    upload = f"upl:{uuid.uuid4()}"
    res = await mcp_client.call(pdf, "sync_document",
                                _args(content_type="application/pdf", upload=upload))
    assert res.is_error and res.text.endswith(BAD_ARG.format(name="body"))
    # an upload names a processed type: a native type with an upload is refused too
    res = await mcp_client.call(pdf, "sync_document", _args(body="", upload=upload))
    assert res.is_error and res.text.endswith(BAD_ARG.format(name="content_type"))
    assert _revisions(admin) == [] and blobs.objects == {}


async def test_processed_type_without_upload_is_refused(mcp_client, admin, blobs):
    for body in ("%PDF-1.7 text", ""):
        res = await mcp_client.call(pdf, "sync_document", _args(body=body, content_type="application/pdf"))
        assert res.is_error and res.text.endswith(BAD_ARG.format(name="content_type"))
    # a policy that does not list the type refuses it as before
    res = await mcp_client.call(auto, "sync_document", _args(content_type="application/pdf"))
    assert res.is_error and res.text.endswith(DENIED)
    assert _revisions(admin) == [] and blobs.objects == {}
