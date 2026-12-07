"""kh reindex: queue index_document jobs for published documents, or report those without chunks."""

from __future__ import annotations

import psycopg
import pytest

from knowledge_hub.cli import main
from tests.support.pg import FRESH_DB
from tests.support.seed import add_chunk, add_doc

pytestmark = pytest.mark.integration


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


def published(db, ref: str, chunks: bool = True, state: str = "published") -> tuple[str, str]:
    """A document with a published revision (and a chunk of it unless ``chunks`` is False)."""
    doc = add_doc(db, source="drive", source_ref=ref, policy="slow", state=state, revision=False)
    rev = str(
        db.execute(
            "INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest, state)"
            " VALUES (%s, 1, 'k', 'slow', 'd', 'published') RETURNING id",
            (doc,),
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
