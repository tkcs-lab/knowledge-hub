"""REST v1: the session routes' neighbours /me, /ui/config, /facets and /documents (plan 115, 3.7)."""

from __future__ import annotations

import statistics
import time
import uuid
from datetime import UTC, date, datetime, timedelta

import httpx
import psycopg
import pytest
from starlette.requests import Request
from starlette.routing import Route

from knowledge_hub.api import models
from knowledge_hub.app import build_app
from knowledge_hub.usage import UsageEvent
from knowledge_hub.web.guard import rest_guard
from tests.integration.conftest import ADMIN_URL, LABELS, PUBLIC_URL, session_cookie, web_config
from tests.support.pg import FRESH_DB
from tests.support.seed import add_doc, add_policy

pytestmark = pytest.mark.integration

EPOCH = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
SORTS = ("updated_desc", "updated_asc", "title_asc", "title_desc", "review_by_asc")


@pytest.fixture
def db(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for name in ("all", "mgmt", "hr", "finance"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        for name in LABELS:
            conn.execute(
                "INSERT INTO kh.labels (name, description) VALUES (%s, '') ON CONFLICT DO NOTHING", (name,)
            )
        conn.commit()
        yield conn
        conn.commit()


async def _get(client, path, **params):
    return await client.get(path, params=params)


def _ids(body):
    return [i["uuid"] for i in body["items"]]


# --- sign-in, headers, errors -----------------------------------------------------------------------


async def test_signed_out_is_401(web_client):
    client = web_client(["all"], signed_in=False)
    for path in ("/api/v1/me", "/api/v1/facets", "/api/v1/documents"):
        res = await client.get(path)
        assert res.status_code == 401, path
        assert res.json()["error"] == "unauthorized"
        assert res.headers["cache-control"] == "no-store"


async def test_oauth_token_refused(web_client):
    client = web_client(["all"])
    for path in ("/api/v1/me", "/api/v1/documents", "/api/v1/ui/config"):
        res = await client.get(path, headers={"Authorization": "Bearer kha_whatever"})
        assert res.status_code == 401, path
        assert res.json()["error"] == "unauthorized"
    bare = web_client(["all"], signed_in=False)
    res = await bare.get("/api/v1/documents", headers={"Authorization": "Bearer kha_whatever"})
    assert res.status_code == 401


async def test_person_without_group_is_signed_out(web_client):
    client = web_client([])
    assert (await client.get("/api/v1/me")).status_code == 401


async def test_ui_config_needs_no_sign_in(web_client):
    client = web_client(["all"], signed_in=False)
    res = await client.get("/api/v1/ui/config")
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    models.UiConfigAnswer.model_validate(res.json())
    assert [f["prefix"] for f in res.json()["facets"]] == ["product:", "secret:"]


async def test_unknown_parameter_and_bad_values_are_400(web_client):
    client = web_client(["all"])
    for params, field in (
        ({"colour": "red"}, "colour"),
        ({"limit": "0"}, "limit"),
        ({"limit": "101"}, "limit"),
        ({"sort": "random"}, "sort"),
        ({"stale": "maybe"}, "stale"),
        ({"q_title": "x" * 101}, "q_title"),
        ({"updated_after": "yesterday"}, "updated_after"),
    ):
        res = await client.get("/api/v1/documents", params=params)
        assert res.status_code == 400, params
        body = res.json()
        assert body["error"] == "bad_request" and body["message"].startswith(field), params


async def test_rate_limit_is_429(web_settings, web_deps, db):
    from httpx import ASGITransport, AsyncClient

    from knowledge_hub.app import build_app
    from knowledge_hub.ratelimit import RateLimiter
    from tests.integration.conftest import web_config

    deps, _ = web_deps(web_config(["all"], (), False))
    deps.ratelimiter = RateLimiter(2)
    app = build_app(web_settings, deps)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url=PUBLIC_URL, headers={"Cookie": session_cookie()}
    ) as client:
        codes = [(await client.get("/api/v1/me")).status_code for _ in range(4)]
    assert codes[:2] == [200, 200] and codes[2] == 429


# --- /me --------------------------------------------------------------------------------------------


async def test_me_answer(web_client):
    client = web_client(["all", "mgmt"], approver_groups=["mgmt"])
    res = await client.get("/api/v1/me")
    assert res.status_code == 200
    body = res.json()
    me = models.Me.model_validate(body)
    assert me.email == "pat@example.test"
    assert me.groups == ["all", "mgmt"] and me.approver_groups == ["mgmt"]
    assert me.admin is False and me.admin_url is None
    assert len(me.csrf) == 64
    assert me.datasets == []
    assert datetime.fromisoformat(me.session_expires_at.replace("Z", "+00:00")) > datetime.now(UTC)


async def test_admin_link_only_for_admins(web_client):
    admin = (await web_client(["all"], admin=True).get("/api/v1/me")).json()
    assert admin["admin"] is True and admin["admin_url"] == ADMIN_URL
    reader = (await web_client(["all"]).get("/api/v1/me")).json()
    assert reader["admin"] is False and reader["admin_url"] is None
    only_admin = await web_client([], admin=True).get("/api/v1/me")  # no group, but an administrator
    assert only_admin.status_code == 200 and only_admin.json()["groups"] == []


# --- the list ---------------------------------------------------------------------------------------


async def test_hidden_document(web_client, db):
    mine = add_doc(db, audience="all", title="Visible")
    secret = add_doc(db, audience="finance", title="Budget")
    db.commit()
    res = await web_client(["all"]).get("/api/v1/documents")
    assert res.status_code == 200
    assert _ids(res.json()) == [mine]
    assert secret not in res.text and "Budget" not in res.text
    both = await web_client(["all", "finance"]).get("/api/v1/documents")
    assert set(_ids(both.json())) == {mine, secret}
    assert (await web_client(["mgmt"]).get("/api/v1/documents")).json()["items"] == []


async def test_row_fields_validate_against_the_model(web_client, db):
    doc = add_doc(
        db, title="Pricing", labels=["product:ember", "topic:a"], source="drive", source_ref="ref-1",
        source_url="https://s.example/1", review_by=date(2027, 5, 6), stale=True, authority="reference",
    )
    add_doc(db, title="Draft", state="draft")
    db.commit()
    res = await web_client(["all"]).get("/api/v1/documents")
    page = models.DocumentPage.model_validate(res.json())
    assert [r.uuid for r in page.items] == [doc]
    row = page.items[0]
    assert row.id == f"doc:{doc}" and row.group == "all" and row.state == "published"
    assert row.labels == ["product:ember", "topic:a"] and row.authority == "reference"
    assert row.stale is True and row.review_by == "2027-05-06"
    assert (row.source, row.source_ref, row.source_url) == ("drive", "ref-1", "https://s.example/1")
    assert row.content_type == "text/markdown" and row.revision == 1 and row.extraction is None
    assert row.superseded_by is None and row.url == f"{PUBLIC_URL}/doc/{doc}"
    assert page.next_cursor is None


async def test_archived_labels_are_not_shown(web_client, db):
    add_doc(db, labels=["product:ember", "topic:a"])
    db.commit()
    client = web_client(["all"])
    body = (await client.get("/api/v1/documents")).json()
    assert body["items"][0]["labels"] == ["product:ember", "topic:a"]


async def test_prefix_filter_does_not_match_archived_labels(web_settings, web_deps, db):
    """A prefix-only filter must not reveal that a readable document carries an archived label."""
    add_doc(db, title="Only", labels=["secret:plan"])
    both = add_doc(db, title="Both", labels=["secret:plan", "product:ember"])
    db.commit()
    config = web_config(["all"], (), False).model_copy(update={"archived_labels": ["secret:plan"]})
    deps, _ = web_deps(config)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=build_app(web_settings, deps)),
        base_url=PUBLIC_URL,
        headers={"Cookie": session_cookie()},
    ) as client:
        res = await client.get("/api/v1/documents", params={"prefix": "secret:"})
        assert res.status_code == 200, res.text
        assert res.json()["items"] == []
        res = await client.get("/api/v1/documents", params={"prefix": "product:"})
        assert set(_ids(res.json())) == {both}


async def test_superseded_hidden(web_client, db):
    new = add_doc(db, title="New")
    old = add_doc(db, title="Old", superseded_by=new)
    db.commit()
    client = web_client(["all"])
    assert _ids((await client.get("/api/v1/documents")).json()) == [new]
    shown = (await client.get("/api/v1/documents", params={"include_superseded": "true"})).json()
    assert set(_ids(shown)) == {new, old}
    by_id = {r["uuid"]: r for r in shown["items"]}
    assert by_id[old]["superseded_by"] == f"doc:{new}"
    facets = (await client.get("/api/v1/facets")).json()
    assert sum(g["count"] for g in facets["groups"]) == 1


async def test_filters(web_client, db):
    a = add_doc(db, title="Alpha", labels=["product:ember", "topic:a"], source="drive",
                authority="reference", stale=True, source_ref="REF-A_1",
                updated_at=EPOCH - timedelta(days=10))
    b = add_doc(db, title="Beta", labels=["product:flint"], source="wiki", authority="authoritative",
                updated_at=EPOCH - timedelta(days=5))
    c = add_doc(db, title="Gamma 100%", labels=["topic:a"], source="wiki", audience="mgmt",
                authority="reference", updated_at=EPOCH)
    db.commit()
    client = web_client(["all", "mgmt"])

    async def ids(**params):
        res = await client.get("/api/v1/documents", params=params)
        assert res.status_code == 200, res.text
        return set(_ids(res.json()))

    assert await ids() == {a, b, c}
    assert await ids(labels=["topic:a"]) == {a, c}
    assert await ids(labels=["topic:a", "product:ember"]) == {a}  # all must match
    assert await ids(prefix="product:", label="flint") == {b}
    assert await ids(prefix="product:") == {a, b}
    assert await ids(source="wiki") == {b, c}
    assert await ids(group="mgmt") == {c}
    assert await ids(authority=["reference"]) == {a, c}
    assert await ids(authority=["reference", "authoritative"]) == {a, b, c}
    assert await ids(stale="true") == {a}
    assert await ids(stale="false") == {b, c}
    assert await ids(q_title="ALP") == {a}
    assert await ids(q_title="ref-a_1") == {a}  # source_ref too, `_` is not a wildcard
    assert await ids(q_title="a_1") == {a}
    assert await ids(q_title="r_f") == set()
    assert await ids(q_title="100%") == {c}
    assert await ids(q_title="%") == {c}
    day = lambda d: (EPOCH - timedelta(days=d)).date().isoformat()  # noqa: E731
    assert await ids(updated_after=day(5)) == {b, c}
    assert await ids(updated_before=day(5)) == {a, b}  # the day itself is included
    assert await ids(updated_after=day(9), updated_before=day(1)) == {b}


async def test_every_sort(web_client, db):
    specs = [
        ("Delta", EPOCH - timedelta(days=1), date(2027, 3, 1)),
        ("alpha", EPOCH - timedelta(days=4), None),
        ("Charlie", EPOCH - timedelta(days=2), date(2027, 1, 1)),
        ("bravo", EPOCH - timedelta(days=2), date(2027, 2, 1)),  # ties with Charlie on updated_at
        ("Echo", EPOCH - timedelta(days=3), None),
    ]
    docs = {}
    for title, when, review in specs:
        docs[add_doc(db, title=title, updated_at=when, review_by=review)] = (title, when, review)
    db.commit()
    client = web_client(["all"])

    def expect(sort):
        items = list(docs.items())
        if sort == "updated_desc":
            return [i for i, _ in sorted(items, key=lambda kv: (-kv[1][1].timestamp(), kv[0]))]
        if sort == "updated_asc":
            return [i for i, _ in sorted(items, key=lambda kv: (kv[1][1], kv[0]))]
        if sort == "title_asc":
            return [i for i, _ in sorted(items, key=lambda kv: (kv[1][0].lower(), kv[0]))]
        if sort == "title_desc":
            first = sorted(items, key=lambda kv: kv[0])
            return [i for i, _ in sorted(first, key=lambda kv: kv[1][0].lower(), reverse=True)]
        return [i for i, _ in sorted(items, key=lambda kv: (kv[1][2] is None, kv[1][2] or date.min, kv[0]))]

    for sort in SORTS:
        res = await client.get("/api/v1/documents", params={"sort": sort})
        assert res.status_code == 200, res.text
        assert _ids(res.json()) == expect(sort), sort
    assert _ids((await client.get("/api/v1/documents")).json()) == expect("updated_desc")


async def test_paging_through_120_documents(web_client, db):
    docs = {}
    for n in range(120):
        when = EPOCH - timedelta(hours=n // 7)  # groups of seven share updated_at: the uuid breaks ties
        review = None if n % 5 == 0 else date(2027, 1, 1) + timedelta(days=n % 9)
        docs[add_doc(db, title=f"{'Ab'[n % 2]}doc{n:03d}", updated_at=when, review_by=review)] = n
    db.commit()
    client = web_client(["all"])
    for sort in SORTS:
        whole, cursor, pages = [], None, 0
        while True:
            params = {"sort": sort, "limit": 25}
            if cursor:
                params["cursor"] = cursor
            res = await client.get("/api/v1/documents", params=params)
            assert res.status_code == 200, res.text
            body = res.json()
            whole += _ids(body)
            pages += 1
            cursor = body["next_cursor"]
            if cursor is None:
                break
            assert pages < 10
        assert pages == 5 and len(whole) == 120 and set(whole) == set(docs), sort
        assert len(set(whole)) == 120
        full = (await client.get("/api/v1/documents", params={"sort": sort, "limit": 100})).json()
        rest = (await client.get("/api/v1/documents", params={"sort": sort, "limit": 100,
                                                              "cursor": full["next_cursor"]})).json()
        assert whole == _ids(full) + _ids(rest), sort


async def test_cursor_is_bound(web_client, db):
    for n in range(6):
        add_doc(db, title=f"Doc{n}", labels=["topic:a"] if n % 2 else [])
    db.commit()
    client = web_client(["all"])
    first = (await client.get("/api/v1/documents", params={"limit": 2})).json()
    token = first["next_cursor"]
    assert token

    async def code(**params):
        res = await client.get("/api/v1/documents", params={"limit": 2, **params})
        return res.status_code, res.json()

    assert (await code(cursor=token))[0] == 200
    status, body = await code(cursor=token, sort="title_asc")
    assert (status, body["error"], body["message"]) == (400, "bad_request", "cursor: invalid")
    assert (await code(cursor=token, labels=["topic:a"]))[0] == 400
    assert (await code(cursor=token + "x"))[0] == 400
    assert (await code(cursor="garbage"))[0] == 400
    # another person's cursor
    other = web_client(["all"])
    other.headers["Cookie"] = session_cookie("boss@example.test")
    res = await other.get("/api/v1/documents", params={"limit": 2, "cursor": token})
    assert res.status_code == 400 and res.json()["message"] == "cursor: invalid"


# --- facets -----------------------------------------------------------------------------------------


async def test_facets_answer_and_sources(web_client, db):
    for _ in range(3):
        add_doc(db, labels=["product:ember"], source="drive", authority="reference")
    add_doc(db, labels=["product:flint", "product:ember"], source="wiki", authority="authoritative")
    add_doc(db, labels=["topic:a"], source="wiki", audience="mgmt")
    db.commit()
    res = await web_client(["all", "mgmt"]).get("/api/v1/facets")
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    body = res.json()
    models.FacetsAnswer.model_validate(body)
    assert body["facets"][0] == {
        "prefix": "product:", "title": "Products",
        "values": [{"label": "ember", "count": 4}, {"label": "flint", "count": 1}],
    }
    assert body["facets"][1] == {"prefix": "secret:", "title": "Secret", "values": []}
    assert body["sources"] == [{"source": "drive", "count": 3}, {"source": "wiki", "count": 2}]
    assert body["groups"] == [{"group": "all", "count": 4}, {"group": "mgmt", "count": 1}]
    by_name = {a["name"]: a for a in body["authority"]}
    assert by_name["reference"]["count"] == 3 and by_name["authoritative"]["count"] == 2
    ranks = [a["rank"] for a in body["authority"]]
    assert ranks == sorted(ranks, reverse=True)


async def test_facet_counts_leak_nothing(web_client, db):
    add_doc(db, audience="all", labels=["product:ember"], source="drive", authority="reference")
    for _ in range(4):
        add_doc(db, audience="finance", labels=["secret:plan", "product:ember"], source="vault",
                authority="authoritative")
    add_doc(db, audience="finance", labels=["product:flint"], source="drive", state="draft")
    db.commit()
    res = await web_client(["all"]).get("/api/v1/facets")
    body = res.json()
    assert body["facets"][0]["values"] == [{"label": "ember", "count": 1}]
    assert body["facets"][1]["values"] == []
    assert body["sources"] == [{"source": "drive", "count": 1}]
    assert body["groups"] == [{"group": "all", "count": 1}]
    assert sum(a["count"] for a in body["authority"]) == 1
    for secret in ("vault", "finance", "plan", "flint"):
        assert secret not in res.text
    wide = (await web_client(["all", "finance"]).get("/api/v1/facets")).json()
    assert wide["facets"][0]["values"] == [{"label": "ember", "count": 5}]
    assert {s["source"] for s in wide["sources"]} == {"drive", "vault"}


# --- usage events -----------------------------------------------------------------------------------


async def test_usage_events_written_after_the_handler(web_settings, web_deps, db):
    from httpx import ASGITransport, AsyncClient
    from starlette.applications import Starlette

    from tests.integration.conftest import web_config

    doc = add_doc(db, title="Read me")
    db.commit()
    deps, web = web_deps(web_config(["all"], (), False))

    async def opened(call, request: Request, user):
        call.events.append(UsageEvent.opened(f"doc:{doc}"))
        return {"ok": True}

    async def failing(call, request: Request, user):
        call.events.append(UsageEvent.opened(f"doc:{doc}"))
        raise RuntimeError("boom")

    app = Starlette(
        routes=[
            Route("/api/v1/_opened", rest_guard(web, deps, "/api/v1/_opened", opened)),
            Route("/api/v1/_failing", rest_guard(web, deps, "/api/v1/_failing", failing)),
        ]
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url=PUBLIC_URL, headers={"Cookie": session_cookie()}
    ) as client:
        res = await client.get("/api/v1/_opened")
        assert res.status_code == 200 and res.json() == {"ok": True}
        res = await client.get("/api/v1/_failing")
        assert res.status_code == 500
        body = res.json()
        assert body["error"] == "internal" and uuid.UUID(body["ref"])
        assert body["message"] == f"internal error (ref {body['ref']})"
    rows = db.execute("SELECT kind, owner_keys, audiences FROM kh.usage_events").fetchall()
    assert rows == [("open", [f"doc:{doc}"], ["all"])]  # the failed call wrote nothing


# --- performance (slow) -----------------------------------------------------------------------------


def _bulk(db, n=10_000):
    add_policy(db, "wf-all", "all")
    db.execute(
        "INSERT INTO kh.documents (doc_key, audience, title, labels, review_by, authority, source,"
        " source_ref, state, policy, updated_at)"
        " SELECT 'k' || g, 'all', 'Doc ' || g,"
        " ARRAY[(ARRAY['product:ember','product:flint'])[1 + g %% 2], 'topic:a'],"
        " date '2027-01-01' + (g %% 300), (ARRAY['authoritative','reference','unverified'])[1 + g %% 3],"
        " (ARRAY['drive','wiki','mail'])[1 + g %% 3], 'r' || g, 'published', 'wf-all',"
        " timestamptz '2026-01-01' + g * interval '1 minute' FROM generate_series(1, %s) g",
        (n,),
    )
    db.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, sha256, size, content_type,"
        " title, labels, supersedes, derived_from, authority, policy, digest, state, published_authority)"
        " SELECT id, 1, 'docs/' || id, 'x', 1, 'text/markdown', title, labels, '{}', '{}', authority,"
        " policy, 'd', 'published', authority FROM kh.documents"
    )
    db.execute(
        "UPDATE kh.documents d SET published_revision = r.id FROM kh.document_revisions r"
        " WHERE r.document_id = d.id"
    )
    db.execute("ANALYZE kh.documents")
    db.commit()


async def _p95(client, path, params, calls=50):
    assert (await client.get(path, params=params)).status_code == 200  # warm-up
    times = []
    for _ in range(calls):
        start = time.perf_counter()
        res = await client.get(path, params=params)
        times.append(time.perf_counter() - start)
        assert res.status_code == 200
    return statistics.quantiles(times, n=20)[18]


@pytest.mark.slow
async def test_document_list_p95(web_client, db):
    _bulk(db)
    client = web_client(["all"])
    for params in ({}, {"labels": ["product:ember"]}, {"sort": "title_asc"}):
        assert await _p95(client, "/api/v1/documents", params) < 0.3, params


@pytest.mark.slow
async def test_facets_p95(web_client, db):
    _bulk(db)
    client = web_client(["all"])
    assert await _p95(client, "/api/v1/facets", {}) < 0.3
