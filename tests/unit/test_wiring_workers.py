"""``KH_WORKERS=false`` builds no worker (plan 128, 3.6); the enhancement lane needs an enhancement
converter too (plan 163, 3.8)."""

import pytest

import knowledge_hub.deps as deps_mod
from knowledge_hub.config import KhConfig
from knowledge_hub.enhancement.route import RouteContext
from knowledge_hub.settings import Settings

pytestmark = pytest.mark.unit


class FakePool:
    async def open(self, wait=False):
        return None

    async def close(self):
        return None


class FakeWorker:
    def __init__(self, *a, **kw):
        self.kw = kw

    def stop(self):
        return None


class FakeLane:
    def __init__(self, *a, **kw):
        self.args = a
        self.kw = kw
        self.stopped = False

    def stop(self):
        self.stopped = True


def enhancement_address(monkeypatch, client):
    monkeypatch.setattr(deps_mod, "make_enhancement_context", lambda s: RouteContext(client=client))


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(deps_mod, "make_embedder", lambda s, c, local=(): object())
    monkeypatch.setattr(deps_mod, "make_blob_store", lambda s: None)
    monkeypatch.setattr(deps_mod, "make_app_pool", lambda s: FakePool())
    monkeypatch.setattr(deps_mod, "make_indexer_pool", lambda s: FakePool())
    monkeypatch.setattr(deps_mod, "make_review_pool", lambda s: None)
    monkeypatch.setattr(deps_mod, "make_converter_client", lambda s: object())
    monkeypatch.setattr(deps_mod, "Worker", FakeWorker)
    monkeypatch.setattr(deps_mod, "EnhancementLane", FakeLane)
    pc = type("P", (), {"from_settings": staticmethod(lambda s: None)})
    monkeypatch.setattr(deps_mod, "ProcessingConfig", pc)


async def test_workers_on_builds_both(patched):
    deps = await deps_mod.build_deps(Settings(env="test", workers=True), KhConfig())
    assert deps.worker is not None and deps.processing_worker is not None
    assert deps.enhancement_worker is None  # no enhancement address: no lane


async def test_workers_off_builds_none(patched):
    deps = await deps_mod.build_deps(Settings(env="test", workers=False), KhConfig())
    assert deps.worker is None and deps.processing_worker is None and deps.enhancement_worker is None
    await deps_mod.close_deps(deps)


async def test_an_enhancement_address_with_workers_builds_the_lane(patched, monkeypatch):
    client = object()
    enhancement_address(monkeypatch, client)
    settings = Settings(env="test", workers=True, enhancement_max_attempts=4)
    deps = await deps_mod.build_deps(settings, KhConfig())
    lane = deps.enhancement_worker
    assert isinstance(lane, FakeLane) and lane.args[4].client is client and lane.kw["max_attempts"] == 4
    # the native lane gets the same route context, so both decide from the same route file
    assert deps.processing_worker.kw["enhancement"] is lane.args[4]
    await deps_mod.close_deps(deps)
    assert lane.stopped


async def test_no_lane_without_workers_even_with_an_enhancement_address(patched, monkeypatch):
    enhancement_address(monkeypatch, object())
    deps = await deps_mod.build_deps(Settings(env="test", workers=False), KhConfig())
    assert deps.enhancement_worker is None


async def test_no_lane_when_the_context_has_no_client(patched, monkeypatch):
    enhancement_address(monkeypatch, None)
    deps = await deps_mod.build_deps(Settings(env="test", workers=True), KhConfig())
    assert deps.enhancement_worker is None and deps.processing_worker is not None
