"""Parsing and exit codes of ``kh daily`` and ``requeue-embeddings``, and the removed commands."""

from types import SimpleNamespace

import pytest

from knowledge_hub import cli
from knowledge_hub.jobs import daily as daily_mod
from knowledge_hub.jobs import requeue as requeue_mod
from knowledge_hub.jobs import usage as usage_mod
from knowledge_hub.revisions import object_queue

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
        processing_keep_builds=1,
        processing_keep_days=30,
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
    assert set(cli.JOB_COMMANDS) == {"daily", "requeue-embeddings"}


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

    async def pending(pool):
        return 0

    monkeypatch.setattr(object_queue, "pending", pending)

    async def purge_uploads(pool, blobs):
        assert pool == "pool" and blobs is stubs.deps.blobs
        return 2, 1, 0

    monkeypatch.setattr(daily_mod, "purge_uploads", purge_uploads)

    async def purge_processing(pool, blobs, keep_builds, keep_days, **kw):
        assert pool == "pool" and blobs is stubs.deps.blobs and (keep_builds, keep_days) == (1, 30)
        return daily_mod.Cleanup(builds=1)

    monkeypatch.setattr(daily_mod, "purge_processing", purge_processing)
    assert cli.main(["daily"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].endswith("; records purged: 3")
    assert lines[2] == "uploads purged: 2 expired, 1 consumed"
    assert lines[3].startswith("processing cleanup: builds 1;")


def test_settings_error_exits_2(monkeypatch, capsys):
    monkeypatch.setenv("KH_ENV", "prod")
    monkeypatch.setenv("KH_EMBED_PROVIDER", "fake")
    for cmd in (["daily"], ["requeue-embeddings"]):
        assert cli.main(cmd) == 2
    assert "KH_EMBED_PROVIDER" in capsys.readouterr().err


def test_config_error_exits_2(monkeypatch, tmp_path, capsys):
    bad = tmp_path / "kh.yaml"
    bad.write_text("nonsense: 1\n")
    monkeypatch.setenv("KH_CONFIG_FILE", str(bad))
    assert cli.main(["daily"]) == 2
    assert capsys.readouterr().err


def test_unknown_command_exits_2():
    with pytest.raises(SystemExit) as exc:
        cli.main(["frobnicate"])
    assert exc.value.code == 2


@pytest.mark.parametrize("command", ["rebuild", "check", "lint"])
def test_removed_commands_are_unknown(command):
    with pytest.raises(SystemExit) as exc:
        cli.main([command])
    assert exc.value.code == 2


def test_requeue_stale_model_flag(monkeypatch, capsys, stubs):
    stubs.deps.settings.embed_model = "m"

    async def stale(pool, model):
        assert pool == "pool" and model == "m"
        return 2, 3

    monkeypatch.setattr(requeue_mod, "requeue_stale_model", stale)
    assert cli.main(["requeue-embeddings", "--stale-model"]) == 0
    out = capsys.readouterr().out.strip()
    assert out == "queued 2 embed_record jobs, 3 index_document jobs (stale model)"
