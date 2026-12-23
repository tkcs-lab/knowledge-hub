"""``KH_WORKERS=false`` builds no worker (plan 128, 3.6)."""

import pytest

import knowledge_hub.deps as deps_mod
from knowledge_hub.config import KhConfig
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


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(deps_mod, "make_embedder", lambda s, c, local=(): object())
    monkeypatch.setattr(deps_mod, "make_blob_store", lambda s: None)
    monkeypatch.setattr(deps_mod, "make_app_pool", lambda s: FakePool())
    monkeypatch.setattr(deps_mod, "make_indexer_pool", lambda s: FakePool())
    monkeypatch.setattr(deps_mod, "make_review_pool", lambda s: None)
    monkeypatch.setattr(deps_mod, "make_converter_client", lambda s: object())
    monkeypatch.setattr(deps_mod, "Worker", FakeWorker)
    pc = type("P", (), {"from_settings": staticmethod(lambda s: None)})
    monkeypatch.setattr(deps_mod, "ProcessingConfig", pc)


async def test_workers_on_builds_both(patched):
    deps = await deps_mod.build_deps(Settings(env="test", workers=True), KhConfig())
    assert deps.worker is not None and deps.processing_worker is not None


async def test_workers_off_builds_none(patched):
    deps = await deps_mod.build_deps(Settings(env="test", workers=False), KhConfig())
    assert deps.worker is None and deps.processing_worker is None
    await deps_mod.close_deps(deps)
