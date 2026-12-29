"""Plan 154: the recorded converter answers for the synthetic table files, through the hub to MCP."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from kh_convert import tables
from kh_convert.selftest_expected import TABLES
from tests.integration import test_process_revision as base
from tests.support.fake_converter import FakeConverter
from tests.support.principals import alice_all

pytestmark = pytest.mark.integration
admin, policies, blobs, deps = base.admin, base.policies, base.blobs, base.deps
FIXTURES = Path(__file__).parent.parent / "fixtures" / "table_structure"
CONTINUES = "[Column headings of this table are not confirmed; it may continue the table on page {}]"


def answer_of(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


class Recorded(FakeConverter):
    def __init__(self, answer: dict) -> None:
        self.answer = answer
        super().__init__()

    async def _convert(self, request: Request) -> Response:
        await request.body()
        return JSONResponse(self.answer)


def squeeze(cells: list[str]) -> list[str]:
    return ["".join(c.split()) for c in cells]


def parsed(text: str) -> list[list[list[str]]]:
    """Every Markdown table of a text as its lines of cells, headings first."""
    out = []
    while (found := tables.parse(text)) is not None:
        out.append([squeeze(found[1]), *map(squeeze, found[2])])
        text = found[3]
    return out


def matches(want: object, got: str, scanned: bool) -> bool:
    if isinstance(want, tuple):
        want = want[scanned]
    return bool(want.fullmatch(got)) if isinstance(want, re.Pattern) else want == got


@pytest.mark.parametrize("mode", ["text", "scan"])
async def test_associations_and_uncertainty_reach_the_mcp_answers(
    mode, admin, fresh_db, policies, blobs, indexer_pool, mcp_client
):
    got = await base.publish(admin, fresh_db, blobs, indexer_pool, Recorded(answer_of(mode)))
    doc_id = got["document_id"]
    ((state, quality, _job),) = base.renditions(admin, doc_id)
    assert state == "passed" and "table_unclear" in quality["reasons"], quality["reasons"]

    doc = (await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc_id}"})).data
    assert doc["table_uncertain"] is True
    stored = parsed(doc["body"])
    assert len(stored) == len(TABLES)
    for number, ((_page, headings, rows, _uncertain), table) in enumerate(zip(TABLES, stored, strict=True)):
        want = [headings, *rows]
        assert len(table) == len(want), number
        for r, (cells, expected) in enumerate(zip(table, want, strict=True)):
            assert len(cells) == len(expected), (number, r)
            for c, (cell, value) in enumerate(zip(cells, expected, strict=True)):
                assert matches(value, cell, mode == "scan"), (number, r, c, cell)

    # every stored chunk of a doubtful table is flagged, and no other
    flags = {
        (page, bool(locator.get("table_uncertain")))
        for _t, _h, page, _to, locator, _r, _a in base.chunk_rows(admin, doc_id)
        if locator["table"]
    }
    assert {page for page, flag in flags if flag} == {13, 15, 16, 17, 18}
    assert not {page for page, flag in flags if flag} & {page for page, flag in flags if not flag}

    # section reads carry the flag and the note of their kind; false is a statement, not an absence
    async def section(page: int) -> dict:
        args = {"id": f"doc:{doc_id}", "section": f"page:{page}"}
        return (await mcp_client.call(alice_all, "get_doc", args)).data

    for page, note in (
        (13, CONTINUES.format(12)),
        (16, tables.NOTE_UNCLEAR),
        (17, CONTINUES.format(16)),
        (18, tables.NOTE_UNREAD),
    ):
        got_page = await section(page)
        assert got_page["table_uncertain"] is True and note in got_page["body"], (page, got_page["body"])
    clean = await section(1)
    assert clean["table_uncertain"] is False and "not confirmed" not in clean["body"]


# per query: the file, what the snippet of the one hit must hold, and table_uncertain
SEARCHES = [
    ("tables", "Service fee amount", ["| Service fee |  | 85 | 2026-02-01 |"], False),
    ("tables", "Back brace group", ["| Back brace | Back group |", CONTINUES.format(14)], True),
    ("tables", "Region North", ["| North | 7 | 8 |", CONTINUES.format(16)], True),
    (
        "wide",
        "C12 wrist tendon surgery",
        ["[Table on page 1; rows 1-5 of 5; columns 5-6 of 6]", "| C12 | Wrist tendon surgery |"],
        False,
    ),
    (
        "wide",
        "Named lists Optic",
        ["[Table on page 3;", "columns 1, ", tables.NOTE_COLUMNS],
        True,
    ),
    (
        "wide",
        "condition50 condition55",
        ["[Table on page 4; rows 1 of 2; part 2 of 2 of this row]", "condition50"],
        False,
    ),
    (
        "wide",
        "heading20 heading22",
        ["[Table on page 5; rows 1 of 5; part 2 of 2 of this row]", tables.NOTE_NO_HEADINGS],
        True,
    ),
]


@pytest.mark.parametrize("mode", ["text", "scan"])
@pytest.mark.parametrize("file,query,holds,uncertain", SEARCHES)
async def test_a_search_hit_shows_the_row_and_its_uncertainty(
    mode, file, query, holds, uncertain, admin, fresh_db, policies, blobs, indexer_pool, mcp_client
):
    name = mode if file == "tables" else f"wide-{mode}"
    await base.publish(admin, fresh_db, blobs, indexer_pool, Recorded(answer_of(name)))
    res = await mcp_client.call(alice_all, "search", {"query": query})
    assert not res.is_error, res.text
    (hit,) = res.data["hits"]  # one hit a document
    for part in holds:
        assert part in hit["snippet"], (part, hit["snippet"])
    assert hit["table_uncertain"] is uncertain
    assert ("not confirmed" in hit["snippet"] or tables.NOTE_COLUMNS in hit["snippet"]) is uncertain
    assert len(hit["snippet"]) <= 1200


@pytest.mark.parametrize("mode", ["text", "scan"])
async def test_a_cut_heading_or_its_absence_is_said(
    mode, admin, fresh_db, policies, blobs, indexer_pool, mcp_client
):
    """Page 2 of the wide file: the text layer has a heading too long for a chunk; on the scan Docling
    detects no heading row, and the answer says that instead."""
    got = await base.publish(admin, fresh_db, blobs, indexer_pool, Recorded(answer_of(f"wide-{mode}")))
    args = {"id": f"doc:{got['document_id']}", "section": "page:2"}
    page = (await mcp_client.call(alice_all, "get_doc", args)).data
    hit = (await mcp_client.call(alice_all, "search", {"query": "K7Q9 M6R2 waived"})).data["hits"][0]
    if mode == "text":
        assert page["table_uncertain"] is False and hit["table_uncertain"] is False
        assert "full heading of column 2 of 2]" in page["body"] and "B1D9-K3J7" in page["body"]
        assert "F1G6-Y8L2…" in hit["snippet"], hit["snippet"]
    else:
        assert page["table_uncertain"] is True and hit["table_uncertain"] is True
        assert tables.NOTE_NO_HEADINGS in page["body"] and tables.NOTE_NO_HEADINGS in hit["snippet"]


async def test_false_and_absent_metadata_are_told_apart(
    admin, fresh_db, policies, blobs, indexer_pool, mcp_client
):
    """An answer without the table fields (an older converter) gives null on hits and reads, not false."""
    older = answer_of("text")
    del older["tables"]
    for chunk in older["chunks"]:
        chunk.pop("table_uncertain", None)
    got = await base.publish(admin, fresh_db, blobs, indexer_pool, Recorded(older))
    doc = (await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{got['document_id']}"})).data
    assert "table_uncertain" in doc and doc["table_uncertain"] is None
    (hit,) = (await mcp_client.call(alice_all, "search", {"query": "Service fee amount"})).data["hits"]
    assert "table_uncertain" in hit and hit["table_uncertain"] is None


async def test_a_prose_hit_has_no_table_statement(admin, fresh_db, policies, blobs, indexer_pool, mcp_client):
    answer = answer_of("text")
    prose = dict(answer["chunks"][0], table=None, headings=[], page_from=1, page_to=1)
    prose["text"] = prose["embed_text"] = "Zebra crossings are repainted every spring."
    prose.pop("table_uncertain", None)
    answer["chunks"] = [prose]
    await base.publish(admin, fresh_db, blobs, indexer_pool, Recorded(answer))
    (hit,) = (await mcp_client.call(alice_all, "search", {"query": "Zebra crossings"})).data["hits"]
    assert "table_uncertain" in hit and hit["table_uncertain"] is None
