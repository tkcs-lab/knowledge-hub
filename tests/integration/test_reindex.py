"""kh reindex: queue index_document jobs for published documents, or report those without chunks."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from knowledge_hub.cli import main
from tests.support.pg import FRESH_DB
from tests.support.seed import add_chunk, add_doc

pytestmark = pytest.mark.integration

PDF = "application/pdf"


@pytest.fixture
def db(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        conn.execute("DELETE FROM kh.index_jobs")
        conn.execute("DELETE FROM kh.documents")  # the seeded documents are published too
        yield conn


@pytest.fixture(autouse=True)
def env(fresh_db, monkeypatch, tmp_path):
    config = tmp_path / "kh.yaml"
    config.write_text("admins: []\n")
    monkeypatch.setenv("KH_CONFIG_FILE", str(config))
    monkeypatch.setenv("KH_DB_HOST", str(fresh_db.sock))
    monkeypatch.setenv("KH_DB_PORT", "5432")
    monkeypatch.setenv("KH_DB_NAME", FRESH_DB)
    return config


def published(
    db, ref: str, chunks: bool = True, state: str = "published", content_type: str = "text/markdown"
) -> tuple[str, str]:
    """A document with a published revision (and a chunk of it unless ``chunks`` is False)."""
    doc = add_doc(db, source="drive", source_ref=ref, policy="slow", state=state, revision=False)
    rev = str(
        db.execute(
            "INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest, state,"
            " content_type, sha256) VALUES (%s, 1, 'k', 'slow', 'd', 'published', %s, %s) RETURNING id",
            (doc, content_type, f"sha-{doc}"),
        ).fetchone()[0]
    )
    db.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (rev, doc))
    if chunks:
        add_chunk(db, document_id=doc, revision_id=rev)
    return doc, rev


def jobs(db):
    return db.execute(
        "SELECT payload ->> 'revision_id' FROM kh.index_jobs WHERE kind = 'index_document' ORDER BY id"
    ).fetchall()


def converted(conn, doc: str, state: str, *, active: bool = True) -> str:
    """Give the published PDF revision of ``doc`` a rendition of ``state``.

    ``active=False`` is a document from before the upgrade: it has chunks but no active rendition.
    """
    rid = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, accepted_by,"
        " finished_at) VALUES (%s, %s, %s, 'cfg', 'docling', %s, %s, now())",
        (rid, doc, f"sha-{doc}", state, "approver@example.test" if state == "degraded" else None),
    )
    if active:
        conn.execute("UPDATE kh.documents SET active_rendition = %s WHERE id = %s", (rid, doc))
    return rid


def build_jobs(db):
    return db.execute(
        "SELECT payload ->> 'document_id', payload ->> 'rendition_id' FROM kh.index_jobs"
        " WHERE kind = 'build_index' ORDER BY id"
    ).fetchall()


def test_reindex_queues_builds_for_converted_documents_and_jobs_for_authored_text(db, capsys):
    """A passed, an accepted degraded and an old converted document get build_index, authored text a job."""
    passed, _ = published(db, "passed", content_type=PDF)
    degraded, _ = published(db, "degraded", content_type=PDF)
    old, _ = published(db, "old", content_type=PDF)  # chunks from before the upgrade, no build
    bare, _ = published(db, "bare", content_type=PDF)  # no active rendition: nothing to build
    text, text_rev = published(db, "text")
    expect = [(d, converted(db, d, s)) for d, s in
              ((passed, "passed"), (degraded, "degraded"), (old, "passed"))]
    converted(db, bare, "passed", active=False)
    assert main(["reindex"]) == 0
    assert capsys.readouterr().out == "queued 4\n"
    assert sorted(build_jobs(db)) == sorted(expect)
    assert jobs(db) == [(text_rev,)]
    assert main(["reindex"]) == 0  # nothing twice, also while a job is running
    assert capsys.readouterr().out == "queued 0\n"
    db.execute("UPDATE kh.index_jobs SET state = 'running' WHERE kind = 'build_index'")
    assert main(["reindex", "--doc", f"doc:{old}"]) == 0
    assert capsys.readouterr().out == "queued 0\n"
    db.execute("UPDATE kh.index_jobs SET state = 'done' WHERE kind = 'build_index'")
    assert main(["reindex", "--doc", f"doc:{old}"]) == 0
    assert capsys.readouterr().out == "queued 1\n"
    assert len(build_jobs(db)) == 4


def test_reindex_of_a_document(db, capsys):
    doc, rev = published(db, "a")
    published(db, "b")
    assert main(["reindex", "--doc", f"doc:{doc}"]) == 0
    assert capsys.readouterr().out == "queued 1\n"
    assert jobs(db) == [(rev,)]
    assert main(["reindex", "--doc", f"doc:{doc}"]) == 0  # already queued: nothing twice
    assert capsys.readouterr().out == "queued 0\n"
    assert jobs(db) == [(rev,)]


def test_reindex_of_every_published_document(db, capsys):
    _, one = published(db, "a")
    _, two = published(db, "b")
    draft = add_doc(db, source="drive", source_ref="d", policy="slow", state="draft")
    gone, _ = published(db, "w", state="withdrawn")
    assert main(["reindex"]) == 0
    assert capsys.readouterr().out == "queued 2\n"
    assert sorted(jobs(db)) == sorted([(one,), (two,)])
    assert draft and gone


def test_reindex_of_a_document_that_is_not_published(db, capsys):
    draft = add_doc(db, source="drive", source_ref="d", policy="slow", state="draft")
    assert main(["reindex", "--doc", f"doc:{draft}"]) == 1
    assert "no published document" in capsys.readouterr().out
    assert main(["reindex", "--doc", "nonsense"]) == 2
    assert jobs(db) == []


def test_check_reports_documents_without_chunks(db, capsys):
    published(db, "ok")
    bare, _ = published(db, "bare", chunks=False)
    assert main(["reindex", "--check"]) == 1
    assert capsys.readouterr().out == f"doc:{bare}: no chunks of its published revision\n"
    assert jobs(db) == []  # --check queues nothing
    db.execute("DELETE FROM kh.documents WHERE id = %s", (bare,))
    assert main(["reindex", "--check"]) == 0
    assert capsys.readouterr().out == ""


def test_reindex_with_invalid_settings(db, env, capsys, monkeypatch):
    env.write_text("nonsense: 1\n")
    assert main(["reindex"]) == 2
    out = capsys.readouterr().out
    assert "config" in out and "nonsense" in out
    assert jobs(db) == []
    monkeypatch.setenv("KH_ENV", "prod")
    monkeypatch.setenv("KH_EMBED_PROVIDER", "fake")
    assert main(["reindex"]) == 2
    assert "KH_EMBED_PROVIDER" in capsys.readouterr().out
