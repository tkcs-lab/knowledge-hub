from __future__ import annotations

import hashlib

import pytest

from knowledge_hub.blobs import BlobExistsError
from knowledge_hub.processing.artifacts import artifact_key, read_artifact, write_artifact
from knowledge_hub.revisions.store import BlobIntegrityError
from tests.support.blobs import MemoryBlobStore


def test_artifact_key() -> None:
    assert artifact_key("d", "s", "c", "content.md") == "derived/d/s/c/content.md"


async def test_write_then_read() -> None:
    blobs = MemoryBlobStore()
    key = artifact_key("d", "s", "c", "content.md")
    ref = await write_artifact(blobs, key, "őrző".encode(), "text/markdown")
    assert ref == {"key": key, "sha256": hashlib.sha256("őrző".encode()).hexdigest(), "size": 6}
    assert await read_artifact(blobs, ref) == "őrző".encode()


async def test_second_write_of_same_bytes_passes() -> None:
    blobs = MemoryBlobStore()
    key = artifact_key("d", "s", "c", "content.md")
    first = await write_artifact(blobs, key, b"abc", "text/markdown")
    assert await write_artifact(blobs, key, b"abc", "text/markdown") == first


async def test_second_write_of_other_bytes_raises() -> None:
    blobs = MemoryBlobStore()
    key = artifact_key("d", "s", "c", "content.md")
    await write_artifact(blobs, key, b"abc", "text/markdown")
    with pytest.raises(BlobExistsError):
        await write_artifact(blobs, key, b"xyz", "text/markdown")


async def test_tampered_blob_fails_read() -> None:
    blobs = MemoryBlobStore()
    key = artifact_key("d", "s", "c", "content.md")
    ref = await write_artifact(blobs, key, b"abc", "text/markdown")
    blobs.tamper(key, b"forged")
    with pytest.raises(BlobIntegrityError):
        await read_artifact(blobs, ref)
