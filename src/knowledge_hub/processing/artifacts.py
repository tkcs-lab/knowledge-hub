"""Derived artifacts of a result, stored write-once next to the revision blobs (plan 3.7, 3.12).

A native document lies under its attempt, a derived file under its rendition with a hash of its bytes in the
name, so no two results ever need the same name and the storage never has to replace an object. The old
``legacy-v1`` folder keeps its place, but each new file there also carries the hash of its bytes.
"""

from __future__ import annotations

import hashlib
from typing import Any

from knowledge_hub.blobs.s3 import BlobExistsError
from knowledge_hub.processing import fingerprints
from knowledge_hub.processing.frames import FrameError, gunzip
from knowledge_hub.revisions.store import BlobIntegrityError, read_verified

NATIVE_CAP = 512 * 1024 * 1024  # the output cap of a native document (3.5)
CHUNKS_CAP = 128 * 1024 * 1024  # the output cap of a chunk file (3.5)
MARKDOWN_CAP = 16 * 1024 * 1024
NATIVE_NAME = "native.json.gz"


def artifact_key(document_id: str, sha256: str, config_hash: str, name: str) -> str:
    """A file of a ``legacy-v1`` rendition."""
    return f"derived/{document_id}/{sha256}/{config_hash}/{name}"


def recognition_prefix(document_id: str, attempt_id: str) -> str:
    return f"derived/{document_id}/recognitions/{attempt_id}/"


def recognition_key(document_id: str, attempt_id: str) -> str:
    """The native document of one attempt (3.12)."""
    return recognition_prefix(document_id, attempt_id) + NATIVE_NAME


def hashed_name(name: str, data: bytes) -> str:
    return f"{hashlib.sha256(data).hexdigest()[:16]}-{name}"


def rendition_key(document_id: str, rendition_id: str, name: str, data: bytes) -> str:
    """A derived file of one rendition, with the hash of its bytes in the name (3.12)."""
    return f"derived/{document_id}/renditions/{rendition_id}/{hashed_name(name, data)}"


async def write_artifact(blobs: Any, key: str, data: bytes, content_type: str) -> dict:
    sha = hashlib.sha256(data).hexdigest()
    try:
        await blobs.put_new(key, data, content_type)
    except BlobExistsError:
        # a retry after a lost answer: accepted only when the stored object is the same bytes
        try:
            await read_verified(blobs, key, sha)
        except BlobIntegrityError:
            raise BlobExistsError(key) from None
    return {"key": key, "sha256": sha, "size": len(data)}


async def read_artifact(blobs: Any, ref: dict) -> bytes:
    return await read_verified(blobs, ref["key"], ref["sha256"])


async def read_gz(blobs: Any, ref: dict, cap: int) -> bytes:
    """A compressed artifact: the stored bytes are verified, then read through the bounded decompressor."""
    data = await read_artifact(blobs, ref)
    try:
        return gunzip(data, cap)
    except FrameError as exc:
        raise BlobIntegrityError(ref["key"]) from exc


async def read_native(blobs: Any, ref: dict, native_sha256: str) -> bytes:
    """The canonical native document of an attempt. Its hash is checked on every read: the stored bytes
    against the reference, and the document against the ``native_sha256`` of the row."""
    raw = await read_gz(blobs, ref, NATIVE_CAP)
    if fingerprints.sha256_hex(raw) != native_sha256:
        raise BlobIntegrityError(ref["key"])
    return raw


async def read_text(blobs: Any, ref: dict) -> str:
    return (await read_artifact(blobs, ref)).decode("utf-8")
