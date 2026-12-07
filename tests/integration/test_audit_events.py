"""kh.audit_events is append-only; ``kh audit list`` filters (plan 109, 3.4, 3.11)."""

from __future__ import annotations

import json

import psycopg
import pytest

from knowledge_hub.audit.cli import main as audit_main

pytestmark = pytest.mark.integration

DB = "kh_fresh"


def put(conn, action, target=None, policy=None, detail=None):
    conn.execute(
        "SELECT kh.audit_put(%s, %s, %s, %s::jsonb)", (action, target, policy, json.dumps(detail or {}))
    )


@pytest.fixture
def events(fresh_db):
    with psycopg.connect(fresh_db.dsn("kh_indexer", DB), autocommit=True) as conn:
        conn.execute("SELECT set_config('kh.sub', 'u:a@example.test', false)")
        conn.execute("SELECT set_config('kh.principal_type', 'person', false)")
        put(conn, "published", "doc:1", "docs", {"revision": 2})
        put(conn, "rejected", "doc:2", "docs")
        put(conn, "published", "doc:3")
    return fresh_db


@pytest.mark.parametrize("role", ["kh_app", "kh_indexer", "kh_migrator"])
def test_audit_rows_cannot_be_changed(events, role):
    with psycopg.connect(events.dsn(role, DB), autocommit=True) as conn:
        if role != "kh_migrator":
            conn.execute("SELECT set_config('kh.audiences', 'all', false)")
        for sql in ("UPDATE kh.audit_events SET action = 'x'", "DELETE FROM kh.audit_events",
                    "TRUNCATE kh.audit_events",
                    "INSERT INTO kh.audit_events (action) VALUES ('forged')"):
            if role == "kh_migrator" and sql.startswith("INSERT"):
                continue  # the migrator inserts only through its own definers
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(sql)
    with psycopg.connect(events.dsn("kh_indexer", DB)) as conn:
        assert conn.execute(
            "SELECT count(*) FROM kh.audit_events"
            " WHERE target IS DISTINCT FROM 'reset-0017'").fetchone() == (3,)
        assert conn.execute(
            "SELECT actor_sub, actor_type FROM kh.audit_events"
            " WHERE target IS DISTINCT FROM 'reset-0017' LIMIT 1").fetchone() == (
            "u:a@example.test", "person")


def test_audit_put_is_granted_to_the_hub_roles_only(events):
    with psycopg.connect(events.admin_dsn(DB), autocommit=True) as conn:
        q = "SELECT has_function_privilege(%s, 'kh.audit_put(text, text, text, jsonb)', 'EXECUTE')"
        got = {r: conn.execute(q, (r,)).fetchone()[0] for r in ("kh_app", "kh_indexer", "kh_bi", "public")}
    assert got == {"kh_app": True, "kh_indexer": True, "kh_bi": False, "public": False}


def lines(capsys, *argv, monkeypatch, fresh_db):
    for key, value in {"KH_DB_HOST": str(fresh_db.sock), "KH_DB_PORT": "5432", "KH_DB_NAME": DB}.items():
        monkeypatch.setenv(key, value)
    assert audit_main(["list", *argv]) == 0
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_audit_list_filters_by_action(events, capsys, monkeypatch):
    got = lines(capsys, "--action", "published", monkeypatch=monkeypatch, fresh_db=events)
    assert [r["target"] for r in got] == ["doc:3", "doc:1"]
    assert all(r["action"] == "published" for r in got)
    assert got[1]["detail"] == {"revision": 2} and got[1]["policy"] == "docs"
    got = lines(capsys, "--target", "doc:2", monkeypatch=monkeypatch, fresh_db=events)
    assert [r["action"] for r in got] == ["rejected"]
    got = lines(capsys, "--limit", "1", monkeypatch=monkeypatch, fresh_db=events)
    assert len(got) == 1
    got = lines(capsys, "--since", "2999-01-01", monkeypatch=monkeypatch, fresh_db=events)
    assert got == []
    got = lines(capsys, "--since", "2000-01-01", monkeypatch=monkeypatch, fresh_db=events)
    assert len([r for r in got if r["target"] != "reset-0017"]) == 3
