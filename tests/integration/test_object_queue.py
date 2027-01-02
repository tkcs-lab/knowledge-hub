"""The object deletion queue (plan 157, 3.1): triggers fill it, ``drain`` empties it and retries failures."""

from __future__ import annotations

import json

import psycopg
import pytest

from knowledge_hub.revisions.object_queue import drain, pending
from tests.support.blobs import MemoryBlobStore
from tests.support.seed import add_doc

pytestmark = pytest.mark.integration

DB = "kh_fresh"


@pytest.fixture
def world(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(DB), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.groups (name) VALUES ('all'), ('extra')")
    return fresh_db


def conn_for(world):
    return psycopg.connect(world.admin_dsn(DB), autocommit=True)


def add_revision(conn, doc, key, number=1):
    conn.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest, state)"
        " VALUES (%s, %s, %s, 'p', 'd', 'retired')",
        (doc, number, key),
    )


def queued(conn):
    return conn.execute("SELECT kind, value FROM kh.object_deletions ORDER BY id").fetchall()


class Flaky(MemoryBlobStore):
    def __init__(self):
        super().__init__()
        self.down = True

    async def delete(self, key):
        if self.down:
            raise OSError("down")
        await super().delete(key)


async def test_a_failed_delete_keeps_the_entry_and_the_next_drain_removes_it(world, indexer_pool):
    blobs = Flaky()
    with conn_for(world) as conn:
        doc = add_doc(conn, source="drive", source_ref="a", policy="p", revision=False)
        add_revision(conn, doc, "docs/a/1/sha")
        await blobs.put("docs/a/1/sha", b"x", "text/plain")
        conn.execute("DELETE FROM kh.documents WHERE id = %s", (doc,))
    assert await pending(indexer_pool) == 2  # the revision blob and the derived prefix
    first = await drain(indexer_pool, blobs)
    assert (first.deleted, first.failed) == (1, 1)  # the prefix lists nothing; the key fails
    assert "docs/a/1/sha" in blobs.objects
    with conn_for(world) as conn:
        assert conn.execute("SELECT value, attempts, last_error FROM kh.object_deletions").fetchall() == [
            ("docs/a/1/sha", 1, "OSError")
        ]
    blobs.down = False
    second = await drain(indexer_pool, blobs)
    assert (second.deleted, second.failed) == (1, 0)
    assert blobs.objects == {}
    assert await pending(indexer_pool) == 0


async def test_a_key_that_is_still_referenced_is_not_deleted(world, indexer_pool):
    blobs = MemoryBlobStore()
    with conn_for(world) as conn:
        doc = add_doc(conn, source="drive", source_ref="a", policy="p", revision=False)
        add_revision(conn, doc, "docs/shared/sha")
        conn.execute(
            "INSERT INTO kh.object_deletions (kind, value) VALUES ('key', 'docs/shared/sha')"
        )
    await blobs.put("docs/shared/sha", b"x", "text/plain")
    result = await drain(indexer_pool, blobs)
    assert (result.deleted, result.failed) == (0, 0)
    assert "docs/shared/sha" in blobs.objects
    assert await pending(indexer_pool) == 0  # the entry is dropped without a delete


async def test_a_key_named_by_a_rendition_artifact_is_not_deleted(world, indexer_pool):
    blobs = MemoryBlobStore()
    with conn_for(world) as conn:
        doc = add_doc(conn, source="drive", source_ref="a", policy="p", revision=False)
        conn.execute(
            "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, artifacts)"
            " VALUES (gen_random_uuid(), %s, 's', 'c', 'docling', 'passed', %s::jsonb)",
            (doc, json.dumps({"markdown": {"key": "derived/x/content.md", "sha256": "z"}})),
        )
        conn.execute(
            "INSERT INTO kh.object_deletions (kind, value, document_id)"
            " VALUES ('key', 'derived/x/content.md', %s)",
            (doc,),
        )
    await blobs.put("derived/x/content.md", b"x", "text/markdown")
    assert (await drain(indexer_pool, blobs)).deleted == 0
    assert "derived/x/content.md" in blobs.objects


async def test_a_prefix_whose_document_still_has_a_rendition_is_not_deleted(world, indexer_pool):
    blobs = MemoryBlobStore()
    with conn_for(world) as conn:
        doc = add_doc(conn, source="drive", source_ref="a", policy="p", revision=False)
        conn.execute(
            "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state)"
            " VALUES (gen_random_uuid(), %s, 's', 'c', 'docling', 'passed')",
            (doc,),
        )
        conn.execute(
            "INSERT INTO kh.object_deletions (kind, value, document_id) VALUES ('prefix', %s, %s)",
            (f"derived/{doc}/", doc),
        )
    key = f"derived/{doc}/s/c/content.md"
    await blobs.put(key, b"x", "text/markdown")
    result = await drain(indexer_pool, blobs)
    assert (result.deleted, result.failed) == (0, 0)
    assert key in blobs.objects
    assert await pending(indexer_pool) == 0


async def test_group_removal_queues_and_drain_deletes_every_file(world, indexer_pool):
    blobs = MemoryBlobStore()
    with psycopg.connect(world.dsn("kh_migrator", DB), autocommit=True) as conn:
        doc = add_doc(conn, source="drive", source_ref="a", policy="p", audience="extra", revision=False)
        keep = add_doc(conn, source="drive", source_ref="b", policy="p", revision=False)
        add_revision(conn, doc, f"docs/{doc}/1/sha")
        add_revision(conn, keep, f"docs/{keep}/1/sha")
        for key in (f"docs/{doc}/1/sha", f"docs/{keep}/1/sha", f"derived/{doc}/s/c/content.md",
                    f"derived/{keep}/s/c/content.md"):
            await blobs.put(key, b"x", "text/plain")
        conn.execute("DELETE FROM kh.documents WHERE audience = 'extra'")  # what kh group remove does
        assert sorted(queued(conn)) == [("key", f"docs/{doc}/1/sha"), ("prefix", f"derived/{doc}/")]
    result = await drain(indexer_pool, blobs)
    assert (result.deleted, result.failed) == (2, 0)
    assert sorted(blobs.objects) == sorted([f"docs/{keep}/1/sha", f"derived/{keep}/s/c/content.md"])


async def test_a_queue_entry_that_would_name_a_wide_prefix_is_refused(world):
    with conn_for(world) as conn:
        for kind, value, doc in (("prefix", "", None), ("prefix", "derived/", None), ("key", "", None)):
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    "INSERT INTO kh.object_deletions (kind, value, document_id) VALUES (%s, %s, %s)",
                    (kind, value, doc),
                )


# --------------------------------------------------------------------------- recognitions (plan 163, 3.12)


def add_recognition(conn, doc, attempt, key, kind="native"):
    rid = conn.execute(
        "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile,"
        " artifacts) VALUES (gen_random_uuid(), %s, 's', 'fp', %s, %s, 'p', %s::jsonb) RETURNING id",
        (doc, attempt, kind, json.dumps({"document": {"key": key, "sha256": "z"}})),
    ).fetchone()[0]
    conn.execute("UPDATE kh.recognitions SET state = 'succeeded', finished_at = now() WHERE id = %s", (rid,))
    return rid


def queue_key(conn, key, doc):
    conn.execute(
        "INSERT INTO kh.object_deletions (kind, value, document_id) VALUES ('key', %s, %s)", (key, doc)
    )


async def test_an_object_that_two_recognitions_name_goes_only_with_the_last(world, indexer_pool):
    blobs = MemoryBlobStore()
    with conn_for(world) as conn:
        doc = add_doc(conn, source="drive", source_ref="a", policy="p", revision=False)
        key = f"derived/{doc}/recognitions/shared/native.json.gz"
        first, second = add_recognition(conn, doc, 0, key), add_recognition(conn, doc, 1, key)
        await blobs.put(key, b"x", "application/gzip")
        for rid, gone in ((first, False), (second, True)):
            conn.execute("DELETE FROM kh.recognitions WHERE id = %s", (rid,))
            queue_key(conn, key, doc)  # what the retention of a recognition does
            result = await drain(indexer_pool, blobs)
            assert (key not in blobs.objects) is gone
            assert result.deleted == int(gone) and await pending(indexer_pool) == 0


async def test_an_object_of_an_old_rendition_and_a_registered_recognition_goes_with_the_last(
    world, indexer_pool
):
    blobs = MemoryBlobStore()
    with conn_for(world) as conn:
        doc = add_doc(conn, source="drive", source_ref="a", policy="p", revision=False)
        key = f"derived/{doc}/s/c/document.json.gz"
        (rendition,) = conn.execute(
            "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, artifacts)"
            " VALUES (gen_random_uuid(), %s, 's', 'c', 'docling', 'passed', %s::jsonb) RETURNING id",
            (doc, json.dumps({"document": {"key": key, "sha256": "z"}})),
        ).fetchone()
        legacy = add_recognition(conn, doc, 0, key, kind="legacy")  # what the backfill registers
        await blobs.put(key, b"x", "application/gzip")
        conn.execute("DELETE FROM kh.renditions WHERE id = %s", (rendition,))
        queue_key(conn, key, doc)
        assert (await drain(indexer_pool, blobs)).deleted == 0 and key in blobs.objects
        conn.execute("DELETE FROM kh.recognitions WHERE id = %s", (legacy,))
        queue_key(conn, key, doc)
        assert (await drain(indexer_pool, blobs)).deleted == 1 and key not in blobs.objects


async def test_a_prefix_whose_document_has_a_recognition_is_not_deleted(world, indexer_pool):
    blobs = MemoryBlobStore()
    with conn_for(world) as conn:
        doc = add_doc(conn, source="drive", source_ref="a", policy="p", revision=False)
        key = f"derived/{doc}/recognitions/a0/native.json.gz"
        add_recognition(conn, doc, 0, key)
        conn.execute(
            "INSERT INTO kh.object_deletions (kind, value, document_id) VALUES ('prefix', %s, %s)",
            (f"derived/{doc}/", doc),
        )
    await blobs.put(key, b"x", "application/gzip")
    assert (await drain(indexer_pool, blobs)).deleted == 0
    assert key in blobs.objects and await pending(indexer_pool) == 0


async def test_rows_of_a_purged_document_keep_no_object_alive(world, indexer_pool):
    """A row that a late writer left for a purged document names its file, but keeps nothing."""
    blobs = MemoryBlobStore()
    with conn_for(world) as conn:
        doc = add_doc(conn, source="drive", source_ref="a", policy="p", revision=False, state="withdrawn",
                      withdrawn_at="now", purged_at="now")
        key = f"derived/{doc}/recognitions/late/native.json.gz"
        add_recognition(conn, doc, 0, key)
        conn.execute(
            "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, artifacts)"
            " VALUES (gen_random_uuid(), %s, 's', 'c', 'docling', 'passed', %s::jsonb)",
            (doc, json.dumps({"markdown": {"key": key, "sha256": "z"}})),
        )
        queue_key(conn, key, doc)
        conn.execute(
            "INSERT INTO kh.object_deletions (kind, value, document_id) VALUES ('prefix', %s, %s)",
            (f"derived/{doc}/", doc),
        )
    other = f"derived/{doc}/renditions/r/chunks.json.gz"
    for k in (key, other):
        await blobs.put(k, b"x", "application/gzip")
    result = await drain(indexer_pool, blobs)
    assert (result.deleted, result.failed) == (2, 0)
    assert blobs.objects == {}
