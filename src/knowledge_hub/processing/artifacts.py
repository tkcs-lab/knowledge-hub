"""Derived artifacts of a rendition, stored write-once next to the revision blobs (plan 3.7)."""

from __future__ import annotations

import hashlib
from typing import Any

from knowledge_hub.blobs.s3 import BlobExistsError
from knowledge_hub.revisions.store import BlobIntegrityError, read_verified


def artifact_key(document_id: str, sha256: str, config_hash: str, name: str) -> str:
    return f"derived/{document_id}/{sha256}/{config_hash}/{name}"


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
