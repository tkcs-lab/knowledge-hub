"""Backup manifest, reference check and restore verification (plan 112, 3.9 and 3.10); no database."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from knowledge_hub.distribution import backup as backup_mod
from knowledge_hub.distribution import restore, versions
from knowledge_hub.settings import Settings

pytestmark = pytest.mark.unit

HEAD = "0023_rendition_hardening"


class StubStore:
    def __init__(self, objects: dict[str, tuple[bytes, str]]) -> None:
        self.objects = dict(objects)
        self.put_calls: list[tuple[str, bytes, str]] = []

    def list_keys(self) -> list[str]:
        return list(self.objects)

    def get(self, key: str) -> tuple[bytes, str]:
        return self.objects[key]

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.put_calls.append((key, data, content_type))


class _Result:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def fetchall(self) -> list[tuple]:
        return self._rows


class FakeConn:
    """Answers the head, role and reference queries from fixed rows."""

    def __init__(
        self,
        refs: dict[str, list[str]],
        roles: list[str],
        head: str = HEAD + ".sql",
        absent: frozenset[str] = frozenset(),
    ) -> None:
        self.refs, self.roles, self.head, self.absent = refs, roles, head, absent
        self.ran: list[str] = []

    def __enter__(self) -> FakeConn:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> _Result:
        if "max(name)" in query:
            return _Result([(self.head,)])
        if "pg_roles" in query:
            return _Result([(r,) for r in self.roles])
        if "to_regclass" in query:  # a table of a newer schema that an older database does not have
            table = params[0]
            return _Result([(None if table in self.absent else table,)])
        for table, text in backup_mod.REFERENCE_QUERIES:
            if query == text:
                assert table not in self.absent, f"{table} does not exist in this schema"
                self.ran.append(table)
                return _Result([(k,) for k in self.refs.get(table, [])])
        raise AssertionError(f"unexpected query {query}")


@pytest.fixture
def work(tmp_path: Path) -> tuple[Path, Settings]:
    directory = tmp_path / "work"
    directory.mkdir()
    (directory / "db.dump").write_bytes(b"dump")
    config = tmp_path / "kh.yaml"
    config.write_text("groups: {}\n")
    return directory, Settings(config_file=config)


TABLES = [table for table, _ in backup_mod.REFERENCE_QUERIES]


def make_backup(
    work: tuple[Path, Settings], source_versions: Path | None = None, **conn: object
) -> tuple[Path, int]:
    directory, settings = work
    store = StubStore({"docs/a/rev1/x": (b"alpha", "text/markdown"), "records/b": (b"beta", "text/plain")})
    refs = {"kh.document_revisions": ["docs/a/rev1/x"], "kh.records": ["records/b"]}
    fake = FakeConn(refs, ["kh_bi_abcdefghij"], **conn)  # type: ignore[arg-type]
    rc = backup_mod.backup(
        directory, settings, "dsn", store, source_versions=source_versions, connect=lambda *a, **k: fake
    )
    return directory, rc


def test_manifest_lists_every_member(work) -> None:
    directory, rc = make_backup(work)
    assert rc == 0
    manifest = json.loads((directory / "manifest.json").read_text())
    assert manifest["kind"] == "knowledge-hub-backup"
    assert manifest["format"] == 1
    assert manifest["migration_head"] == HEAD
    assert manifest["bi_roles"] == ["kh_bi_abcdefghij"]
    assert manifest["objects"] == 2
    assert set(manifest["members"]) == {
        "db.dump",
        "objects.json",
        "config/kh.yaml",
        "objects/000001",
        "objects/000002",
    }
    for member, digest in manifest["members"].items():
        assert hashlib.sha256((directory / member).read_bytes()).hexdigest() == digest
    entries = json.loads((directory / "objects.json").read_text())
    assert entries[0] == {
        "key": "docs/a/rev1/x",
        "file": "objects/000001",
        "size": 5,
        "content_type": "text/markdown",
        "sha256": hashlib.sha256(b"alpha").hexdigest(),
    }
    assert restore.verify(directory) == 0


def test_records_query_exempts_only_dataset_mirrors() -> None:
    queries = dict(backup_mod.REFERENCE_QUERIES)
    assert queries["kh.records"] == (
        "SELECT blob_key FROM kh.records WHERE NOT (blob_key = '' AND dataset_row <> '')"
    )
    assert not any("dataset_row" in q for t, q in queries.items() if t != "kh.records")


def _backup_with_ref(work: tuple[Path, Settings], table: str, key: str) -> int:
    directory, settings = work
    store = StubStore({"records/b": (b"beta", "text/plain")})
    fake = FakeConn({table: [key]}, [])
    return backup_mod.backup(directory, settings, "dsn", store, connect=lambda *a, **k: fake)


@pytest.mark.parametrize("table", TABLES)
def test_empty_reference_fails_backup(work, capsys, table) -> None:
    assert _backup_with_ref(work, table, "") == 1
    assert f"backup: {table} holds a row with an empty object key" in capsys.readouterr().err
    assert not (work[0] / "manifest.json").exists()


@pytest.mark.parametrize("table", TABLES)
def test_missing_object_fails_backup(work, capsys, table) -> None:
    assert _backup_with_ref(work, table, "docs/gone") == 1
    assert f"backup: object docs/gone referenced by {table} is missing" in capsys.readouterr().err
    assert not (work[0] / "manifest.json").exists()


def test_manifest_names_the_source_release(work) -> None:
    source = work[0] / "source-versions.json"
    image = "ghcr.io/tkcs-lab/knowledge-hub:0.11.0"
    release = {"hub_image": image, "postgres_major": 16, "product": "0.11.0"}
    source.write_text(json.dumps(release))
    directory, rc = make_backup(work, source_versions=source)
    assert rc == 0
    manifest = json.loads((directory / "manifest.json").read_text())
    assert manifest["product_version"] == "0.11.0"
    assert manifest["components"] == release
    assert manifest["written_by"] == versions.PRODUCT
    assert "source-versions.json" in manifest["members"]
    assert restore.verify(directory) == 0


def test_manifest_without_a_source_release_names_this_one(work) -> None:
    directory, rc = make_backup(work)
    assert rc == 0
    manifest = json.loads((directory / "manifest.json").read_text())
    assert manifest["product_version"] == manifest["written_by"] == versions.PRODUCT


@pytest.mark.parametrize("content", [None, "[]", "{}", '{"product": "x"}'])
def test_invalid_source_versions_refused(work, capsys, content) -> None:
    source = work[0] / "source-versions.json"
    if content is not None:
        source.write_text(content)
    directory, rc = make_backup(work, source_versions=source)
    assert rc == 1
    assert "backup: source-versions.json is not a release description" in capsys.readouterr().err
    assert not (directory / "manifest.json").exists()


@pytest.mark.parametrize("how", ["elsewhere", "dot-dot", "symlink"])
def test_source_versions_outside_the_work_directory_refused(work, tmp_path, capsys, how) -> None:
    outside = tmp_path / "source-versions.json"
    outside.write_text('{"product": "0.11.0"}')
    source = outside
    if how == "dot-dot":
        source = work[0] / ".." / outside.name
    elif how == "symlink":
        source = work[0] / outside.name
        source.symlink_to(outside)
    directory, rc = make_backup(work, source_versions=source)
    assert rc == 1
    assert "backup: --source-versions must name a file inside --dir" in capsys.readouterr().err
    assert not (directory / "manifest.json").exists()


def test_verify_rejects_checksum_mismatch(work, capsys) -> None:
    directory, _ = make_backup(work)
    (directory / "objects/000002").write_bytes(b"tampered")
    assert restore.verify(directory) == 1
    assert "restore: checksum mismatch for objects/000002" in capsys.readouterr().err


def test_verify_rejects_newer_migration(work, capsys) -> None:
    directory, _ = make_backup(work, head="9999_future.sql")
    assert restore.verify(directory) == 1
    err = capsys.readouterr().err
    assert "restore: the backup holds migration 9999_future, newer than this release (" in err
    assert "install product " in err and " or newer first" in err


def test_verify_rejects_foreign_archive(work, capsys) -> None:
    directory, _ = work
    assert restore.verify(directory) == 1
    assert "restore: not a knowledge-hub backup" in capsys.readouterr().err
    (directory / "manifest.json").write_text(json.dumps({"kind": "other", "members": {}}))
    assert restore.verify(directory) == 1


def test_restore_objects_puts_every_object(work) -> None:
    directory, _ = make_backup(work)
    store = StubStore({})
    assert restore.restore_objects(directory, store) == 0
    assert store.put_calls[0] == ("docs/a/rev1/x", b"alpha", "text/markdown")
    assert len(store.put_calls) == 2


def test_restore_objects_checks_sha_before_putting(work, capsys) -> None:
    directory, _ = make_backup(work)
    (directory / "objects/000002").write_bytes(b"tampered")
    store = StubStore({})
    assert restore.restore_objects(directory, store) == 1
    assert store.put_calls == []


@pytest.mark.parametrize("dropped", ["db.dump", "objects.json", "config/kh.yaml", "objects/000001"])
def test_verify_requires_the_fixed_member_set(work, capsys, dropped) -> None:
    directory, _ = make_backup(work)
    manifest = json.loads((directory / "manifest.json").read_text())
    del manifest["members"][dropped]
    (directory / "manifest.json").write_text(json.dumps(manifest))
    assert restore.verify(directory) == 1
    assert f"restore: the manifest does not list {dropped}" in capsys.readouterr().err


def test_verify_rejects_symlink_member_with_matching_checksum(work, tmp_path, capsys) -> None:
    directory, _ = make_backup(work)
    outside = tmp_path / "outside"
    outside.write_bytes(b"host file")
    link = directory / "objects/000002"
    link.unlink()
    link.symlink_to(outside)
    manifest = json.loads((directory / "manifest.json").read_text())
    manifest["members"]["objects/000002"] = hashlib.sha256(b"host file").hexdigest()
    (directory / "manifest.json").write_text(json.dumps(manifest))
    assert restore.verify(directory) == 1
    assert "restore: checksum mismatch for objects/000002" in capsys.readouterr().err


def test_recognition_files_are_checked_like_rendition_files(work, capsys) -> None:
    directory, settings = work
    store = StubStore({"derived/d/recognitions/a/native.json.gz": (b"n", "application/gzip")})
    present = FakeConn({"kh.recognitions": ["derived/d/recognitions/a/native.json.gz"]}, [])
    assert backup_mod.backup(directory, settings, "dsn", store, connect=lambda *a, **k: present) == 0
    assert "kh.recognitions" in present.ran
    lost = FakeConn({"kh.recognitions": ["derived/d/recognitions/b/native.json.gz"]}, [])
    assert backup_mod.backup(directory, settings, "dsn", store, connect=lambda *a, **k: lost) == 1
    assert (
        "backup: object derived/d/recognitions/b/native.json.gz referenced by kh.recognitions is missing"
        in capsys.readouterr().err
    )


def test_an_older_schema_without_recognitions_still_backs_up(work) -> None:
    # the bridge of an upgrade from 0.11.0 or 0.12.0 runs this step against a database without the table
    directory, settings = work
    store = StubStore({"records/b": (b"beta", "text/plain")})
    old = FakeConn({"kh.records": ["records/b"]}, [], absent=backup_mod.NEWER_TABLES)
    assert backup_mod.backup(directory, settings, "dsn", store, connect=lambda *a, **k: old) == 0
    assert "kh.recognitions" not in old.ran and "kh.records" in old.ran
