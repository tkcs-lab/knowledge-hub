"""Document browser against a real database: RLS, tiers, paging, verbatim bodies (plan 107, 3.3)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import httpx
import psycopg
import pytest

from knowledge_hub.config import GroupConfig, KhConfig, TechRepoConfig
from knowledge_hub.panel.app import build_panel_app
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.membership import PanelMembership
from knowledge_hub.panel.settings import PanelSettings
from tests.support.pg import FRESH_DB
from tests.support.seed import add_doc

pytestmark = pytest.mark.integration

EVIL = "# Hi\n\n<script>alert(1)</script>\n\n[x](javascript:alert(1))\n"


def _config() -> KhConfig:
    return KhConfig(
        people={"ann": "ann@example.test", "bob": "bob@example.test"},
        labels={"ember": "Ember", "other": "Other", "old": "Old"},
        archived_labels=["old"],
        tech_org="tech",
        tech_repos={
            "svc": TechRepoConfig(
                labels=["ember"], dirs=["docs"], audience="a", origin_url="https://git.example.test/org/svc"
            )
        },
        groups={
            "a": GroupConfig(members=["ann"], approvers=["ann"]),
            "b": GroupConfig(members=["bob"], approvers=["bob"]),
        },
    )


@pytest.fixture
def seeded(fresh_db):
    ids: dict[str, str] = {}
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for name in ("a", "b"):
            conn.execute("INSERT INTO kh.groups (name, repo) VALUES (%s, %s)", (name, f"kb-{name}"))
        for label in ("ember", "other", "old"):
            conn.execute("INSERT INTO kh.labels (name) VALUES (%s)", (label,))
        ids["a1"] = add_doc(conn, audience="a", repo="kb-a", title="Alpha", labels=["ember"])
        ids["a2"] = add_doc(conn, audience="a", repo="kb-a", title="Beta 50%_off", labels=["ember", "other"])
        ids["a3"] = add_doc(conn, audience="a", repo="kb-a", title="Gamma", labels=["other"], body=EVIL)
        ids["old"] = add_doc(conn, audience="a", repo="kb-a", title="Alpha old", labels=["ember"])
        ids["t0a"] = add_doc(
            conn, audience="a", repo="svc", path="docs/x.md", tier="T0a", title="Tech", labels=["ember"],
            commit_sha="abc123",
        )
        ids["b1"] = add_doc(conn, audience="b", repo="kb-b", title="Bravo", labels=["ember"])
        conn.execute("UPDATE kh.documents SET superseded_by = %s WHERE id = %s", (ids["a1"], ids["old"]))
        conn.commit()
    return ids


def _client(app_pool, tmp_path, who):
    cfg_file = tmp_path / "kh.yaml"
    cfg_file.write_text("")
    now = lambda: 1000.0  # noqa: E731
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
    return httpx.AsyncClient(transport=transport, base_url="http://panel.test")


async def _titles(client, query=""):
    body = (await client.get(f"/api/user/documents{query}")).json()
    return [d["title"] for d in body["documents"]], body


async def test_per_label_and_all(seeded, app_pool, tmp_path):
    client = _client(app_pool, tmp_path, "ann@example.test")
    assert (await _titles(client))[0] == ["Alpha", "Beta 50%_off", "Gamma"]
    assert (await _titles(client, "?label=ember"))[0] == ["Alpha", "Beta 50%_off"]
    assert (await _titles(client, "?label=other"))[0] == ["Beta 50%_off", "Gamma"]
    titles, body = await _titles(client, "?group=a")
    assert body["total"] == 3 and "Bravo" not in titles
    first = body["documents"][0]
    assert set(first) == {
        "id", "title", "group", "tier", "repo", "path", "labels", "review_by", "stale", "updated_at",
    }
    assert first["group"] == "a" and first["tier"] == "T0"


async def test_tier_default_is_t0_and_toggle_adds_t0a(seeded, app_pool, tmp_path):
    client = _client(app_pool, tmp_path, "ann@example.test")
    assert "Tech" not in (await _titles(client))[0]
    assert (await _titles(client, "?tier=T0a"))[0] == ["Tech"]
    assert "Tech" in (await _titles(client, "?tier=all"))[0]


async def test_superseded_hidden_from_list(seeded, app_pool, tmp_path):
    client = _client(app_pool, tmp_path, "ann@example.test")
    assert "Alpha old" not in (await _titles(client, "?tier=all"))[0]
    detail = (await client.get(f"/api/user/documents/{seeded['old']}")).json()
    assert detail["superseded_by"] == seeded["a1"]


async def test_other_group_document_404_like_unknown(seeded, app_pool, tmp_path):
    client = _client(app_pool, tmp_path, "ann@example.test")
    hidden = await client.get(f"/api/user/documents/{seeded['b1']}")
    unknown = await client.get(f"/api/user/documents/{uuid.uuid4()}")
    assert hidden.status_code == unknown.status_code == 404
    assert hidden.json() == unknown.json() == {"error": "not_found", "detail": ""}
    assert "Bravo" not in (await _titles(client, "?tier=all"))[0]


async def test_title_filter_and_total_with_paging(seeded, app_pool, tmp_path):
    client = _client(app_pool, tmp_path, "ann@example.test")
    assert (await _titles(client, "?q=ALPHA"))[0] == ["Alpha"]
    assert (await _titles(client, "?q=50%25_off"))[0] == ["Beta 50%_off"]
    assert (await _titles(client, "?q=%25"))[0] == ["Beta 50%_off"]
    assert (await _titles(client, "?q=a_a"))[0] == []
    titles, body = await _titles(client, "?limit=2&offset=1")
    assert titles == ["Beta 50%_off", "Gamma"] and body["total"] == 3
    titles, body = await _titles(client, "?limit=2&offset=50")
    assert titles == [] and body["total"] == 0 and body["offset"] == 50


async def test_t0a_detail_marked_unreviewed_with_source_link(seeded, app_pool, tmp_path):
    client = _client(app_pool, tmp_path, "ann@example.test")
    detail = (await client.get(f"/api/user/documents/{seeded['t0a']}")).json()
    assert detail["unreviewed"] is True
    assert detail["source_link"] == "https://git.example.test/org/svc/blob/abc123/docs/x.md"
    assert detail["commit_sha"] == "abc123"
    t0 = (await client.get(f"/api/user/documents/{seeded['a1']}")).json()
    assert t0["unreviewed"] is False and t0["source_link"] == "" and t0["superseded_by"] is None


async def test_markdown_body_returned_verbatim(seeded, app_pool, tmp_path):
    client = _client(app_pool, tmp_path, "ann@example.test")
    r = await client.get(f"/api/user/documents/{seeded['a3']}")
    assert r.headers["content-type"].startswith("application/json")
    assert r.json()["body"] == EVIL
