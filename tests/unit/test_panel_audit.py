"""``record_op``: what it stores and that a failure never reaches the operation (plan 115, 3.14)."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from knowledge_hub.panel import audit, pipeline_ops
from knowledge_hub.panel.audit import record_op

pytestmark = pytest.mark.unit


class FakeConn:
    def __init__(self, sink, fail=False):
        self.sink, self.fail = sink, fail

    async def execute(self, sql, params=()):
        if self.fail:
            raise RuntimeError("database is down")
        self.sink.append((" ".join(sql.split()), tuple(params)))

    @asynccontextmanager
    async def transaction(self):
        yield


class FakePool:
    def __init__(self, fail=False):
        self.calls: list[tuple[str, tuple]] = []
        self.fail = fail

    @asynccontextmanager
    async def connection(self):
        yield FakeConn(self.calls, self.fail)


async def test_record_op_sets_the_actor_then_stores_the_event():
    pool = FakePool()
    await record_op(pool, "a@example.test", "label.add", ["name", "description"], False, 0)
    set_sql, set_params = pool.calls[0]
    assert "set_config('kh.sub', %s, true)" in set_sql
    assert "set_config('kh.principal_type', 'admin', true)" in set_sql
    assert set_params == ("u:a@example.test",)
    put_sql, put_params = pool.calls[1]
    assert "kh.audit_put(%s, %s, '', %s::jsonb)" in put_sql
    assert put_params[:2] == ("admin_op", "label.add")


async def test_detail_holds_sorted_argument_names_never_values():
    pool = FakePool()
    args = {"name": "secret-label-value", "description": "do not store me"}
    await record_op(pool, "a@example.test", "label.add", args, True, 3)
    stored = pool.calls[1][1][2]
    assert json.loads(stored) == {"args": ["description", "name"], "dry_run": True, "exit_code": 3}
    assert "secret-label-value" not in stored and "do not store me" not in stored


async def test_a_failure_is_logged_at_error_level_and_not_raised(caplog):
    with caplog.at_level(logging.ERROR, logger="knowledge_hub.panel.audit"):
        await record_op(FakePool(fail=True), "a@example.test", "label.add", [], False, 0)
        await record_op(None, "a@example.test", "label.add", [], False, 0)
    assert [r.levelno for r in caplog.records] == [logging.ERROR, logging.ERROR]


def _ctx(pool):
    return SimpleNamespace(pool=pool)


async def test_inproc_op_audits_itself_for_the_runner_actor(monkeypatch):
    async def count(pool, *a):
        return 2

    monkeypatch.setattr("knowledge_hub.panel.pipeline_ops.reclaim_stuck", count)
    pool = FakePool()
    token = audit.ACTOR.set("a@example.test")
    try:
        assert await pipeline_ops.run_inproc("jobs.reclaim", {}, _ctx(pool)) == "reclaimed 2 jobs"
    finally:
        audit.ACTOR.reset(token)
    assert json.loads(pool.calls[1][1][2]) == {"args": [], "dry_run": False, "exit_code": 0}
    assert pool.calls[1][1][1] == "jobs.reclaim"


async def test_a_refused_inproc_op_is_audited_with_exit_code_1(monkeypatch):
    pool = FakePool()
    token = audit.ACTOR.set("a@example.test")
    try:
        with pytest.raises(Exception, match="unknown operation"):
            await pipeline_ops.run_inproc("nope", {"x": 1}, _ctx(pool))
    finally:
        audit.ACTOR.reset(token)
    assert json.loads(pool.calls[1][1][2]) == {"args": ["x"], "dry_run": False, "exit_code": 1}


async def test_a_failing_audit_does_not_change_the_inproc_answer(monkeypatch):
    async def count(pool, *a):
        return 1

    monkeypatch.setattr("knowledge_hub.panel.pipeline_ops.reclaim_stuck", count)
    token = audit.ACTOR.set("a@example.test")
    try:
        ctx = _ctx(FakePool(fail=True))
        assert await pipeline_ops.run_inproc("jobs.reclaim", {}, ctx) == "reclaimed 1 jobs"
    finally:
        audit.ACTOR.reset(token)


async def test_an_inproc_call_without_actor_stores_nothing(monkeypatch):
    async def count(pool, *a):
        return 1

    monkeypatch.setattr("knowledge_hub.panel.pipeline_ops.reclaim_stuck", count)
    pool = FakePool()
    await pipeline_ops.run_inproc("jobs.reclaim", {}, _ctx(pool))
    assert pool.calls == []
