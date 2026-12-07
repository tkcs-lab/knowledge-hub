"""kh authority set: kh.set_authority through kh_migrator (plan 109, 3.6 and 3.11)."""

from __future__ import annotations

import json

import psycopg
import pytest

from knowledge_hub.admin.authority_cmd import AuthorityError, do_set_authority
from knowledge_hub.admin.cli import main as admin_main
from tests.support.pg import FRESH_DB
from tests.support.seed import add_chunked_doc, add_chunked_record, add_record

pytestmark = pytest.mark.integration

ADMIN = "admin@example.test"


@pytest.fixture
def db(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        yield conn


def events(db):
    return db.execute(
        "SELECT actor_sub, actor_type, action, target, detail FROM kh.audit_events"
        " WHERE action = 'authority_changed'"
    ).fetchall()


async def test_administrator_sets_authority(db, db_settings):
    rec = add_chunked_record(db, "quokka migration notes")
    assert await do_set_authority(db_settings, ADMIN, f"rec:{rec}", "reference") == {
        "id": f"rec:{rec}", "authority": "reference",
    }
    assert db.execute("SELECT authority FROM kh.records WHERE id = %s", (rec,)).fetchone() == ("reference",)
    assert db.execute("SELECT authority FROM kh.chunks WHERE record_id = %s", (rec,)).fetchall() == [
        ("reference",)
    ]
    assert events(db) == [
        (f"admin:{ADMIN}", "admin", "authority_changed", f"rec:{rec}",
         {"from": "unverified", "to": "reference"}),
    ]


async def test_document_authority_reaches_its_chunks_and_revision(db, db_settings):
    doc = add_chunked_doc(db, "guide text", authority="reference", revision=False)
    rev = db.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest, state)"
        " VALUES (%s, 1, 'k', 'p', 'd', 'published') RETURNING id",
        (doc,),
    ).fetchone()[0]
    db.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (rev, doc))
    await do_set_authority(db_settings, ADMIN, f"doc:{doc}", "authoritative")
    row = db.execute("SELECT authority FROM kh.documents WHERE id = %s", (doc,)).fetchone()
    assert row == ("authoritative",)
    assert db.execute("SELECT authority FROM kh.chunks WHERE document_id = %s", (doc,)).fetchall() == [
        ("authoritative",)
    ]
    assert db.execute(
        "SELECT published_authority FROM kh.document_revisions WHERE id = %s", (rev,)
    ).fetchone() == ("authoritative",)
    assert [e[3] for e in events(db)] == [f"doc:{doc}"]


@pytest.mark.parametrize(
    ("id", "category", "text"),
    [
        ("doc:00000000-0000-4000-8000-000000000000", "reference", "not found"),
        ("rec:00000000-0000-4000-8000-000000000000", "reference", "not found"),
        ("nonsense", "reference", "id is invalid"),
        ("{rec}", "nothing", "authority is unknown"),
    ],
)
async def test_refusals_change_nothing(db, db_settings, id, category, text):
    rec = add_record(db)
    with pytest.raises(AuthorityError, match=text):
        await do_set_authority(db_settings, ADMIN, id.format(rec=f"rec:{rec}"), category)
    assert events(db) == []
    assert db.execute("SELECT authority FROM kh.records WHERE id = %s", (rec,)).fetchone() == ("unverified",)


async def test_the_application_role_cannot_call_it(fresh_db):
    with psycopg.connect(fresh_db.dsn("kh_app", FRESH_DB)) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT kh.set_authority('rec:00000000-0000-4000-8000-000000000000', 'reference')")


def test_command_runs_for_an_administrator_only(db, db_settings, tmp_path, monkeypatch, capsys):
    rec = add_record(db)
    config = tmp_path / "kh.yaml"
    config.write_text(f"admins:\n  - {ADMIN}\n")
    monkeypatch.setenv("KH_CONFIG_FILE", str(config))
    monkeypatch.setenv("KH_DB_HOST", db_settings.db_host)
    monkeypatch.setenv("KH_DB_PORT", "5432")
    monkeypatch.setenv("KH_DB_NAME", db_settings.db_name)
    argv = ["authority", "set", f"rec:{rec}", "reference", "--by"]
    assert admin_main([*argv, "eve@example.test"]) == 1
    assert "not an administrator" in capsys.readouterr().out
    assert admin_main([*argv, ADMIN.upper()]) == 0
    assert json.loads(capsys.readouterr().out) == {"authority": "reference", "id": f"rec:{rec}"}
    assert db.execute("SELECT authority FROM kh.records WHERE id = %s", (rec,)).fetchone() == ("reference",)
