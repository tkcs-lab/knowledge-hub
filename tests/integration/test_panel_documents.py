"""The panel's document list, the three lifecycle operations and the preview digest (plan 157, 3.5)."""

from __future__ import annotations

import asyncio
import json

import httpx
import psycopg
import pytest

from knowledge_hub.admin.document_cmd import do_purge
from knowledge_hub.config import load_config
from knowledge_hub.datasets.model import Column
from knowledge_hub.panel.app import ROUTE_BUILDERS, build_panel_app
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.runner import MAX_LIFECYCLE_OUTPUT, MAX_OUTPUT, Runner, child_environment
from knowledge_hub.panel.session import Signer
from knowledge_hub.panel.settings import PanelSettings
from knowledge_hub.revisions import lifecycle
from tests.support.blobs import MemoryBlobStore
from tests.support.datasets import make_dataset
from tests.support.pg import FRESH_DB
from tests.support.seed import add_doc

pytestmark = pytest.mark.integration

ADMIN = "admin@example.test"
KH_YAML = f"""\
people:
  anna: anna@example.test
groups:
  sales:
    members: [anna]
    approvers: [anna]
  vault:
    members: [anna]
    approvers: [anna]
    local_only: true
admins: [{ADMIN}]
"""
HEADERS = {"Origin": "https://panel.test", "Content-Type": "application/json"}
BODY_TEXT = "BODY-TEXT-MUST-NOT-LEAK"
NAME_COLS = (Column("name", "text", "Name", 0, embed=True, filterable=True),)


@pytest.fixture
def panel(fresh_db, indexer_pool, tmp_path, monkeypatch):
    cfg_file = tmp_path / "kh.yaml"
    cfg_file.write_text(KH_YAML)
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for name in ("sales", "vault"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s)", (name,))
        conn.commit()
    env = {
        **child_environment(),
        "KH_DB_HOST": str(fresh_db.sock),
        "KH_DB_PORT": "5432",
        "KH_DB_NAME": FRESH_DB,
        "KH_CONFIG_FILE": str(cfg_file),
    }

    def make(dev_admin=ADMIN, extra_env=None):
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
        runner = Runner(ctx, env={**env, **(extra_env or {})})
        monkeypatch.setattr(
            "knowledge_hub.panel.app.ROUTE_BUILDERS",
            tuple(
                (lambda c, b=b: b(c, runner)) if b.__name__ == "build_ops_routes" else b
                for b in ROUTE_BUILDERS
            ),
        )
        transport = httpx.ASGITransport(app=build_panel_app(ctx))
        return httpx.AsyncClient(transport=transport, base_url="https://panel.test"), runner

    return make


@pytest.fixture
def db(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        yield conn
        conn.commit()


def _states(db):
    return dict(db.execute("SELECT source_ref, state FROM kh.documents").fetchall())


async def _post(client, runner, body):
    r = await client.post("/api/ops", headers=HEADERS, json=body)
    if r.status_code != 202:
        return r, None
    await asyncio.wait_for(runner.wait_idle(), 60)
    return r, runner.get(r.json()["id"])


# ---- GET /api/documents ----


async def test_the_document_list_is_paged_and_filtered(panel, db):
    ids = sorted(
        add_doc(db, audience="sales", source="drive", source_ref=f"r{i}", title=f"T{i}", body=BODY_TEXT)
        for i in range(3)
    )
    add_doc(db, audience="sales", source="drive", source_ref="old", state="withdrawn", withdrawn_at="now")
    db.commit()
    client, _ = panel()
    async with client:
        first = await client.get("/api/documents?limit=2")
        assert first.status_code == 200 and first.headers["cache-control"] == "no-store"
        page = first.json()
        assert [i["id"] for i in page["items"]] == [f"doc:{d}" for d in ids[:2]]
        assert page["next"] == f"doc:{ids[1]}"
        second = (await client.get(f"/api/documents?limit=2&after={page['next']}")).json()
        assert [i["id"] for i in second["items"]] == [f"doc:{ids[2]}"] and second["next"] is None
        item = page["items"][0]
        assert item["state"] == "published" and item["local_only"] is False
        assert item["audience"] == "sales" and item["source"] == "drive"
        assert (item["published_revision"], item["revisions"], item["pending"]) == (1, 1, 0)
        withdrawn = (await client.get("/api/documents?state=withdrawn")).json()["items"]
        assert [i["source_ref"] for i in withdrawn] == ["old"] and withdrawn[0]["withdrawn_at"]
        assert (await client.get("/api/documents?audience=vault")).json()["items"] == []
        text = first.text + (await client.get("/api/documents?limit=40")).text
        assert BODY_TEXT not in text


@pytest.mark.parametrize(
    "query", ["limit=0", "limit=41", "limit=x", "state=nope", "after=doc:nope", "after=" + "a" * 36]
)
async def test_the_document_list_refuses_bad_parameters(panel, query):
    client, _ = panel()
    async with client:
        assert (await client.get(f"/api/documents?{query}")).status_code == 400


async def test_local_only_rows_are_masked(panel, db):
    add_doc(db, audience="vault", source="drive", source_ref="secret-ref", title="Secret plan",
            source_url="https://example.test/secret")
    add_doc(db, audience="sales", source="drive", source_ref="open-ref", title="Open plan")
    db.commit()
    client, _ = panel()
    async with client:
        r = await client.get("/api/documents")
    rows = {i["audience"]: i for i in r.json()["items"]}
    vault, sales = rows["vault"], rows["sales"]
    assert vault["local_only"] is True
    assert (vault["title"], vault["source_ref"], vault["source_url"]) == ("(local only)",) * 3
    assert (sales["title"], sales["source_ref"]) == ("Open plan", "open-ref")
    assert "Secret plan" not in r.text and "secret-ref" not in r.text and "example.test/secret" not in r.text
    assert vault["source"] == "drive" and vault["revisions"] == 1  # ids and counts stay


async def test_the_document_list_needs_a_session(panel):
    client, _ = panel(None)
    async with client:
        r = await client.get("/api/documents")
    assert r.status_code == 401


# ---- preview, then apply, through the runner ----


async def test_withdraw_previews_then_applies_with_the_digest_and_audits_both(panel, db, fresh_db):
    add_doc(db, audience="sales", source="drive", source_ref="keep")
    gone = add_doc(db, audience="sales", source="drive", source_ref="gone")
    db.commit()
    args = {"docs": [f"doc:{gone}"]}
    client, runner = panel()
    async with client:
        r, _ = await _post(client, runner, {"op": "documents.withdraw", "args": args})
        assert r.status_code == 400 and "preview_digest is required" in r.json()["detail"]
        _, preview = await _post(client, runner, {"op": "documents.withdraw", "args": args, "dry_run": True})
        assert preview["ok"] is True, preview["output"]
        digest = json.loads(preview["output"])["digest"]
        assert preview["preview_digest"] == digest and len(digest) == 64
        assert _states(db)["gone"] == "published"  # a preview changes nothing
        _, stale = await _post(
            client, runner, {"op": "documents.withdraw", "args": args, "preview_digest": "0" * 64}
        )
        assert stale["ok"] is False and stale["exit_code"] == 2 and stale["preview_digest"] is None
        assert "changed since the preview" in stale["output"]
        assert _states(db)["gone"] == "published"
        _, applied = await _post(
            client, runner, {"op": "documents.withdraw", "args": args, "preview_digest": digest}
        )
    assert applied["ok"] is True, applied["output"]
    out = json.loads(applied["output"])
    assert (out["dry_run"], out["withdrawn"], out["digest"]) == (False, 1, digest)
    assert applied["preview_digest"] is None
    assert _states(db) == {"keep": "published", "gone": "withdrawn"}
    events = db.execute(
        "SELECT actor_sub, target, detail FROM kh.audit_events WHERE action = 'admin_op' ORDER BY id"
    ).fetchall()
    assert [(a, t, d["dry_run"], d["exit_code"]) for a, t, d in events] == [
        (f"u:{ADMIN}", "documents.withdraw", True, 0),
        (f"u:{ADMIN}", "documents.withdraw", False, 2),
        (f"u:{ADMIN}", "documents.withdraw", False, 0),
    ]
    assert all(d["args"] == ["docs"] for _, _, d in events)
    assert db.execute("SELECT count(*) FROM kh.audit_events WHERE action = 'withdrawn'").fetchone()[0] == 1


async def test_purge_previews_then_applies_through_the_child_process(panel, db, tmp_path):
    # No store is reachable here: the file delete fails and stays queued, which the apply reports.
    gone = add_doc(db, audience="sales", source="drive", source_ref="gone", state="withdrawn",
                   withdrawn_at="now", revision=False)
    db.commit()
    args = {"docs": [f"doc:{gone}"]}
    key = tmp_path / "s3-key"
    key.write_text("not-a-real-key")
    store = {
        "KH_S3_ENDPOINT": "http://127.0.0.1:9", "KH_S3_BUCKET": "kh", "KH_S3_ACCESS_KEY_FILE": str(key),
        "KH_S3_SECRET_KEY_FILE": str(key), "KH_EMBED_PROVIDER": "fake", "KH_ENV": "test",
    }
    client, runner = panel(extra_env=store)
    async with client:
        r, _ = await _post(client, runner, {"op": "documents.purge", "args": args})
        assert r.status_code == 400 and "preview_digest is required" in r.json()["detail"]
        _, preview = await _post(client, runner, {"op": "documents.purge", "args": args, "dry_run": True})
        assert preview["ok"] is True, preview["output"]
        digest = json.loads(preview["output"])["digest"]
        assert preview["preview_digest"] == digest and len(digest) == 64
        assert db.execute("SELECT purged_at IS NULL FROM kh.documents WHERE id = %s", (gone,)).fetchone()[0]
        _, applied = await _post(
            client, runner, {"op": "documents.purge", "args": args, "preview_digest": digest}
        )
    assert applied["ok"] is True, applied["output"]
    out = json.loads(applied["output"])
    assert (out["dry_run"], out["purged"], out["digest"]) == (False, 1, digest)
    db.commit()
    assert not db.execute("SELECT purged_at IS NULL FROM kh.documents WHERE id = %s", (gone,)).fetchone()[0]


async def test_dataset_delete_previews_then_applies_through_the_child_process(panel, db, fresh_db):
    make_dataset(fresh_db, columns=NAME_COLS, audiences=("sales",))
    args = {"dataset": "deals"}
    client, runner = panel()
    async with client:
        r, _ = await _post(client, runner, {"op": "dataset.delete", "args": args})
        assert r.status_code == 400 and "preview_digest is required" in r.json()["detail"]
        _, preview = await _post(client, runner, {"op": "dataset.delete", "args": args, "dry_run": True})
        assert preview["ok"] is True, preview["output"]
        digest = json.loads(preview["output"])["digest"]
        assert preview["preview_digest"] == digest and len(digest) == 64
        db.commit()
        assert db.execute("SELECT count(*) FROM kh.datasets WHERE name = 'deals'").fetchone()[0] == 1
        _, applied = await _post(
            client, runner, {"op": "dataset.delete", "args": args, "preview_digest": digest}
        )
    assert applied["ok"] is True, applied["output"]
    assert json.loads(applied["output"])["dry_run"] is False
    db.commit()
    assert db.execute("SELECT count(*) FROM kh.datasets WHERE name = 'deals'").fetchone()[0] == 0


# ---- the output of a large purge ----


async def test_a_forty_document_purge_apply_fits_the_lifecycle_cap(db, db_settings, indexer_pool):
    group = "g" + "0" * 62  # the longest group name there is: 63 characters
    db.execute("INSERT INTO kh.groups (name) VALUES (%s)", (group,))
    docs = [
        add_doc(db, audience=group, source="drive", source_ref=f"r{i}", state="withdrawn", withdrawn_at="now",
                revision=False)
        for i in range(40)
    ]
    db.commit()
    ids = lifecycle.parse_ids(f"doc:{d}" for d in docs)
    blobs = MemoryBlobStore()
    preview = await do_purge(db_settings, ADMIN, ids, confirm=None, pool=indexer_pool, blobs=blobs)
    out = await do_purge(db_settings, ADMIN, ids, confirm=preview["digest"], pool=indexer_pool, blobs=blobs)
    text = json.dumps(out)
    assert MAX_OUTPUT < len(text) < MAX_LIFECYCLE_OUTPUT
    keys = list(out)
    assert keys.index("objects_pending") < keys.index("items") and out["count"] == 40
    assert out["purged"] == 40
