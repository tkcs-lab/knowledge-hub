"""Migration 0019: renditions, uploads, chunk locators and revision publish rule columns (plan 111, 3.3)."""

from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg import errors

from tests.support.pg import FRESH_DB
from tests.support.seed import add_doc

pytestmark = pytest.mark.integration

DB = "kh_fresh"


@pytest.fixture
def mig(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB)) as conn:
        yield conn
        conn.rollback()


def _as(fresh_db, role: str, audiences: str = "all", sub: str = "key:k1", ptype: str = "n8n_workflow",
        policy: str = ""):
    conn = psycopg.connect(fresh_db.dsn(role, DB), autocommit=True)
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false), set_config('kh.principal_type', %s, false),"
        " set_config('kh.sub', %s, false), set_config('kh.policy', %s, false)",
        (audiences, ptype, sub, policy),
    )
    return conn


def _rendition(conn, doc: str, sha: str = "s", config_hash: str = "c") -> str:
    rid = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor)"
        " VALUES (%s, %s, %s, %s, 'docling')",
        (rid, doc, sha, config_hash),
    )
    return rid


def _upload(conn, sub: str = "key:k1", audience: str = "all") -> None:
    policy = conn.execute("SELECT name FROM kh.policies LIMIT 1").fetchone()[0]
    conn.execute(
        "INSERT INTO kh.uploads (id, key_sub, policy, audience, blob_key, sha256, size, content_type,"
        " expires_at) VALUES (%s, %s, %s, %s, 'docs/_in/x', 's', 1, 'application/pdf',"
        " now() + interval '1 hour')",
        (str(uuid.uuid4()), sub, policy, audience),
    )


def test_renditions_unique_per_content_and_config(mig):
    doc = add_doc(mig)
    _rendition(mig, doc)
    _rendition(mig, doc, config_hash="other")
    _rendition(mig, doc, sha="other")
    with pytest.raises(errors.UniqueViolation):
        _rendition(mig, doc)


def test_kh_app_sees_renditions_of_readable_documents_only(mig, fresh_db):
    visible = add_doc(mig, audience="all")
    hidden = add_doc(mig, audience="hr")
    draft = add_doc(mig, audience="all", state="draft")
    want = {_rendition(mig, visible)}
    _rendition(mig, hidden)
    _rendition(mig, draft)
    # since 0032 kh_app reads only a rendition that is or was active; make each one active
    mig.execute(
        "UPDATE kh.documents d SET active_rendition = r.id FROM kh.renditions r WHERE r.document_id = d.id"
    )
    mig.commit()
    with _as(fresh_db, "kh_app") as app:
        got = {r[0] for r in app.execute("SELECT id::text FROM kh.renditions").fetchall()}
    assert got == {str(r) for r in want}


def test_kh_app_cannot_update_uploads(mig, fresh_db):
    _upload(mig)
    mig.commit()
    with _as(fresh_db, "kh_app") as app:
        assert app.execute("SELECT count(*) FROM kh.uploads").fetchone() == (1,)
        for stmt in ("UPDATE kh.uploads SET consumed_at = now()", "DELETE FROM kh.uploads"):
            with pytest.raises(errors.InsufficientPrivilege):
                app.execute(stmt)


def test_kh_app_inserts_upload_only_for_own_sub(mig, fresh_db):
    policy, other_policy = [r[0] for r in mig.execute("SELECT name FROM kh.policies ORDER BY name LIMIT 2")]
    mig.commit()
    insert = (
        "INSERT INTO kh.uploads (id, key_sub, policy, audience, blob_key, sha256, size, content_type,"
        " expires_at) VALUES (%s, %s, %s, %s, %s, 's', 1, 'application/pdf', now() + interval '1 hour')"
    )

    def row(who: str = "key:k1", pol: str = policy, audience: str = "all", blob: str | None = None) -> tuple:
        upload = str(uuid.uuid4())
        return (upload, who, pol, audience, f"docs/_in/{upload}/s" if blob is None else blob)

    with _as(fresh_db, "kh_app", policy=policy) as app:
        app.execute(insert, row())
        # another key, a group not held, another policy than the key's (0023), a blob key that is not
        # docs/_in/<id>/<sha256> (0023)
        for bad in (row(who="key:other"), row(audience="hr"), row(pol=other_policy),
                    row(blob="docs/_in/x"), row(blob=f"docs/_in/{uuid.uuid4()}/s")):
            with pytest.raises(errors.InsufficientPrivilege):
                app.execute(insert, bad)
    with _as(fresh_db, "kh_app", ptype="person", policy=policy) as person:
        with pytest.raises(errors.InsufficientPrivilege):
            person.execute(insert, row())
    with _as(fresh_db, "kh_app", sub="key:other") as other:
        assert other.execute("SELECT count(*) FROM kh.uploads").fetchone() == (0,)


def test_publish_rule_is_immutable(mig):
    doc = add_doc(mig, revision=False)
    rev = mig.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest, state,"
        " publish_rule, publish_authority) VALUES (%s, 1, 'docs/k', 'docs', 'd', 'pending', 'reduced',"
        " 'unverified') RETURNING id",
        (doc,),
    ).fetchone()[0]
    for col, val in (("publish_rule", "now"), ("publish_authority", "reference")):
        with pytest.raises(psycopg.Error) as err, mig.transaction():
            mig.execute(f"UPDATE kh.document_revisions SET {col} = %s WHERE id = %s", (val, rev))
        assert err.value.sqlstate == "P0K14"
    mig.execute("UPDATE kh.document_revisions SET state = 'published' WHERE id = %s", (rev,))
    with pytest.raises(errors.CheckViolation), mig.transaction():
        mig.execute("INSERT INTO kh.document_revisions (document_id, number, blob_key, policy, digest,"
                    " publish_rule) VALUES (%s, 2, 'k', 'docs', 'd', 'bogus')", (doc,))


def test_is_processed_type(mig):
    q = "SELECT kh.is_processed_type(%s)"
    assert mig.execute(q, ("text/markdown",)).fetchone() == (False,)
    assert mig.execute(q, ("text/plain",)).fetchone() == (False,)
    assert mig.execute(q, ("application/pdf",)).fetchone() == (True,)
    for role in ("kh_app", "kh_indexer", "kh_review"):
        assert mig.execute("SELECT has_function_privilege(%s, 'kh.is_processed_type(text)', 'EXECUTE')",
                           (role,)).fetchone() == (True,)
