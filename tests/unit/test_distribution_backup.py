"""Backup manifest, reference check and restore verification (plan 112, 3.9 and 3.10); no database."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from knowledge_hub.distribution import backup as backup_mod
from knowledge_hub.distribution import restore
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

    def __init__(self, refs: dict[str, list[str]], roles: list[str], head: str = HEAD + ".sql") -> None:
        self.refs, self.roles, self.head = refs, roles, head

    def __enter__(self) -> FakeConn:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> _Result:
        if "max(name)" in query:
            return _Result([(self.head,)])
        if "pg_roles" in query:
            return _Result([(r,) for r in self.roles])
        for table, text in backup_mod.REFERENCE_QUERIES:
            if query == text:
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


def make_backup(work: tuple[Path, Settings], **conn: object) -> tuple[Path, int]:
    directory, settings = work
    store = StubStore({"docs/a/rev1/x": (b"alpha", "text/markdown"), "records/b": (b"beta", "text/plain")})
    refs = {"kh.document_revisions": ["docs/a/rev1/x"], "kh.records": ["records/b"]}
    fake = FakeConn(refs, ["kh_bi_abcdefghij"], **conn)  # type: ignore[arg-type]
    rc = backup_mod.backup(directory, settings, "dsn", store, connect=lambda *a, **k: fake)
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


def test_missing_object_fails_backup(work, capsys) -> None:
    directory, settings = work
    store = StubStore({"records/b": (b"beta", "text/plain")})
    fake = FakeConn({"kh.document_revisions": ["docs/gone"]}, [])
    rc = backup_mod.backup(directory, settings, "dsn", store, connect=lambda *a, **k: fake)
    assert rc == 1
    assert (
        "backup: object docs/gone referenced by kh.document_revisions is missing" in capsys.readouterr().err
    )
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
