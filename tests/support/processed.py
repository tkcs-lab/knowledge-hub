"""Helpers for processed (uploaded) originals (plan 111)."""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta

from tests.support.blobs import SEEDED_BODIES


def make_upload(
    conn,
    *,
    key_sub: str,
    policy: str,
    audience: str,
    content_type: str,
    data: bytes,
    expires_in: timedelta = timedelta(hours=24),
    consumed: bool = False,
) -> uuid.UUID:
    """Store ``data`` as the test blob of a new upload and insert its ``kh.uploads`` row.

    ``conn`` must bypass row-level security (kh_migrator or a superuser): kh_app has no write path
    but the INSERT policy of the endpoint. The blob is served by every ``MemoryBlobStore`` of the tests
    under the upload's blob key. A negative ``expires_in`` makes an expired upload.
    """
    upload_id = uuid.uuid4()
    digest = hashlib.sha256(data).hexdigest()
    blob_key = f"docs/_in/{upload_id}/{digest}"
    SEEDED_BODIES[blob_key] = data
    conn.execute(
        "INSERT INTO kh.uploads (id, key_sub, policy, audience, blob_key, sha256, size, content_type,"
        " expires_at, consumed_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now() + %s,"
        " CASE WHEN %s THEN now() END)",
        (
            upload_id,
            key_sub,
            policy,
            audience,
            blob_key,
            digest,
            len(data),
            content_type,
            expires_in,
            consumed,
        ),
    )
    return upload_id
