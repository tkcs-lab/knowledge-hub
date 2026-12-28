"""REST v1 confidentiality marks and filter (plan 151, 3.5).

``pat`` holds ``all`` (shared) and ``hr`` (local-only, marked in ``kh.yaml`` unless a test says otherwise).
The local app serves both groups; the public app withholds ``hr``.
"""

from __future__ import annotations

import dataclasses

import httpx
import psycopg
import pytest

from knowledge_hub.api import models
from knowledge_hub.app import build_app
from knowledge_hub.datasets.model import Column
from knowledge_hub.embed.base import FakeEmbedder
from tests.integration.conftest import EVERY_GROUP, PUBLIC_URL, ensure_groups, session_cookie, web_config
from tests.integration.test_rest_reviews import (
    add_policy as add_review_policy,
)
from tests.integration.test_rest_reviews import rig  # noqa: F401  (fixture)
from tests.support.datasets import make_dataset
from tests.support.pg import FRESH_DB
from tests.support.seed import add_chunked_doc, add_chunked_record, add_doc, add_policy

pytestmark = pytest.mark.integration

MARKED = ("hr",)


@pytest.fixture
def db(fresh_db):
    ensure_groups(fresh_db, EVERY_GROUP)
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        add_policy(conn, "wf-all", "all")
        add_policy(conn, "wf-hr", "hr")
        conn.commit()
        yield conn
        conn.commit()


@pytest.fixture
def web_settings(web_settings):
    """The review rig of ``test_rest_reviews`` runs on the local instance, which serves ``hr``."""
    return web_settings.model_copy(update={"trust_zone": "local"})


@pytest.fixture
async def client_in(web_settings, web_deps, db):
    """``client_in(zone, marked=("hr",))``: a client of ``pat`` holding ``all`` and ``hr`` in that zone."""
    clients: list[httpx.AsyncClient] = []

    def make(zone: str, marked=MARKED) -> httpx.AsyncClient:
        config = web_config(["all", "hr"], (), False)
        for name in marked:
            config.groups[name].local_only = True
        deps, web = web_deps(config)
        settings = web_settings.model_copy(update={"trust_zone": zone})
        deps.settings = settings
        deps.embedder = FakeEmbedder()
        deps.web = dataclasses.replace(web, settings=settings)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=build_app(settings, deps)),
            base_url=PUBLIC_URL,
            headers={"Cookie": session_cookie()},
        )
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()


def seed_documents(db, shared: int = 3, confidential: int = 3) -> dict[str, list[str]]:
    docs = {
        "all": [add_doc(db, audience="all", title=f"Shared {n}") for n in range(shared)],
        "hr": [add_doc(db, audience="hr", title=f"Secret {n}") for n in range(confidential)],
    }
    db.commit()
    return docs


async def list_all(client, **params) -> list[dict]:
    """Every row over every page, following ``next_cursor`` with a page size of two."""
    rows: list[dict] = []
    cursor = None
    for _ in range(10):
        query = {**params, "limit": 2, **({"cursor": cursor} if cursor else {})}
        res = await client.get("/api/v1/documents", params=query)
        assert res.status_code == 200, res.text
        page = models.DocumentPage.model_validate(res.json())
        rows += [r.model_dump() for r in page.items]
        cursor = page.next_cursor
        if cursor is None:
            return rows
    raise AssertionError("the list does not end")


# --- the library ------------------------------------------------------------------------------------


async def test_both_kinds_in_one_library(client_in, db):
    """Scenario "Both kinds in one library" (API): the local app lists both kinds, each with its mark."""
    docs = seed_documents(db)
    rows = await list_all(client_in("local"))
    marks = {r["uuid"]: r["local_only"] for r in rows}
    assert marks == {**{d: False for d in docs["all"]}, **{d: True for d in docs["hr"]}}
    me = models.Me.model_validate((await client_in("local").get("/api/v1/me")).json())
    assert me.zone == "local" and me.groups == ["all", "hr"]


async def test_filter_by_confidentiality_over_every_page(client_in, db):
    """Scenario "Filter by confidentiality": the filter holds on every page, both ways."""
    docs = seed_documents(db)
    client = client_in("local")
    confidential = await list_all(client, confidentiality="local_only")
    assert {r["uuid"] for r in confidential} == set(docs["hr"]) and len(confidential) == 3
    assert all(r["local_only"] for r in confidential)
    shared = await list_all(client, confidentiality="shared")
    assert {r["uuid"] for r in shared} == set(docs["all"]) and len(shared) == 3
    assert not any(r["local_only"] for r in shared)
    assert len(await list_all(client)) == 6
    assert (await client.get("/api/v1/documents", params={"confidentiality": "other"})).status_code == 400


async def test_cursor_is_bound_to_the_confidentiality_filter(client_in, db):
    seed_documents(db)
    client = client_in("local")
    query = {"limit": 2, "confidentiality": "local_only"}
    first = (await client.get("/api/v1/documents", params=query)).json()
    cursor = first["next_cursor"]
    assert cursor
    same = await client.get("/api/v1/documents", params={"cursor": cursor, "confidentiality": "local_only"})
    assert same.status_code == 200
    for other in ({"confidentiality": "shared"}, {}):
        res = await client.get("/api/v1/documents", params={"cursor": cursor, **other})
        assert res.status_code == 400, other


async def test_mark_waits_for_setup(client_in, db):
    """Scenario "Mark waits for setup": marked in kh.yaml, not in the database, already confidential."""
    docs = seed_documents(db, shared=1, confidential=1)
    assert db.execute("SELECT local_only FROM kh.groups WHERE name = 'hr'").fetchone()[0] is False
    rows = await list_all(client_in("local", marked=("hr",)), confidentiality="local_only")
    assert [r["uuid"] for r in rows] == docs["hr"]
    # the other way: applied in the database, not in kh.yaml
    db.execute("UPDATE kh.groups SET local_only = true WHERE name = 'hr'")
    db.commit()
    rows = await list_all(client_in("local", marked=()), confidentiality="local_only")
    assert [r["uuid"] for r in rows] == docs["hr"]
    # and unmarked in both places: shared
    db.execute("UPDATE kh.groups SET local_only = false WHERE name = 'hr'")
    db.commit()
    assert await list_all(client_in("local", marked=()), confidentiality="local_only") == []


async def test_public_instance_shows_no_marks(client_in, db):
    """Scenario "Public instance shows no marks": the zone is public, the confidential filter is empty."""
    docs = seed_documents(db)
    client = client_in("public")
    me = models.Me.model_validate((await client.get("/api/v1/me")).json())
    assert me.zone == "public" and me.groups == ["all"]
    assert await list_all(client, confidentiality="local_only") == []
    rows = await list_all(client)
    assert {r["uuid"] for r in rows} == set(docs["all"]) and not any(r["local_only"] for r in rows)
    assert {r["uuid"] for r in await list_all(client, confidentiality="shared")} == set(docs["all"])


# --- every other answer kind ------------------------------------------------------------------------


async def test_every_answer_kind_carries_the_mark(client_in, db, fresh_db):
    """A member of both kinds sees both marks on detail, record, search and dataset answers."""
    shared = add_chunked_doc(db, "chunk shared", audience="all", title="Shared doc")
    secret = add_chunked_doc(db, "chunk secret", audience="hr", title="Secret doc")
    rec_shared = add_chunked_record(db, "chunk record shared", audience="all", title="Shared rec")
    rec_secret = add_chunked_record(db, "chunk record secret", audience="hr", title="Secret rec")
    for name, audience in (("open_deals", "all"), ("vault_deals", "hr")):
        make_dataset(fresh_db, name=name, audiences=(audience,), columns=(Column("name", "text", "Name", 0),))
    db.commit()
    client = client_in("local")
    for doc, expected in ((shared, False), (secret, True)):
        body = (await client.get(f"/api/v1/documents/{doc}")).json()
        assert body["local_only"] is expected
    for rec, expected in ((rec_shared, False), (rec_secret, True)):
        body = (await client.get(f"/api/v1/records/{rec}")).json()
        assert models.RecordDetail.model_validate(body).local_only is expected
    found = await client.get("/api/v1/search", params={"q": "chunk"})
    hits = models.SearchAnswer.model_validate(found.json())
    by_id = {h.id: h.local_only for h in hits.hits}
    assert by_id == {
        f"doc:{shared}": False, f"doc:{secret}": True, f"rec:{rec_shared}": False, f"rec:{rec_secret}": True,
    }
    datasets = models.DatasetsAnswer.model_validate((await client.get("/api/v1/datasets")).json())
    assert {d.name: d.local_only for d in datasets.datasets if d.name.endswith("_deals")} == {
        "open_deals": False, "vault_deals": True,
    }


async def test_review_answers_carry_the_mark(rig, db):  # noqa: F811
    """Review rows and details of a local-only group are marked, those of a shared group are not."""
    with rig.admin() as conn:
        add_review_policy(conn, "all-docs", "all", "all")
        conn.execute("UPDATE kh.groups SET local_only = true WHERE name = 'hr'")
        conn.execute("INSERT INTO kh.approvers (audience, email) VALUES ('all', 'pat@example.test')")
    hr = await rig.submit("hr-docs", "hr", b"hr body", title="HR plan")
    shared = await rig.submit("all-docs", "all", b"all body", title="All plan")
    client = rig.client(["hr", "all"], ["hr", "all"])
    listed = models.ReviewList.model_validate((await client.get("/api/v1/reviews")).json())
    assert {r.title: r.local_only for r in listed.items} == {"HR plan": True, "All plan": False}
    for pending, expected in ((hr, True), (shared, False)):
        body = (await client.get(f"/api/v1/reviews/{pending['revision_id']}")).json()
        assert models.ReviewDetail.model_validate(body).local_only is expected


async def test_reader_without_review_rights(client_in):
    """Scenario "Reader without review rights": 403 forbidden."""
    res = await client_in("local").get("/api/v1/reviews")
    assert res.status_code == 403 and res.json()["error"] == "forbidden"


async def test_administrator_link_only_for_administrators(client_in):
    """Scenario "Administrator link only for administrators": admin false and no admin_url."""
    body = (await client_in("local").get("/api/v1/me")).json()
    assert body["admin"] is False and body["admin_url"] is None


# --- MCP answers do not change ----------------------------------------------------------------------


async def test_mcp_answers_hold_no_local_only_key(read_stack):
    keys_stack = read_stack
    key = await keys_stack.create_key("all", ("search", "get_doc"))
    found = await keys_stack.mcp_call(key, "search", {"query": "chunk", "min_authority": "authoritative"})
    assert not found.is_error and found.data["hits"]
    assert "local_only" not in found.text
    doc = await keys_stack.mcp_call(key, "get_doc", {"id": keys_stack.doc("all")})
    assert not doc.is_error and "local_only" not in doc.text
