"""kh document: the checks that run before any database is reached, and the digest (plan 157, 3.2, 3.4)."""

from __future__ import annotations

import uuid

import pytest

from knowledge_hub import cli
from knowledge_hub.revisions import lifecycle

pytestmark = pytest.mark.unit

ADMIN = "admin@example.test"
DOC = "doc:00000000-0000-4000-8000-000000000001"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in [k for k in __import__("os").environ if k.startswith("KH_")]:
        monkeypatch.delenv(k)


@pytest.fixture
def config(tmp_path):
    path = tmp_path / "kh.yaml"
    path.write_text(f"admins: [{ADMIN}]\n")
    return str(path)


@pytest.mark.parametrize("flags", [[], ["--dry-run", "--confirm", "a" * 64]])
def test_withdraw_needs_exactly_one_mode(flags, config, capsys):
    assert cli.main(["document", "withdraw", DOC, "--by", ADMIN, "--config", config, *flags]) == 2
    assert capsys.readouterr().out.strip() == "documents: give --dry-run or --confirm"


def test_withdraw_refuses_a_bad_id(config, capsys):
    argv = ["document", "withdraw", DOC, "doc:nope", "--by", ADMIN, "--config", config, "--dry-run"]
    assert cli.main(argv) == 2
    assert capsys.readouterr().out.strip() == "documents: doc:nope is not a document id"


def test_withdraw_refuses_more_than_500_ids(config, capsys):
    ids = [f"doc:{uuid.UUID(int=n + 1)}" for n in range(501)]
    assert cli.main(["document", "withdraw", *ids, "--by", ADMIN, "--config", config, "--dry-run"]) == 2
    assert capsys.readouterr().out.strip() == "documents: give at most 500 documents"


def test_withdraw_refuses_a_person_who_is_no_administrator(config, capsys):
    argv = ["document", "withdraw", DOC, "--by", "Pat@Example.test", "--config", config, "--dry-run"]
    assert cli.main(argv) == 1
    assert capsys.readouterr().out.strip() == "documents: pat@example.test is not an administrator"


def test_withdraw_and_list_need_a_config(capsys):
    assert cli.main(["document", "withdraw", DOC, "--by", ADMIN, "--dry-run"]) == 2
    assert capsys.readouterr().out.strip() == "documents: --config or KH_CONFIG_FILE is required"
    assert cli.main(["document", "list"]) == 2
    assert capsys.readouterr().out.strip() == "documents: --config or KH_CONFIG_FILE is required"


def test_list_limit_and_after_are_checked(config, capsys):
    for argv in (["--limit", "0"], ["--limit", "501"], ["--after", "x"], ["--state", "gone"]):
        with pytest.raises(SystemExit) as exc:
            cli.main(["document", "list", "--config", config, *argv])
        assert exc.value.code == 2
    capsys.readouterr()


def test_ids_keep_their_order_and_count_once():
    a, b = f"doc:{uuid.UUID(int=2)}", f"doc:{uuid.UUID(int=1)}"
    assert lifecycle.parse_ids([a, b, a]) == [uuid.UUID(int=2), uuid.UUID(int=1)]
    with pytest.raises(lifecycle.BadDocumentId):
        lifecycle.parse_id(a.upper())


def test_parse_id_refuses_a_trailing_newline():
    with pytest.raises(lifecycle.BadDocumentId):
        lifecycle.parse_id(f"doc:{uuid.UUID(int=1)}\n")


def item(**kw):
    base = {
        "id": DOC, "state": "published", "audience": "all", "published_revision": 1, "latest_revision": 1,
        "revisions": 1, "pending": 0, "renditions": 0, "purged": False, "chunks": 3, "title": "T",
    }
    return {**base, **kw}


def test_digest_ignores_order_chunks_and_titles_but_not_state():
    other = item(id="doc:00000000-0000-4000-8000-000000000002")
    base = lifecycle.digest_of("withdraw", [item(), other])
    assert len(base) == 64
    assert lifecycle.digest_of("withdraw", [other, item(chunks=9, title="other")]) == base
    assert lifecycle.digest_of("purge", [item(), other]) != base
    for change in ({"state": "withdrawn"}, {"pending": 1}, {"latest_revision": 2}, {"purged": True}):
        assert lifecycle.digest_of("withdraw", [item(**change), other]) != base
