"""Migration 0009: kh.authority, authority columns kept in step with tier (plan 109, 3.2)."""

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


def _doc(conn, doc_id: str) -> tuple[str, str]:
    return conn.execute("SELECT tier, authority FROM kh.documents WHERE id = %s", (doc_id,)).fetchone()


def test_chunk_carries_owner_authority(mig):
    doc = add_doc(mig, tier="T0a")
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


def test_tier_and_authority_stay_in_step(mig):
    doc = add_doc(mig)
    assert _doc(mig, doc) == ("T0", "authoritative")
    mig.execute("UPDATE kh.documents SET tier = 'T0a' WHERE id = %s", (doc,))
    assert _doc(mig, doc) == ("T0a", "reference")
    mig.execute("UPDATE kh.documents SET authority = 'authoritative' WHERE id = %s", (doc,))
    assert _doc(mig, doc) == ("T0", "authoritative")
    # a category without a tier leaves the tier alone
    mig.execute("UPDATE kh.documents SET authority = 'unverified' WHERE id = %s", (doc,))
    assert _doc(mig, doc) == ("T0", "unverified")


def test_insert_without_authority_gets_it_from_tier(mig):
    assert _doc(mig, add_doc(mig)) == ("T0", "authoritative")
    assert _doc(mig, add_doc(mig, tier="T0a")) == ("T0a", "reference")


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
