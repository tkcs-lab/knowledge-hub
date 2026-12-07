"""Parsing and exit codes of ``kh rebuild``, ``check``, ``daily`` and ``requeue-embeddings``."""

from types import SimpleNamespace

import pytest

from knowledge_hub import cli
from knowledge_hub.indexer import rebuild as rebuild_mod
from knowledge_hub.jobs import daily as daily_mod
from knowledge_hub.jobs import requeue as requeue_mod
from knowledge_hub.jobs import usage as usage_mod

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def stubs(monkeypatch):
    for k in [k for k in __import__("os").environ if k.startswith("KH_")]:
        monkeypatch.delenv(k)
    state = SimpleNamespace(closed=0, calls=[])
    settings = SimpleNamespace(
        usage_retention_days=180,
        dataset_history_days=730,
        record_purge_days=30,
        document_purge_days=90,
    )
    deps = SimpleNamespace(indexer_pool="pool", settings=settings, blobs=None)

    async def build_deps(settings, config):
        return deps

    async def close_deps(d):
        assert d is deps
        state.closed += 1

    monkeypatch.setattr("knowledge_hub.deps.build_deps", build_deps)
    monkeypatch.setattr("knowledge_hub.deps.close_deps", close_deps)
    state.deps = deps
    return state


def test_commands_are_registered():
    assert set(cli.JOB_COMMANDS) == {"rebuild", "check", "daily", "requeue-embeddings"}


def test_rebuild_passes_repo_and_prints(monkeypatch, stubs, capsys):
    async def rebuild(deps, repo=None):
        stubs.calls.append(repo)
        return {"kb-all": SimpleNamespace(head_sha="abc")}

    monkeypatch.setattr(rebuild_mod, "rebuild", rebuild)
    assert cli.main(["rebuild", "--repo", "kb-all"]) == 0
    assert cli.main(["rebuild"]) == 0
    assert stubs.calls == ["kb-all", None]
    assert capsys.readouterr().out == "rebuilt kb-all at abc\n" * 2
    assert stubs.closed == 2


def test_rebuild_unknown_repo_exits_2(monkeypatch, stubs, capsys):
    async def rebuild(deps, repo=None):
        raise ValueError("repo x is in no group")

    monkeypatch.setattr(rebuild_mod, "rebuild", rebuild)
    assert cli.main(["rebuild", "--repo", "x"]) == 2
    assert "in no group" in capsys.readouterr().err
    assert stubs.closed == 1


@pytest.mark.parametrize(("lines", "code"), [([], 0), (["head of kb-all is a, indexed b"], 1)])
def test_check_exit_code_follows_drift(monkeypatch, capsys, lines, code):
    async def check(deps):
        return lines

    monkeypatch.setattr(rebuild_mod, "check", check)
    assert cli.main(["check"]) == code
    assert capsys.readouterr().out == "".join(f"{x}\n" for x in lines)


def test_daily_and_requeue(monkeypatch, capsys, stubs):
    async def run_daily(pool):
        assert pool == "pool"
        return 3

    async def requeue(pool):
        assert pool == "pool"
        return 4

    async def purge_usage(pool, days):
        assert pool == "pool"
        assert days == 180
        return 5

    async def purge_identity(pool):
        assert pool == "pool"
        return 2

    monkeypatch.setattr(daily_mod, "run_daily", run_daily)
    async def purge_dataset_history(pool, days):
        assert pool == "pool"
        return 7

    monkeypatch.setattr(daily_mod, "purge_identity", purge_identity)
    monkeypatch.setattr(daily_mod, "purge_dataset_history", purge_dataset_history)
    monkeypatch.setattr(usage_mod, "purge_usage", purge_usage)
    monkeypatch.setattr(requeue_mod, "requeue_embeddings", requeue)
    assert cli.main(["daily"]) == 0
    assert cli.main(["requeue-embeddings"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == (
        "stale flags changed: 3; identity rows purged: 2; usage events purged: 5"
        "; dataset history rows purged: 7; records purged: skipped (no blob store)"
    )
    assert "stale flags changed: 3" in out and "queued 4 embed_record jobs" in out

    stubs.deps.blobs = object()

    async def purge_records(pool, blobs, days):
        assert pool == "pool" and blobs is stubs.deps.blobs and days == 30
        return 3, 0

    monkeypatch.setattr(daily_mod, "purge_records", purge_records)

    async def purge_documents(pool, blobs, days):
        assert pool == "pool" and blobs is stubs.deps.blobs and days == 90
        return 0, 0

    monkeypatch.setattr(daily_mod, "purge_documents", purge_documents)
    assert cli.main(["daily"]) == 0
    assert capsys.readouterr().out.splitlines()[0].endswith("; records purged: 3")


def test_settings_error_exits_2(monkeypatch, capsys):
    monkeypatch.setenv("KH_ENV", "prod")
    monkeypatch.setenv("KH_EMBED_PROVIDER", "fake")
    for cmd in (["rebuild"], ["check"], ["daily"], ["requeue-embeddings"]):
        assert cli.main(cmd) == 2
    assert "KH_EMBED_PROVIDER" in capsys.readouterr().err


def test_config_error_exits_2(monkeypatch, tmp_path, capsys):
    bad = tmp_path / "kh.yaml"
    bad.write_text("nonsense: 1\n")
    monkeypatch.setenv("KH_CONFIG_FILE", str(bad))
    assert cli.main(["check"]) == 2
    assert capsys.readouterr().err


def test_unknown_command_exits_2():
    with pytest.raises(SystemExit) as exc:
        cli.main(["frobnicate"])
    assert exc.value.code == 2


def _queue_config(stubs):
    from knowledge_hub.config import parse_config

    stubs.deps.config = parse_config(
        {"groups": {"all": {"members": ["a"], "approvers": ["a"]}}, "people": {"a": "a@x.test"}}
    )


def test_rebuild_queue_needs_repo(stubs, capsys):
    assert cli.main(["rebuild", "--queue"]) == 2
    assert "kh rebuild --queue needs --repo" in capsys.readouterr().out


def test_rebuild_queue_queues_job(monkeypatch, stubs, capsys):
    from knowledge_hub.jobs import rebuild_queue as queue_mod

    _queue_config(stubs)
    results = iter([True, False])

    async def queue_rebuild(pool, repo):
        stubs.calls.append((pool, repo))
        return next(results)

    monkeypatch.setattr(queue_mod, "queue_rebuild", queue_rebuild)
    assert cli.main(["rebuild", "--queue", "--repo", "kb-all"]) == 0
    assert cli.main(["rebuild", "--queue", "--repo", "kb-all"]) == 0
    assert stubs.calls == [("pool", "kb-all")] * 2
    assert capsys.readouterr().out == "queued rebuild of kb-all\nrebuild of kb-all is already queued\n"


def test_rebuild_queue_unknown_repo_exits_2(stubs, capsys):
    _queue_config(stubs)
    assert cli.main(["rebuild", "--queue", "--repo", "kb-x"]) == 2
    assert "repo kb-x is in no group" in capsys.readouterr().err
