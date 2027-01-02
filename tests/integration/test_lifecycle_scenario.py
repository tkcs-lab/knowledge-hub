"""End-to-end cleanup of a synthetic installation (plan 157, p7).

Four groups: ``all`` (shared) and ``vault`` (local only) stay; ``evalpub`` (shared) and ``evalloc`` (local
only) are the evaluation groups. Each holds documents; two datasets mirror records. The administrator lists,
withdraws, purges (one store failure, then ``kh document purge --resume``), deletes a dataset, lets the
retention purge remove the kept rows and removes the evaluation groups. After each step the retained groups
are byte-for-byte what they were, no backup reference dangles, and the MCP tool list holds no lifecycle tool.
All names are synthetic.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any

import psycopg
import pytest

from knowledge_hub import cli
from knowledge_hub.admin import document_cmd
from knowledge_hub.admin.document_cmd import do_list, do_purge, do_withdraw
from knowledge_hub.config import GroupConfig
from knowledge_hub.datasets import cli as dataset_cli
from knowledge_hub.datasets.model import Column
from knowledge_hub.distribution.backup import _missing_reference
from knowledge_hub.jobs.daily import purge_documents
from knowledge_hub.mcp.server import build_mcp
from knowledge_hub.revisions import lifecycle
from knowledge_hub.setup.postgres import PostgresStep
from tests.integration.test_confidential_matrix import (
    ALL_TOOLS,
    LOCAL_HOST,
    LOCAL_URL,
    PUBLIC_HOST,
    _settings,
)
from tests.support.blobs import SEEDED_BODIES, MemoryBlobStore
from tests.support.datasets import make_dataset, migrator_dsn
from tests.support.oauth_app import booted_stack, stack_config
from tests.support.pg import FRESH_DB
from tests.support.seed import add_chunk, add_chunked_doc, add_policy, vector_literal

pytestmark = pytest.mark.integration

ADMIN = "admin@example.test"
STAY = ("all", "vault")
EVAL = ("evalpub", "evalloc")
LOCAL = ("vault", "evalloc")
WORD = {"all": "marmot", "vault": "lemur", "evalpub": "gannet", "evalloc": "ibex"}
BODY = "zq7body"  # in every body, so a listing that carries body text is caught
NAME_COLS = (Column("name", "text", "Name", 0, embed=True, filterable=True),)


class Flaky(MemoryBlobStore):
    """A store whose deletes fail while ``down`` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.down = False

    async def delete(self, key: str) -> None:
        if self.down:
            raise OSError("down")
        await super().delete(key)


def scenario_config():
    cfg = stack_config()
    cfg.admins = [ADMIN]
    cfg.groups["vault"] = GroupConfig(members=["sam"], approvers=["sam"], local_only=True)
    cfg.groups["evalpub"] = GroupConfig(members=["sam"], approvers=["sam"])
    cfg.groups["evalloc"] = GroupConfig(members=["sam"], approvers=["sam"], local_only=True)
    return cfg


async def rich_doc(db, blobs, audience: str, ref: str) -> str:
    """A published document of two revisions (one original file each) and two renditions with chunks."""
    word = WORD[audience]
    doc = _doc(db, audience, ref, revision=False)
    revs = []
    for number in (1, 2):
        sha = hashlib.sha256(f"{ref}{number}".encode()).hexdigest()
        key = f"docs/{doc}/rev{number}/{sha}"
        await blobs.put(key, f"# {ref} {BODY} {word}".encode(), "text/markdown")
        (rev,) = db.execute(
            "INSERT INTO kh.document_revisions (document_id, number, blob_key, sha256, size, content_type,"
            " title, policy, digest, state, published_authority, authority) VALUES (%s, %s, %s, %s, 1,"
            " 'text/markdown', %s, %s, %s, %s, %s, 'authoritative') RETURNING id",
            (doc, number, key, sha, f"Title {ref}", f"wf-{audience}", sha,
             "published" if number == 2 else "retired", "authoritative"),
        ).fetchone()
        revs.append(rev)
        md = f"derived/{doc}/{sha}/cfg/document.md"
        await blobs.put(md, b"md", "text/markdown")
        (rendition,) = db.execute(
            "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, artifacts)"
            " VALUES (gen_random_uuid(), %s, %s, 'cfg', 'docling', 'passed', %s::jsonb) RETURNING id",
            (doc, sha, json.dumps({"markdown": {"key": md}})),
        ).fetchone()
        text = f"{word} {ref} chunk {number}"
        add_chunk(db, document_id=doc, ordinal=number, rendition_id=rendition, revision_id=rev, text=text,
                  audience=audience, embedding=vector_literal(text), embedding_model="fake")
    db.execute("UPDATE kh.documents SET published_revision = %s, active_rendition = (SELECT id FROM"
               " kh.renditions WHERE document_id = %s LIMIT 1) WHERE id = %s", (revs[1], doc, doc))
    return doc


def _doc(db, audience: str, ref: str, **extra: Any) -> str:
    from tests.support.seed import add_doc

    return add_doc(db, audience=audience, source="lc", source_ref=ref, title=f"Title {ref}",
                   policy=f"wf-{audience}", body=f"# {ref} {BODY} {WORD[audience]}", **extra)


def plain_doc(db, audience: str, ref: str) -> str:
    text = f"{WORD[audience]} {ref} chunk"
    return add_chunked_doc(db, text, audience=audience, source="lc", source_ref=ref, title=f"Title {ref}",
                           policy=f"wf-{audience}", body=f"# {ref} {BODY} {WORD[audience]}")


def add_dataset(fresh_db, name: str, audiences: tuple[str, ...]) -> None:
    make_dataset(fresh_db, name, audiences=audiences, columns=NAME_COLS)
    with psycopg.connect(migrator_dsn(fresh_db), autocommit=True) as conn:
        for audience in audiences:
            conn.execute(
                f"INSERT INTO kh_data.{name} (_key, _audience, _source_updated_at, name)"
                " VALUES (%s, %s, now(), %s)", (f"{name}-{audience}", audience, f"{WORD[audience]} row"))
        for rec, audience in conn.execute(
                "SELECT id, audience FROM kh.records WHERE source = %s", (f"dataset:{name}",)).fetchall():
            text = f"{WORD[audience]} row chunk"
            add_chunk(conn, record_id=str(rec), text=text, audience=audience,
                      embedding=vector_literal(text), embedding_model="fake")


class World:
    def __init__(self, db, fresh_db, db_settings, indexer_pool, blobs, public, local) -> None:
        self.db, self.fresh_db, self.settings = db, fresh_db, db_settings
        self.pool, self.blobs, self.public, self.local = indexer_pool, blobs, public, local
        self.config = scenario_config()
        self.keys: dict[str, str] = {}
        self.docs: dict[str, list[str]] = {}
        self.rich: str = ""

    def stack(self, group: str):
        return self.local if group in LOCAL else self.public

    async def tool(self, group: str, tool: str, args: dict[str, Any]):
        return await self.stack(group).mcp_call(self.keys[group], tool, args)

    async def hits(self, group: str, kind: str = "doc:") -> list[str]:
        query = {"query": f"{WORD[group]} chunk", "min_authority": "unverified"}
        res = await self.tool(group, "search", query)
        assert not res.is_error, res.text
        return sorted(h["id"] for h in res.data["hits"] if h["id"].startswith(kind))

    def sql(self, query: str, params: tuple = ()) -> list[tuple]:
        return self.db.execute(query, params).fetchall()

    def stored(self) -> set[str]:
        records = self.sql("SELECT blob_key FROM kh.records")
        return set(self.blobs.objects) | set(SEEDED_BODIES) | {k for (k,) in records}

    def backup_ok(self) -> None:
        assert _missing_reference(self.db, self.stored()) is None

    def retained(self) -> list[Any]:
        """Everything the retained groups own, for a before-and-after comparison."""
        keep = list(STAY)
        queries = [
            "SELECT to_jsonb(d) FROM kh.documents d WHERE audience = ANY(%s) ORDER BY id",
            "SELECT to_jsonb(r) FROM kh.document_revisions r JOIN kh.documents d ON d.id = r.document_id"
            " WHERE d.audience = ANY(%s) ORDER BY r.id",
            "SELECT to_jsonb(r) FROM kh.renditions r JOIN kh.documents d ON d.id = r.document_id"
            " WHERE d.audience = ANY(%s) ORDER BY r.id",
            "SELECT to_jsonb(r) FROM kh.records r WHERE audience = ANY(%s) ORDER BY id",
            "SELECT to_jsonb(c) FROM kh.chunks c WHERE audience = ANY(%s) ORDER BY id",
            "SELECT to_jsonb(k) FROM kh_data.keepds k ORDER BY _id",
        ]
        out = [self.sql(q, (keep,) if "%s" in q else ()) for q in queries]
        files = sorted(k for (k,) in self.sql(
            "SELECT blob_key FROM kh.document_revisions r JOIN kh.documents d ON d.id = r.document_id"
            " WHERE d.audience = ANY(%s)", (keep,)))
        out.append([(k, k in self.blobs.objects or k in SEEDED_BODIES) for k in files])
        return out

    async def settled(self) -> list[Any]:
        """The retained rows once the background workers are idle and two reads agree (F18): a worker of the
        booted stacks may still be indexing the seeded documents, and its write would otherwise differ the
        snapshot from the later check."""
        last = None
        for _ in range(60):
            busy = self.sql("SELECT count(*) FROM kh.index_jobs WHERE state IN ('queued', 'running')")[0][0]
            now = self.retained()
            if not busy and now == last:
                return now
            last = now
            await asyncio.sleep(0.5)
        raise AssertionError("the background workers did not settle")

    async def citations(self) -> dict[str, list[Any]]:
        got = {}
        for group in STAY:
            res = await self.tool(group, "search", {"query": f"{WORD[group]} chunk",
                                                    "min_authority": "unverified"})
            assert not res.is_error, res.text
            got[group] = sorted(json.dumps(h, sort_keys=True) for h in res.data["hits"])
            assert got[group], group
        return got

    async def tool_names(self) -> set[str]:
        return {t.name for t in await build_mcp(self.public.deps).list_tools()} | {
            t.name for t in await build_mcp(self.local.deps).list_tools()}

    async def check(self, retained: list[Any], citations: dict[str, list[Any]]) -> None:
        """After every step: retained groups unchanged, no dangling reference, no lifecycle tool."""
        assert self.retained() == retained
        assert await self.citations() == citations
        self.backup_ok()
        names = await self.tool_names()
        assert names <= set(ALL_TOOLS), sorted(names - set(ALL_TOOLS))
        assert not [n for n in names if any(w in n for w in ("purge", "lifecycle"))]
        assert "list_documents" not in names and "delete_dataset" not in names

    def audit(self, action: str) -> list[tuple]:
        return self.sql("SELECT actor_sub, actor_type, target, detail FROM kh.audit_events WHERE action = %s"
                        " ORDER BY id", (action,))


@pytest.fixture
async def world(db_settings, fresh_db, seeded_db, indexer_pool, tmp_path, monkeypatch):
    blobs = Flaky()
    monkeypatch.setattr("knowledge_hub.deps.make_blob_store", lambda settings: blobs)
    db = psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True)
    for group in ("vault", "evalpub", "evalloc"):
        db.execute("INSERT INTO kh.groups (name, local_only) VALUES (%s, %s)", (group, group in LOCAL))
    for group in ("vault", *EVAL):
        add_policy(db, f"wf-{group}", group)
    (tmp_path / "local").mkdir()
    cfg = scenario_config
    async with booted_stack(db_settings, fresh_db, seeded_db, tmp_path, read=True, config=cfg(),
                            extra=_settings(tmp_path, PUBLIC_HOST)) as public:
        async with booted_stack(db_settings, fresh_db, seeded_db, tmp_path / "local", read=True, config=cfg(),
                                public_url=LOCAL_URL, scope="kh:read",
                                extra=_settings(tmp_path / "local", LOCAL_HOST, trust_zone="local",
                                                oauth_dcr=False, oauth_scopes="kh:read")) as local:
            w = World(db, fresh_db, db_settings, indexer_pool, blobs, public, local)
            for group in (*STAY, *EVAL):
                w.keys[group] = await w.stack(group).create_key(group, ALL_TOOLS, name=f"k-{group}")
                db.execute("UPDATE kh.api_keys SET policy = %s WHERE id = %s",
                           (f"wf-{group}", w.keys[group].split(".", 1)[0].removeprefix("khk_")))
            # the documents: two plain in every group, one rich in each evaluation group and a retained one
            for group in (*STAY, *EVAL):
                w.docs[group] = [plain_doc(db, group, f"{group}-a"), plain_doc(db, group, f"{group}-b")]
            w.rich = await rich_doc(db, blobs, "evalpub", "rich-pub")
            w.docs["evalpub"].append(w.rich)
            w.docs["evalloc"].append(await rich_doc(db, blobs, "evalloc", "rich-loc"))
            w.docs["all"].append(await rich_doc(db, blobs, "all", "rich-all"))
            add_dataset(fresh_db, "keepds", ("all",))  # a dataset never mixes local-only and shared groups
            add_dataset(fresh_db, "evalds", ("evalpub",))
            yield w
    db.close()


def ids(w: World, *groups: str) -> list[str]:
    return [f"doc:{d}" for g in groups for d in w.docs[g]]


async def test_cleanup_of_the_evaluation_groups_end_to_end(world: World, monkeypatch, tmp_path, capsys):
    w, db = world, world.db
    cfg, settings = w.config, w.settings
    evals = [d for g in EVAL for d in w.docs[g]]
    eval_ids = lifecycle.parse_ids(ids(w, *EVAL))
    mine = {d for g in (*STAY, *EVAL) for d in w.docs[g]}
    before, cites = await w.settled(), await w.citations()
    for group in EVAL:
        assert len(await w.hits(group)) >= 1, group
    assert w.sql("SELECT count(*) FROM kh.records WHERE source = 'dataset:evalds'") == [(1,)]
    w.backup_ok()

    # 1. the listing is complete, stable across two runs, and holds no body text
    async def listing(**kw):
        return await do_list(settings, cfg, states=["published", "draft", "withdrawn"], limit=500, after=None,
                             audience=None, source=None, policy=None, **kw)

    first, second = await listing(), await listing()
    assert first == second and first["next"] is None
    listed = {i["id"] for i in first["items"]}
    assert {f"doc:{d}" for d in mine} <= listed
    assert len(listed) == db.execute("SELECT count(*) FROM kh.documents").fetchone()[0]
    assert BODY not in json.dumps(first) and all(WORD[g] not in json.dumps(first) for g in WORD)
    local_flags = {i["audience"]: i["local_only"] for i in first["items"] if i["audience"] in WORD}
    assert local_flags == {"all": False, "vault": True, "evalpub": False, "evalloc": True}
    pages, after = [], None
    while True:
        page = await do_list(settings, cfg, states=["published", "draft", "withdrawn"], limit=4, after=after,
                             audience=None, source=None, policy=None)
        pages += page["items"]
        after = page["next"]
        if after is None:
            break
    assert pages == first["items"]
    await w.check(before, cites)

    # 2. preview and withdraw the evaluation documents; the public and the local app stop returning them
    preview = await do_withdraw(settings, ADMIN, eval_ids, confirm=None)
    assert (preview["dry_run"], preview["withdrawn"], preview["count"]) == (True, len(evals), len(evals))
    assert db.execute("SELECT count(*) FROM kh.documents WHERE state = 'withdrawn'").fetchone() == (0,)
    assert w.audit("withdrawn") == []
    await w.check(before, cites)
    done = await do_withdraw(settings, ADMIN, eval_ids, confirm=preview["digest"])
    assert (done["dry_run"], done["withdrawn"], done["already_withdrawn"]) == (False, len(evals), 0)
    for group in EVAL:
        assert await w.hits(group) == [], group
        for doc in w.docs[group]:
            res = await w.tool(group, "get_doc", {"id": f"doc:{doc}"})
            assert res.is_error, (group, res.text)
    assert len(await w.hits("evalpub", "rec:")) == 1  # the dataset's mirror stays until the dataset goes
    assert len(w.audit("withdrawn")) == len(evals)
    assert {a[0] for a in w.audit("withdrawn")} == {f"admin:{ADMIN}"}
    await w.check(before, cites)

    # 3. purge with one injected store failure, then resume through the command path
    purge_preview = await do_purge(settings, ADMIN, eval_ids, confirm=None, pool=w.pool, blobs=w.blobs)
    assert purge_preview["purged"] == len(evals)
    w.blobs.down = True
    out = await do_purge(
        settings, ADMIN, eval_ids, confirm=purge_preview["digest"], pool=w.pool, blobs=w.blobs)
    # the empty prefixes of the plain documents succeed without a store call; every real object fails
    assert out["purged"] == len(evals) and out["objects_pending"] > 0
    assert w.sql("SELECT count(*) FROM kh.object_deletions WHERE last_error = 'OSError'")[0][0] > 0
    assert any(str(d) in k for d in evals for k in w.blobs.objects)  # files are still there
    assert w.sql("SELECT count(*) FROM kh.document_revisions r JOIN kh.documents d ON d.id = r.document_id"
                 " WHERE d.audience = ANY(%s)", (list(EVAL),)) == [(0,)]
    await w.check(before, cites)  # a leftover object breaks no backup
    w.blobs.down = False
    path = tmp_path / "kh.yaml"
    path.write_text("")
    monkeypatch.setattr(document_cmd, "load_config", lambda p: cfg)
    monkeypatch.setattr(document_cmd, "load_settings",
                        lambda: settings.model_copy(update={"s3_endpoint": "http://blobs.test.example:9000",
                                                           "embed_provider": "fake"}))
    capsys.readouterr()
    argv = ["document", "purge", "--resume", "--by", ADMIN, "--config", str(path)]
    code = await asyncio.to_thread(cli.main, argv)
    resumed = capsys.readouterr().out.strip()
    assert code == 0, resumed
    pending = out["objects_pending"]
    assert json.loads(resumed) == {"objects_deleted": pending, "objects_pending": 0}
    assert not any(str(d) in k for d in evals for k in w.blobs.objects)
    assert w.sql("SELECT count(*) FROM kh.object_deletions") == [(0,)]
    assert len(w.audit("purged")) == len(evals)
    assert w.sql("SELECT count(*) FROM kh.documents WHERE id = ANY(%s::uuid[]) AND purged_at IS NOT NULL",
                 (evals,)) == [(len(evals),)]
    await w.check(before, cites)

    # 4. delete one dataset
    monkeypatch.setattr(dataset_cli, "load_config", lambda p: cfg)
    dsn = migrator_dsn(w.fresh_db)

    class S:
        def dsn(self, role):
            return dsn

    monkeypatch.setattr(dataset_cli, "load_settings", lambda: S())

    async def delete_dataset(*extra: str) -> tuple[int, str]:
        code = await asyncio.to_thread(dataset_cli.main, ["delete", "evalds", "--by", ADMIN, "--config",
                                                          str(path), *extra])
        return code, capsys.readouterr().out.strip()

    code, text = await delete_dataset("--dry-run")
    assert code == 0, text
    code, text = await delete_dataset("--confirm", json.loads(text)["digest"])
    assert code == 0, text
    assert w.sql("SELECT count(*) FROM kh.datasets WHERE name = 'evalds'") == [(0,)]
    assert w.sql("SELECT count(*) FROM kh.records WHERE source = 'dataset:evalds'") == [(0,)]
    assert w.sql("SELECT count(*) FROM kh.records WHERE source = 'dataset:keepds'") == [(1,)]
    assert await w.hits("evalpub", "rec:") == []
    (event,) = w.audit("dataset_deleted")
    assert (event[0], event[1], event[2]) == (f"admin:{ADMIN}", "admin", "dataset:evalds")
    await w.check(before, cites)

    # 5. delete the kept rows: backdate withdrawn_at as the administrator, then the daily purge
    assert await purge_documents(w.pool, w.blobs, settings.document_purge_days) == (0, 0)
    db.execute("UPDATE kh.documents SET withdrawn_at = now() - make_interval(days => %s)"
               " WHERE id = ANY(%s::uuid[])", (settings.document_purge_days + 1, evals))
    assert await purge_documents(w.pool, w.blobs, settings.document_purge_days) == (len(evals), 0)
    assert w.sql("SELECT count(*) FROM kh.documents WHERE id = ANY(%s::uuid[])", (evals,)) == [(0,)]
    assert len(w.audit("purged")) == 2 * len(evals)
    assert not any(str(d) in k for d in evals for k in w.blobs.objects)
    await w.check(before, cites)

    # 6. remove the evaluation groups
    step = PostgresStep(cfg, settings, None)
    for group in EVAL:
        change = await step.remove_group(group, write=True)
        assert change.prefix == "-", change.render()
    assert w.sql("SELECT name FROM kh.groups WHERE name = ANY(%s) ORDER BY name", (list(EVAL),)) == []
    assert w.sql("SELECT count(*) FROM kh.documents WHERE audience = ANY(%s)", (list(EVAL),)) == [(0,)]
    await w.check(before, cites)
    assert w.blobs.objects.keys() == {k for k in w.blobs.objects if any(str(d) in k for d in w.docs["all"])}
