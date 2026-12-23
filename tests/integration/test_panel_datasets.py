"""The panel's dataset catalog against a real database (plan 72, 3.11)."""

from __future__ import annotations

import asyncio

import httpx
import psycopg
import pytest

from knowledge_hub.config import load_config
from knowledge_hub.panel import stats
from knowledge_hub.panel.app import build_panel_app
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.runner import Runner, child_environment
from knowledge_hub.panel.session import Signer
from knowledge_hub.panel.settings import PanelSettings
from tests.support.datasets import make_dataset
from tests.support.pg import FRESH_DB

pytestmark = pytest.mark.integration


async def test_dataset_catalog_lists_deals_with_columns(seeded_db, fresh_db, indexer_pool):
    make_dataset(fresh_db)
    catalog = {d["name"]: d for d in await stats.dataset_catalog(indexer_pool)}
    deals = catalog["deals"]
    assert deals["title"] == "Deals"
    assert deals["audiences"] == ["all", "mgmt"]
    assert deals["title_column"] == "name"
    assert "rows_estimate" in deals
    assert deals["rows_estimate"] is None or deals["rows_estimate"] >= 0
    names = [c["name"] for c in deals["columns"]]
    assert names == ["name", "stage", "amount", "close_date", "secret_note", "account"]
    stage = deals["columns"][1]
    assert stage["type"] == "choice" and stage["choices"] == ["open", "won", "lost"]
    assert stage["filterable"] is True and deals["columns"][4]["sensitive"] is True
    assert deals["columns"][5]["ref_dataset"] == "accounts"
    assert "accounts" in catalog


# --- POST /api/ops dataset.create through the panel app with the real Runner (plan 131, 3.1) ---

ADMIN = "admin@example.test"
KH_YAML = f"""\
people:
  anna: anna@example.test
groups:
  sales:
    members: [anna]
    approvers: [anna]
  old:
    members: [anna]
    approvers: [anna]
    archived: true
admins: [{ADMIN}]
"""
HEADERS = {"Origin": "https://panel.test", "Content-Type": "application/json"}
CREATE = {
    "op": "dataset.create",
    "dry_run": False,
    "args": {"dataset": "suppliers", "title": "Suppliers", "audiences": ["sales"]},
}


@pytest.fixture
def panel(fresh_db, indexer_pool, tmp_path, monkeypatch):
    cfg_file = tmp_path / "kh.yaml"
    cfg_file.write_text(KH_YAML)
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for name in ("sales", "old"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s)", (name,))
        conn.commit()
    env = {
        **child_environment(),
        "KH_DB_HOST": str(fresh_db.sock),
        "KH_DB_PORT": "5432",
        "KH_DB_NAME": FRESH_DB,
        "KH_CONFIG_FILE": str(cfg_file),
    }

    def make(dev_admin):
        kw: dict = {"env": "dev", "config_file": cfg_file, "public_url": "https://panel.test"}
        if dev_admin:
            kw["dev_admin"] = dev_admin
        else:
            kw.update(
                oidc_issuer="https://idp.example.test",
                oidc_client_id="c",
                oidc_client_secret_file=cfg_file,
                oidc_allowed_domains="example.test",
                session_key_file=cfg_file,
            )
        ctx = PanelContext(
            settings=PanelSettings(**kw),
            signer=None if dev_admin else Signer(b"k" * 32),
            upstream=None,
            load_config=lambda: load_config(cfg_file),
            pool=indexer_pool,
        )
        runner = Runner(ctx, env=env)
        monkeypatch.setattr(
            "knowledge_hub.panel.app.ROUTE_BUILDERS",
            tuple(
                (lambda c, b=b: b(c, runner)) if b.__name__ == "build_ops_routes" else b
                for b in __import__("knowledge_hub.panel.app", fromlist=["ROUTE_BUILDERS"]).ROUTE_BUILDERS
            ),
        )
        transport = httpx.ASGITransport(app=build_panel_app(ctx))
        return httpx.AsyncClient(transport=transport, base_url="https://panel.test"), runner

    return make


def _datasets(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        return [r[0] for r in conn.execute("SELECT name FROM kh.datasets ORDER BY name")]


def _op_events(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        return conn.execute(
            "SELECT actor_sub, target FROM kh.audit_events WHERE action = 'admin_op' ORDER BY id"
        ).fetchall()


async def _post(client, runner, body):
    r = await client.post("/api/ops", headers=HEADERS, json=body)
    if r.status_code != 202:
        return r, None
    await asyncio.wait_for(runner.wait_idle(), 60)
    return r, runner.get(r.json()["id"])


async def test_panel_creates_a_dataset_and_audits_it(panel, fresh_db):
    client, runner = panel(ADMIN)
    async with client:
        r, job = await _post(client, runner, CREATE)
    assert r.status_code == 202
    assert job["ok"] is True, job["output"]
    assert _datasets(fresh_db) == ["suppliers"]
    assert _op_events(fresh_db) == [(f"u:{ADMIN}", "dataset.create")]


async def test_panel_refuses_a_duplicate_name(panel, fresh_db):
    client, runner = panel(ADMIN)
    async with client:
        _, first = await _post(client, runner, CREATE)
        _, second = await _post(client, runner, CREATE)
    assert first["ok"] is True and second["ok"] is False
    assert "exists" in second["output"]
    assert _datasets(fresh_db) == ["suppliers"]


async def test_panel_refuses_an_archived_audience(panel, fresh_db):
    client, runner = panel(ADMIN)
    body = {**CREATE, "args": {**CREATE["args"], "audiences": ["old"]}}
    async with client:
        _, job = await _post(client, runner, body)
    assert job["ok"] is False
    assert "old" in job["output"], job["output"]
    assert _datasets(fresh_db) == []


async def test_panel_creates_nothing_without_an_admin_session(panel, fresh_db):
    client, runner = panel(None)
    async with client:
        r, _ = await _post(client, runner, CREATE)
    assert r.status_code == 401
    assert _datasets(fresh_db) == []
