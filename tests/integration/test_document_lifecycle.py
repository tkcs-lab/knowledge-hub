"""kh document list and withdraw: listing, preview, digest and the administrator's definer (plan 157, 3.2)."""

from __future__ import annotations

import asyncio
import json

import psycopg
import pytest

from knowledge_hub.admin.document_cmd import DocumentError, do_list, do_withdraw
from knowledge_hub.auth.claims import Caller
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.revisions import lifecycle
from tests.support.pg import FRESH_DB
from tests.support.principals import KH_CONFIG, alice_all
from tests.support.seed import add_chunk, add_doc, add_policy

pytestmark = pytest.mark.integration

ADMIN = "admin@example.test"
CONFIG = KH_CONFIG
FEED = Caller(
    sub="key:keep",
    principal_type="n8n_workflow",
    email=None,
    audiences=frozenset({"all"}),
    token_id=None,
    policy="docs-keep",
)


@pytest.fixture
def db(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        yield conn
        conn.commit()


def make(db, ref, state="published", audience="all", chunks=1, **extra) -> str:
    doc = add_doc(db, source="lc", source_ref=ref, audience=audience, state=state, title=f"T {ref}", **extra)
    if state != "draft":
        for n in range(chunks):
            add_chunk(db, document_id=doc, ordinal=n)
    db.commit()
    return doc


def ids(items) -> list[str]:
    return [item["id"] for item in items]


async def listing(db_settings, **kw):
    return await do_list(
        db_settings,
        CONFIG,
        audience=None,
        source="lc",
        policy=None,
        states=kw.pop("states", ["published"]),
        limit=kw.pop("limit", 100),
        after=None,
        **kw,
    )


async def withdraw(db_settings, docs, confirm=None):
    return await do_withdraw(
        db_settings, ADMIN, lifecycle.parse_ids([f"doc:{d}" for d in docs]), confirm=confirm
    )


async def apply(db_settings, docs):
    digest = (await withdraw(db_settings, docs))["digest"]
    return await withdraw(db_settings, docs, digest)


# -- listing ---------------------------------------------------------------------------------------


async def test_list_published_documents_in_id_order_without_content(db, db_settings):
    docs = [make(db, f"d{n}") for n in range(3)]
    make(db, "draft", state="draft")
    make(db, "gone", state="withdrawn")
    page = await listing(db_settings)
    assert ids(page["items"]) == [f"doc:{d}" for d in sorted(docs)]
    assert page["next"] is None
    item = page["items"][0]
    assert list(item) == [
        "id",
        "audience",
        "local_only",
        "state",
        "source",
        "source_ref",
        "source_url",
        "title",
        "policy",
        "authority",
        "published_revision",
        "latest_revision",
        "revisions",
        "pending",
        "renditions",
        "superseded_by",
        "updated_at",
        "withdrawn_at",
        "purged_at",
    ]
    assert item["state"] == "published" and item["published_revision"] == 1 and item["revisions"] == 1
    assert item["pending"] == 0 and item["renditions"] == 0 and item["purged_at"] is None
    assert "body" not in item and "excerpt" not in item and "text" not in item
    assert "Body" not in json.dumps(page)


async def test_withdrawn_and_draft_only_on_request(db, db_settings):
    pub, draft, gone = make(db, "p"), make(db, "d", state="draft"), make(db, "g", state="withdrawn")
    page = await listing(db_settings, states=["draft", "withdrawn"])
    assert sorted(ids(page["items"])) == sorted([f"doc:{draft}", f"doc:{gone}"])
    assert f"doc:{pub}" not in ids(page["items"])
    states = {i["id"]: i for i in page["items"]}
    assert states[f"doc:{draft}"]["published_revision"] is None and states[f"doc:{draft}"]["revisions"] == 0


async def test_list_filters_and_pages(db, db_settings):
    docs = sorted(make(db, f"f{n}") for n in range(5))
    other = make(db, "other", audience="mgmt")
    everything = await listing(db_settings)
    assert f"doc:{other}" in ids(everything["items"])
    page = await do_list(
        db_settings,
        CONFIG,
        audience="mgmt",
        source="lc",
        policy=None,
        states=["published"],
        limit=10,
        after=None,
    )
    assert ids(page["items"]) == [f"doc:{other}"]
    seen, after = [], None
    while True:
        page = await do_list(
            db_settings,
            CONFIG,
            audience="all",
            source="lc",
            policy=None,
            states=["published"],
            limit=2,
            after=after,
        )
        seen += ids(page["items"])
        if page["next"] is None:
            break
        assert len(page["items"]) == 2
        after = page["next"]
    assert seen == [f"doc:{d}" for d in docs]
    nothing = await do_list(
        db_settings,
        CONFIG,
        audience=None,
        source="lc",
        policy="nope",
        states=["published"],
        limit=5,
        after=None,
    )
    assert nothing == {"items": [], "next": None}


async def test_local_only_follows_config_and_database(db, db_settings):
    doc = make(db, "secret", audience="hr")
    assert (await listing(db_settings))["items"][0]["local_only"] is False
    db.execute("UPDATE kh.groups SET local_only = true WHERE name = 'hr'")
    db.commit()
    assert (await listing(db_settings))["items"][0]["local_only"] is True
    db.execute("UPDATE kh.groups SET local_only = false WHERE name = 'hr'")
    db.commit()
    marked = KH_CONFIG.model_copy(deep=True)
    marked.groups["hr"].local_only = True
    page = await do_list(
        db_settings,
        marked,
        audience="hr",
        source="lc",
        policy=None,
        states=["published"],
        limit=5,
        after=None,
    )
    assert ids(page["items"]) == [f"doc:{doc}"] and page["items"][0]["local_only"] is True


async def test_indexer_role_can_run_the_listing(db, fresh_db, db_settings):
    doc = make(db, "idx")
    with psycopg.connect(fresh_db.dsn("kh_indexer", FRESH_DB)) as conn:
        assert conn.execute("SELECT count(*) FROM kh.document_revisions").fetchone() is not None
    from knowledge_hub.db.pool import make_indexer_pool

    pool = make_indexer_pool(db_settings)
    await pool.open()
    try:
        async with pool.connection() as conn:
            items, _ = await lifecycle.list_documents(conn, states=["published", "draft"])
            assert f"doc:{doc}" in ids(items)
            preview = await lifecycle.preview(
                conn, "withdraw", [lifecycle.parse_id(f"doc:{doc}")], lock=False
            )
            assert preview[0]["chunks"] == 1
    finally:
        await pool.close()


# -- withdraw --------------------------------------------------------------------------------------


async def test_preview_changes_nothing(db, db_settings):
    doc = make(db, "pv", chunks=2)
    out = await withdraw(db_settings, [doc])
    assert list(out) == [
        "digest",
        "operation",
        "dry_run",
        "count",
        "withdrawn",
        "already_withdrawn",
        "warnings",
        "items",
    ]
    assert (out["operation"], out["dry_run"], out["count"], out["withdrawn"], out["already_withdrawn"]) == (
        "withdraw",
        True,
        1,
        1,
        0,
    )
    assert out["items"] == [
        {
            "id": f"doc:{doc}",
            "audience": "all",
            "state": "published",
            "revisions": 1,
            "pending": 0,
            "renditions": 0,
            "chunks": 2,
        }
    ]
    assert len(out["digest"]) == 64
    assert "T pv" not in json.dumps(out) and "source_ref" not in json.dumps(out)
    assert db.execute("SELECT state FROM kh.documents WHERE id = %s", (doc,)).fetchone() == ("published",)
    assert db.execute("SELECT count(*) FROM kh.chunks WHERE document_id = %s", (doc,)).fetchone() == (2,)
    assert db.execute("SELECT count(*) FROM kh.audit_events WHERE action = 'withdrawn'").fetchone() == (0,)
    db.commit()


async def test_withdraw_under_a_keep_policy(db, db_settings, mcp_client):
    add_policy(
        db,
        "docs-keep",
        "all",
        kind="document",
        sources=["lc"],
        content_types=["text/markdown"],
        on_source_delete="keep",
        on_update="publish",
    )
    db.commit()
    res = await mcp_client.call(
        FEED, "sync_document", {"source": "lc", "source_ref": "k", "title": "K", "body": "# K\n"}
    )
    assert not res.is_error, res.text
    doc = res.data["id"].removeprefix("doc:")
    assert db.execute("SELECT on_source_delete FROM kh.policies WHERE name = 'docs-keep'").fetchone() == (
        "keep",
    )
    gone = await mcp_client.call(FEED, "withdraw_documents", {"source": "lc", "source_refs": ["k"]})
    assert gone.is_error  # the feed cannot: its policy keeps documents
    db.commit()
    out = await apply(db_settings, [doc])
    assert (out["dry_run"], out["withdrawn"], out["already_withdrawn"]) == (False, 1, 0)
    row = db.execute(
        "SELECT state, withdrawn_at IS NOT NULL, published_revision IS NOT NULL"
        " FROM kh.documents WHERE id = %s",
        (doc,),
    ).fetchone()
    assert row == ("withdrawn", True, True)
    assert db.execute(
        "SELECT state FROM kh.document_revisions WHERE document_id = %s", (doc,)
    ).fetchall() == [("retired",)]
    assert db.execute("SELECT count(*) FROM kh.chunks WHERE document_id = %s", (doc,)).fetchone() == (0,)
    assert db.execute(
        "SELECT actor_sub, actor_type, target, policy, detail FROM kh.audit_events WHERE action = 'withdrawn'"
    ).fetchall() == [
        (
            f"admin:{ADMIN}",
            "admin",
            f"doc:{doc}",
            "docs-keep",
            {"source": "lc", "source_ref": "k", "reason": "administrator"},
        ),
    ]
    db.commit()
    # the feed's sync of the same source_ref is refused
    again = await mcp_client.call(
        FEED, "sync_document", {"source": "lc", "source_ref": "k", "title": "K", "body": "# K\n\nnew\n"}
    )
    assert again.is_error and "withdrawn" in again.text, again.text


async def test_withdraw_hides_the_document_at_once(db, db_settings, mcp_client, deps):
    deps.embedder = FakeEmbedder()
    add_policy(
        db,
        "docs-keep",
        "all",
        kind="document",
        sources=["lc"],
        content_types=["text/markdown"],
        on_source_delete="keep",
        on_update="publish",
    )
    db.commit()
    res = await mcp_client.call(
        FEED, "sync_document", {"source": "lc", "source_ref": "h", "title": "H", "body": "# H\n"}
    )
    doc = res.data["id"]
    db.execute("UPDATE kh.documents SET state = 'published' WHERE id = %s", (doc.removeprefix("doc:"),))
    add_chunk(db, document_id=doc.removeprefix("doc:"), text="hidden quokka")
    db.commit()
    visible = await mcp_client.call(alice_all, "search", {"query": "hidden quokka"})
    assert doc in visible.text
    await apply(db_settings, [doc.removeprefix("doc:")])
    after = await mcp_client.call(alice_all, "search", {"query": "hidden quokka"})
    assert doc not in after.text


async def test_draft_and_pending_revision_are_withdrawn(db, db_settings):
    draft = make(db, "dr", state="draft")
    pend = make(db, "pe")
    db.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest, state)"
        " VALUES (%s, 2, 'k2', 'p', 'd2', 'pending')",
        (pend,),
    )
    db.commit()
    preview = await withdraw(db_settings, [draft, pend])
    assert {i["id"]: (i["state"], i["pending"]) for i in preview["items"]} == {
        f"doc:{draft}": ("draft", 0),
        f"doc:{pend}": ("published", 1),
    }
    out = await apply(db_settings, [draft, pend])
    assert out["withdrawn"] == 2
    assert db.execute(
        "SELECT state FROM kh.document_revisions WHERE document_id = %s ORDER BY number", (pend,)
    ).fetchall() == [("retired",), ("retired",)]
    assert db.execute("SELECT state FROM kh.documents WHERE id = %s", (draft,)).fetchone() == ("withdrawn",)
    db.commit()


async def test_withdraw_again_changes_nothing(db, db_settings):
    doc = make(db, "again")
    await apply(db_settings, [doc])
    before = db.execute("SELECT withdrawn_at, updated_at FROM kh.documents WHERE id = %s", (doc,)).fetchone()
    events = db.execute("SELECT count(*) FROM kh.audit_events WHERE action = 'withdrawn'").fetchone()
    db.commit()
    out = await apply(db_settings, [doc, doc])  # duplicates count once
    assert (out["count"], out["withdrawn"], out["already_withdrawn"]) == (1, 0, 1)
    assert (
        db.execute("SELECT withdrawn_at, updated_at FROM kh.documents WHERE id = %s", (doc,)).fetchone()
        == before
    )
    assert db.execute("SELECT count(*) FROM kh.audit_events WHERE action = 'withdrawn'").fetchone() == events
    db.commit()


async def test_digest_is_stale_after_a_new_revision(db, db_settings):
    doc = make(db, "stale")
    digest = (await withdraw(db_settings, [doc]))["digest"]
    db.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest, state)"
        " VALUES (%s, 2, 'k2', 'p', 'd2', 'pending')",
        (doc,),
    )
    db.commit()
    with pytest.raises(DocumentError, match="changed since the preview; preview again") as exc:
        await withdraw(db_settings, [doc], digest)
    assert exc.value.status == 2
    assert db.execute("SELECT state FROM kh.documents WHERE id = %s", (doc,)).fetchone() == ("published",)
    db.commit()
    with pytest.raises(DocumentError, match="changed since the preview"):
        await withdraw(db_settings, [doc], "0" * 64)


async def test_an_unknown_id_refuses_the_whole_call(db, db_settings):
    doc = make(db, "known")
    ghost = "00000000-0000-4000-8000-000000000000"
    for confirm in (None, "0" * 64):
        with pytest.raises(DocumentError) as exc:
            await withdraw(db_settings, [doc, ghost], confirm)
        assert str(exc.value) == f"unknown document doc:{ghost}" and exc.value.status == 1
    assert db.execute("SELECT state FROM kh.documents WHERE id = %s", (doc,)).fetchone() == ("published",)
    db.commit()


async def test_app_and_indexer_roles_cannot_call_the_definer(db, fresh_db):
    for role in ("kh_app", "kh_indexer"):
        with (
            psycopg.connect(fresh_db.dsn(role, FRESH_DB)) as conn,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
        ):
            conn.execute("SELECT kh.admin_withdraw_documents(ARRAY[]::uuid[])")


async def test_a_sync_waits_for_the_withdrawal_lock_and_is_then_refused(db, fresh_db, mcp_client):
    add_policy(
        db,
        "docs-keep",
        "all",
        kind="document",
        sources=["lc"],
        content_types=["text/markdown"],
        on_source_delete="keep",
        on_update="publish",
    )
    db.commit()
    args = {"source": "lc", "source_ref": "race", "title": "R", "body": "# R\n"}
    doc = (await mcp_client.call(FEED, "sync_document", args)).data["id"].removeprefix("doc:")
    holder = psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB))
    try:
        holder.execute(
            "SELECT set_config('kh.sub', 'admin:a', true), set_config('kh.principal_type', 'admin', true)"
        )
        holder.execute("SELECT kh.admin_withdraw_documents(ARRAY[%s]::uuid[])", (doc,))
        task = asyncio.create_task(mcp_client.call(FEED, "sync_document", {**args, "body": "# R\n\nnew\n"}))
        await asyncio.sleep(0.7)
        assert not task.done()  # waits on the row lock
        holder.commit()
        res = await asyncio.wait_for(task, 10)
    finally:
        holder.close()
    assert res.is_error and "withdrawn" in res.text, res.text
