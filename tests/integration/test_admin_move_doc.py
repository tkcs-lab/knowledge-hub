"""kh move for documents: through kh.move_document, the id stays (plan 109, 3.6 and 3.11)."""

from __future__ import annotations

import hashlib
import logging

import psycopg
import pytest

from knowledge_hub.admin.move_cmd import do_move
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.mcp import errors
from knowledge_hub.mcp.errors import KhError
from knowledge_hub.mcp.server import Deps
from tests.support.bearer import TestBearerResolver
from tests.support.mcp_client import HOST
from tests.support.pg import FRESH_DB
from tests.support.seed import add_chunk, add_doc, add_record

pytestmark = pytest.mark.integration

ADMIN = "admin@example.test"


@pytest.fixture
def app_settings(db_settings, tmp_path):
    key = tmp_path / "cursor.key"
    key.write_bytes(b"k" * 32)
    return db_settings.model_copy(update={"env": "test", "allowed_hosts": HOST, "cursor_key_file": key})


@pytest.fixture
def deps(app_settings, kh_config, app_pool, indexer_pool) -> Deps:
    return Deps(
        settings=app_settings, config=kh_config, app_pool=app_pool, indexer_pool=indexer_pool,
        embedder=FakeEmbedder(), bearer=TestBearerResolver(kh_config),
    )


@pytest.fixture
def db(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        yield conn
        conn.commit()


def make_doc(db, ref="guide", authority="reference", state="published", **extra) -> tuple[str, str | None]:
    """A document of the group ``all`` with one published revision and one chunk; ``(id, revision id)``."""
    doc = add_doc(
        db, source="drive", source_ref=ref, policy="slow", authority=authority, state=state,
        revision=False, **extra
    )
    if state == "draft":
        db.commit()
        return doc, None
    sha = hashlib.sha256(ref.encode()).hexdigest()
    rev = db.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, sha256, size, content_type, title,"
        " policy, digest, state, published_authority) VALUES (%s, 1, %s, %s, 1, 'text/markdown', 'Doc',"
        " 'slow', 'd', 'published', %s) RETURNING id",
        (doc, f"docs/{doc}/r/{sha}", sha, authority),
    ).fetchone()[0]
    db.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (rev, doc))
    add_chunk(db, document_id=doc, revision_id=str(rev))
    db.commit()
    return doc, str(rev)


async def move(deps, id, from_group="all", to_group="mgmt", declassify=False):
    return await do_move(deps, ADMIN, id, from_group, to_group, declassify=declassify)


async def refused(deps, id, from_group="all", to_group="mgmt", declassify=False) -> str:
    with pytest.raises(KhError) as exc:
        await move(deps, id, from_group, to_group, declassify)
    return exc.value.text


async def test_document_move_keeps_its_id(deps, db):
    doc, rev = make_doc(db)
    res = await move(deps, f"doc:{doc}")
    assert res == {
        "authority": "reference", "id": f"doc:{doc}", "from_group": "all", "to_group": "mgmt", "moved": True,
    }
    assert db.execute(
        "SELECT audience, published_revision::text, state FROM kh.documents WHERE id = %s", (doc,)
    ).fetchone() == ("mgmt", rev, "published")
    db.commit()
    q = "SELECT audience FROM kh.chunks WHERE document_id = %s"
    assert db.execute(q, (doc,)).fetchall() == [("mgmt",)]
    q = "SELECT count(*) FROM kh.document_revisions WHERE document_id = %s"
    assert db.execute(q, (doc,)).fetchone() == (1,)
    assert db.execute(
        "SELECT actor_sub, actor_type, action, target, detail FROM kh.audit_events WHERE action = 'moved'"
    ).fetchall() == [(f"admin:{ADMIN}", "admin", "moved", f"doc:{doc}", {"from": "all", "to": "mgmt"})]
    assert db.execute(
        "SELECT payload ->> 'revision_id' FROM kh.index_jobs WHERE kind = 'index_document'"
    ).fetchall() == [(rev,)]
    db.commit()


async def test_draft_document_moves(deps, db):
    doc, _ = make_doc(db, ref="draft", state="draft")
    assert (await move(deps, f"doc:{doc}"))["moved"] is True
    assert db.execute("SELECT audience FROM kh.documents WHERE id = %s", (doc,)).fetchone() == ("mgmt",)
    assert db.execute("SELECT count(*) FROM kh.index_jobs WHERE kind = 'index_document'").fetchone() == (0,)
    db.commit()


async def test_wrong_from_group(deps, db):
    doc, _ = make_doc(db)
    assert await refused(deps, f"doc:{doc}", from_group="mgmt", to_group="all") == errors.MOVE_WRONG_GROUP


async def test_same_group_is_bad_arg(deps, db):
    doc, _ = make_doc(db)
    assert await refused(deps, f"doc:{doc}", "all", "all") == errors.BAD_ARG.format(name="to_group")


async def test_inactive_target_group(deps, db):
    doc, _ = make_doc(db)
    assert await refused(deps, f"doc:{doc}", "all", "nowhere") == errors.AUDIENCE_NOT_HELD


async def test_target_with_same_source_and_ref_is_conflict(deps, db):
    doc, _ = make_doc(db)
    add_doc(db, audience="mgmt", source="drive", source_ref="guide", policy="slow")
    db.commit()
    assert await refused(deps, f"doc:{doc}") == errors.MOVE_CONFLICT
    assert db.execute("SELECT audience FROM kh.documents WHERE id = %s", (doc,)).fetchone() == ("all",)
    db.commit()


async def test_superseded_document_is_linked(deps, db):
    newer, _ = make_doc(db, ref="newer")
    doc, _ = make_doc(db, superseded_by=newer)
    assert await refused(deps, f"doc:{doc}") == errors.MOVE_LINKED
    assert await refused(deps, f"doc:{newer}") == errors.MOVE_LINKED  # it supersedes the other one


async def test_document_named_by_a_record_is_linked(deps, db):
    doc, _ = make_doc(db)
    add_record(
        db, outdated=True, outdated_at="2026-01-01T00:00:00Z", outdated_by="alice", replaced_by=f"doc:{doc}"
    )
    db.commit()
    assert await refused(deps, f"doc:{doc}") == errors.MOVE_LINKED


async def test_withdrawn_document_is_refused(deps, db):
    doc, _ = make_doc(db, state="withdrawn", withdrawn_at="2026-01-01T00:00:00Z")
    assert "withdrawn" in await refused(deps, f"doc:{doc}")


async def test_unknown_document_is_not_found(deps, db):
    assert await refused(deps, "doc:00000000-0000-4000-8000-000000000000") == errors.NOT_FOUND


async def test_log_line(deps, db, caplog):
    doc, _ = make_doc(db)
    with caplog.at_level(logging.INFO, logger="knowledge_hub.tools"):
        await move(deps, f"doc:{doc}")
    assert f"move_item sub=admin:{ADMIN} id=doc:{doc} from=all to=mgmt" in caplog.text


@pytest.mark.parametrize("where", ["config", "database"])
async def test_move_out_of_a_local_only_group_needs_declassify(deps, db, where):
    doc, _ = make_doc(db, audience="hr")
    if where == "config":
        deps.config = deps.config.model_copy(deep=True)  # the shared config stays as it is
        deps.config.groups["hr"].local_only = True
    else:
        db.execute("UPDATE kh.groups SET local_only = true WHERE name = 'hr'")
    db.commit()
    assert await refused(deps, f"doc:{doc}", "hr", "all") == "hr is local-only; add --declassify"
    assert db.execute("SELECT audience FROM kh.documents WHERE id = %s", (doc,)).fetchone() == ("hr",)
    db.commit()
    assert (await move(deps, f"doc:{doc}", "hr", "all", declassify=True))["moved"] is True
    # the flag is audited whichever place marks the group
    assert db.execute("SELECT detail FROM kh.audit_events WHERE action = 'moved'").fetchall() == [
        ({"from": "hr", "to": "all", "declassify": True},)
    ]
    db.commit()


async def test_move_into_a_group_marked_only_in_kh_yaml_leaves_a_tombstone(deps, db):
    doc, _ = make_doc(db)
    deps.config = deps.config.model_copy(deep=True)
    deps.config.groups["hr"].local_only = True  # marked in kh.yaml, not applied to kh.groups yet
    assert db.execute("SELECT local_only FROM kh.groups WHERE name = 'hr'").fetchone() == (False,)
    db.commit()
    await move(deps, f"doc:{doc}", "all", "hr")
    assert db.execute("SELECT audience, source, source_ref FROM kh.document_moves").fetchall() == [
        ("all", "drive", "guide")
    ]
    db.commit()


async def test_old_feed_cannot_republish_a_moved_document(mcp_client, deps, db):
    from knowledge_hub.auth.claims import Caller
    from tests.support.blobs import MemoryBlobStore
    from tests.support.seed import add_policy

    add_policy(
        db, "docs-all", "all", kind="document", sources=["git:docs"], content_types=["text/markdown"],
        on_update="publish",
    )
    db.execute("UPDATE kh.groups SET local_only = true WHERE name = 'hr'")
    db.commit()
    deps.blobs = MemoryBlobStore()
    feed = Caller(
        sub="key:all", principal_type="n8n_workflow", email=None, audiences=frozenset({"all"}), token_id=None,
        policy="docs-all",
    )
    args = {"source": "git:docs", "source_ref": "a.md", "title": "A", "body": "# A\n\ntext\n"}
    res = await mcp_client.call(feed, "sync_document", args)
    assert not res.is_error, res.text
    doc = res.data["id"].removeprefix("doc:")
    await move(deps, f"doc:{doc}", "all", "hr")
    again = await mcp_client.call(feed, "sync_document", {**args, "body": "# A\n\nchanged\n"})
    assert again.is_error and "withdrawn" in again.text, again.text
    assert db.execute(
        "SELECT audience, count(*) OVER () FROM kh.documents WHERE source_ref = 'a.md'"
    ).fetchall() == [("hr", 1)]
    db.commit()
