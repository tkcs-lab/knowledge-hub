"""User overview and sources routes without a database (plan 107, 3.3): shapes, status, cache."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.directory.model import Membership
from knowledge_hub.panel import health
from knowledge_hub.panel.app import build_panel_app
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.settings import PanelSettings
from knowledge_hub.panel.user_read import overall

pytestmark = pytest.mark.unit


class Cursor:
    async def fetchall(self):
        return []


class Conn:
    queries: list[str]

    def __init__(self, queries):
        self.queries = queries

    async def execute(self, sql, *args):
        self.queries.append(sql)
        return Cursor()

    @asynccontextmanager
    async def transaction(self):
        yield


class Pool:
    def __init__(self):
        self.queries: list[str] = []

    @asynccontextmanager
    async def connection(self, timeout=None):
        yield Conn(self.queries)


class FakeMembership:
    async def view(self, config):
        return Membership.from_config(config)


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def _config() -> KhConfig:
    return KhConfig(
        people={"ann": "ann@example.test", "bob": "bob@example.test"},
        labels={"ember": "Ember", "old": "Old one"},
        archived_labels=["old"],
        groups={"all": GroupConfig(members=["ann"], approvers=["ann"])},
    )


def _ctx(tmp_path: Path, who: str, clock=None, pool=None) -> PanelContext:
    cfg = tmp_path / "kh.yaml"
    cfg.write_text("")
    return PanelContext(
        settings=PanelSettings(env="dev", config_file=cfg, dev_user=who),
        signer=None,
        upstream=None,
        load_config=_config,
        now=clock or Clock(),
        app_pool=pool,
        membership=FakeMembership(),
    )


def _steps(box, statuses=None, detail=""):
    """Replace the nine checks of health with fakes; ``box['runs']`` counts the runs."""

    def fake(ctx, client, pending):
        box["runs"] = box.get("runs", 0) + 1

        def make(id_):
            async def fn():
                status = (statuses or {}).get(id_, "ok")
                if status == "boom":
                    raise RuntimeError("secret detail text")
                return {"id": id_, "status": status, "detail": detail}

            return fn

        return [(id_, make(id_)) for id_ in ("config", *health.USER_CHECKS, "queue")]

    return fake


def test_no_group_overview_shape(tmp_path):
    pool = Pool()
    client = TestClient(build_panel_app(_ctx(tmp_path, "bob@example.test", pool=pool)))
    r = client.get("/api/user/overview")
    assert r.status_code == 200
    assert r.json() == {
        "email": "bob@example.test",
        "is_admin": False,
        "held": [],
        "labels": [],
        "groups": [],
        "status": None,
    }
    assert pool.queries == []


def test_no_group_sources_shape(tmp_path):
    pool = Pool()
    client = TestClient(build_panel_app(_ctx(tmp_path, "bob@example.test", pool=pool)))
    assert client.get("/api/user/sources").json() == {"groups": []}
    assert pool.queries == []


def test_overall_status_is_worst():
    assert overall([]) == "ok"
    assert overall([{"id": "a", "status": "ok"}, {"id": "b", "status": "n/a"}]) == "ok"
    assert overall([{"id": "a", "status": "ok"}, {"id": "b", "status": "warn"}]) == "warn"
    assert (
        overall([{"id": "a", "status": "warn"}, {"id": "b", "status": "fail"}, {"id": "c", "status": "ok"}])
        == "fail"
    )


def test_overall_status_in_overview(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "_steps", _steps({}, {"hub": "warn", "embeddings": "fail"}))
    client = TestClient(build_panel_app(_ctx(tmp_path, "ann@example.test", pool=Pool())))
    status = client.get("/api/user/overview").json()["status"]
    assert status["overall"] == "fail"
    assert [c["id"] for c in status["checks"]] == list(health.USER_CHECKS)


def test_status_run_is_shared_for_30_seconds(tmp_path, monkeypatch):
    box: dict = {}
    monkeypatch.setattr(health, "_steps", _steps(box))
    clock = Clock()
    client = TestClient(build_panel_app(_ctx(tmp_path, "ann@example.test", clock, Pool())))
    client.get("/api/user/overview")
    client.get("/api/user/overview")
    assert box["runs"] == 1
    clock.t += 31
    client.get("/api/user/overview")
    assert box["runs"] == 2


def test_status_has_no_detail_text(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "_steps", _steps({}, {"database": "boom"}, detail="more detail"))
    client = TestClient(build_panel_app(_ctx(tmp_path, "ann@example.test", pool=Pool())))
    r = client.get("/api/user/overview")
    assert "secret detail text" not in r.text and "more detail" not in r.text
    checks = r.json()["status"]["checks"]
    assert all(set(c) == {"id", "status"} for c in checks)
    assert {c["id"]: c["status"] for c in checks}["database"] == "fail"


def test_archived_label_not_listed(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "_steps", _steps({}))
    client = TestClient(build_panel_app(_ctx(tmp_path, "ann@example.test", pool=Pool())))
    body = client.get("/api/user/overview").json()
    assert body["labels"] == [{"name": "ember", "description": "Ember", "documents": 0}]
    assert body["held"] == ["all"]
    assert body["groups"] == [
        {
            "name": "all",
            "repo": "kb-all",
            "approvers": [{"login": "ann", "email": "ann@example.test"}],
            "held": True,
        }
    ]
