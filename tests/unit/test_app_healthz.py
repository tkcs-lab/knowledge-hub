"""``/healthz`` carries the digest of the loaded config (plan 3.2)."""

from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from knowledge_hub.app import make_healthz
from knowledge_hub.config import KhConfig
from knowledge_hub.config_watch import config_digest

pytestmark = pytest.mark.unit


def test_healthz_answers_ok_with_digest():
    config = KhConfig.model_validate({"people": {"a": "a@x.test"}, "admins": ["a@x.test"]})
    app = Starlette(routes=[Route("/healthz", make_healthz(config))])
    resp = TestClient(app).get("/healthz")
    assert resp.status_code == 200
    assert resp.text == "ok"
    assert resp.headers["X-KH-Config-Digest"] == config_digest(config)


class _Conn:
    async def execute(self, *_a):
        return None


class _Pool:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def connection(self):
        import contextlib

        @contextlib.asynccontextmanager
        async def cm():
            if self.fail:
                raise RuntimeError("down")
            yield _Conn()

        return cm()


def _readyz_app(pool):
    from types import SimpleNamespace

    from knowledge_hub.app import make_readyz

    deps = SimpleNamespace(app_pool=pool, blobs=object(), embedder=None, oauth=None, web=None, read=None)
    settings = SimpleNamespace(mcp=True)
    return Starlette(routes=[Route("/readyz", make_readyz(settings, deps), methods=["GET"])])


def test_readyz_lists_the_four_checks_when_the_database_answers():
    resp = TestClient(_readyz_app(_Pool())).get("/readyz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["checks"] == {
        "database": "ok", "blobs": "ok", "embedder": "missing", "oauth": "off",
        "web": "off", "read": "off", "mcp": "on",
    }
    assert "directory_snapshot_age_seconds" in body


def test_readyz_stays_ready_with_a_stale_directory_snapshot():
    from knowledge_hub.metrics import METRICS

    METRICS.directory_snapshot_age(10_000_000)
    try:
        resp = TestClient(_readyz_app(_Pool())).get("/readyz")
    finally:
        METRICS.directory_snapshot_age(0)
    assert resp.status_code == 200
    assert resp.json()["status"] == "ready"
    assert resp.json()["directory_snapshot_age_seconds"] == 10_000_000


def test_readyz_is_503_when_the_database_fails():
    resp = TestClient(_readyz_app(_Pool(fail=True))).get("/readyz")
    assert resp.status_code == 503
    assert resp.json()["status"] == "not_ready" and resp.json()["checks"]["database"] == "fail"


def test_readyz_is_hidden_on_the_public_host():
    from knowledge_hub.app import PUBLIC_PATHS
    from knowledge_hub.auth.hostguard import PublicHostGuard

    guard = PublicHostGuard(_readyz_app(_Pool()), "hub.example.test", PUBLIC_PATHS)
    client = TestClient(guard, base_url="http://hub.example.test")
    assert client.get("/readyz").status_code == 404
    assert TestClient(guard, base_url="http://internal:8080").get("/readyz").status_code == 200
