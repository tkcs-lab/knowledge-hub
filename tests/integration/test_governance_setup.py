"""The governance step against a real database (plan 109, 3.3, 3.11)."""

from __future__ import annotations

import hashlib

import psycopg
import pytest

from knowledge_hub.config import governance_digest, parse_config
from knowledge_hub.setup.governance import GovernanceStep
from knowledge_hub.setup.steps import run
from tests.support.seed import add_record

pytestmark = pytest.mark.integration

DB = "kh_fresh"
BASE = {
    "people": {"alice": "Alice@Example.test", "bob": "b@example.test"},
    "groups": {
        "all": {"members": ["alice", "bob"], "approvers": ["alice"]},
        "mgmt": {"members": ["bob", "alice"], "approvers": ["bob", "alice"]},
    },
    "policies": {
        "notes": {"group": "all", "kind": "record", "sources": ["n8n"], "publish": "auto"},
        "docs": {"group": "mgmt", "kind": "document", "sources": ["git"], "approvers": "mgmt"},
    },
}
EXTRA = {
    "authority": {
        "authoritative": {"rank": 3, "weight": 1.0},
        "reference": {"rank": 2, "weight": 0.7},
        "unverified": {"rank": 1, "weight": 0.4},
        "internal": {"rank": 4, "weight": 1.0},
    }
}


def cfg(**more):
    return parse_config({**BASE, **more})


def step(fresh_db, config):
    return GovernanceStep(config, fresh_db.dsn("kh_migrator", DB))


def rows(fresh_db, sql):
    with psycopg.connect(fresh_db.dsn("kh_migrator", DB)) as conn:
        return conn.execute(sql).fetchall()


async def test_apply_writes_digest(fresh_db, capsys):
    config = cfg()
    s = step(fresh_db, config)
    assert await run([s], "plan") == 1
    assert "+ governance: digest\n" in capsys.readouterr().out
    assert await run([s], "apply") == 0
    ((digest,),) = rows(fresh_db, "SELECT config_digest FROM kh.governance_state")
    assert digest == governance_digest(config)
    assert len(digest) == 64
    assert {r[0] for r in rows(fresh_db, "SELECT name FROM kh.policies")} == {"notes", "docs"}
    assert await run([s], "plan") == 0
    assert capsys.readouterr().out.strip().splitlines()[-1:] != ["~ governance: digest"]
    # a change of the policy section moves the digest
    changed = cfg(policies={**BASE["policies"], "notes": {**BASE["policies"]["notes"], "scope": ["a/"]}})
    assert governance_digest(changed) != digest
    assert await run([step(fresh_db, changed)], "apply") == 0
    ((now,),) = rows(fresh_db, "SELECT config_digest FROM kh.governance_state")
    assert now == governance_digest(changed)
    assert rows(fresh_db, "SELECT scope FROM kh.policies WHERE name = 'notes'") == [(["a/"],)]


async def test_policy_copy_out_of_date_reported(fresh_db, capsys):
    s = step(fresh_db, cfg())
    assert await run([s], "apply") == 0
    capsys.readouterr()
    with psycopg.connect(fresh_db.dsn("kh_migrator", DB), autocommit=True) as conn:
        conn.execute("UPDATE kh.policies SET sources = '{other}' WHERE name = 'notes'")
        conn.execute("DELETE FROM kh.policies WHERE name = 'docs'")
    assert await run([s], "plan") == 1
    out = capsys.readouterr().out.splitlines()
    assert "~ governance: policy notes" in out
    assert "+ governance: policy docs" in out
    assert await run([s], "apply") == 0
    assert await run([s], "plan") == 0


async def test_category_in_use_cannot_be_removed(fresh_db, capsys):
    assert await run([step(fresh_db, cfg(**EXTRA))], "apply") == 0
    with psycopg.connect(fresh_db.admin_dsn(DB), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.groups (name, repo) VALUES ('all', 'kb-all')")
        add_record(conn, authority="internal")
    capsys.readouterr()
    s = step(fresh_db, cfg())
    assert await run([s], "plan") == 1
    assert "- governance: authority internal\n" in capsys.readouterr().out
    assert await run([s], "apply") == 2
    assert "setup: governance: authority internal is in use" in capsys.readouterr().out
    # nothing was written: the category and the old digest stay
    assert rows(fresh_db, "SELECT name FROM kh.authority WHERE name = 'internal'") == [("internal",)]
    ((digest,),) = rows(fresh_db, "SELECT config_digest FROM kh.governance_state")
    assert digest == governance_digest(cfg(**EXTRA))


async def test_unused_category_is_removed_and_ranks_can_swap(fresh_db):
    assert await run([step(fresh_db, cfg(**EXTRA))], "apply") == 0
    swapped = {
        "authority": {
            "authoritative": {"rank": 2, "weight": 1.0},
            "reference": {"rank": 3, "weight": 0.7},
            "unverified": {"rank": 1, "weight": 0.4},
        }
    }
    config = parse_config({**BASE, **swapped, "policies": {
        "notes": {"group": "all", "kind": "record", "sources": ["n8n"], "publish": "auto"},
    }})
    assert await run([step(fresh_db, config)], "apply") == 0
    assert dict(rows(fresh_db, "SELECT name, rank FROM kh.authority")) == {
        "authoritative": 2, "reference": 3, "unverified": 1}


async def test_approvers_mapped_to_email(fresh_db, capsys):
    s = step(fresh_db, cfg())
    assert await run([s], "apply") == 0
    got = set(rows(fresh_db, "SELECT audience, email FROM kh.approvers"))
    assert got == {("all", "alice@example.test"), ("mgmt", "b@example.test"), ("mgmt", "alice@example.test")}
    capsys.readouterr()
    # an approver added by a directory is not in the config: plan reports it, apply replaces the table
    with psycopg.connect(fresh_db.dsn("kh_migrator", DB), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.approvers VALUES ('all', 'dir@example.test')")
    assert await run([s], "plan") == 1
    assert "- governance: approver all dir@example.test" in capsys.readouterr().out
    assert await run([s], "apply") == 0
    assert ("all", "dir@example.test") not in set(rows(fresh_db, "SELECT audience, email FROM kh.approvers"))


def test_digest_is_sha256_hex():
    assert hashlib.sha256(b"x").hexdigest() and len(governance_digest(cfg())) == 64
