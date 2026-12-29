"""kh document purge: the definer, the preview, the file queue and the kept row (plan 157, 3.3)."""

from __future__ import annotations

import hashlib
import json
import uuid
from argparse import Namespace

import psycopg
import pytest

from knowledge_hub import cli
from knowledge_hub.admin import document_cmd
from knowledge_hub.admin.document_cmd import DocumentError, do_purge, do_withdraw
from knowledge_hub.distribution.backup import _missing_reference
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.jobs.daily import purge_documents
from knowledge_hub.revisions import lifecycle
from tests.integration.test_process_revision import CFG, main_lane, submit_pdf
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_process_revision import policies as _policies
from tests.support.blobs import SEEDED_BODIES, MemoryBlobStore
from tests.support.fake_converter import FakeConverter
from tests.support.pg import FRESH_DB
from tests.support.principals import KH_CONFIG
from tests.support.seed import add_chunk, add_doc, add_policy

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies

ADMIN = "admin@example.test"


@pytest.fixture
def db(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        yield conn
        conn.commit()


class Flaky(MemoryBlobStore):
    """A store whose deletes fail while ``down`` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.down = False

    async def delete(self, key: str) -> None:
        if self.down:
            raise OSError("down")
        await super().delete(key)


async def make_rich(db, blobs, ref="rich", state="withdrawn") -> str:
    """A document of two revisions and renditions with chunks, jobs and four files."""
    extra = {"withdrawn_at": "now"} if state == "withdrawn" else {}
    doc = add_doc(db, source="lc", source_ref=ref, title=f"Secret {ref}", revision=False, state=state,
                  source_url="https://example.test/x", policy="p", **extra)
    revs = []
    for number in (1, 2):
        sha = hashlib.sha256(f"{ref}{number}".encode()).hexdigest()
        key = f"docs/{doc}/rev{number}/{sha}"
        await blobs.put(key, b"original", "application/pdf")
        (rev,) = db.execute(
            "INSERT INTO kh.document_revisions (document_id, number, blob_key, sha256, size, content_type,"
            " title, policy, digest, state) VALUES (%s, %s, %s, %s, 1, 'application/pdf', 't', 'p', %s,"
            " 'retired') RETURNING id", (doc, number, key, sha, sha)).fetchone()
        revs.append((rev, sha))
        md = f"derived/{doc}/{sha}/cfg/document.md"
        await blobs.put(md, b"md", "text/markdown")
        (rendition,) = db.execute(
            "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, artifacts)"
            " VALUES (gen_random_uuid(), %s, %s, 'cfg', 'docling', 'passed', %s::jsonb) RETURNING id",
            (doc, sha, json.dumps({"markdown": {"key": md}}))).fetchone()
        add_chunk(db, document_id=doc, ordinal=number, rendition_id=rendition)
    db.execute("UPDATE kh.documents SET published_revision = %s, active_rendition = (SELECT id FROM"
               " kh.renditions WHERE document_id = %s LIMIT 1) WHERE id = %s", (revs[0][0], doc, doc))
    db.execute("INSERT INTO kh.index_jobs (kind, payload, state) VALUES"
               " ('process_revision', %s::jsonb, 'queued'), ('index_document', %s::jsonb, 'queued'),"
               " ('index_document', %s::jsonb, 'failed')",
               tuple(json.dumps({"revision_id": str(r)}) for r in (revs[0][0], revs[1][0], revs[1][0])))
    db.commit()
    return doc


def stored(db, blobs) -> set[str]:
    """The keys a backup would find: the store's objects and the files of the seeded rows."""
    records = db.execute("SELECT blob_key FROM kh.records").fetchall()
    return set(blobs.objects) | set(SEEDED_BODIES) | {k for (k,) in records}


def parsed(docs) -> list[uuid.UUID]:
    return lifecycle.parse_ids([f"doc:{d}" for d in docs])


async def purge(db_settings, pool, blobs, docs, confirm=None):
    return await do_purge(db_settings, ADMIN, parsed(docs), confirm=confirm, pool=pool, blobs=blobs)


async def apply(db_settings, pool, blobs, docs):
    digest = (await purge(db_settings, pool, blobs, docs))["digest"]
    return await purge(db_settings, pool, blobs, docs, digest)


def left(db, doc) -> dict[str, int]:
    one = lambda sql: db.execute(sql, (doc,)).fetchone()[0]  # noqa: E731
    return {
        "revisions": one("SELECT count(*) FROM kh.document_revisions WHERE document_id = %s"),
        "renditions": one("SELECT count(*) FROM kh.renditions WHERE document_id = %s"),
        "chunks": one("SELECT count(*) FROM kh.chunks WHERE document_id = %s"),
        "jobs": db.execute(
            "SELECT count(*) FROM kh.index_jobs WHERE kind IN ('process_revision', 'index_document')"
        ).fetchone()[0],
    }


async def test_purge_a_withdrawn_document_leaves_nothing_of_its_content(db, db_settings, indexer_pool):
    blobs = MemoryBlobStore()
    doc = await make_rich(db, blobs)
    other = await make_rich(db, blobs, ref="other", state="published")
    other_objects = {k for k in blobs.objects if str(other) in k}
    assert len(blobs.objects) == 8
    preview = await purge(db_settings, indexer_pool, blobs, [doc])
    assert list(preview) == [
        "digest", "operation", "dry_run", "count", "purged", "already_purged", "warnings", "items"]
    assert (preview["operation"], preview["dry_run"], preview["count"], preview["purged"]) == (
        "purge", True, 1, 1)
    assert preview["warnings"] == [
        "source references stay blocked until each item's blocked_until",
        "backups made before now still hold this content",
    ]
    (item,) = preview["items"]
    assert list(item) == ["id", "audience", "state", "revisions", "pending", "renditions", "chunks",
                          "blocked_until"]
    assert (item["revisions"], item["renditions"], item["chunks"]) == (2, 2, 2)
    assert "Secret" not in json.dumps(preview) and "example.test" not in json.dumps(preview)
    assert left(db, doc)["revisions"] == 2 and len(blobs.objects) == 8  # a dry run changes nothing
    db.commit()
    out = await purge(db_settings, indexer_pool, blobs, [doc], preview["digest"])
    assert list(out) == ["digest", "operation", "dry_run", "count", "purged", "already_purged",
                         "objects_deleted", "objects_pending", "warnings", "items"]
    assert (out["purged"], out["already_purged"], out["objects_pending"]) == (1, 0, 0)
    assert out["objects_deleted"] == 3  # two revision files and the derived prefix
    mine = db.execute(
        "SELECT count(*) FROM kh.index_jobs WHERE payload ->> 'revision_id' IN"
        " (SELECT id::text FROM kh.document_revisions WHERE document_id = %s)", (doc,)).fetchone()
    assert mine == (0,)
    counts = left(db, doc)
    assert (counts["revisions"], counts["renditions"], counts["chunks"]) == (0, 0, 0)
    assert counts["jobs"] == 3  # the published document's jobs are not touched
    assert {k for k in blobs.objects} == other_objects  # only the other document's files remain
    assert left(db, other) == {"revisions": 2, "renditions": 2, "chunks": 2, "jobs": 3}
    row = db.execute("SELECT state, title, labels, source_url, published_revision, active_rendition,"
                     " purged_at IS NOT NULL FROM kh.documents WHERE id = %s", (doc,)).fetchone()
    assert row == ("withdrawn", "", [], None, None, None, True)
    assert db.execute("SELECT actor_sub, actor_type, detail FROM kh.audit_events WHERE action = 'purged'"
                      ).fetchall() == [(f"admin:{ADMIN}", "admin", {
                          "source": "lc", "source_ref": "rich", "revisions": 2, "renditions": 2,
                          "reason": "administrator"})]
    assert _missing_reference(db, stored(db, blobs)) is None
    db.commit()
    again = await apply(db_settings, indexer_pool, blobs, [doc])
    assert (again["purged"], again["already_purged"]) == (0, 1)
    assert db.execute("SELECT count(*) FROM kh.audit_events WHERE action = 'purged'").fetchone() == (1,)
    db.commit()


async def test_a_failed_delete_is_pending_and_resume_finishes_it(db, db_settings, indexer_pool):
    blobs = Flaky()
    doc = await make_rich(db, blobs)
    blobs.down = True
    out = await apply(db_settings, indexer_pool, blobs, [doc])
    assert (out["purged"], out["objects_deleted"], out["objects_pending"]) == (1, 0, 3)
    assert left(db, doc)["revisions"] == 0
    assert any(str(doc) in k for k in blobs.objects)
    assert _missing_reference(db, stored(db, blobs)) is None  # leftover objects do not break a backup
    db.commit()
    blobs.down = False
    done = await document_cmd._drain(indexer_pool, blobs)
    assert done == {"objects_deleted": 3, "objects_pending": 0}
    assert blobs.objects == {}


async def test_a_published_document_is_refused(db, db_settings, indexer_pool):
    blobs = MemoryBlobStore()
    doc = await make_rich(db, blobs, state="published")
    ready = await make_rich(db, blobs, ref="ready")
    for confirm in (None, "0" * 64):
        with pytest.raises(DocumentError) as exc:
            await purge(db_settings, indexer_pool, blobs, [ready, doc], confirm)
        assert str(exc.value) == f"doc:{doc} is not withdrawn; withdraw it first" and exc.value.status == 1
    assert left(db, ready)["revisions"] == 2 and left(db, doc)["revisions"] == 2
    ghost = "00000000-0000-4000-8000-000000000000"
    with pytest.raises(DocumentError, match=f"unknown document doc:{ghost}"):
        await purge(db_settings, indexer_pool, blobs, [ready, ghost])
    db.commit()


async def test_a_live_conversion_blocks_the_purge_and_an_expired_lease_does_not(
    db, db_settings, indexer_pool, fresh_db
):
    blobs = MemoryBlobStore()
    doc = await make_rich(db, blobs)
    rev = db.execute("SELECT id FROM kh.document_revisions WHERE document_id = %s AND number = 2", (doc,)
                     ).fetchone()[0]
    db.execute("INSERT INTO kh.index_jobs (kind, payload, state, attempts, lease_until)"
               " VALUES ('process_revision', %s::jsonb, 'running', 1, now() + interval '10 minutes')",
               (json.dumps({"revision_id": str(rev)}),))
    db.commit()
    with pytest.raises(DocumentError) as exc:
        await purge(db_settings, indexer_pool, blobs, [doc])
    assert str(exc.value) == f"doc:{doc} is being converted; try again when the job ends"
    assert exc.value.status == 1
    # the definer refuses it on its own too, with its own SQLSTATE
    with psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB)) as conn, \
            pytest.raises(psycopg.Error) as err:
        conn.execute("SELECT kh.admin_purge_documents(ARRAY[%s]::uuid[])", (doc,))
    assert err.value.sqlstate == "P0K16"
    assert left(db, doc)["revisions"] == 2
    db.commit()
    db.execute("UPDATE kh.index_jobs SET lease_until = now() - interval '1 minute' WHERE state = 'running'")
    db.commit()
    out = await apply(db_settings, indexer_pool, blobs, [doc])
    assert out["purged"] == 1 and left(db, doc)["revisions"] == 0
    db.commit()


async def test_a_conversion_that_starts_after_the_check_is_refused_by_the_definer(
    db, db_settings, indexer_pool, monkeypatch
):
    blobs = MemoryBlobStore()
    doc = await make_rich(db, blobs)
    rev = db.execute("SELECT id FROM kh.document_revisions WHERE document_id = %s AND number = 2", (doc,)
                     ).fetchone()[0]
    db.execute("INSERT INTO kh.index_jobs (kind, payload, state, attempts, lease_until)"
               " VALUES ('process_revision', %s::jsonb, 'running', 1, now() + interval '10 minutes')",
               (json.dumps({"revision_id": str(rev)}),))
    db.commit()
    async def idle(conn, ids):  # the check sees no job: the job starts before the delete
        return []
    monkeypatch.setattr(lifecycle, "converting", idle)
    digest = (await purge(db_settings, indexer_pool, blobs, [doc]))["digest"]
    with pytest.raises(DocumentError) as exc:
        await purge(db_settings, indexer_pool, blobs, [doc], digest)
    assert str(exc.value) == "a document is being converted; try again when the job ends"
    assert left(db, doc)["revisions"] == 2


async def test_the_row_stays_and_the_source_stays_blocked_until_retention(
    db, db_settings, indexer_pool, mcp_client, deps
):
    deps.embedder = FakeEmbedder()
    add_policy(db, "docs-keep", "all", kind="document", sources=["lc"], content_types=["text/markdown"],
               on_source_delete="keep", on_update="publish")
    db.commit()
    from tests.integration.test_document_lifecycle import FEED as feed

    args = {"source": "lc", "source_ref": "tomb", "title": "T", "body": "# T\n"}
    doc = (await mcp_client.call(feed, "sync_document", args)).data["id"].removeprefix("doc:")
    blobs = MemoryBlobStore()
    sha = hashlib.sha256(b"# T\n").hexdigest()
    (key,) = db.execute(
        "SELECT blob_key FROM kh.document_revisions WHERE document_id = %s", (doc,)).fetchone()
    await blobs.put(key, b"# T\n", "text/markdown")
    db.commit()
    assert sha
    digest = (await do_withdraw(db_settings, ADMIN, parsed([doc]), confirm=None))["digest"]
    await do_withdraw(db_settings, ADMIN, parsed([doc]), confirm=digest)
    out = await apply(db_settings, indexer_pool, blobs, [doc])
    assert out["purged"] == 1 and blobs.objects == {}
    assert db.execute("SELECT state, withdrawn_at IS NOT NULL FROM kh.documents WHERE id = %s", (doc,)
                      ).fetchone() == ("withdrawn", True)
    db.commit()
    again = await mcp_client.call(feed, "sync_document", {**args, "body": "# T\n\nnew\n"})
    assert again.is_error and "withdrawn" in again.text, again.text
    assert db.execute("SELECT count(*) FROM kh.documents WHERE source = 'lc' AND source_ref = 'tomb'"
                      ).fetchone() == (1,)
    db.commit()
    item = out["items"][0]
    withdrawn = db.execute("SELECT (withdrawn_at + make_interval(days => %s))::date::text FROM kh.documents"
                           " WHERE id = %s", (db_settings.document_purge_days, doc)).fetchone()[0]
    assert item["blocked_until"] == withdrawn
    db.commit()
    # kh daily removes the kept row once the retention days have passed
    assert await purge_documents(indexer_pool, blobs, db_settings.document_purge_days) == (0, 0)
    db.execute("UPDATE kh.documents SET withdrawn_at = now() - make_interval(days => %s) WHERE id = %s",
               (db_settings.document_purge_days + 1, doc))
    db.commit()
    assert await purge_documents(indexer_pool, blobs, db_settings.document_purge_days) == (1, 0)
    assert db.execute("SELECT count(*) FROM kh.documents WHERE id = %s", (doc,)).fetchone() == (0,)
    db.commit()


async def test_app_and_indexer_roles_cannot_call_the_definer(db, fresh_db):
    for role in ("kh_app", "kh_indexer"):
        with (
            psycopg.connect(fresh_db.dsn(role, FRESH_DB)) as conn,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
        ):
            conn.execute("SELECT kh.admin_purge_documents(ARRAY[]::uuid[])")


async def test_a_stale_digest_is_refused(db, db_settings, indexer_pool):
    blobs = MemoryBlobStore()
    doc = await make_rich(db, blobs)
    digest = (await purge(db_settings, indexer_pool, blobs, [doc]))["digest"]
    db.execute("INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest, state)"
               " VALUES (%s, 3, 'k3', 'p', 'd3', 'retired')", (doc,))
    db.commit()
    with pytest.raises(DocumentError, match="changed since the preview; preview again") as exc:
        await purge(db_settings, indexer_pool, blobs, [doc], digest)
    assert exc.value.status == 2
    assert left(db, doc)["revisions"] == 3 and len(blobs.objects) == 4
    db.commit()


def test_purge_cli_refusals(tmp_path, capsys, monkeypatch):
    for k in [k for k in __import__("os").environ if k.startswith("KH_")]:
        monkeypatch.delenv(k)
    path = tmp_path / "kh.yaml"
    path.write_text(f"admins: [{ADMIN}]\n")
    base = ["document", "purge", "--config", str(path)]
    doc = "doc:00000000-0000-4000-8000-000000000001"
    assert cli.main([*base, doc, "--by", ADMIN]) == 2
    assert capsys.readouterr().out.strip() == "documents: give --dry-run or --confirm"
    assert cli.main([*base, "--by", ADMIN, "--dry-run"]) == 2
    assert capsys.readouterr().out.strip() == "documents: give document ids or --resume"
    assert cli.main([*base, doc, "--by", ADMIN, "--resume"]) == 2
    assert "--resume takes no ids" in capsys.readouterr().out
    assert cli.main([*base, "nope", "--by", ADMIN, "--dry-run"]) == 2
    assert capsys.readouterr().out.strip() == "documents: nope is not a document id"
    for extra in ([doc, "--dry-run"], ["--resume"]):
        assert cli.main([*base, *extra, "--by", "Pat@Example.test"]) == 1
        assert capsys.readouterr().out.strip() == "documents: pat@example.test is not an administrator"


async def test_no_blob_store_is_refused_before_any_change(db, db_settings, monkeypatch, capsys, tmp_path):
    doc = await make_rich(db, MemoryBlobStore())
    path = tmp_path / "kh.yaml"
    path.write_text(f"admins: [{ADMIN}]\n")
    monkeypatch.setattr(document_cmd, "load_settings", lambda: db_settings)
    args = Namespace(ids=[f"doc:{doc}"], by=ADMIN, config=path, dry_run=True, confirm=None, resume=False)
    with pytest.raises(DocumentError, match="no blob store configured") as exc:
        await document_cmd._purge(args)
    assert exc.value.status == 2
    assert left(db, doc)["revisions"] == 2
    db.commit()


async def test_a_worker_that_claims_a_job_of_a_withdrawn_document_creates_no_rendition(
    admin, fresh_db, policies, db_settings, indexer_pool
):
    fake, blobs = FakeConverter(), MemoryBlobStore()
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 gone")
    doc = got["document_id"]
    digest = (await do_withdraw(db_settings, ADMIN, parsed([doc]), confirm=None))["digest"]
    await do_withdraw(db_settings, ADMIN, parsed([doc]), confirm=digest)
    worker = Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                    kinds=("process_revision",), converter=fake.client(), processing_config=CFG)
    while await worker.run_once():
        pass
    while await main_lane(indexer_pool, blobs).run_once():
        pass
    for table in ("renditions", "chunks"):
        query = f"SELECT count(*) FROM kh.{table} WHERE document_id = %s"
        assert admin.execute(query, (doc,)).fetchone() == (0,)


async def test_a_purge_leaves_the_queue_of_other_documents_to_the_daily_drain(db, db_settings, indexer_pool):
    blobs = MemoryBlobStore()
    doc = await make_rich(db, blobs)
    await blobs.put("docs/elsewhere/1/sha", b"x", "text/plain")
    db.execute(
        "INSERT INTO kh.object_deletions (kind, value, document_id)"
        " VALUES ('key', 'docs/elsewhere/1/sha', %s)",
        (uuid.uuid4(),),
    )
    db.commit()
    out = await apply(db_settings, indexer_pool, blobs, [doc])
    assert (out["objects_deleted"], out["objects_pending"]) == (3, 1)
    assert "docs/elsewhere/1/sha" in blobs.objects
