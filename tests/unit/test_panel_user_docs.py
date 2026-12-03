"""Document browser routes without a database (plan 107, 3.3): validation, empty shapes, escaping."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.directory.model import Membership
from knowledge_hub.panel.app import build_panel_app
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.settings import PanelSettings
from knowledge_hub.panel.user_docs import like_escape

pytestmark = pytest.mark.unit


class Cursor:
    async def fetchall(self):
        return []

    async def fetchone(self):
        return None


class Conn:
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


def _config() -> KhConfig:
    return KhConfig(
        people={"ann": "ann@example.test", "bob": "bob@example.test"},
        labels={"ember": "Ember", "old": "Old one"},
        archived_labels=["old"],
        groups={"all": GroupConfig(members=["ann"], approvers=["ann"])},
    )


def _client(tmp_path: Path, who: str) -> tuple[TestClient, Pool]:
    cfg = tmp_path / "kh.yaml"
    cfg.write_text("")
    pool = Pool()
    ctx = PanelContext(
        settings=PanelSettings(env="dev", config_file=cfg, dev_user=who),
        signer=None,
        upstream=None,
        load_config=_config,
        now=lambda: 1000.0,
        app_pool=pool,
        membership=FakeMembership(),
    )
    return TestClient(build_panel_app(ctx)), pool


def _assert_bad(client: TestClient, query: str, name: str) -> None:
    r = client.get(f"/api/user/documents?{query}")
    assert r.status_code == 400
    assert r.json() == {"error": "bad_args", "detail": name}


def test_bad_label_400(tmp_path):
    client, pool = _client(tmp_path, "ann@example.test")
    _assert_bad(client, "label=Bad Label", "label")
    _assert_bad(client, "label=nope", "label")
    _assert_bad(client, "label=old", "label")  # archived
    assert pool.queries == []


def test_unknown_tier_400(tmp_path):
    client, _ = _client(tmp_path, "ann@example.test")
    _assert_bad(client, "tier=T3", "tier")


def test_group_not_held_400(tmp_path):
    client, _ = _client(tmp_path, "ann@example.test")
    _assert_bad(client, "group=other", "group")
    assert client.get("/api/user/documents?group=all").status_code == 200


def test_q_too_long_400(tmp_path):
    client, _ = _client(tmp_path, "ann@example.test")
    _assert_bad(client, "q=" + "x" * 101, "q")
    assert client.get("/api/user/documents?q=" + "x" * 100).status_code == 200


def test_limit_bounds(tmp_path):
    client, _ = _client(tmp_path, "ann@example.test")
    for bad in ("0", "101", "-1", "abc"):
        _assert_bad(client, f"limit={bad}", "limit")
    _assert_bad(client, "offset=-1", "offset")
    _assert_bad(client, "offset=100001", "offset")
    body = client.get("/api/user/documents?limit=100&offset=100000").json()
    assert body["limit"] == 100 and body["offset"] == 100000
    assert client.get("/api/user/documents").json()["limit"] == 50


def test_no_group_returns_empty(tmp_path):
    client, pool = _client(tmp_path, "bob@example.test")
    r = client.get("/api/user/documents?limit=10&offset=5")
    assert r.json() == {"documents": [], "total": 0, "offset": 5, "limit": 10}
    assert client.get("/api/user/documents/6f1f8c7e-0000-4000-8000-000000000000").status_code == 404
    assert pool.queries == []


def test_bad_uuid_404(tmp_path):
    client, pool = _client(tmp_path, "ann@example.test")
    r = client.get("/api/user/documents/not-a-uuid")
    assert r.status_code == 404
    assert r.json() == {"error": "not_found", "detail": ""}
    assert pool.queries == []


def test_like_escape_function():
    assert like_escape("plain") == "plain"
    assert like_escape("50%_off\\") == "50\\%\\_off\\\\"
