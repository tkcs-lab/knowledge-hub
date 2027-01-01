"""``profile.save`` in the panel's environment: no converter settings, a real database, a worker with a stub
converter; and the timeout when no worker runs (plan 163, p33b)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml

from knowledge_hub import cli
from knowledge_hub.admin import profile_cmd
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.processing.contract_v2 import InfoV2, ResolvedV2
from knowledge_hub.processing.profiles import ProfilesConfig
from tests.support.pg import FRESH_DB
from tests.support.principals import KH_CONFIG

pytestmark = pytest.mark.integration

PDF = "application/pdf"
GOOD = json.dumps({"extends": "native-standard", "recognition": {PDF: {"pipeline": "standard"}}})


class _Embedder:
    model = "fake"
    dim = 1024

    def may_embed(self, audience):
        return False


class Stages:
    def __init__(self) -> None:
        self.problems: list[dict[str, str]] = []
        self.asked: list[str] = []

    async def info(self) -> InfoV2:
        return InfoV2(contract=2, stages=["recognize", "derive"], formats=[PDF], versions={}, models=[],
                      catalog_hash="a" * 64, limits={})

    async def resolve(self, request: dict[str, Any]) -> ResolvedV2:
        self.asked.append(request["profile"])
        if self.problems and request["profile"] == "quality":
            return ResolvedV2(ok=False, errors=self.problems)
        return ResolvedV2(ok=True, effective={}, recognition_input={"p": 1}, derived_input={"t": 1},
                          sends_pages=False)


@pytest.fixture
def panel_env(monkeypatch, db_settings, tmp_path):
    """What the panel's container has: the database, the config file, and no converter of any kind."""
    for key in [k for k in os.environ if k.startswith("KH_")]:
        monkeypatch.delenv(key)
    assert db_settings.converter_url is None and db_settings.converter_token_file is None
    monkeypatch.setattr(profile_cmd, "load_settings", lambda: db_settings)
    monkeypatch.setattr(profile_cmd, "POLL_SECONDS", 0.05)
    data = {
        "admins": ["ann@x.org"],
        "people": {"ann": "ann@x.org"},
        "groups": {"eng": {"members": ["ann"], "approvers": ["ann"]}},
    }
    path = tmp_path / "kh.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def kh(path: Path, *extra: str) -> int:
    return cli.main(["profile", "set", f"--config={path}", "--by=ann@x.org", *extra, "--", "quality", GOOD])


def worker(pool, stages, path):
    return Worker(pool, None, _Embedder(), KH_CONFIG, None, kinds=("process_revision", "validate_profiles"),
                  stage_client=stages, profiles=ProfilesConfig(), config_file=path, poll_seconds=0.05)


async def run_worker(w):
    while True:
        if not await w.run_once():
            await asyncio.sleep(0.05)


def jobs(world):
    with psycopg.connect(world.admin_dsn(FRESH_DB), autocommit=True) as conn:
        return conn.execute("SELECT kind, state, payload FROM kh.index_jobs ORDER BY id").fetchall()


def profile_rows(world):
    with psycopg.connect(world.admin_dsn(FRESH_DB), autocommit=True) as conn:
        return conn.execute("SELECT count(*) FROM kh.profile_state").fetchone()[0]


async def test_preview_and_save_through_the_job_without_any_converter_setting(
    panel_env, fresh_db, indexer_pool, capsys
):
    stages = Stages()
    task = asyncio.create_task(run_worker(worker(indexer_pool, stages, panel_env)))
    try:
        assert await asyncio.to_thread(kh, panel_env, "--dry-run") == 0
        out = capsys.readouterr().out
        digest = json.loads(next(x for x in out.splitlines() if x.startswith('{"digest"')))["digest"]
        before = panel_env.read_text()
        assert "quality" not in before
        assert await asyncio.to_thread(kh, panel_env, f"--confirm={digest}") == 0
    finally:
        task.cancel()
    saved = yaml.safe_load(panel_env.read_text())
    assert saved["processing"]["profiles"]["quality"]["extends"] == "native-standard"
    assert "quality" in stages.asked
    done = jobs(fresh_db)
    assert [j[:2] for j in done] == [("validate_profiles", "done")] * 2
    assert all(j[2]["result"]["ok"] is True for j in done)
    assert profile_rows(fresh_db) == 0  # nothing of an unsaved profile is stored as profile state


async def test_a_problem_of_the_converter_saves_nothing(panel_env, fresh_db, indexer_pool, capsys):
    stages = Stages()
    stages.problems = [{"path": "recognition.application/pdf.options.imges_scale", "code": "unknown_option",
                        "message": "not an option"}]
    before = panel_env.read_text()
    task = asyncio.create_task(run_worker(worker(indexer_pool, stages, panel_env)))
    try:
        assert await asyncio.to_thread(kh, panel_env, "--dry-run") == 1
    finally:
        task.cancel()
    out = capsys.readouterr().out
    assert "unknown_option" in out and "digest" not in out
    assert panel_env.read_text() == before
    assert profile_rows(fresh_db) == 0


async def test_a_file_that_changed_after_the_preview_saves_nothing(panel_env, fresh_db, indexer_pool, capsys):
    stages = Stages()
    task = asyncio.create_task(run_worker(worker(indexer_pool, stages, panel_env)))
    try:
        assert await asyncio.to_thread(kh, panel_env, "--dry-run") == 0
        out = capsys.readouterr().out
        digest = json.loads(next(x for x in out.splitlines() if x.startswith('{"digest"')))["digest"]
        panel_env.write_text(panel_env.read_text() + "# edited\n")
        changed = panel_env.read_text()
        assert await asyncio.to_thread(kh, panel_env, f"--confirm={digest}") == 2
    finally:
        task.cancel()
    assert panel_env.read_text() == changed


async def test_a_worker_that_sees_another_file_refuses(panel_env, fresh_db, indexer_pool, capsys, tmp_path):
    other = tmp_path / "other.yaml"
    other.write_text(panel_env.read_text() + "# the hub's copy differs\n")
    digest = hashlib.sha256
    assert digest(other.read_bytes()).hexdigest() != digest(panel_env.read_bytes()).hexdigest()
    stages = Stages()
    before = panel_env.read_text()
    task = asyncio.create_task(run_worker(worker(indexer_pool, stages, other)))
    try:
        assert await asyncio.to_thread(kh, panel_env, "--dry-run") == 1
    finally:
        task.cancel()
    assert "file_changed" in capsys.readouterr().out
    assert stages.asked == [] and panel_env.read_text() == before


async def test_without_a_worker_the_command_times_out_and_saves_nothing(
    panel_env, fresh_db, indexer_pool, capsys, monkeypatch
):
    monkeypatch.setattr(profile_cmd, "WAIT_SECONDS", 0.4)
    before = panel_env.read_text()
    assert await asyncio.to_thread(kh, panel_env, "--dry-run") == 2
    out = capsys.readouterr().out
    assert "no answer within" in out and "digest" not in out
    assert panel_env.read_text() == before
    assert [j[:2] for j in jobs(fresh_db)] == [("validate_profiles", "queued")]
    # a write with a digest of the right shape is refused as well
    assert await asyncio.to_thread(kh, panel_env, f"--confirm={'0' * 64}") == 2
    assert panel_env.read_text() == before


async def test_a_job_failure_is_a_refusal(panel_env, fresh_db, indexer_pool, capsys, monkeypatch):
    monkeypatch.setattr(profile_cmd, "WAIT_SECONDS", 1.5)

    async def fail_jobs():
        while True:
            with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
                conn.execute(
                    "UPDATE kh.index_jobs SET state = 'failed', last_error = 'boom'"
                    " WHERE kind = 'validate_profiles'"
                )
            await asyncio.sleep(0.05)

    task = asyncio.create_task(fail_jobs())
    try:
        assert await asyncio.to_thread(kh, panel_env, "--dry-run") == 2
    finally:
        task.cancel()
    assert "the validation job failed: boom" in capsys.readouterr().out
