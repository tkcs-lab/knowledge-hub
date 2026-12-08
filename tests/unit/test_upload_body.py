"""The upload endpoint's body read (plan 111, 3.6): memory and limits, without a database."""

from __future__ import annotations

import asyncio
import hashlib
import tracemalloc
from types import SimpleNamespace

import pytest

from knowledge_hub.ingest.upload import UploadEndpoint

pytestmark = pytest.mark.unit

SETTINGS = SimpleNamespace(allowed_hosts="kh.internal", public_url=None, upload_concurrency=2)
SIZE = 8 * 1024 * 1024
CHUNK = 64 * 1024


def receiver(data: bytes, chunk: int = CHUNK):
    offsets = list(range(0, len(data), chunk))

    async def receive():
        start = offsets.pop(0)
        return {"type": "http.request", "body": data[start:start + chunk], "more_body": bool(offsets)}

    return receive


async def test_body_is_held_once():
    data = bytes(range(256)) * (SIZE // 256)
    endpoint = UploadEndpoint(SETTINGS, SimpleNamespace())
    tracemalloc.start()
    try:
        body, sha = await endpoint._read_body(receiver(data), len(data))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert body == data and sha == hashlib.sha256(data).hexdigest()
    assert peak < SIZE * 1.25  # chunks plus a joined copy would peak near twice the size


async def test_slow_body_answers_408_and_frees_its_slot(monkeypatch):
    from knowledge_hub.ingest import upload

    monkeypatch.setattr(upload, "BODY_SECONDS", 0.2)
    endpoint = UploadEndpoint(SETTINGS, SimpleNamespace())

    async def never():
        await asyncio.sleep(3600)

    async def checks(*_args):
        return None

    monkeypatch.setattr(endpoint, "_caller", checks)
    monkeypatch.setattr(endpoint, "_policy", checks)
    monkeypatch.setattr(endpoint, "_check_open", checks)
    endpoint.settings = SimpleNamespace(**vars(SETTINGS), processing_enabled=True, max_original_bytes=100)
    endpoint.deps = SimpleNamespace(blobs=object())
    scope = {"type": "http", "method": "POST", "headers": [
        (b"host", b"kh.internal"), (b"content-type", b"application/pdf"), (b"content-length", b"10")]}
    with pytest.raises(upload._Answer) as answer:
        await asyncio.wait_for(endpoint._handle(scope, never), 5)
    assert answer.value.status == 408
    assert endpoint.slots._value == SETTINGS.upload_concurrency
