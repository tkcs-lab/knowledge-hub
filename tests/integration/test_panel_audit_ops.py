"""Every operation the panel runs leaves one ``admin_op`` audit event (plan 115, 3.14)."""

from __future__ import annotations

import asyncio

import psycopg
import pytest

from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.ops import validate
from knowledge_hub.panel.pipeline_ops import run_inproc
from knowledge_hub.panel.runner import Runner
from knowledge_hub.panel.settings import PanelSettings
from tests.support.pg import FRESH_DB

pytestmark = pytest.mark.integration

EMAIL = "admin@example.test"


class FakeProc:
    def __init__(self, code=0, out=b"ok\n"):
        self.pid = 4242
        self.code = code
        self._out = [out]

        class Stream:
            async def read(_, n):  # noqa: N805
                return self._out.pop(0) if self._out else b""

        self.stdout = Stream()

    async def wait(self):
        return self.code


class FakeSpawn:
    def __init__(self, code=0):
        self.code = code
        self.calls = []

    async def __call__(self, *cmd, **kwargs):
        self.calls.append(list(cmd))
        return FakeProc(self.code)


@pytest.fixture
def ctx(fresh_db, indexer_pool, tmp_path):
    cfg_file = tmp_path / "kh.yaml"
    cfg_file.write_text("")
    cfg = KhConfig(
        people={"alice": "alice@example.test"},
        groups={"all": GroupConfig(members=["alice"], approvers=["alice"])},
    )
    return PanelContext(
        settings=PanelSettings(env="dev", config_file=cfg_file, dev_admin=EMAIL),
        signer=None,
        upstream=None,
        load_config=lambda: cfg,
        pool=indexer_pool,
    )


def _events(world):
    with psycopg.connect(world.admin_dsn(FRESH_DB), autocommit=True) as conn:
        return conn.execute(
            "SELECT actor_sub, actor_type, action, target, policy, detail FROM kh.audit_events"
            " WHERE action = 'admin_op' ORDER BY id"
        ).fetchall()


async def _run(runner, valid):
    job_id = await runner.submit(valid, EMAIL)
    await runner.wait_idle()
    return runner.get(job_id)


async def test_label_added(ctx, fresh_db):
    runner = Runner(ctx, inproc=run_inproc, env={}, spawn=FakeSpawn(code=0))
    valid = validate("label.add", {"name": "ops", "description": "Operations text"}, False, None)
    job = await _run(runner, valid)
    assert job["ok"] is True
    assert _events(fresh_db) == [
        (
            f"u:{EMAIL}",
            "admin",
            "admin_op",
            "label.add",
            "",
            {"args": ["description", "name"], "dry_run": False, "exit_code": 0},
        )
    ]


async def test_failed_and_previewed_operations_are_audited_with_their_exit_code(ctx, fresh_db):
    runner = Runner(ctx, inproc=run_inproc, env={}, spawn=FakeSpawn(code=2))
    await _run(runner, validate("label.archive", {"name": "old"}, True, None))
    [(_, _, _, target, _, detail)] = _events(fresh_db)
    assert target == "label.archive"
    assert detail == {"args": ["name"], "dry_run": True, "exit_code": 2}


async def test_values_are_never_stored(ctx, fresh_db):
    runner = Runner(ctx, inproc=run_inproc, env={}, spawn=FakeSpawn())
    args = {"name": "ops", "description": "very-private-text"}
    await _run(runner, validate("label.add", args, False, None))
    assert "very-private-text" not in repr(_events(fresh_db))


async def test_an_inproc_operation_is_audited_once(ctx, fresh_db):
    runner = Runner(ctx, inproc=run_inproc, env={}, spawn=FakeSpawn())
    job = await _run(runner, validate("jobs.reclaim", {}, False, None))
    assert job["ok"] is True
    [event] = _events(fresh_db)
    assert event[:4] == (f"u:{EMAIL}", "admin", "admin_op", "jobs.reclaim")
    assert event[5] == {"args": [], "dry_run": False, "exit_code": 0}


async def test_a_failing_audit_does_not_change_the_operation(ctx, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        conn.execute("ALTER TABLE kh.audit_events RENAME TO audit_events_gone")
    try:
        runner = Runner(ctx, inproc=run_inproc, env={}, spawn=FakeSpawn())
        job = await asyncio.wait_for(
            _run(runner, validate("label.add", {"name": "ops", "description": "d"}, False, None)), 10
        )
    finally:
        with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
            conn.execute("ALTER TABLE kh.audit_events_gone RENAME TO audit_events")
    assert job["ok"] is True and job["exit_code"] == 0
