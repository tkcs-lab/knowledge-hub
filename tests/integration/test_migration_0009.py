"""Migration 0009: kh.authority and the authority columns of documents, records and chunks (plan 109, 3.2)."""

from __future__ import annotations

import psycopg
import pytest
from psycopg import errors

from tests.support.pg import FRESH_DB
from tests.support.seed import add_chunk, add_doc, add_record

pytestmark = pytest.mark.integration


@pytest.fixture
def mig(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.dsn("kh_migrator", FRESH_DB)) as conn:
        yield conn
        conn.commit()


def _chunk_authority(conn, chunk_id: str) -> str:
    return conn.execute("SELECT authority FROM kh.chunks WHERE id = %s", (chunk_id,)).fetchone()[0]


def test_chunk_carries_owner_authority(mig):
    doc = add_doc(mig, authority="reference")
    rec = add_record(mig, authority="reference")
    assert _chunk_authority(mig, add_chunk(mig, document_id=doc)) == "reference"
    assert _chunk_authority(mig, add_chunk(mig, record_id=rec)) == "reference"
    plain = add_record(mig)
    assert _chunk_authority(mig, add_chunk(mig, record_id=plain)) == "unverified"


def test_authority_change_propagates(mig):
    doc = add_doc(mig)
    chunk = add_chunk(mig, document_id=doc)
    assert _chunk_authority(mig, chunk) == "authoritative"
    mig.execute("UPDATE kh.documents SET authority = 'unverified' WHERE id = %s", (doc,))
    assert _chunk_authority(mig, chunk) == "unverified"


def test_invalid_group_name_rejected(mig):
    with pytest.raises(errors.CheckViolation):
        mig.execute("INSERT INTO kh.groups (name) VALUES ('Sales')")


def test_authority_table_readonly_for_app(mig, fresh_db):
    assert mig.execute("SELECT count(*) FROM kh.authority").fetchone()[0] == 3
    for role in ("kh_app", "kh_indexer"):
        with psycopg.connect(fresh_db.dsn(role, FRESH_DB)) as conn:
            assert conn.execute("SELECT count(*) FROM kh.authority").fetchone()[0] == 3
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute("UPDATE kh.authority SET weight = 2")
            conn.rollback()
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute("INSERT INTO kh.authority (name, rank, weight) VALUES ('x', 9, 1)")
