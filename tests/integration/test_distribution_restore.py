"""Restore preparation, reference check and dump round trip on a real cluster (plan 112, 3.9, 3.10)."""

from __future__ import annotations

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
from knowledge_hub.settings import Settings
from tests.support.pg import FRESH_DB, PG_BIN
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
