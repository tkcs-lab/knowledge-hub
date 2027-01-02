"""Doubt in search hits, section reads and whole reads (plan 163, 3.11): raw MCP calls on the layout corpus.

Every converted text here is a rendition with a recognition, a derivation and an assessment written straight
into the tables, so the tests read what the stored rows say; the checks and the stage are tested elsewhere.
The size of each answer is recorded in the test output (``-s``) and as a test property.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

import psycopg
import pytest

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.mcp.server import Deps
from knowledge_hub.search.snippet import NOTICE
from knowledge_hub.search.sql import SearchFilters, build_search_query
from tests.support.bearer import TestBearerResolver, rpc_body
from tests.support.blobs import MemoryBlobStore
from tests.support.layout_truth import D_CLASS, TRUTH
from tests.support.mcp_client import HOST, PROTOCOL_VERSION
from tests.support.pg import FRESH_DB
from tests.support.principals import alice_all, dave_none
from tests.support.processed import add_processed_doc, add_ready_build
from tests.support.seed import add_chunk, add_chunked_doc, add_doc, add_policy, vector_literal

pytestmark = pytest.mark.integration

BOX = [50.0, 100.0, 300.0, 200.0]


@pytest.fixture
def app_settings(db_settings, tmp_path):
    key = tmp_path / "cursor.key"
    key.write_bytes(b"k" * 32)
    return db_settings.model_copy(update={"env": "test", "allowed_hosts": HOST, "cursor_key_file": key})


@pytest.fixture
def deps(app_settings, kh_config, app_pool, indexer_pool) -> Deps:
    return Deps(
        settings=app_settings,
        config=kh_config,
        app_pool=app_pool,
        indexer_pool=indexer_pool,
        embedder=FakeEmbedder(),
        bearer=TestBearerResolver(kh_config),
        blobs=MemoryBlobStore(),
    )


@pytest.fixture
def admin(fresh_db, seeded_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        yield conn


# --- seeding ---


def pipe_table(page: int) -> str:
    """The Markdown table of the first table on a page of the layout truth."""
    table = TRUTH[page]["tables"][0]
    head = table["head"][0]
    lines = ["| " + " | ".join(head) + " |", "|" + " - |" * len(head)]
    lines += ["| " + " | ".join(row) + " |" for row in table["rows"]]
    return "\n".join(lines)


def check(name: str, outcome: str, *locators: dict[str, Any], reason: str | None = None) -> dict[str, Any]:
    return {"check": name, "version": 1, "outcome": outcome, "reason": reason, "locators": list(locators)}


def finding(reason: str, page: int | None, box: list[float] | None = None) -> dict[str, Any]:
    return {"reason": reason, "page": page, "box": box, "numbers": [1.0]}


def chunk(page: int, text: str, *, heading: str = "", box: list[float] | None = None, **loc: Any) -> dict:
    return {"page": page, "text": text, "heading": heading, "box": box or BOX, "locator": loc}


def assess(
    conn,
    rendition: str,
    checks: list[dict[str, Any]],
    outcome: str,
    *,
    version: int = 1,
    kind: str = "native",
) -> str:
    """The recognition (once) and one assessment of the rendition's derivation."""
    doc, sha, rec, derivation, chunks_sha = conn.execute(
        "SELECT document_id, sha256, recognition_id, derivation_id, artifacts -> 'chunks' ->> 'sha256'"
        " FROM kh.renditions WHERE id = %s",
        (rendition,),
    ).fetchone()
    if rec is None:
        rec = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile,"
            " state, result_id) VALUES (%s, %s, %s, %s, 0, %s, 'native-standard', 'succeeded', %s)",
            (rec, doc, sha, f"fp-{rec}", kind, f"result-{rec}"),
        )
        derivation = f"derivation-{rec}"
        chunks_sha = "c" * 64
        conn.execute(
            "UPDATE kh.renditions SET recognition_id = %s, derivation_id = %s,"
            " artifacts = artifacts || jsonb_build_object('chunks', jsonb_build_object('sha256', %s::text))"
            " WHERE id = %s",
            (rec, derivation, chunks_sha, rendition),
        )
    result_id = conn.execute("SELECT result_id FROM kh.recognitions WHERE id = %s", (rec,)).fetchone()[0]
    found = conn.execute(
        "INSERT INTO kh.assessments (id, rendition_id, recognition_id, result_id, derivation_id,"
        " chunks_sha256,"
        " quality_version, applicable, outcome, checks)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)"
        " RETURNING id",
        (
            str(uuid.uuid4()),
            rendition,
            rec,
            result_id,
            derivation,
            chunks_sha,
            version,
            [c["check"] for c in checks],
            outcome,
            json.dumps(checks),
        ),
    ).fetchone()
    return str(found[0])


def converted(
    conn,
    title: str,
    chunks: list[dict],
    *,
    checks: list[dict[str, Any]] | None = None,
    outcome: str = "uncertain",
    authority: str | None = None,
    content_type: str = "application/pdf",
    kind: str = "native",
) -> tuple[str, str]:
    """A published converted document with one chunk per entry of ``chunks`` and, when ``checks`` is given,
    an assessment of them. Returns ``(document, rendition)``."""
    doc, rendition = add_processed_doc(conn, title=title, content_type=content_type, chunk_text="x")
    revision = conn.execute("SELECT published_revision FROM kh.documents WHERE id = %s", (doc,)).fetchone()[0]
    conn.execute("DELETE FROM kh.chunks WHERE document_id = %s", (doc,))
    if authority:
        conn.execute("UPDATE kh.documents SET authority = %s WHERE id = %s", (authority, doc))
    for ordinal, c in enumerate(chunks):
        locator = {"table": None, "boxes": [[c["page"], *c["box"]]], **c["locator"]}
        add_chunk(
            conn,
            document_id=doc,
            revision_id=revision,
            ordinal=ordinal,
            text=c["text"],
            heading_path=c["heading"],
            rendition_id=rendition,
            page_from=c["page"],
            page_to=c["page"],
            locator=json.dumps(locator),
            embedding=vector_literal(c["text"]),
            embedding_model=FakeEmbedder.model,
            authority=authority or "authoritative",
        )
    if checks is not None:
        assess(conn, rendition, checks, outcome, kind=kind)
    return doc, rendition


async def search(mcp_client, query: str, who=alice_all, **args) -> list[dict[str, Any]]:
    res = await mcp_client.call(who, "search", {"query": query, **args})
    assert not res.is_error, res.text
    return res.data["hits"]


def measure(record_property, name: str, answer: Any) -> None:
    """The size of an answer in bytes and in tokens (four characters to the token is the usual estimate)."""
    raw = json.dumps(answer, ensure_ascii=False).encode()
    tokens = -(-len(raw) // 4)
    record_property(f"size:{name}", f"{len(raw)} bytes, {tokens} tokens")
    print(f"answer size {name}: {len(raw)} bytes, about {tokens} tokens")  # noqa: T201


def hit_of(hits: list[dict[str, Any]], doc: str) -> dict[str, Any]:
    return next(h for h in hits if h["id"] == f"doc:{doc}")


@pytest.fixture
def corpus(admin):
    """The seeded layout corpus: indexation tables (pages 1 to 3 of the truth), typed signs (page 12) and a
    table without headings in three chunks."""
    indexation = [chunk(n, pipe_table(n), heading="Indexation table") for n in (1, 2, 3)]
    doc_a, rend_a = converted(
        admin,
        "Indexation tables",
        indexation,
        checks=[
            check("table_header", "pass"),
            check(
                "table_text_coverage",
                "uncertain",
                finding("ink_in_empty_cell", 2, [60.0, 110.0, 120.0, 150.0]),
            ),
            check("control_state", "pass"),
        ],
    )
    typed = [chunk(12, pipe_table(12), heading="Typed signs")]
    doc_b, rend_b = converted(
        admin,
        "Typed signs",
        typed,
        checks=[
            check(
                "control_state",
                "uncertain",
                finding("control_state_differs", 12, [60.0, 110.0, 120.0, 150.0]),
            )
        ],
    )
    rows = "\n".join(f"| K{i} | {i * 7} |" for i in range(40))
    head = "| Code | Rate |\n| - | - |\n"
    unknown = [
        chunk(5, f"{NOTICE}\n{head}{rows}", heading="Rates", box=[20.0, 20.0, 200.0, 200.0]),
        chunk(5, f"{NOTICE}\n{head}{rows}", heading="Rates", box=[20.0, 200.0, 200.0, 400.0]),
        chunk(5, f"{head}{rows}\nquokka footer row", heading="Rates", box=[20.0, 400.0, 200.0, 600.0]),
    ]
    doc_c, rend_c = converted(
        admin,
        "Rates without headings",
        unknown,
        checks=[check("table_header", "uncertain", finding("no_header", 5, [20.0, 20.0, 200.0, 600.0]))],
    )
    return {"a": (doc_a, rend_a), "b": (doc_b, rend_b), "c": (doc_c, rend_c)}


# --- hits ---


async def test_a_doubt_sits_beside_the_hit_it_concerns(mcp_client, corpus, record_property):
    hits = await search(mcp_client, "108.3")
    measure(record_property, "search", hits)
    hit = hit_of(hits, corpus["a"][0])
    assert hit["assessment"] == "uncertain" and hit["recognition"] == "native"
    assert hit["assessment_reasons"] == ["ink_in_empty_cell"] and hit["form_uncertain"] is False
    assert (hit["page_from"], hit["page_to"]) == (2, 2)  # the chunk of page 2 ranks first for this finding
    assert hit["provisional"] in (True, False)
    for old in ("table_uncertain", "extraction", "ai_generated", "authority_rank", "lifecycle"):
        assert old in hit  # the values that exist keep their names


async def test_a_passage_the_findings_do_not_touch_says_nothing_of_them(mcp_client, corpus):
    (chunk_hit,) = [
        h for h in await search(mcp_client, "111.5", limit=1) if h["id"] == f"doc:{corpus['a'][0]}"
    ]
    # the only finding lies on page 2; the chunk of page 1 or 3 carries no reason for it
    assert chunk_hit["assessment_reasons"] in (["ink_in_empty_cell"], [])
    if chunk_hit["page_from"] != 2:
        assert chunk_hit["assessment_reasons"] == []


async def test_doubt_is_read_before_the_snippet_is_cut(mcp_client, admin):
    rows = "\n".join(f"| K{i} | {i * 7} | {'pad ' * 25} |" for i in range(60))
    text = f"| Code | Rate | Note |\n| - | - | - |\n{rows}"
    doc, _ = converted(
        admin,
        "Long rates",
        [chunk(1, text, heading="Rates")],
        checks=[
            check("table_groups", "uncertain", finding("span_against_rules", 1, [60.0, 110.0, 120.0, 150.0]))
        ],
    )
    hit = hit_of(await search(mcp_client, "K47"), doc)
    assert "K47" in hit["snippet"] and "K12 |" not in hit["snippet"] and len(hit["snippet"]) < len(text)
    assert hit["assessment_reasons"] == ["span_against_rules"]


async def test_a_table_without_headings_says_header_unknown_in_every_chunk(mcp_client, corpus):
    doc = corpus["c"][0]
    hits = await search(mcp_client, "quokka footer row")
    hit = hit_of(hits, doc)  # the third chunk: its text holds no notice and its snippet cannot either
    assert NOTICE not in hit["snippet"]
    assert hit["assessment_reasons"][0] == "header_unknown" and hit["assessment"] == "uncertain"
    assert "no_header" in hit["assessment_reasons"]


async def test_header_unknown_without_any_assessment_still_follows_the_notice(mcp_client, admin):
    text = f"{NOTICE}\n| Code | Rate |\n| - | - |\n| walrus | 1 |"
    doc, _ = converted(admin, "Unassessed rates", [chunk(1, text)])
    hit = hit_of(await search(mcp_client, "walrus"), doc)
    assert hit["assessment"] == "not_assessed" and hit["assessment_reasons"] == ["header_unknown"]


async def test_a_finding_of_a_derived_check_reaches_its_chunk(mcp_client, admin):
    second = [60.0, 460.0, 120.0, 490.0]
    chunks = [
        chunk(1, "first tapir text", box=[50.0, 100.0, 300.0, 200.0]),
        chunk(1, "second tapir text", box=[50.0, 450.0, 300.0, 500.0]),
    ]
    doc, _ = converted(
        admin,
        "Derived doubt",
        chunks,
        checks=[check("derived_tables", "uncertain", finding("chunk_cell_missing", 1, second))],
    )
    second_hit = hit_of(await search(mcp_client, "second tapir"), doc)
    assert second_hit["snippet"] == "second tapir text"
    assert second_hit["assessment_reasons"] == ["chunk_cell_missing"]
    first_hit = hit_of(await search(mcp_client, "first tapir"), doc)
    assert first_hit["snippet"] == "first tapir text" and first_hit["assessment_reasons"] == []
    assert first_hit["assessment"] == "uncertain"  # the assessment of the text, the reasons of the passage


async def test_a_carried_heading_finding_reaches_a_hit_under_the_same_heading(mcp_client, admin):
    """Review finding F10: the hit is placed with its heading path, as a read places its passage."""
    chunks = [
        chunk(2, "opening marmot words", heading="Alpha", box=[50.0, 100.0, 300.0, 200.0]),
        chunk(5, "middle jackal words", heading="Alpha > Sub", box=[50.0, 100.0, 300.0, 200.0]),
        chunk(6, "other quetzal words", heading="Beta", box=[50.0, 100.0, 300.0, 200.0]),
        chunk(8, "late narwhal text", heading="Alpha > Later", box=[50.0, 100.0, 300.0, 200.0]),
    ]
    doc, _ = converted(
        admin,
        "Carried heading",
        chunks,
        # the heading lies above the first passage on page 2 and touches no chunk box
        checks=[check("heading_scope", "uncertain",
                      finding("heading_scope_wide", 2, [50.0, 20.0, 300.0, 40.0]))],
    )
    late = hit_of(await search(mcp_client, "late narwhal text"), doc)
    assert late["snippet"] == "late narwhal text" and late["assessment_reasons"] == ["heading_scope_wide"]
    other = hit_of(await search(mcp_client, "other quetzal words"), doc)
    assert other["snippet"] == "other quetzal words" and other["assessment_reasons"] == []


async def test_findings_of_another_derivation_are_not_shown(mcp_client, admin):
    doc, rendition = converted(
        admin,
        "New derivation",
        [chunk(1, "ocelot text")],
        checks=[check("table_groups", "uncertain", finding("span_against_rules", 1, BOX))],
    )
    assert hit_of(await search(mcp_client, "ocelot"), doc)["assessment_reasons"] == ["span_against_rules"]
    admin.execute("ALTER TABLE kh.renditions DISABLE TRIGGER USER")
    admin.execute("UPDATE kh.renditions SET derivation_id = 'another-derivation' WHERE id = %s", (rendition,))
    admin.execute("ALTER TABLE kh.renditions ENABLE TRIGGER USER")
    hit = hit_of(await search(mcp_client, "ocelot"), doc)
    assert hit["assessment"] == "not_assessed" and hit["assessment_reasons"] == []


async def test_an_old_extraction_is_not_assessed_and_never_clear(mcp_client, admin):
    doc, _ = add_processed_doc(admin, chunk_text="capybara scan")
    hit = hit_of(await search(mcp_client, "capybara scan"), doc)
    assert hit["assessment"] == "not_assessed" and hit["assessment_reasons"] == []
    assert hit["recognition"] == "legacy" and hit["form_uncertain"] is None
    read = (await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc}"})).data
    assert read["assessment"] == "not_assessed" and read["recognition"] == "legacy"


async def test_an_uncertain_control_is_told_in_form_uncertain(mcp_client, corpus):
    hit = hit_of(await search(mcp_client, "Dental basic Travel Accident"), corpus["b"][0])
    assert hit["form_uncertain"] is True and hit["assessment_reasons"] == ["control_state_differs"]
    a = hit_of(await search(mcp_client, "108.3"), corpus["a"][0])
    assert a["form_uncertain"] is False  # the control check ran and found nothing there


async def test_clear_names_the_checks_and_nothing_more(mcp_client, admin):
    doc, _ = converted(
        admin,
        "Clean",
        [chunk(1, "pangolin clean text")],
        checks=[check("table_header", "pass"), check("control_state", "pass")],
        outcome="clear",
    )
    hit = hit_of(await search(mcp_client, "pangolin"), doc)
    assert hit["assessment"] == "clear" and hit["assessment_reasons"] == []
    init = rpc_body(
        "initialize",
        {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "0"},
        },
        id=0,
    )
    token = mcp_client.resolver.register(alice_all)
    said = (await mcp_client.post(init, token)).text
    assert "Clear means only that the stated checks found nothing" in said
    assert "not that the text is correct" in said


async def test_a_check_that_did_not_run_keeps_a_clear_out(mcp_client, admin):
    doc, _ = converted(
        admin,
        "Unfinished",
        [chunk(1, "manatee text")],
        checks=[
            check("table_header", "pass"),
            check("text_agreement", "not_run", reason="ocr_not_independent"),
        ],
        outcome="uncertain",
    )
    hit = hit_of(await search(mcp_client, "manatee"), doc)
    assert hit["assessment"] == "uncertain" and hit["assessment_reasons"] == ["incomplete_checks"]


async def test_not_converted_items_carry_null(mcp_client, admin, seeded_db):
    doc = add_chunked_doc(admin, "aardvark authored note", audience="all")
    hit = hit_of(await search(mcp_client, "aardvark authored"), doc)
    for name in ("assessment", "assessment_reasons", "recognition", "provisional", "form_uncertain"):
        assert hit[name] is None, name
    records = [h for h in await search(mcp_client, "chunk", limit=50) if h["id"].startswith("rec:")]
    assert records
    for h in records:
        assert h["assessment"] is None and h["provisional"] is None and h["assessment_reasons"] is None


async def test_provisional_text_is_allowed_and_told(mcp_client, admin):
    doc, rendition = converted(admin, "Provisional scan", [chunk(1, "dugong scan text")])
    policy = admin.execute("SELECT policy FROM kh.documents WHERE id = %s", (doc,)).fetchone()[0]
    admin.execute("UPDATE kh.policies SET enhancement = 'off' WHERE name = %s", (policy,))
    assert hit_of(await search(mcp_client, "dugong scan"), doc)["provisional"] is False
    admin.execute(
        "UPDATE kh.policies SET enhancement = 'on_request', enhancement_profile = 'granite-full'"
        " WHERE name = %s",
        (policy,),
    )
    hit = hit_of(await search(mcp_client, "dugong scan"), doc)
    assert hit["provisional"] is True  # a native text that a better reading may still replace
    admin.execute("ALTER TABLE kh.renditions DISABLE TRIGGER USER")
    admin.execute("UPDATE kh.renditions SET origin = 'enhanced' WHERE id = %s", (rendition,))
    admin.execute("ALTER TABLE kh.renditions ENABLE TRIGGER USER")
    assert hit_of(await search(mcp_client, "dugong scan"), doc)["provisional"] is False


async def test_after_a_reassess_the_hit_shows_the_new_reason_without_a_new_build(mcp_client, corpus, admin):
    doc, rendition = corpus["a"]
    before = hit_of(await search(mcp_client, "108.3"), doc)
    assert before["assessment_reasons"] == ["ink_in_empty_cell"]
    builds = admin.execute("SELECT count(*) FROM kh.index_builds WHERE document_id = %s", (doc,)).fetchone()[
        0
    ]
    assess(
        admin,
        rendition,
        [check("table_groups", "uncertain", finding("group_mark_against_rules", 2, BOX))],
        "uncertain",
        version=2,
    )
    after = hit_of(await search(mcp_client, "108.3"), doc)
    assert after["assessment_reasons"] == ["group_mark_against_rules"]
    assert (
        admin.execute("SELECT count(*) FROM kh.index_builds WHERE document_id = %s", (doc,)).fetchone()[0]
        == builds
    )


# --- citations, ranking ------------------------------------------------------------------------------------


async def test_the_citation_names_the_page_and_the_link_leads_to_it(mcp_client, corpus):
    hit = hit_of(await search(mcp_client, "108.3"), corpus["a"][0])
    assert (hit["page_from"], hit["page_to"]) == (2, 2)
    assert hit["citation"].startswith("Indexation tables (rev 1, Indexation table, p. 2)")
    if hit["hub_url"]:  # the link of the citation is the read page of the document
        assert hit["citation"].endswith(hit["hub_url"]) and hit["hub_url"].endswith(f"doc:{corpus['a'][0]}")


async def test_the_governing_edition_ranks_above_the_reference_edition(mcp_client, admin):
    ref, _ = converted(admin, "Edition 2020", [chunk(1, "narwhal tariff edition")], authority="reference")
    gov, _ = converted(admin, "Edition 2024", [chunk(1, "narwhal tariff edition")], authority="authoritative")
    hits = [h["id"] for h in await search(mcp_client, "narwhal tariff edition")]
    assert hits.index(f"doc:{gov}") < hits.index(f"doc:{ref}")


async def test_selected_and_general_benefit_stay_apart(mcp_client, admin):
    selected, _ = converted(
        admin,
        "Selected benefit",
        [chunk(1, "| Option | Selected |\n| - | - |\n| gryphon cover | [x] |")],
        checks=[check("control_state", "uncertain", finding("control_state_differs", 1, BOX))],
    )
    general, _ = converted(
        admin,
        "General benefit",
        [chunk(1, "| Option | Limit |\n| - | - |\n| wyvern cover | 500 |")],
        checks=[check("control_state", "pass")],
        outcome="clear",
    )
    a = hit_of(await search(mcp_client, "gryphon cover"), selected)
    b = hit_of(await search(mcp_client, "wyvern cover"), general)
    assert (a["form_uncertain"], a["assessment"]) == (True, "uncertain")
    assert (b["form_uncertain"], b["assessment"]) == (False, "clear")
    assert (await search(mcp_client, "gryphon cover"))[0]["id"] == f"doc:{selected}"
    assert (await search(mcp_client, "wyvern cover"))[0]["id"] == f"doc:{general}"


# --- sections and whole reads ---


async def test_a_section_read_carries_the_doubt_of_its_passages(mcp_client, corpus, record_property):
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{corpus['a'][0]}", "section": "page:2"})
    assert not res.is_error, res.text
    measure(record_property, "section", res.data)
    assert res.data["assessment"] == "uncertain" and res.data["assessment_reasons"] == ["ink_in_empty_cell"]
    assert res.data["recognition"] == "native" and res.data["form_uncertain"] is False
    page1 = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{corpus['a'][0]}", "section": "page:1"})
    assert page1.data["assessment_reasons"] == []
    third = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{corpus['c'][0]}", "section": "Rates"})
    assert third.data["assessment_reasons"][0] == "header_unknown"


async def test_a_whole_read_reports_every_finding_and_the_controls(mcp_client, corpus, record_property):
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{corpus['a'][0]}"})
    assert not res.is_error, res.text
    measure(record_property, "whole read", res.data)
    assert res.data["assessment"] == "uncertain" and res.data["assessment_reasons"] == ["ink_in_empty_cell"]
    assert res.data["recognition"] == "native" and res.data["form_uncertain"] is False
    assert res.data["table_uncertain"] is None or isinstance(res.data["table_uncertain"], bool)
    typed = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{corpus['b'][0]}"})
    assert typed.data["form_uncertain"] is True


async def test_authored_text_and_records_read_null(mcp_client, admin):
    doc = add_doc(admin, title="Authored", body="# Intro\n\nwords")
    read = (await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc}"})).data
    for name in ("assessment", "assessment_reasons", "recognition", "provisional", "form_uncertain"):
        assert read[name] is None, name


async def test_a_reader_without_the_group_learns_nothing_of_the_doubt(mcp_client, admin):
    doc, _ = converted(
        admin,
        "Hidden",
        [chunk(1, "okapi hidden text")],
        checks=[check("table_header", "uncertain", finding("no_header", 1))],
    )
    admin.execute("UPDATE kh.documents SET audience = 'hr' WHERE id = %s", (doc,))
    admin.execute("UPDATE kh.chunks SET audience = 'hr' WHERE document_id = %s", (doc,))
    assert all(h["id"] != f"doc:{doc}" for h in await search(mcp_client, "okapi hidden"))
    assert all(h["id"] != f"doc:{doc}" for h in await search(mcp_client, "okapi hidden", who=dave_none))
    res = await mcp_client.call(dave_none, "get_doc", {"id": f"doc:{doc}"})
    assert res.is_error and "assessment" not in res.text


# --- the staged rows stay out of normal search and read ---


async def test_normal_search_and_read_never_name_staged_rows_and_find_no_candidate(mcp_client, corpus, admin):
    doc, rendition = corpus["a"]
    admin.execute("UPDATE kh.policies SET enhancement = 'off' WHERE name = 'wf-all'")
    build = add_ready_build(admin, doc, rendition, texts=("xylograph candidate text",))
    # a held native replacement: a finished build of a text that is not the active one of its document
    other, other_rendition = converted(admin, "Held replacement", [chunk(1, "unrelated active text")])
    admin.execute("DELETE FROM kh.chunks WHERE document_id = %s", (other,))  # it has no index of its own
    admin.execute("UPDATE kh.documents SET active_rendition = NULL WHERE id = %s", (other,))
    held = add_ready_build(admin, other, other_rendition, texts=("held native replacement text",))
    admin.execute("REVOKE SELECT ON kh.staged_chunks FROM kh_app")  # a statement that names it would fail
    try:
        for query in ("xylograph candidate", "held native replacement"):
            hits = await search(mcp_client, query, limit=50)  # the vector list may return unrelated hits
            assert all(q not in h["snippet"] for h in hits for q in ("xylograph", "held native"))
            assert all(h["id"] != f"doc:{other}" for h in hits)
        assert hit_of(await search(mcp_client, "108.3"), doc)["assessment"] == "uncertain"
        for section in ("page:1", "page:2"):
            res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc}", "section": section})
            assert not res.is_error and "xylograph" not in res.text and "held native" not in res.text
        whole = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc}"})
        assert not whole.is_error and "xylograph" not in whole.text
    finally:
        admin.execute("GRANT SELECT ON kh.staged_chunks TO kh_app")
    assert build != held


async def test_no_key_of_the_truth_files_is_in_an_index(corpus, admin):
    keys: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                keys.add(str(k))
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(TRUTH)
    assert {"headings", "tables", "controls", "pairs", "layer"} <= keys
    rows = admin.execute("SELECT text, locator::text, heading_path FROM kh.chunks").fetchall()
    rows += admin.execute("SELECT text, locator::text, heading_path FROM kh.staged_chunks").fetchall()
    stored = "\n".join(" ".join(r) for r in rows)
    for key in keys:
        assert not re.search(rf'"{re.escape(key)}"\s*:', stored), key  # no JSON key of the truth in a locator
    for d_class in set(D_CLASS.values()):
        assert not re.search(rf"\b{d_class}\b", stored), d_class  # nor a defect class of the corpus


# --- the chunk source of an evaluation (3.9) ---


@pytest.fixture
def candidate_admin(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        for name in ("all", "hr", "loc"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        add_policy(conn, "wf-all", "all")
        add_policy(conn, "wf-hr", "hr")
        yield conn


def test_builds_bring_the_staged_rows_of_a_grant_and_no_others(fresh_db, candidate_admin):
    from tests.integration.test_candidate_grants import SECRET, candidate, grant, reader

    c = candidate(candidate_admin, "enhanced")
    add_chunk(
        candidate_admin,
        document_id=c["doc"],
        ordinal=0,
        text="active text of the same document",
        rendition_id=c["active"],
        embedding=vector_literal("active"),
        embedding_model=FakeEmbedder.model,
    )
    other = add_chunked_doc(candidate_admin, "other document text", audience="all")
    filters = SearchFilters(
        query="text or zebra",
        query_vector=None,
        embedding_model=FakeEmbedder.model,
        authorities=["authoritative", "reference", "informal", "unverified"],
        limit=50,
    )

    def run(conn, builds):
        sql, params = build_search_query(filters, builds)
        with conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute(sql, params)
            return [r for r in cur.fetchall() if r["id"] is not None]

    with reader(fresh_db) as conn:  # no grant: the named build adds nothing, and the document keeps its text
        before = {r["owner_key"]: r["text"] for r in run(conn, [c["build"]])}
        assert f"doc:{c['doc']}" in before and SECRET not in before.values()
        assert f"doc:{other}" in before
    grant(fresh_db, c["build"])
    with reader(fresh_db) as conn:
        plain = {r["owner_key"]: r for r in run(conn, None)}
        staged = {r["owner_key"]: r for r in run(conn, [c["build"]])}
        assert SECRET not in {r["text"] for r in plain.values()}  # the normal search never reads staged rows
        assert staged[f"doc:{c['doc']}"]["text"] == SECRET  # the build replaces the chunks of its document
        assert staged[f"doc:{c['doc']}"]["staged"] is True and staged[f"doc:{other}"]["staged"] is False
        assert run(conn, [str(uuid.uuid4())]) and all(  # an unknown build: the normal rows only
            SECRET != r["text"] for r in run(conn, [str(uuid.uuid4())])
        )
