"""``kh group`` against a real database, a real file (plan 45, 3.1, 3.6)."""

import psycopg
import pytest
import yaml

from knowledge_hub.admin import apply
from knowledge_hub.admin import cli as admin_cli
from knowledge_hub.config import parse_config
from knowledge_hub.setup.postgres import PostgresStep
from tests.support.seed import add_record

pytestmark = pytest.mark.integration

DB = "kh_fresh"
TEXT = """# keep
people:
  alice: a@example.test
  bob: b@example.test
groups:
  all:
    members: [alice, bob]
    approvers: [alice]
"""


class RealSteps:
    def __init__(self, config, settings):
        self._config, self._settings = config, settings

    def postgres(self):
        return PostgresStep(self._config, self._settings, None)


@pytest.fixture
def cfg(tmp_path, monkeypatch, fresh_db, db_settings):
    monkeypatch.delenv("KH_CONFIG_FILE", raising=False)
    path = tmp_path / "kh.yaml"
    path.write_text(TEXT)
    monkeypatch.setattr(apply, "default_steps_factory", lambda config: RealSteps(config, db_settings))
    return path


def main(*argv):
    return admin_cli.main(list(argv))


def db(fresh_db):
    return psycopg.connect(fresh_db.dsn("kh_migrator", DB), autocommit=True)


def groups(fresh_db):
    with db(fresh_db) as conn:
        return {n for (n,) in conn.execute("SELECT name FROM kh.groups").fetchall()}


def test_group_add_without_forge_account(cfg, fresh_db):
    # carol has no forge account and is not in people: add only needs the file and the database
    args = ("--members", "alice,bob", "--approvers", "alice", "--config", str(cfg))
    assert main("group", "add", "dev", *args) == 0
    parsed = parse_config(yaml.safe_load(cfg.read_text()))
    assert parsed.groups["dev"].members == ["alice", "bob"]
    assert "# keep" in cfg.read_text()
    assert "dev" in groups(fresh_db)  # the group row exists; no repository or team was created


def test_group_member_and_remove_roundtrip(cfg, fresh_db):
    args = ("--members", "alice,bob", "--approvers", "alice", "--config", str(cfg))
    assert main("group", "add", "dev", *args) == 0
    assert main("group", "member", "add", "dev", "carol", "--config", str(cfg)) == 2  # not in people
    assert main("person", "add", "carol", "c@example.test", "--config", str(cfg)) == 0
    assert main("group", "member", "add", "dev", "carol", "--config", str(cfg)) == 0
    assert main("group", "member", "remove", "dev", "carol", "--config", str(cfg)) == 0
    assert main("group", "remove", "dev", "--config", str(cfg)) == 2  # needs --yes
    assert main("group", "remove", "dev", "--yes", "--config", str(cfg)) == 0
    assert "dev:" not in cfg.read_text()
    assert "dev" not in groups(fresh_db)


def test_group_remove_with_records_is_refused_and_file_unchanged(cfg, fresh_db, capsys):
    args = ("--members", "alice", "--approvers", "alice", "--config", str(cfg))
    assert main("group", "add", "dev", *args) == 0
    with db(fresh_db) as conn:
        add_record(conn, audience="dev")
    before = cfg.read_text()
    capsys.readouterr()
    assert main("group", "remove", "dev", "--yes", "--config", str(cfg)) == 2
    out = capsys.readouterr().out
    assert "! group dev: still has 1 records" in out
    assert "kh.yaml unchanged" in out
    assert cfg.read_text() == before
    assert "dev" in groups(fresh_db)
    # without --yes the pre-check reports the records too
    assert main("group", "remove", "dev", "--config", str(cfg)) == 2
    assert "admin: group dev still has 1 records" in capsys.readouterr().out
