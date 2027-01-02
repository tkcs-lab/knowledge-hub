"""REST v1 confidentiality marks and filter (plan 151, 3.5).

``pat`` holds ``all`` (shared) and ``hr`` (local-only, marked in ``kh.yaml`` unless a test says otherwise).
The local app serves both groups; the public app withholds ``hr``.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import uuid

import httpx
import psycopg
import pytest

from knowledge_hub.api import models
from knowledge_hub.app import build_app
from knowledge_hub.datasets.model import Column
from knowledge_hub.directory.model import Membership
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.mcp.server import Deps
from tests.integration.conftest import EVERY_GROUP, PUBLIC_URL, ensure_groups, session_cookie, web_config
from tests.integration.test_rest_documents import _decide
from tests.integration.test_rest_reviews import (
    add_policy as add_review_policy,
)
from tests.integration.test_rest_reviews import rig  # noqa: F401  (fixture)
from tests.integration.test_search_assessment import BOX, check, finding
from tests.integration.test_stage_tables import add_assessment, add_recognition, add_rendition
from tests.support.bearer import TestBearerResolver
from tests.support.blobs import SEEDED_BODIES, MemoryBlobStore
from tests.support.datasets import make_dataset
from tests.support.pg import FRESH_DB
from tests.support.principals import alice_all, dave_none
from tests.support.processed import add_processed_doc, add_ready_build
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
        client.membership = deps.web.membership  # a test swaps ``.m`` to change the person's groups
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


# --- a candidate is invisible to readers (plan 163, p35, 3.9 and 3.11) ------------------------------------
#
# A candidate is the enhanced rendition of a document or a native replacement that is held; neither is the
# document's active text. Every case runs for both kinds. The answers of every route are compared, byte for
# byte, with the answers given before the candidate existed, and searched for every mark of the candidate.

KINDS = ("enhanced", "native")
SECRET = "candidate zebra secret"
CANDIDATE_REASON = "candidate_only_reason"
ACTIVE_REASON = "active_reason"


def seed_active(db, *, audience: str = "all") -> tuple[str, str]:
    """A published converted document with its active text, an assessment with one finding and a blob for
    its original. Returns ``(document, active rendition)``."""
    doc, active = add_processed_doc(
        db, audience=audience, title="Rates scan", markdown="Active reading", chunk_text="active lynx text"
    )
    sha = db.execute("SELECT sha256 FROM kh.renditions WHERE id = %s", (active,)).fetchone()[0]
    SEEDED_BODIES[f"docs/{doc}/rev1/{sha}"] = b"%PDF-1.7 original bytes " + doc.encode()
    _decide(db, doc)
    db.execute(  # a section read takes the chunks of the published revision
        "UPDATE kh.chunks SET revision_id = (SELECT published_revision FROM kh.documents WHERE id = %s)"
        " WHERE document_id = %s", (doc, doc),
    )
    assess(db, active, [check("table_header", "uncertain", finding(ACTIVE_REASON, 1, BOX))], "uncertain")
    db.commit()
    return doc, active


def assess(db, rendition: str, checks: list, outcome: str) -> None:
    from tests.integration.test_search_assessment import assess as write

    write(db, rendition, checks, outcome)


def add_candidate(db, doc: str, active: str, kind: str) -> dict[str, str]:
    """A passed rendition of the same original that is not active, with its Markdown, an assessment that has
    a finding of its own and a ready build of one staged row. ``kind`` is the recognition: ``enhanced``, or
    ``native`` for a held replacement of the native text."""
    original = db.execute("SELECT sha256 FROM kh.renditions WHERE id = %s", (active,)).fetchone()[0]
    rec = add_recognition(db, doc, original, kind=kind, fingerprint=f"fp-{kind}", attempt_no=1)
    md = SECRET.encode()
    key = f"derived/{doc}/candidate-{kind}.md"
    SEEDED_BODIES[key] = md
    artifacts = {"markdown": {"key": key, "sha256": hashlib.sha256(md).hexdigest()},
                 "chunks": {"key": f"{key}.json", "sha256": "c" * 64}}
    rendition = add_rendition(db, doc, original, rec, artifacts=json.dumps(artifacts))
    assessment = add_assessment(
        db, rendition, outcome="uncertain",
        checks=json.dumps([check("table_header", "uncertain", finding(CANDIDATE_REASON, 2, BOX))]),
    )
    build = add_ready_build(db, doc, rendition, texts=(SECRET,))
    db.commit()
    return {"rendition": rendition, "recognition": rec, "assessment": assessment, "build": build}


HEADERS = ("etag", "cache-control", "content-disposition", "content-type", "content-length", "vary")


def routes(doc: str) -> list[str]:
    base = f"/api/v1/documents/{doc}"
    return [
        "/api/v1/documents", "/api/v1/documents?limit=1", base, f"{base}/revisions", f"{base}/content",
        f"{base}/content?revision=1", f"{base}/original", f"{base}/original?revision=1", "/api/v1/facets",
        "/api/v1/search?q=zebra", "/api/v1/search?q=lynx", "/api/v1/search?q=active+reading+rates",
        "/api/v1/search?q=candidate", "/api/v1/search?q=secret&limit=50",
    ]


async def sweep(client, doc: str) -> dict[str, tuple]:
    """Status, body and the headers that decide caching and download of every reader route."""
    out: dict[str, tuple] = {}
    for path in routes(doc):
        res = await client.get(path)
        out[path] = (res.status_code, res.content, {h: res.headers.get(h) for h in HEADERS})
    tag = out[f"/api/v1/documents/{doc}/original"][2]["etag"]
    if tag:  # a conditional request gets the same answer with or without a candidate
        again = await client.get(f"/api/v1/documents/{doc}/original", headers={"If-None-Match": tag})
        out["conditional"] = (again.status_code, again.content, {h: again.headers.get(h) for h in HEADERS})
    return out


def marks(c: dict[str, str]) -> list[str]:
    return [SECRET, "zebra secret", CANDIDATE_REASON, *(v for v in c.values() if v)]


def assert_no_sign(answers: dict[str, tuple], c: dict[str, str]) -> None:
    for path, (_, body, headers) in answers.items():
        text = body.decode("utf-8", errors="replace") + json.dumps(headers)
        for mark in marks(c):
            assert mark not in text, (path, mark)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("zone", ["local", "public"])
async def test_a_reader_gets_no_sign_of_a_candidate_on_any_route(client_in, db, kind, zone):
    """Search, detail, list, counts, history, content, downloads, citation and caching headers are the
    answers of the world without the candidate; the candidate's findings are not the document's."""
    doc, active = seed_active(db)
    client = client_in(zone)
    before = await sweep(client, doc)
    assert before[f"/api/v1/documents/{doc}"][0] == 200
    assert before[f"/api/v1/documents/{doc}/original"][0] == 200
    c = add_candidate(db, doc, active, kind)
    after = await sweep(client, doc)
    assert after == before
    assert_no_sign(after, c)
    found = models.SearchAnswer.model_validate(json.loads(after["/api/v1/search?q=lynx"][1]))
    assert [h.id for h in found.hits] == [f"doc:{doc}"] and found.hits[0].citation
    zebra = json.loads(after["/api/v1/search?q=zebra"][1])["hits"]  # the vector half always answers
    assert all(h["id"] == f"doc:{doc}" and "zebra" not in json.dumps(h) for h in zebra)
    detail = models.DocumentDetail.model_validate(json.loads(after[f"/api/v1/documents/{doc}"][1]))
    assert [f.reason for f in detail.findings or []] == [ACTIVE_REASON]  # the active text's own
    assert (detail.history_count, detail.recognition) == (1, "native")
    assert detail.rendition is not None and detail.rendition.id == active
    facets = json.loads(after["/api/v1/facets"][1])
    assert facets == json.loads(before["/api/v1/facets"][1])


@pytest.mark.parametrize("kind", KINDS)
async def test_a_reader_of_the_public_instance_gets_nothing_of_a_local_only_document(client_in, db, kind):
    """The document's group is local-only: the public instance answers as for a missing document, with or
    without a candidate; the local instance shows the active text and still no candidate."""
    doc, active = seed_active(db, audience="hr")
    c = add_candidate(db, doc, active, kind)
    public = await sweep(client_in("public"), doc)
    gone = str(uuid.uuid4())
    missing = await sweep(client_in("public"), gone)
    for path, (status, body, _) in public.items():
        if "/search" in path or path.endswith(("/documents", "limit=1", "/facets")):
            assert status == 200 and doc not in body.decode() and b"lynx" not in body, path
        else:
            assert status == 404, path
    assert json.loads(public["/api/v1/search?q=lynx"][1])["hits"] == []
    assert json.loads(public["/api/v1/documents"][1])["items"] == []
    for tail in ("", "/revisions", "/content", "/original"):  # a hidden document answers as a missing one
        assert public[f"/api/v1/documents/{doc}{tail}"][1] == missing[f"/api/v1/documents/{gone}{tail}"][1]
    assert_no_sign(public, c)
    assert_no_sign(missing, c)
    local = await sweep(client_in("local"), doc)
    assert local[f"/api/v1/documents/{doc}/content"][0] == 200
    assert_no_sign(local, c)
    assert json.loads(local[f"/api/v1/documents/{doc}"][1])["local_only"] is True


@pytest.mark.parametrize("kind", KINDS)
async def test_a_person_who_loses_the_group_between_two_requests_gets_nothing(client_in, db, kind):
    """One session, two requests: the same cookie reads the document, then the person's group is gone and
    search, detail, citation, content and download answer as for a stranger. The candidate never shows."""
    doc, active = seed_active(db, audience="hr")
    c = add_candidate(db, doc, active, kind)
    client = client_in("local")
    first = await sweep(client, doc)
    hit = json.loads(first["/api/v1/search?q=lynx"][1])["hits"][0]
    assert first[f"/api/v1/documents/{doc}/content"][0] == 200 and hit["citation"]
    assert first[f"/api/v1/documents/{doc}/original"][0] == 200
    client.membership.m = Membership.from_config(web_config(["all"], (), False))
    second = await sweep(client, doc)
    for path, (status, body, _) in second.items():
        if "/search" in path or path.endswith(("/documents", "limit=1", "/facets")):
            assert status == 200 and doc not in body.decode() and b"lynx" not in body, path
        else:
            assert status == 404, path
    assert json.loads(second["/api/v1/search?q=lynx"][1])["hits"] == []
    assert hit["citation"] not in b"".join(v[1] for v in second.values()).decode()
    assert_no_sign(first, c)
    assert_no_sign(second, c)


@pytest.fixture
def deps(app_settings, kh_config, app_pool, indexer_pool) -> Deps:
    return Deps(
        settings=app_settings, config=kh_config, app_pool=app_pool, indexer_pool=indexer_pool,
        embedder=FakeEmbedder(), bearer=TestBearerResolver(kh_config), blobs=MemoryBlobStore(),
    )


@pytest.mark.parametrize("kind", KINDS)
async def test_search_section_whole_read_and_citation_show_no_candidate(mcp_client, db, kind):
    """The connector's reads of the same document: search, a whole read, a read by section and by page.
    A person without the group gets nothing from any of them."""
    doc, active = seed_active(db)
    c = add_candidate(db, doc, active, kind)
    seen: list[str] = []
    for query in ("zebra", "lynx", "candidate secret"):
        res = await mcp_client.call(alice_all, "search", {"query": query})
        assert not res.is_error, res.text
        seen.append(res.text)
    whole = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc}"})
    assert not whole.is_error and whole.data["body"] == "Active reading"
    assert whole.data["citation"] and whole.data["rendition"]["id"] == active
    seen.append(whole.text)
    for section in ("Heading", "page:3"):
        part = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc}", "section": section})
        assert not part.is_error and part.data["body"] == "active lynx text", part.text
        seen.append(part.text)
    for text in seen:
        for mark in marks(c):
            assert mark not in text, mark
    # the same requests without the group: nothing, not even the citation of the document
    cited = whole.data["citation"]
    for tool, args in (
        ("search", {"query": "lynx"}), ("get_doc", {"id": f"doc:{doc}"}),
        ("get_doc", {"id": f"doc:{doc}", "section": "Heading"}),
    ):
        lost = await mcp_client.call(dave_none, tool, args)
        assert (lost.is_error and "not found" in lost.text) or (tool == "search" and lost.data["hits"] == [])
        assert cited not in lost.text and "lynx" not in lost.text and doc not in lost.text
