from __future__ import annotations

import gzip
import hashlib

import pytest

from knowledge_hub.blobs import BlobExistsError
from knowledge_hub.processing import fingerprints
from knowledge_hub.processing.artifacts import (
    artifact_key,
    hashed_name,
    read_artifact,
    read_gz,
    read_native,
    recognition_key,
    rendition_key,
    write_artifact,
)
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


def test_the_paths_of_a_result_follow_the_plan() -> None:
    assert recognition_key("doc", "att") == "derived/doc/recognitions/att/native.json.gz"
    data = b"# text"
    leaf = f"{hashlib.sha256(data).hexdigest()[:16]}-content.md"
    assert hashed_name("content.md", data) == leaf
    assert rendition_key("doc", "rend", "content.md", data) == f"derived/doc/renditions/rend/{leaf}"
    # other bytes, other name: two results never need the same object
    other = rendition_key("doc", "rend", "content.md", b"other")
    assert other != rendition_key("doc", "rend", "content.md", data)


async def test_a_native_document_is_read_through_the_bound_and_its_hash() -> None:
    blobs = MemoryBlobStore()
    native = fingerprints.canonical({"schema": "docling", "pages": [1, 2]})
    packed = gzip.compress(native, mtime=0)
    ref = await write_artifact(blobs, recognition_key("d", "a"), packed, "application/gzip")
    assert await read_native(blobs, ref, fingerprints.sha256_hex(native)) == native
    with pytest.raises(BlobIntegrityError):  # the row names another document than the stored one
        await read_native(blobs, ref, "0" * 64)
    with pytest.raises(BlobIntegrityError):  # more output than the cap
        await read_gz(blobs, ref, 4)


async def test_a_stored_file_that_is_not_gzip_fails_the_bounded_read() -> None:
    blobs = MemoryBlobStore()
    ref = await write_artifact(blobs, recognition_key("d", "a"), b"not gzip", "application/gzip")
    with pytest.raises(BlobIntegrityError):
        await read_gz(blobs, ref, 1024)
