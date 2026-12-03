"""User overview and sources against a real database: RLS, records by key, caching (plan 107, 3.3)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import psycopg
import pytest

from knowledge_hub.config import GroupConfig, KhConfig, TechRepoConfig
from knowledge_hub.panel import user_read
from knowledge_hub.panel.app import build_panel_app
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.membership import PanelMembership
from knowledge_hub.panel.settings import PanelSettings
from tests.support.pg import FRESH_DB
from tests.support.seed import add_doc, add_record

pytestmark = pytest.mark.integration

D1 = datetime(2026, 1, 1, tzinfo=UTC)
D2 = datetime(2026, 1, 2, tzinfo=UTC)
D3 = datetime(2026, 1, 3, tzinfo=UTC)
KEY = "abcdefghij"
OLD_KEY = "klmnopqrst"
B_KEY = "uvwxyzabcd"


def _config() -> KhConfig:
    return KhConfig(
        people={"ann": "ann@example.test", "bob": "bob@example.test", "Cy": "cy@example.test"},
        labels={"ember": "Ember", "other": "Other", "old": "Old"},
        archived_labels=["old"],
        tech_org="tech",
        tech_repos={"svc": TechRepoConfig(labels=["ember", "old"], dirs=["docs"], audience="a")},
        groups={
            "a": GroupConfig(members=["ann", "Cy"], approvers=["ann"]),
            "b": GroupConfig(members=["bob"], approvers=["bob"]),
        },
    )


@pytest.fixture
def seeded(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for name in ("a", "b"):
            conn.execute("INSERT INTO kh.groups (name, repo) VALUES (%s, %s)", (name, f"kb-{name}"))
        for label in ("ember", "other", "old"):
            conn.execute("INSERT INTO kh.labels (name) VALUES (%s)", (label,))
        add_doc(conn, audience="a", repo="kb-a", title="a1", labels=["ember"], indexed_at=D1)
        add_doc(conn, audience="a", repo="kb-a", title="a2", labels=["ember", "other"], indexed_at=D2)
        add_doc(conn, audience="a", repo="svc", tier="T0a", title="t1", labels=["ember"], indexed_at=D3)
        add_doc(conn, audience="b", repo="kb-b", title="b1", labels=["ember", "other"], indexed_at=D3)
        add_doc(conn, audience="b", repo="kb-b", title="b2", labels=["other"], indexed_at=D3)
        for key_id, name, aud, url in (
            (KEY, "meet flow", "a", "https://n8n.example.test/workflow/1"),
            (OLD_KEY, "old flow", "a", ""),
            (B_KEY, "b flow", "b", "https://n8n.example.test/workflow/b"),
        ):
            conn.execute(
                "INSERT INTO kh.api_keys (id, secret_sha256, name, audience, tools, created_by, workflow_url)"
                " VALUES (%s, %s, %s, %s, ARRAY['kh_ingest_record'], 'admin', %s)",
                (key_id, b"\x00" * 32, name, aud, url),
            )
        conn.execute("UPDATE kh.api_keys SET revoked_at = now() WHERE id = %s", (OLD_KEY,))
        for ref, key_id, aud, at in (
            ("r1", KEY, "a", D1),
            ("r2", KEY, "a", D2),
            ("r3", OLD_KEY, "a", D1),
            ("r4", B_KEY, "b", D3),
        ):
            add_record(
                conn,
                audience=aud,
                source="meet",
                source_ref=ref,
                created_by_sub=f"key:{key_id}",
                created_by_type="workflow",
                ingested_at=at,
            )
        conn.execute("UPDATE kh.records SET outdated = true, outdated_at = now() WHERE source_ref = 'r2'")
        conn.execute(
            "INSERT INTO kh.datasets (name, title, description, audiences) VALUES"
            " ('deals', 'Deals', 'All deals', ARRAY['a']), ('hires', 'Hires', '', ARRAY['b'])"
        )
        conn.execute(
            "INSERT INTO kh.dataset_syncs"
            " (dataset, audience, sync_id, started_at, finished_at, rows_seen, outdated)"
            " VALUES ('deals', 'a', 's1', %s, %s, 5, 0), ('deals', 'a', 's2', %s, %s, 7, 1),"
            " ('hires', 'b', 's1', %s, %s, 9, 0)",
            (D1, D1, D2, D2, D3, D3),
        )
        conn.commit()


def _client(app_pool, db_settings, tmp_path, who, monkeypatch, clock=None):
    cfg_file = tmp_path / "kh.yaml"
    cfg_file.write_text("")

    async def no_checks(ctx):
        return [{"id": "database", "status": "ok"}]

    monkeypatch.setattr(user_read, "run_user_checks", no_checks)
    now = clock or (lambda: 1000.0)
    ctx = PanelContext(
        settings=PanelSettings(env="dev", config_file=cfg_file, dev_user=who),
        signer=None,
        upstream=None,
        load_config=_config,
        now=now,
        app_pool=app_pool,
        membership=PanelMembership(app_pool, SimpleNamespace(directory_view_seconds=30), now),
    )
    transport = httpx.ASGITransport(app=build_panel_app(ctx))
    return httpx.AsyncClient(transport=transport, base_url="http://panel.test"), ctx


async def test_other_group_hidden(seeded, app_pool, db_settings, tmp_path, monkeypatch):
    client, _ = _client(app_pool, db_settings, tmp_path, "ann@example.test", monkeypatch)
    sources = (await client.get("/api/user/sources")).json()
    assert [g["group"] for g in sources["groups"]] == ["a"]
    text = (await client.get("/api/user/sources")).text
    assert "b flow" not in text and "Hires" not in text and "kb-b" not in text
    overview = (await client.get("/api/user/overview")).json()
    assert overview["held"] == ["a"]
    # group b has two T0 documents with labels, group a one with ember and other; only a counts
    assert {label["name"]: label["documents"] for label in overview["labels"]} == {"ember": 2, "other": 1}


async def test_records_by_key_and_revoked(seeded, app_pool, db_settings, tmp_path, monkeypatch):
    client, _ = _client(app_pool, db_settings, tmp_path, "ann@example.test", monkeypatch)
    records = (await client.get("/api/user/sources")).json()["groups"][0]["t3"]["records"]
    by_key = {r["key_id"]: r for r in records}
    assert by_key[KEY] == {
        "source": "meet",
        "key_id": KEY,
        "key_name": "meet flow",
        "workflow_url": "https://n8n.example.test/workflow/1",
        "key_status": "active",
        "live": 1,
        "outdated": 1,
        "first_at": D1.isoformat(),
        "last_at": D2.isoformat(),
    }
    assert by_key[OLD_KEY]["key_status"] == "revoked" and by_key[OLD_KEY]["live"] == 1
    assert len(records) == 2


async def test_group_repo_and_tech_repo_sources(seeded, app_pool, db_settings, tmp_path, monkeypatch):
    client, _ = _client(app_pool, db_settings, tmp_path, "ann@example.test", monkeypatch)
    group = (await client.get("/api/user/sources")).json()["groups"][0]
    assert group["t0"] == {"repo": "kb-a", "documents": 2, "last_document_at": D2.isoformat()}
    assert group["t0a"] == [
        {
            "repo": "svc",
            "dirs": ["docs"],
            "labels": ["ember"],
            "documents": 1,
            "last_document_at": D3.isoformat(),
        }
    ]
    assert group["t3"]["datasets"] == [
        {
            "name": "deals",
            "title": "Deals",
            "description": "All deals",
            "last_sync": {
                "started_at": D2.isoformat(),
                "finished_at": D2.isoformat(),
                "rows_seen": 7,
                "outdated": 1,
            },
        }
    ]


async def test_approvers_listed_and_held_flags(seeded, app_pool, db_settings, tmp_path, monkeypatch):
    client, _ = _client(app_pool, db_settings, tmp_path, "ann@example.test", monkeypatch)
    body = (await client.get("/api/user/overview")).json()
    assert body["groups"] == [
        {
            "name": "a",
            "repo": "kb-a",
            "approvers": [{"login": "ann", "email": "ann@example.test"}],
            "held": True,
        },
        {
            "name": "b",
            "repo": "kb-b",
            "approvers": [{"login": "bob", "email": "bob@example.test"}],
            "held": False,
        },
    ]
    assert body["status"] == {"overall": "ok", "checks": [{"id": "database", "status": "ok"}]}


async def test_sources_cached_60_seconds(seeded, fresh_db, app_pool, db_settings, tmp_path, monkeypatch):
    clock = [1000.0]
    client, ctx = _client(app_pool, db_settings, tmp_path, "ann@example.test", monkeypatch, lambda: clock[0])
    first = (await client.get("/api/user/sources")).json()
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        add_doc(conn, audience="a", repo="kb-a", title="late")
        conn.commit()
    clock[0] += 59
    assert (await client.get("/api/user/sources")).json() == first
    clock[0] += 2
    assert (await client.get("/api/user/sources")).json()["groups"][0]["t0"]["documents"] == 3
    assert len(ctx.source_cache) == 1


async def test_label_counts_follow_rls(seeded, app_pool, db_settings, tmp_path, monkeypatch):
    client, _ = _client(app_pool, db_settings, tmp_path, "bob@example.test", monkeypatch)
    body = (await client.get("/api/user/overview")).json()
    assert {label["name"]: label["documents"] for label in body["labels"]} == {"ember": 1, "other": 2}
