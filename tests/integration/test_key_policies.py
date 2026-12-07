"""Hub keys bound to ingestion policies: deny by default, authority and policy on the record (plan 109, 3.3, 3.6)."""

from __future__ import annotations

import asyncio

import psycopg
import pytest

from knowledge_hub.auth import keys_cli
from knowledge_hub.auth.keys import verify_key
from knowledge_hub.config import parse_config
from knowledge_hub.policy.engine import AUTHORITY_ABOVE_MAX, DENIED
from knowledge_hub.setup.governance import GovernanceStep
from knowledge_hub.setup.steps import run
from tests.support.blobs import MemoryBlobStore
from tests.support.pg import FRESH_DB
from tests.support.principals import KH_CONFIG, wf_all, wf_unbound

pytestmark = pytest.mark.integration

ARGS = {
    "source": "meet",
    "source_ref": "m-1",
    "title": "Weekly",
    "body": "We agreed on the plan.",
    "audience": "all",
    "occurred_at": "2026-03-04T10:00:00+01:00",
}


@pytest.fixture
def deps(deps):
    deps.blobs = MemoryBlobStore()
    return deps


def _rows(fresh_db, sql: str, *params):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        return conn.execute(sql, params).fetchall()


def _denied(fresh_db):
    return _rows(
        fresh_db,
        "SELECT actor_sub, actor_type, policy, detail->>'reason' FROM kh.audit_events"
        " WHERE action = 'policy_denied' ORDER BY id",
    )


async def test_key_without_policy_refused(mcp_client, seeded_db, fresh_db):
    res = await mcp_client.call(wf_unbound, "ingest_record", ARGS)
    assert res.is_error and res.text.endswith(DENIED)
    assert _rows(fresh_db, "SELECT count(*) FROM kh.records WHERE source_ref = 'm-1'") == [(0,)]
    assert _denied(fresh_db) == [("key:wf-unbound", "n8n_workflow", None, "no_policy")]


async def test_key_created_with_policy(fresh_db, seeded_db, db_settings, app_pool, monkeypatch, capsys):
    monkeypatch.setattr(keys_cli, "load_settings", lambda: db_settings)
    monkeypatch.setattr(keys_cli, "load_config", lambda _path: KH_CONFIG)

    async def cli(*argv):
        code = await asyncio.to_thread(keys_cli.main, list(argv))  # the CLI runs its own event loop
        return code, capsys.readouterr().out

    code, out = await cli("create", "--group", "all", "--name", "n", "--policy", "wf-all")
    assert code == 0, out
    full = next(line for line in out.splitlines() if line.startswith("key: "))[5:]
    caller = await verify_key(app_pool, KH_CONFIG, full)
    assert caller is not None and caller.policy == "wf-all"

    code, out = await cli("create", "--group", "all", "--name", "m", "--policy", "wf-mgmt")
    assert code == 1 and "belongs to group mgmt" in out
    code, out = await cli("create", "--group", "all", "--name", "m", "--policy", "nope")
    assert code == 1 and "does not exist" in out

    code, out = await cli("create", "--group", "all", "--name", "plain")
    assert code == 0, out
    plain = next(line for line in out.splitlines() if line.startswith("key: "))[5:]
    assert (await verify_key(app_pool, KH_CONFIG, plain)).policy is None
    plain_id = plain.split(".")[0][4:]
    code, out = await cli("set-policy", plain_id, "wf-all")
    assert code == 0, out
    assert (await verify_key(app_pool, KH_CONFIG, plain)).policy == "wf-all"
    code, out = await cli("set-policy", plain_id, "wf-hr")
    assert code == 1 and "belongs to group hr" in out

    code, out = await cli("list")
    assert code == 0
    assert out.splitlines()[0].split("\t")[3] == "policy"
    assert [line.split("\t")[3] for line in out.splitlines()[1:]] == ["wf-all", "wf-all"]


async def test_record_gets_policy_authority(mcp_client, seeded_db, fresh_db):
    res = await mcp_client.call(wf_all, "ingest_record", ARGS)
    assert not res.is_error, res.text
    res2 = await mcp_client.call(
        wf_all, "ingest_record", {**ARGS, "source_ref": "m-2", "authority": "reference"}
    )
    assert not res2.is_error, res2.text
    rows = _rows(
        fresh_db, "SELECT source_ref, authority, policy FROM kh.records WHERE audience = 'all'"
        " AND source = 'meet' ORDER BY source_ref",
    )
    assert rows == [("m-1", "unverified", "wf-all"), ("m-2", "reference", "wf-all")]
    above = await mcp_client.call(
        wf_all, "ingest_record", {**ARGS, "source_ref": "m-3", "authority": "authoritative"}
    )
    assert above.is_error and above.text.endswith(AUTHORITY_ABOVE_MAX)
    assert _rows(fresh_db, "SELECT count(*) FROM kh.records WHERE source_ref = 'm-3'") == [(0,)]
    assert _denied(fresh_db) == [("key:wf-all", "n8n_workflow", "wf-all", "authority_above_max")]


async def test_removed_policy_denied_after_apply(mcp_client, seeded_db, fresh_db):
    base = {
        "people": {"alice": "alice@example.test"},
        "groups": {"all": {"members": ["alice"], "approvers": ["alice"]}},
    }
    with_policy = parse_config(
        {**base, "policies": {"wf-all": {"group": "all", "kind": "record", "sources": ["meet"],
                                         "publish": "auto"}}}
    )
    dsn = fresh_db.dsn("kh_migrator", FRESH_DB)
    assert await run([GovernanceStep(with_policy, dsn)], "apply") == 0
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO kh.api_keys (id, secret_sha256, name, audience, tools, created_by, policy)"
            " VALUES ('aaaaaaaaaa', sha256('x'), 'k', 'all', ARRAY['ingest_record'], 't', 'wf-all')"
        )
    assert not (await mcp_client.call(wf_all, "ingest_record", ARGS)).is_error

    assert await run([GovernanceStep(parse_config(base), dsn)], "apply") == 0
    assert _rows(fresh_db, "SELECT policy FROM kh.api_keys WHERE id = 'aaaaaaaaaa'") == [(None,)]
    res = await mcp_client.call(wf_all, "ingest_record", {**ARGS, "source_ref": "m-2"})
    assert res.is_error and res.text.endswith(DENIED)
    assert _denied(fresh_db)[-1][3] == "no_policy"


async def test_policy_refusal_audited(mcp_client, seeded_db, fresh_db):
    outside = await mcp_client.call(wf_all, "ingest_record", {**ARGS, "source": "elsewhere"})
    assert outside.is_error and outside.text.endswith(DENIED)
    wrong_type = await mcp_client.call(wf_all, "ingest_record", {**ARGS, "content_type": "image/png"})
    assert wrong_type.is_error and wrong_type.text.endswith(DENIED)
    assert _denied(fresh_db) == [
        ("key:wf-all", "n8n_workflow", "wf-all", "source"),
        ("key:wf-all", "n8n_workflow", "wf-all", "content_type"),
    ]
    assert _rows(fresh_db, "SELECT count(*) FROM kh.records WHERE source_ref = 'm-1'") == [(0,)]
