"""Restore preparation, reference check and dump round trip on a real cluster (plan 112, 3.9, 3.10)."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import uuid
from pathlib import Path

import psycopg
import pytest

from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.distribution import backup as backup_mod
from knowledge_hub.distribution import restore
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.settings import Settings
from tests.integration import test_candidate_promotion as promotion
from tests.integration.test_atomic_activation import search_hits
from tests.support.datasets import make_dataset, migrator_dsn
from tests.support.pg import FRESH_DB, PG_BIN
from tests.support.principals import KH_CONFIG
from tests.support.seed import add_doc

BI = ("kh_bi_abcdefabcd", "kh_bi_cdefcdefcd")
CONFIG = KhConfig(
    people={"alice": "a@example.test"}, groups={"all": GroupConfig(members=["alice"], approvers=["alice"])}
)


class Store:
    def __init__(self, keys: set[str]) -> None:
        self.keys = keys

    def list_keys(self) -> list[str]:
        return sorted(self.keys)

    def get(self, key: str) -> tuple[bytes, str]:
        return key.encode(), "text/plain"

    def put(self, key: str, data: bytes, content_type: str) -> None:  # pragma: no cover
        raise AssertionError


def manifest(directory: Path, bi_roles: tuple[str, ...] = ()) -> Path:
    directory.mkdir(exist_ok=True)
    (directory / "manifest.json").write_text(
        json.dumps({"kind": backup_mod.KIND, "members": {}, "bi_roles": list(bi_roles)})
    )
    return directory


@pytest.fixture
def settings(fresh_db, tmp_path) -> Settings:
    config = tmp_path / "kh.yaml"
    config.write_text("groups: {}\n")
    return Settings(db_host=str(fresh_db.sock), db_name=FRESH_DB, config_file=config)


@pytest.fixture
def bi_cleanup(fresh_db):
    yield
    with psycopg.connect(fresh_db.admin_dsn(), autocommit=True) as conn:
        for role in BI:
            conn.execute(f"DROP ROLE IF EXISTS {role}")


def test_prepare_recreates_empty_database_and_roles(fresh_db, settings, tmp_path) -> None:
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        conn.execute("CREATE TABLE kh.leftover (x int)")
    assert restore.prepare(manifest(tmp_path / "w"), settings, CONFIG, fresh_db.admin_dsn()) == 0
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        assert conn.execute("SELECT to_regnamespace('kh') IS NULL").fetchone() == (True,)
        owner = conn.execute(
            "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", (FRESH_DB,)
        ).fetchone()
        assert owner == ("kh_migrator",)
        assert conn.execute("SELECT count(*) FROM pg_extension WHERE extname = 'vector'").fetchone() == (0,)


def test_bi_roles_recreated_without_login(fresh_db, settings, tmp_path, capsys, bi_cleanup) -> None:
    with psycopg.connect(fresh_db.admin_dsn(), autocommit=True) as conn:
        conn.execute(f"CREATE ROLE {BI[1]} LOGIN")
    work = manifest(tmp_path / "w", BI)
    assert restore.prepare(work, settings, CONFIG, fresh_db.admin_dsn()) == 0
    out = capsys.readouterr().out
    assert (
        f"restore: bi role {BI[0]} recreated without login; recreate the login with kh dataset bi-role" in out
    )
    assert BI[1] not in out
    with psycopg.connect(fresh_db.admin_dsn(), autocommit=True) as conn:
        rows = dict(
            conn.execute(
                "SELECT rolname, rolcanlogin FROM pg_roles WHERE rolname = ANY(%s)", (list(BI),)
            ).fetchall()
        )
        assert rows == {BI[0]: False, BI[1]: True}
        assert conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = %s", (BI[0],)
        ).fetchone() == (False, False)


def test_reference_check_on_real_schema(seeded_db, fresh_db, settings, tmp_path, capsys) -> None:
    dsn = fresh_db.admin_dsn(FRESH_DB)
    with psycopg.connect(dsn, autocommit=True) as conn:
        doc = conn.execute("SELECT id FROM kh.documents LIMIT 1").fetchone()[0]
        conn.execute(
            "INSERT INTO kh.uploads (id, key_sub, policy, audience, blob_key, sha256, size,"
            " content_type, expires_at) VALUES (%s, 'key:x', 'wf-all', 'all', 'docs/_in/up', 'f', 1,"
            " 'text/plain', now() + interval '1 day')",
            (uuid.uuid4(),),
        )
        conn.execute(
            "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, artifacts)"
            " VALUES (%s, %s, 'f', 'c', 'docling', %s)",
            (
                uuid.uuid4(),
                doc,
                json.dumps({"markdown": {"key": "docs/r/md"}, "images": [{"key": "docs/r/img"}]}),
            ),
        )
        keys = {k for _t, q in backup_mod.REFERENCE_QUERIES for (k,) in conn.execute(q).fetchall()}
    assert {"docs/_in/up", "docs/r/md", "docs/r/img"} <= keys
    work = tmp_path / "work"
    work.mkdir()
    (work / "db.dump").write_bytes(b"d")
    for gone, table in (
        ("docs/_in/up", "kh.uploads"),
        ("docs/r/img", "kh.renditions"),
        (next(k for k in sorted(keys) if k.startswith("records/")), "kh.records"),
        (next(k for k in sorted(keys) if k.startswith("docs/") and "rev1" in k), "kh.document_revisions"),
    ):
        rc = backup_mod.backup(work, settings, dsn, Store(keys - {gone}))
        assert rc == 1
        assert f"backup: object {gone} referenced by {table} is missing" in capsys.readouterr().err
    assert backup_mod.backup(work, settings, dsn, Store(keys)) == 0
    written = json.loads((work / "manifest.json").read_text())
    assert written["migration_head"] == backup_mod.newest_shipped_migration()
    assert restore.verify(work) == 0


def _tool(name: str) -> str | None:
    path = PG_BIN / name
    return str(path) if path.exists() else shutil.which(name)


def test_restore_round_trip(seeded_db, fresh_db, settings, tmp_path) -> None:
    pg_dump, pg_restore = _tool("pg_dump"), _tool("pg_restore")
    if not (pg_dump and pg_restore):
        pytest.skip("pg tools missing")
    dsn = fresh_db.admin_dsn(FRESH_DB)
    with psycopg.connect(dsn, autocommit=True) as conn:
        doc = add_doc(
            conn, doc_key="round-trip", source_ref="round-trip.md", title="Round trip", body="Body RT"
        )
        conn.execute(
            "INSERT INTO kh.api_keys (id, secret_sha256, name, audience, tools, created_by)"
            " VALUES ('abcdefghij', decode(repeat('ab', 32), 'hex'), 'rt key', 'all',"
            " ARRAY['search'], 'alice')"
        )
        conn.execute("INSERT INTO kh.audit_events (action, target) VALUES ('round-trip', %s)", (doc,))
        before = conn.execute(
            "SELECT (SELECT count(*) FROM kh.documents), (SELECT count(*) FROM kh.document_revisions),"
            " (SELECT count(*) FROM kh.api_keys), (SELECT count(*) FROM kh.audit_events)"
        ).fetchone()
    dump = tmp_path / "db.dump"
    host = ["-h", str(fresh_db.sock), "-U", "postgres"]
    subprocess.run([pg_dump, "-Fc", *host, "-d", FRESH_DB, "-f", str(dump)], check=True)
    assert restore.prepare(manifest(tmp_path / "w"), settings, CONFIG, fresh_db.admin_dsn()) == 0
    subprocess.run(
        [pg_restore, "--exit-on-error", "--single-transaction", *host, "-d", FRESH_DB, str(dump)], check=True
    )
    with psycopg.connect(dsn, autocommit=True) as conn:
        after = conn.execute(
            "SELECT (SELECT count(*) FROM kh.documents), (SELECT count(*) FROM kh.document_revisions),"
            " (SELECT count(*) FROM kh.api_keys), (SELECT count(*) FROM kh.audit_events)"
        ).fetchone()
        assert after == before
        assert conn.execute("SELECT title FROM kh.documents WHERE id = %s", (doc,)).fetchone() == (
            "Round trip",
        )
        assert conn.execute("SELECT name FROM kh.api_keys").fetchone() == ("rt key",)
        assert conn.execute(
            "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = 'kh.documents'::regclass"
        ).fetchone() == ("kh_migrator",)


class MemoryStore:
    def __init__(self, objects: dict[str, tuple[bytes, str]] | None = None) -> None:
        self.objects = dict(objects or {})

    def list_keys(self) -> list[str]:
        return sorted(self.objects)

    def get(self, key: str) -> tuple[bytes, str]:
        return self.objects[key]

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = (data, content_type)


SNAPSHOTS = {
    "rows": "SELECT to_jsonb(t) FROM kh_data.deals t ORDER BY _key",
    "mirrors": "SELECT id, title, excerpt, blob_key, source, source_ref, audience, outdated, dataset_row"
    " FROM kh.records WHERE dataset_row <> '' ORDER BY id",
    "chunks": "SELECT id, record_id FROM kh.chunks WHERE record_id IS NOT NULL ORDER BY id",
    "records": "SELECT id, title, blob_key FROM kh.records WHERE dataset_row = '' ORDER BY id",
    "revisions": "SELECT id, document_id, number, blob_key, sha256 FROM kh.document_revisions ORDER BY id",
}


def snapshot(dsn: str) -> dict[str, list[tuple]]:
    with psycopg.connect(dsn, autocommit=True) as conn:
        return {name: conn.execute(query).fetchall() for name, query in SNAPSHOTS.items()}


@pytest.fixture
def mirrored(seeded_db, fresh_db, indexer_pool) -> tuple[str, MemoryStore]:
    """Seeded data plus two indexed dataset rows and a rendition; a store holding every referenced object."""
    make_dataset(fresh_db)
    with psycopg.connect(migrator_dsn(fresh_db), autocommit=True) as conn:
        # the seeded jobs of documents need a blob store, so only the jobs of the rows may run
        conn.execute("DELETE FROM kh.index_jobs")
        for key, name in (("k1", "Acme deal"), ("k2", "Other deal")):
            conn.execute(
                "INSERT INTO kh_data.deals (_key, _audience, _source_updated_at, name, stage, amount)"
                " VALUES (%s, 'all', now(), %s, 'open', 10)",
                (key, name),
            )

    async def index() -> None:
        worker = Worker(
            indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, None, chunker_version=1, poll_seconds=0.05
        )
        while await worker.run_once():
            pass

    asyncio.run(index())
    dsn = fresh_db.admin_dsn(FRESH_DB)
    with psycopg.connect(dsn, autocommit=True) as conn:
        doc = conn.execute("SELECT id FROM kh.documents LIMIT 1").fetchone()[0]
        conn.execute(
            "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, artifacts)"
            " VALUES (%s, %s, 'f', 'c', 'docling', %s)",
            (
                uuid.uuid4(),
                doc,
                json.dumps({"markdown": {"key": "docs/r/md"}, "images": [{"key": "docs/r/img"}]}),
            ),
        )
        keys = {k for _t, q in backup_mod.REFERENCE_QUERIES for (k,) in conn.execute(q).fetchall()}
    keys.discard(None)
    assert "" not in keys
    store = MemoryStore(
        {k: (f"content of {k}".encode(), "text/markdown" if n % 2 else "text/plain")
         for n, k in enumerate(sorted(keys))}
    )
    return dsn, store


def test_dataset_mirrors_survive_backup_and_restore(mirrored, fresh_db, settings, tmp_path) -> None:
    pg_dump, pg_restore = _tool("pg_dump"), _tool("pg_restore")
    if not (pg_dump and pg_restore):
        pytest.skip("pg tools missing")
    dsn, store = mirrored
    before = snapshot(dsn)
    assert len(before["rows"]) == 2 and len(before["mirrors"]) == 2 and before["chunks"]
    assert before["records"] and before["revisions"]
    work = tmp_path / "work"
    work.mkdir()
    host = ["-h", str(fresh_db.sock), "-U", "postgres"]
    subprocess.run([pg_dump, "-Fc", *host, "-d", FRESH_DB, "-f", str(work / "db.dump")], check=True)
    assert backup_mod.backup(work, settings, dsn, store) == 0
    assert restore.verify(work) == 0
    assert restore.prepare(work, settings, CONFIG, fresh_db.admin_dsn()) == 0
    subprocess.run(
        [pg_restore, "--exit-on-error", "--single-transaction", *host, "-d", FRESH_DB, str(work / "db.dump")],
        check=True,
    )
    restored = MemoryStore()
    assert restore.restore_objects(work, restored) == 0
    assert snapshot(dsn) == before
    assert restored.objects == store.objects


def test_missing_object_next_to_mirrors_fails(mirrored, settings, tmp_path, capsys) -> None:
    dsn, store = mirrored
    gone = next(k for k in store.list_keys() if k.startswith("records/"))
    del store.objects[gone]
    work = tmp_path / "work"
    work.mkdir()
    (work / "db.dump").write_bytes(b"d")
    assert backup_mod.backup(work, settings, dsn, store) == 1
    assert f"backup: object {gone} referenced by kh.records is missing" in capsys.readouterr().err
    assert not (work / "manifest.json").exists()


def test_empty_key_outside_mirrors_fails(mirrored, settings, tmp_path, capsys) -> None:
    dsn, store = mirrored
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(
            "UPDATE kh.records SET blob_key = ''"
            " WHERE id = (SELECT id FROM kh.records WHERE dataset_row = '' LIMIT 1)"
        )
    work = tmp_path / "work"
    work.mkdir()
    (work / "db.dump").write_bytes(b"d")
    assert backup_mod.backup(work, settings, dsn, store) == 1
    assert "backup: kh.records holds a row with an empty object key" in capsys.readouterr().err
    assert not (work / "manifest.json").exists()


# --------------------------------------------------------------------------- processing results (p37, 3.12)

staged_db = promotion.db  # groups, policies and the index identity of the promotion tests

STAGE_SNAPSHOT = {
    "documents": "SELECT id, state, published_revision, active_rendition, audience FROM kh.documents"
    " ORDER BY id",
    "recognitions": "SELECT id, sha256, fingerprint, kind, state, result_id, artifacts FROM kh.recognitions"
    " ORDER BY id",
    "renditions": "SELECT id, state, origin, recognition_id, derivation_id, first_active_at, artifacts"
    " FROM kh.renditions ORDER BY id",
    "assessments": "SELECT id, rendition_id, outcome, compared_result_id FROM kh.assessments ORDER BY id",
    "builds": "SELECT id, rendition_id, state, fingerprint, chunks, chunks_sha256 FROM kh.index_builds"
    " ORDER BY id",
    "staged": "SELECT build_id, ordinal, text FROM kh.staged_chunks ORDER BY build_id, ordinal",
    "chunks": "SELECT id, rendition_id, text FROM kh.chunks WHERE document_id IS NOT NULL ORDER BY id",
    "promotions": "SELECT id, action, from_rendition, to_rendition, from_build, to_build, person, rule"
    " FROM kh.promotions ORDER BY id",
    "queue": "SELECT id, state, fingerprint, upstream FROM kh.enhancements ORDER BY id",
    "grants": "SELECT build_id, email FROM kh.candidate_grants ORDER BY build_id, email",
}


def stage_snapshot(dsn: str) -> dict[str, list[tuple]]:
    with psycopg.connect(dsn, autocommit=True) as conn:
        return {name: conn.execute(query).fetchall() for name, query in STAGE_SNAPSHOT.items()}


def staged_world(db, fresh_db):
    """A published PDF: a native text, an enhanced one that was promoted and rolled back, a held candidate
    with a grant, a native result with a file, and two waiting enhancement requests."""
    w = promotion.world(db, fresh_db)
    enh = promotion.candidate(db, w, "enh")
    promotion.promote(fresh_db, w, enh)
    promotion.rollback(fresh_db, w, w["native"])
    held = promotion.candidate(db, w, "held", fingerprint="fp-held")
    db.execute(
        "INSERT INTO kh.candidate_grants (build_id, email, granted_by, expires_at)"
        " VALUES (%s, 'pat@example.test', 'admin', now() + interval '2 days')",
        (held["build"],),
    )
    for fingerprint, state in (("fp-a", "queued"), ("fp-b", "waiting_runtime")):
        db.execute(
            "INSERT INTO kh.enhancements (document_id, sha256, fingerprint, requested_by, state)"
            " VALUES (%s, %s, %s, 'auto', %s)",
            (w["doc"], w["original"], fingerprint, state),
        )
    # the native result of the original has a file; the backup needs every object that a row names
    db.execute("ALTER TABLE kh.recognitions DISABLE TRIGGER recognitions_frozen")
    try:
        db.execute(
            "UPDATE kh.recognitions SET artifacts = %s::jsonb WHERE id = %s",
            (
                json.dumps({"document": {"key": f"derived/{w['doc']}/recognitions/n/native.json.gz"}}),
                w["native_rec"]["id"],
            ),
        )
    finally:
        db.execute("ALTER TABLE kh.recognitions ENABLE TRIGGER recognitions_frozen")
    db.execute("UPDATE kh.index_jobs SET state = 'done' WHERE state IN ('queued', 'running')")
    return w, enh, held


def stored_objects(dsn: str) -> MemoryStore:
    with psycopg.connect(dsn, autocommit=True) as conn:
        keys = {k for _t, q in backup_mod.REFERENCE_QUERIES for (k,) in conn.execute(q).fetchall()}
    keys.discard(None)
    return MemoryStore({k: (f"content of {k}".encode(), "application/octet-stream") for k in sorted(keys)})


def visible(fresh_db, doc: str) -> set[str]:
    with psycopg.connect(fresh_db.dsn("kh_app", FRESH_DB), autocommit=True) as conn:
        conn.execute(
            "SELECT set_config('kh.audiences', 'all', false),"
            " set_config('kh.sub', 'u:a@example.test', false),"
            " set_config('kh.principal_type', 'claude_client', false), set_config('kh.policy', '', false)"
        )
        return {h[2] for h in search_hits(conn, "alpha") if h[0] == doc}


def test_restore_keeps_candidates_a_rolled_back_promotion_and_waiting_requests(
    staged_db, fresh_db, settings, tmp_path, capsys
) -> None:
    """Scenario "Restore": search, history and rollback work as before the backup."""
    pg_dump, pg_restore = _tool("pg_dump"), _tool("pg_restore")
    if not (pg_dump and pg_restore):
        pytest.skip("pg tools missing")
    w, enh, held = staged_world(staged_db, fresh_db)
    dsn = fresh_db.admin_dsn(FRESH_DB)
    before = stage_snapshot(dsn)
    assert [p[1] for p in before["promotions"]].count("promote") == 1 and before["grants"]
    assert {r[1] for r in before["queue"]} == {"queued", "waiting_runtime"}
    assert len(before["builds"]) >= 3 and before["staged"]
    shown = visible(fresh_db, w["doc"])
    assert shown and shown <= promotion.tagged("native")
    store = stored_objects(dsn)
    work = tmp_path / "work"
    work.mkdir()
    host = ["-h", str(fresh_db.sock), "-U", "postgres"]
    subprocess.run([pg_dump, "-Fc", *host, "-d", FRESH_DB, "-f", str(work / "db.dump")], check=True)
    assert backup_mod.backup(work, settings, dsn, store) == 0
    assert restore.verify(work) == 0
    assert restore.prepare(work, settings, CONFIG, fresh_db.admin_dsn()) == 0
    subprocess.run(
        [pg_restore, "--exit-on-error", "--single-transaction", *host, "-d", FRESH_DB, str(work / "db.dump")],
        check=True,
    )
    restored = MemoryStore()
    assert restore.restore_objects(work, restored, dsn) == 0
    assert "restore: rows and objects agree" in capsys.readouterr().out
    assert restored.objects == store.objects
    assert stage_snapshot(dsn) == before
    # search and history show what they showed; a held candidate is still promoted by a person, and a
    # rollback returns to the native text
    assert visible(fresh_db, w["doc"]) == shown
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert promotion.state(conn, w)["active"] == w["native"]["rendition"]
        assert promotion.promote(fresh_db, w, held)["action"] == "promoted"
        assert promotion.texts(conn, w) == promotion.tagged("held")
        assert promotion.rollback(fresh_db, w, w["native"])["action"] == "rolled_back"
        assert promotion.texts(conn, w) == promotion.tagged("native")
        assert restore.check_database(conn, restored) == []


class LossyStore(MemoryStore):
    """A store that fails at the ``fail_at``-th put, or silently loses the keys in ``lose``."""

    def __init__(self, fail_at: int | None = None, lose: frozenset[str] = frozenset()) -> None:
        super().__init__()
        self.fail_at, self.lose, self.puts = fail_at, lose, 0

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.puts += 1
        if self.fail_at == self.puts:
            raise OSError("connection lost")
        if key not in self.lose:
            super().put(key, data, content_type)


def test_an_interrupted_restore_is_not_taken_for_a_finished_one(
    staged_db, fresh_db, settings, tmp_path, capsys
) -> None:
    w, enh, held = staged_world(staged_db, fresh_db)
    dsn = fresh_db.admin_dsn(FRESH_DB)
    store = stored_objects(dsn)
    assert len(store.objects) >= 4
    work = tmp_path / "work"
    work.mkdir()
    (work / "db.dump").write_bytes(b"d")
    assert backup_mod.backup(work, settings, dsn, store) == 0
    capsys.readouterr()
    target = LossyStore(fail_at=3)
    with pytest.raises(OSError):
        restore.restore_objects(work, target, dsn)
    assert len(target.objects) == 2
    with psycopg.connect(dsn, autocommit=True) as conn:
        problems = restore.check_database(conn, target)
    assert problems and all(p.startswith("restore: object ") and "is missing" in p for p in problems)
    # run the step again: it completes, and the check passes
    target.fail_at = None
    assert restore.restore_objects(work, target, dsn) == 0
    assert target.objects == store.objects
    # an object that the store reports as written but lost is found by the check
    lost = next(k for k in store.objects if "/recognitions/" in k)
    lossy = LossyStore(lose=frozenset({lost}))
    capsys.readouterr()
    assert restore.restore_objects(work, lossy, dsn) == 1
    assert f"restore: object {lost} referenced by kh.recognitions is missing" in capsys.readouterr().err
    # without a database the step works as before
    assert restore.restore_objects(work, MemoryStore()) == 0


def test_the_checks_of_a_restored_database_name_each_fault(staged_db, fresh_db) -> None:
    w, enh, held = staged_world(staged_db, fresh_db)
    dsn = fresh_db.admin_dsn(FRESH_DB)
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert restore.check_database(conn) == []
        doc = w["doc"]
        active = conn.execute(
            "SELECT id FROM kh.index_builds WHERE document_id = %s AND state = 'active'", (doc,)
        ).fetchone()[0]
        # a second active build of the same document
        conn.execute("DROP INDEX kh.index_builds_one_active")
        conn.execute("ALTER TABLE kh.index_builds DISABLE TRIGGER index_builds_guard")
        conn.execute("UPDATE kh.index_builds SET state = 'active' WHERE id = %s", (held["build"],))
        faults = restore.check_database(conn)
        assert f"restore: more than one active build: document {doc}" in faults
        assert f"restore: an active build that is not of the active rendition: document {doc}" in faults
        conn.execute("UPDATE kh.index_builds SET state = 'ready' WHERE id = %s", (held["build"],))
        assert restore.check_database(conn) == []
        # a published converted document without an active build, chunks or a waiting job
        conn.execute("UPDATE kh.index_builds SET state = 'retired' WHERE id = %s", (active,))
        conn.execute("DELETE FROM kh.chunks WHERE document_id = %s", (doc,))
        assert restore.check_database(conn) == [
            "restore: a published document with neither an active build, chunks nor a queued build_index"
            f" job: document {doc}"
        ]
        conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload) VALUES ('build_index', %s::jsonb)",
            (json.dumps({"document_id": doc, "rendition_id": w["native"]["rendition"]}),),
        )
        assert restore.check_database(conn) == []
