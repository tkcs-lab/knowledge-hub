"""The upload endpoint's body read (plan 111, 3.6): memory and limits, without a database."""

from __future__ import annotations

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
