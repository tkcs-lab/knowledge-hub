"""kh.source_summary() (migration 0009): the sources derivation of the dashboard (plan 107, 3.6)."""

from __future__ import annotations

import secrets

import psycopg
import pytest

from tests.support.seed import add_record

DB = "kh_fresh"
URL = "https://n8n.example.test/workflow/7"


def role_conn(cluster, role: str, audiences: str):
    conn = psycopg.connect(cluster.dsn(role, DB))
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false),"
        " set_config('kh.principal_type', 'claude_client', false), set_config('kh.sub', 'someone', false)",
        (audiences,))
    return conn


def summary(cluster, audiences: str):
    with role_conn(cluster, "kh_app", audiences) as conn:
        return conn.execute(
            "SELECT audience, source, key_id, key_name, workflow_url, key_status, live, outdated"
            " FROM kh.source_summary() ORDER BY audience, source").fetchall()


@pytest.fixture
def admin(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(DB), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.groups (name, repo) VALUES ('a', 'kb-a'), ('b', 'kb-b')")
        yield conn


def _key(admin, audience="a", name="Drive feed", url=URL) -> str:
    kid = "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz234567") for _ in range(10))
    admin.execute(
        "INSERT INTO kh.api_keys (id, secret_sha256, name, audience, tools, created_by, workflow_url)"
        " VALUES (%s, %s, %s, %s, %s, 'test', %s)", (kid, b"x" * 32, name, audience, ["search"], url))
    return kid


def _rec(admin, kid, audience="a", source="gdrive", **fields) -> str:
    return add_record(admin, audience=audience, source=source, created_by_sub=f"key:{kid}",
                      created_by_type="n8n_workflow", **fields)


def test_records_by_key(admin, fresh_db):
    kid = _key(admin)
    _rec(admin, kid)
    _rec(admin, kid)
    assert summary(fresh_db, "a") == [("a", "gdrive", kid, "Drive feed", URL, "active", 2, 0)]


def test_other_group_sees_nothing(admin, fresh_db):
    _rec(admin, _key(admin))
    assert summary(fresh_db, "b") == []


def test_revoked_key(admin, fresh_db):
    kid = _key(admin)
    _rec(admin, kid)
    admin.execute("UPDATE kh.api_keys SET revoked_at = now() WHERE id = %s", (kid,))
    assert summary(fresh_db, "a")[0][5] == "revoked"


def test_moved_record(admin, fresh_db):
    kid = _key(admin)
    rid = _rec(admin, kid)
    with role_conn(fresh_db, "kh_app", "a,b") as conn:
        conn.execute("SELECT kh.move_record(%s, 'a', 'b')", (rid,))
        conn.commit()
    assert summary(fresh_db, "b") == [("b", "gdrive", "", "", "", "moved", 1, 0)]
    assert summary(fresh_db, "a") == []


def test_removed_records_not_counted(admin, fresh_db):
    kid = _key(admin)
    _rec(admin, kid)
    _rec(admin, kid, outdated=True, outdated_at="2026-01-01", outdated_by="x",
         outdated_note="removed from source", outdated_reason="delete")
    assert summary(fresh_db, "a")[0][6:] == (1, 0)


def test_outdated_counted_separately(admin, fresh_db):
    kid = _key(admin)
    _rec(admin, kid)
    _rec(admin, kid, outdated=True, outdated_at="2026-01-01", outdated_by="x", outdated_note="old")
    assert summary(fresh_db, "a")[0][6:] == (1, 1)


def test_dataset_mirror_rows_excluded(admin, fresh_db):
    kid = _key(admin)
    _rec(admin, kid, source="dataset:contacts", dataset_row="r1")
    assert summary(fresh_db, "a") == []


def test_not_executable_by_public(admin, fresh_db):
    with role_conn(fresh_db, "kh_indexer", "") as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("SELECT * FROM kh.source_summary()")


def test_key_moved_to_another_group_does_not_leak(admin, fresh_db):
    kid = _key(admin, audience="a", name="Secret feed", url="https://n8n.example.test/workflow/99")
    _rec(admin, kid, audience="a")
    admin.execute("UPDATE kh.api_keys SET audience = 'b' WHERE id = %s", (kid,))
    rows_b = summary(fresh_db, "b")
    assert all(r[3] != "Secret feed" and r[4] != "https://n8n.example.test/workflow/99" for r in rows_b)
    for row in summary(fresh_db, "a"):
        assert row[0] == "a"
