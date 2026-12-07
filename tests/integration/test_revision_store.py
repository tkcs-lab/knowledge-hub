"""Revision store: verified reads, blob lifecycle around submit (plan 3.5)."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

import psycopg
import pytest

from knowledge_hub.revisions.store import BlobIntegrityError, read_verified, submit
from tests.support.blobs import MemoryBlobStore
from tests.support.pg import FRESH_DB

pytestmark = pytest.mark.integration

KEY_SUB = "n8n-token:feed"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def add_policy(conn, name: str, **over) -> None:
    row = dict(name=name, audience="all", kind="document", sources=["drive"], scope=[],
               content_types=["text/markdown"], authority="reference", max_authority="authoritative",
               labels=[], operations=["create", "update", "withdraw"], publish="auto", on_update="publish",
               reduced_authority=None, on_source_delete="withdraw", approver_group="mgmt")
    row.update(over)
    cols = list(row)
    conn.execute(f"INSERT INTO kh.policies ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
                 list(row.values()))


async def key_call(cluster, blobs, policy: str, settings):
    """A tool call as a hub key bound to ``policy`` (kh_app, n8n_workflow)."""
    conn = await psycopg.AsyncConnection.connect(cluster.dsn("kh_app", FRESH_DB), autocommit=True)
    await conn.execute(
        "SELECT set_config('kh.audiences', 'all', false),"
        " set_config('kh.principal_type', 'n8n_workflow', false),"
        " set_config('kh.sub', %s, false), set_config('kh.policy', %s, false)", (KEY_SUB, policy))
    return conn, SimpleNamespace(conn=conn, deps=SimpleNamespace(blobs=blobs, settings=settings))


async def submit_doc(
    cluster, blobs, settings, body: bytes, policy: str = "auto", ref: str = "drive:a", **rev
):
    conn, call = await key_call(cluster, blobs, policy, settings)
    try:
        fields = dict(policy=policy, content_type="text/markdown", title="Spec", labels=[],
                      review_by="2027-01-01", supersedes=[], derived_from=[], authority="",
                      source_revision="r1", source_url="", summary="")
        fields.update(rev)
        return await submit(call, {"source": "drive", "source_ref": ref}, fields, body)
    finally:
        await conn.close()


@pytest.fixture
def blobs() -> MemoryBlobStore:
    return MemoryBlobStore()


@pytest.fixture
def admin(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        add_policy(conn, "auto")
        add_policy(conn, "slow", publish="approval", on_update="approval")
        yield conn


async def test_tampered_blob_fails_closed(admin, fresh_db, blobs, app_settings):
    res = await submit_doc(fresh_db, blobs, app_settings, b"# Spec\n\nthe truth", "auto")
    key, digest = admin.execute(
        "SELECT blob_key, sha256 FROM kh.document_revisions WHERE id = %s", (res.revision_id,)).fetchone()
    assert await read_verified(blobs, key, digest) == b"# Spec\n\nthe truth"
    blobs.tamper(key, b"# Spec\n\na lie")
    with pytest.raises(BlobIntegrityError):
        await read_verified(blobs, key, digest)


async def test_submit_writes_the_blob_under_the_revision_key(admin, fresh_db, blobs, app_settings):
    body = b"# Spec\n\ntext"
    res = await submit_doc(fresh_db, blobs, app_settings, body)
    assert res.state == "published" and res.number == 1 and not res.unchanged
    assert list(blobs.objects) == [f"docs/{res.document_id}/{res.revision_id}/{sha(body)}"]


async def test_submit_removes_the_blob_when_the_database_refuses(admin, fresh_db, blobs, app_settings):
    with pytest.raises(psycopg.Error):
        await submit_doc(fresh_db, blobs, app_settings, b"x", policy="auto", ref="")
    assert blobs.objects == {}


async def test_submit_removes_the_blob_of_an_unchanged_resubmission(admin, fresh_db, blobs, app_settings):
    first = await submit_doc(fresh_db, blobs, app_settings, b"same")
    again = await submit_doc(fresh_db, blobs, app_settings, b"same")
    assert again.unchanged and again.revision_id == first.revision_id
    assert list(blobs.objects) == [f"docs/{first.document_id}/{first.revision_id}/{sha(b'same')}"]


async def test_submit_refuses_a_body_over_the_limit(admin, fresh_db, blobs, app_settings):
    small = app_settings.model_copy(update={"max_record_bytes": 4})
    with pytest.raises(ValueError):
        await submit_doc(fresh_db, blobs, small, b"12345")
    assert blobs.objects == {}
