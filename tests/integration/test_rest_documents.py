"""REST v1: document detail, revisions, records and search (plan 115, 3.7, 3.9 and 3.10)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import pytest

from knowledge_hub.api import models
from knowledge_hub.app import build_app
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.embed.ollama import EmbeddingError
from tests.integration.conftest import LABELS, PUBLIC_URL, session_cookie, web_config
from tests.support.pg import FRESH_DB
from tests.support.seed import add_chunked_doc, add_chunked_record, add_doc, add_policy, add_record

pytestmark = pytest.mark.integration

T0 = datetime.now(UTC)  # a seeded revision is created now; later rows are placed after it


class DownEmbedder(FakeEmbedder):
    async def embed(self, texts):
        raise EmbeddingError("down")


@pytest.fixture
def db(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for name in ("all", "mgmt", "hr", "finance"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        for name in LABELS:
            conn.execute(
                "INSERT INTO kh.labels (name, description) VALUES (%s, '') ON CONFLICT DO NOTHING", (name,)
            )
        add_policy(conn, "wf-all", "all")
        conn.commit()
        yield conn
        conn.commit()


@pytest.fixture
async def client_for(web_settings, web_deps, db):
    """``client_for(groups, embedder=FakeEmbedder())``: a client of the app with an embedder."""
    clients: list[httpx.AsyncClient] = []

    def make(groups, embedder=None, opens_limiter=None) -> httpx.AsyncClient:
        deps, _ = web_deps(web_config(groups, (), False))
        deps.embedder = embedder or FakeEmbedder()
        if opens_limiter is not None:
            deps.opens_limiter = opens_limiter
        app = build_app(web_settings, deps)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=PUBLIC_URL, headers={"Cookie": session_cookie()}
        )
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()


def _decide(db, doc: str, number: int = 1, *, state: str = "published") -> None:
    """Mark a seeded revision as decided (a published or retired revision with an approver)."""
    db.execute("ALTER TABLE kh.document_revisions DISABLE TRIGGER document_revisions_immutable")
    db.execute(  # the seed leaves submitted_by_type empty; a real submission always sets it
        "UPDATE kh.document_revisions SET state = %s, decided_by = 'boss@example.test', decided_at = %s,"
        " submitted_by_type = 'claude_client' WHERE document_id = %s AND number = %s",
        (state, T0, doc, number),
    )
    db.execute("ALTER TABLE kh.document_revisions ENABLE TRIGGER document_revisions_immutable")


# --- detail -----------------------------------------------------------------------------------------


async def test_document_detail(client_for, db):
    old = add_doc(db, title="Old")
    doc = add_doc(db, title="Pricing", labels=["product:ember"], body="Secret body text", superseded_by=None)
    db.execute("UPDATE kh.documents SET supersedes = %s WHERE id = %s", ([f"doc:{old}"], doc))
    db.execute("UPDATE kh.documents SET superseded_by = %s WHERE id = %s", (doc, old))
    _decide(db, doc)
    _decide(db, old)
    db.commit()
    client = client_for(["all"])
    res = await client.get(f"/api/v1/documents/{doc}")
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    assert "Secret body text" not in res.text
    detail = models.DocumentDetail.model_validate(res.json())
    assert detail.id == f"doc:{doc}" and detail.title == "Pricing" and detail.labels == ["product:ember"]
    assert detail.url == f"{PUBLIC_URL}/doc/{doc}"
    assert detail.history_count == 1 and detail.superseded_by_title is None
    assert detail.rendition is None and detail.content_type == "text/markdown"
    assert detail.supersedes == [f"doc:{old}"]
    older = models.DocumentDetail.model_validate((await client.get(f"/api/v1/documents/{old}")).json())
    assert older.superseded_by == f"doc:{doc}" and older.superseded_by_title == "Pricing"


async def test_document_detail_is_not_charged_to_the_mcp_opens_budget(client_for, db):
    from knowledge_hub.ratelimit import RateLimiter

    doc = add_doc(db, title="Pricing")
    db.commit()
    client = client_for(["all"], opens_limiter=RateLimiter(1, 3600))
    for _ in range(2):
        assert (await client.get(f"/api/v1/documents/{doc}")).status_code == 200


async def test_hidden_document(client_for, db):
    secret = add_doc(db, audience="finance", title="Budget")
    db.commit()
    client = client_for(["all"])
    missing = await client.get(f"/api/v1/documents/{uuid.uuid4()}")
    hidden = await client.get(f"/api/v1/documents/{secret}")
    assert hidden.status_code == 404 and hidden.json() == {"error": "not_found", "message": "not found"}
    assert hidden.json() == missing.json() and "Budget" not in hidden.text
    for path in ("revisions",):
        res = await client.get(f"/api/v1/documents/{secret}/{path}")
        assert res.status_code == 404 and res.json() == hidden.json()


async def test_link_opened_by_a_non_member(client_for, db):
    doc = add_doc(db, audience="hr", title="Salaries")
    _decide(db, doc)
    db.commit()
    member = await client_for(["hr"]).get(f"/api/v1/documents/{doc}")
    assert member.status_code == 200
    outsider = client_for(["all", "mgmt"])
    gone = await outsider.get(f"/api/v1/documents/{uuid.uuid4()}")
    res = await outsider.get(f"/api/v1/documents/{doc}")
    assert res.status_code == 404 and res.json() == gone.json()
    assert (await outsider.get(f"/api/v1/documents/{doc}/revisions")).status_code == 404


async def test_ids_are_bare_uuids(client_for):
    client = client_for(["all"])
    for path in ("documents/doc:" + str(uuid.uuid4()), "documents/nope", "documents/nope/revisions",
                 "records/nope", "records/" + str(uuid.uuid4()).upper()):
        res = await client.get(f"/api/v1/{path}")
        assert res.status_code == 400, path
        assert res.json() == {"error": "bad_request", "message": "id: invalid"}


async def test_signed_out_is_401(web_client):
    client = web_client(["all"], signed_in=False)
    for path in (f"documents/{uuid.uuid4()}", f"documents/{uuid.uuid4()}/revisions",
                 f"records/{uuid.uuid4()}", "search?q=x"):
        assert (await client.get(f"/api/v1/{path}")).status_code == 401, path


# --- revisions --------------------------------------------------------------------------------------


async def test_revisions_after_a_move(client_for, db):
    doc = add_doc(db, audience="all", title="Policy")
    _decide(db, doc, 1, state="retired")
    db.execute(
        "INSERT INTO kh.audit_events (at, action, target) VALUES (%s, 'moved', %s)",
        (T0 + timedelta(days=1), f"doc:{doc}"),
    )
    cols = (
        "document_id, number, blob_key, sha256, size, content_type, title, supersedes, derived_from,"
        " authority, policy, digest, state, published_authority, decided_by, decided_at, created_at, summary,"
        " submitted_by_type"
    )
    blob, sha = db.execute(
        "SELECT blob_key, sha256 FROM kh.document_revisions WHERE document_id = %s AND number = 1", (doc,)
    ).fetchone()
    for number, state, day in ((2, "published", 2), (3, "pending", 3), (4, "rejected", 4)):
        when = T0 + timedelta(days=day)
        db.execute(
            f"INSERT INTO kh.document_revisions ({cols}) VALUES (%s, %s, %s, %s, 5, 'text/markdown', %s,"
            " '{}', '{}', 'authoritative', 'wf-all', 'abc', %s, 'authoritative', %s, %s, %s, 'note',"
            " 'claude_client')",
            (doc, number, blob, sha, f"T{number}", state,
             None if state == "pending" else "u:boss@example.test",
             None if state == "pending" else when, when),
        )
    db.execute(
        "UPDATE kh.documents SET published_revision = (SELECT id FROM kh.document_revisions"
        " WHERE document_id = %s AND number = 2) WHERE id = %s", (doc, doc),
    )
    db.commit()
    res = await client_for(["all"]).get(f"/api/v1/documents/{doc}/revisions")
    assert res.status_code == 200
    page = models.RevisionList.model_validate(res.json())
    # revision 1 predates the move, 3 is pending and 4 rejected: only revision 2 is shown
    assert [r.number for r in page.items] == [2]
    row = page.items[0]
    assert row.state == "published" and row.approved_by == "boss@example.test" and row.summary == "note"
    assert row.title == "T2" and row.url == f"{PUBLIC_URL}/doc/{doc}/v/2"
    detail = (await client_for(["all"]).get(f"/api/v1/documents/{doc}")).json()
    assert detail["history_count"] == 1


async def test_revisions_newest_first(client_for, db):
    doc = add_doc(db, title="Two")
    _decide(db, doc, 1, state="retired")
    cols = ("document_id, number, blob_key, sha256, size, content_type, title, supersedes, derived_from,"
            " authority, policy, digest, state, published_authority, decided_by, decided_at, created_at")
    db.execute(
        f"INSERT INTO kh.document_revisions ({cols}) VALUES (%s, 2, 'k2', 'abc', 5, 'text/markdown', 'Two',"
        " '{}', '{}', 'authoritative', 'wf-all', 'abc', 'published', 'authoritative', 'b', %s, %s)",
        (doc, T0 + timedelta(days=1), T0 + timedelta(days=1)),
    )
    db.commit()
    body = (await client_for(["all"]).get(f"/api/v1/documents/{doc}/revisions")).json()
    assert [r["number"] for r in body["items"]] == [2, 1]
    assert [r["state"] for r in body["items"]] == ["published", "retired"]


# --- records ----------------------------------------------------------------------------------------


async def test_record_view(client_for, db):
    rec = add_record(db, title="Meeting", labels=["topic:a"], source_url="https://m.example/1")
    hidden = add_record(db, title="Pay", audience="finance")
    db.commit()
    client = client_for(["all"])
    res = await client.get(f"/api/v1/records/{rec}")
    assert res.status_code == 200
    detail = models.RecordDetail.model_validate(res.json())
    assert detail.id == f"rec:{rec}" and detail.title == "Meeting" and detail.labels == ["topic:a"]
    assert detail.body == "excerpt" and detail.source_url == "https://m.example/1"
    gone = await client.get(f"/api/v1/records/{uuid.uuid4()}")
    res = await client.get(f"/api/v1/records/{hidden}")
    assert res.status_code == 404 and res.json() == gone.json() and "Pay" not in res.text


# --- search -----------------------------------------------------------------------------------------


async def test_search_hybrid_hits(client_for, db):
    doc = add_chunked_doc(db, "quarterly pricing policy", title="Pricing")
    rec = add_chunked_record(db, "quarterly pricing meeting", title="Pricing call")
    add_chunked_doc(db, "quarterly pricing salaries", title="Pay", audience="finance")
    db.commit()
    res = await client_for(["all"]).get("/api/v1/search", params={"q": "quarterly pricing"})
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    answer = models.SearchAnswer.model_validate(res.json())
    assert answer.mode == "hybrid" and answer.next_cursor is None
    by_id = {h.id: h for h in answer.hits}
    assert set(by_id) == {f"doc:{doc}", f"rec:{rec}"} and "Pay" not in res.text
    assert by_id[f"doc:{doc}"].url == f"{PUBLIC_URL}/doc/{doc}"
    assert by_id[f"rec:{rec}"].url is None
    assert by_id[f"doc:{doc}"].content_type == "text/markdown"


async def test_search_keyword_fallback_and_paging(client_for, db):
    for n in range(3):
        add_chunked_doc(db, f"harvest plan {n}", title=f"Plan {n}")
    db.commit()
    client = client_for(["all"], embedder=DownEmbedder())
    first = await client.get("/api/v1/search", params={"q": "harvest", "limit": 2})
    page = models.SearchAnswer.model_validate(first.json())
    assert page.mode == "keyword" and len(page.hits) == 2 and page.next_cursor
    second = models.SearchAnswer.model_validate(
        (await client.get(
            "/api/v1/search", params={"q": "harvest", "limit": 2, "cursor": page.next_cursor}
        )).json()
    )
    assert len(second.hits) == 1 and second.next_cursor is None
    assert not {h.id for h in page.hits} & {h.id for h in second.hits}


async def test_search_filters_and_errors(client_for, db):
    add_chunked_doc(db, "alpha beta", title="A", labels=["topic:a"])
    db.commit()
    client = client_for(["all"])
    hit = await client.get("/api/v1/search", params=[("q", "alpha"), ("labels", "topic:a")])
    assert len(hit.json()["hits"]) == 1
    miss = await client.get("/api/v1/search", params=[("q", "alpha"), ("labels", "product:ember")])
    assert miss.json()["hits"] == []
    for params, field in (
        ({}, "q"), ({"q": "x", "limit": "51"}, "limit"), ({"q": "x", "colour": "r"}, "colour"),
    ):
        res = await client.get("/api/v1/search", params=params)
        assert res.status_code == 400 and res.json()["message"].startswith(field), params
    bad = await client.get("/api/v1/search", params={"q": "alpha", "min_authority": "nonsense"})
    assert bad.status_code == 400 and bad.json()["error"] == "bad_request"
    foreign = await client.get("/api/v1/search", params={"q": "alpha", "cursor": "garbage"})
    assert foreign.status_code == 400


# --- the assessment beside a converted text (plan 163, 3.11) ---


def _converted(db, title: str, text: str, *, reason: str | None = "no_header") -> str:
    """A converted document; its assessment has one finding, or is clear when ``reason`` is null."""
    from tests.integration.test_search_assessment import check, chunk, converted, finding

    checks = (
        [check("table_header", "uncertain", finding(reason, 1, [50.0, 100.0, 300.0, 200.0]))]
        if reason
        else [check("table_header", "pass")]
    )
    doc, _ = converted(db, title, [chunk(1, text, heading="Rates")], checks=checks,
                       outcome="uncertain" if reason else "clear")
    db.commit()
    return doc


async def test_detail_search_and_list_carry_the_assessment(client_for, db):
    doc = _converted(db, "Scanned rates", "| Code | Rate |\n| - | - |\n| heron | 3 |")
    clear = _converted(db, "Clean rates", "| Code | Rate |\n| - | - |\n| egret | 4 |", reason=None)
    authored = add_chunked_doc(db, "authored heron note", title="Authored")
    for one in (doc, clear, authored):
        _decide(db, one)
    db.commit()
    client = client_for(["all"])
    res = await client.get(f"/api/v1/documents/{doc}")
    assert res.status_code == 200, res.text
    detail = models.DocumentDetail.model_validate(res.json())
    assert (detail.assessment, detail.assessment_reasons) == ("uncertain", ["header_unknown", "no_header"])
    assert detail.recognition == "native" and detail.form_uncertain is None
    plain = models.DocumentDetail.model_validate((await client.get(f"/api/v1/documents/{authored}")).json())
    assert plain.assessment is None and plain.assessment_reasons is None and plain.provisional is None
    hits = models.SearchAnswer.model_validate(
        (await client.get("/api/v1/search", params={"q": "heron"})).json()
    ).hits
    by_id = {h.id: h for h in hits}
    shown = by_id[f"doc:{doc}"]
    assert shown.assessment == "uncertain" and shown.recognition == "native"
    assert shown.assessment_reasons == ["header_unknown", "no_header"]
    assert by_id[f"doc:{authored}"].assessment is None and by_id[f"doc:{authored}"].provisional is None
    page = models.DocumentPage.model_validate((await client.get("/api/v1/documents")).json())
    rows = {r.id: r for r in page.items}
    assert rows[f"doc:{doc}"].assessment == "uncertain" and rows[f"doc:{doc}"].recognition == "native"
    assert rows[f"doc:{doc}"].assessment_reasons == ["header_unknown", "no_header"]
    assert rows[f"doc:{clear}"].assessment == "clear" and rows[f"doc:{clear}"].assessment_reasons == []
    assert rows[f"doc:{authored}"].assessment is None and rows[f"doc:{authored}"].provisional is None


async def test_detail_carries_the_findings_with_page_and_box(client_for, db):
    """Plan 163, 3.11: the open findings of the shown text, each with check, reason, page and box; a resolved
    one is no finding, one without a place is a finding of the whole document, authored text has none."""
    from tests.integration.test_search_assessment import check, chunk, converted, finding

    box = [50.0, 100.0, 300.0, 200.0]
    checks = [
        check(
            "table_header", "uncertain", finding("no_header", 1, box),
            {**finding("gone", 2, box), "resolved": True},
        ),
        check("control_state", "failed", finding("control_differs", 3)),
        check("derived_doubt", "uncertain", reason="doubt_without_place"),
        check("text_agreement", "pass", finding("never_shown", 1, box)),
        check("heading_scope", "not_run", reason="no_source"),
    ]
    doc, _ = converted(db, "Scanned rates", [chunk(1, "| a |\n| - |\n| 1 |")], checks=checks)
    clear, _ = converted(
        db, "Clean rates", [chunk(1, "| a |\n| - |\n| 2 |")], checks=[check("table_header", "pass")],
        outcome="clear",
    )
    authored = add_chunked_doc(db, "authored note", title="Authored")
    for one in (doc, clear, authored):
        _decide(db, one)
    db.commit()
    client = client_for(["all"])

    async def detail(key: str) -> models.DocumentDetail:
        res = await client.get(f"/api/v1/documents/{key}")
        assert res.status_code == 200, res.text
        return models.DocumentDetail.model_validate(res.json())

    shown = await detail(doc)
    assert [f.model_dump() for f in shown.findings or []] == [
        {"check": "table_header", "reason": "no_header", "page": 1, "box": box},
        {"check": "control_state", "reason": "control_differs", "page": 3, "box": None},
        {"check": "derived_doubt", "reason": "doubt_without_place", "page": None, "box": None},
    ]
    assert (await detail(clear)).findings == []
    assert (await detail(authored)).findings is None
