"""Revision blobs: written once, read only after their SHA-256 matched (plan 3.5)."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # the indexer imports this module and must not pull in the MCP layer
    from knowledge_hub.mcp.errors import ToolCall

log = logging.getLogger(__name__)


class BlobIntegrityError(Exception):
    """The bytes of a stored revision do not hash to the recorded SHA-256."""


class TooLargeError(ValueError):
    """The body exceeds ``KH_MAX_RECORD_BYTES``."""


@dataclass(frozen=True)
class SubmitResult:
    document_id: str
    revision_id: str
    number: int
    state: str
    unchanged: bool = False


def blob_key(document_id: str, revision_id: str, sha256: str) -> str:
    return f"docs/{document_id}/{revision_id}/{sha256}"


async def read_verified(blobs: Any, blob_key: str, sha256: str) -> bytes:
    """The blob's bytes; ``BlobIntegrityError`` when their SHA-256 differs from ``sha256``."""
    data: bytes = await blobs.get(blob_key)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise BlobIntegrityError(blob_key)
    return data


async def submit(
    call: ToolCall, doc_fields: dict[str, Any], rev_fields: dict[str, Any], body: bytes
) -> SubmitResult:
    """Write the blob, then call the definer ``kh.submit_revision``; the blob goes again on any failure.

    ``doc_fields`` holds ``source`` and ``source_ref`` (and optionally ``id``); ``rev_fields`` the revision
    metadata including ``policy`` and ``content_type``. The server sets ``id``, ``blob_key``, ``sha256``
    and ``size``.

    With ``rev_fields["upload"]`` (plan 111, 3.6) the upload's blob is the content: nothing is written or
    deleted here, ``rev_fields`` carries the upload's ``sha256`` and ``size``, ``blob_key`` is sent empty
    and the definer takes the key from the upload row.
    """
    blobs = call.deps.blobs
    if blobs is None:
        raise RuntimeError("no blob store configured")
    if len(body) > call.deps.settings.max_record_bytes:
        raise TooLargeError(len(body))
    doc_id = str(doc_fields.get("id") or uuid.uuid4())
    rev_id = str(uuid.uuid4())
    doc = {**doc_fields, "id": doc_id}
    uploaded = bool(rev_fields.get("upload"))
    if uploaded:
        key = ""
        rev = {**rev_fields, "id": rev_id, "blob_key": ""}
    else:
        sha = hashlib.sha256(body).hexdigest()
        key = blob_key(doc_id, rev_id, sha)
        rev = {**rev_fields, "id": rev_id, "blob_key": key, "sha256": sha, "size": len(body)}
        await blobs.put_new(key, body, str(rev.get("content_type") or "text/markdown"))
    try:
        async with call.conn.cursor() as cur:
            await cur.execute(
                "SELECT kh.submit_revision(%s::jsonb, %s::jsonb)", (json.dumps(doc), json.dumps(rev))
            )
            row = await cur.fetchone()
    except BaseException:
        if not uploaded:
            await _drop(blobs, key)
        raise
    out = row[0]
    if out.get("unchanged") and not uploaded:
        await _drop(blobs, key)  # the published or pending revision already holds this content
    return SubmitResult(
        document_id=str(out["document_id"]),
        revision_id=str(out["revision_id"]),
        number=int(out["number"]),
        state=str(out["state"]),
        unchanged=bool(out.get("unchanged")),
    )


async def _drop(blobs: Any, key: str) -> None:
    try:
        await blobs.delete(key)
    except Exception:
        log.exception("could not delete blob %s", key)
