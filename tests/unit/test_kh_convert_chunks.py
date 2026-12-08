"""kh-convert chunk mapping: chunk.meta provenance to the contract v1 chunk fields (plan 111, 3.7)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from kh_convert import chunks, worker
from knowledge_hub.processing.contract import ConvertChunk

pytestmark = pytest.mark.unit


def _prov(page: int, l: float = 10.0, t: float = 20.0, r: float = 30.0, b: float = 40.0) -> NS:  # noqa: E741
    return NS(page_no=page, bbox=NS(l=l, t=t, r=r, b=b))


def _item(label: str, ref: str, *provs: NS) -> NS:
    return NS(label=NS(value=label), self_ref=ref, prov=list(provs))


def _chunk(text: str, headings, *items: NS) -> NS:
    return NS(text=text, meta=NS(headings=headings, doc_items=list(items)))


def test_maps_headings_pages_table_and_boxes():
    chunk = _chunk(
        "Tétel | Db\nőrző | 3",
        ["Jelentés", "Leltár"],
        _item("text", "#/texts/3", _prov(3, 1, 2, 3, 4)),
        _item("table", "#/tables/0", _prov(2, 72.0, 500.0, 520.0, 420.0), _prov(4)),
        _item("table", "#/tables/1", _prov(4)),
    )
    out = chunks.map_chunk(chunk, "Jelentés\nLeltár\nTétel | Db\nőrző | 3")
    assert out == {
        "text": "Tétel | Db\nőrző | 3",
        "embed_text": "Jelentés\nLeltár\nTétel | Db\nőrző | 3",
        "headings": ["Jelentés", "Leltár"],
        "page_from": 2,
        "page_to": 4,
        "table": "#/tables/0",
        "boxes": [
            [3, 1.0, 2.0, 3.0, 4.0],
            [2, 72.0, 500.0, 520.0, 420.0],
            [4, 10.0, 20.0, 30.0, 40.0],
            [4, 10.0, 20.0, 30.0, 40.0],
        ],
    }
    ConvertChunk.model_validate(out)


def test_chunk_without_provenance_or_headings():
    out = chunks.map_chunk(_chunk("plain", None, _item("text", "#/texts/0")), "plain")
    assert out["headings"] == []
    assert out["page_from"] is None and out["page_to"] is None
    assert out["table"] is None
    assert out["boxes"] == []
    ConvertChunk.model_validate(out)


def test_boxes_capped_at_20_but_pages_use_all_provenance():
    items = [_item("text", f"#/texts/{i}", _prov(i + 1)) for i in range(30)]
    out = chunks.map_chunk(_chunk("long", ["H"], *items), "H\nlong")
    assert len(out["boxes"]) == chunks.MAX_BOXES == 20
    assert [b[0] for b in out["boxes"]] == list(range(1, 21))
    assert (out["page_from"], out["page_to"]) == (1, 30)
    ConvertChunk.model_validate(out)


def test_failure_answer_and_categories():
    answer = worker.failure("timeout", "x" * 900, 1.23456, 5)
    assert len(answer["errors"][0]["message"]) == 500
    assert answer["stats"]["seconds"] == 1.235
    for err, category in [
        (NS(error_message="Document processing timeout: exceeded", category=NS(value="timeout")), "timeout"),
        (NS(error_message="PDF is password protected", category=NS(value="unknown")), "password_protected"),
        (
            NS(error_message="Document has 9 pages, exceeding the max_num_pages limit of 5.",
               category=NS(value="policy"), component_type=NS(value="user_input")),
            "too_many_pages",
        ),
        (NS(error_message="File format not allowed: x", category=NS(value="policy")), "unsupported"),
        (NS(error_message="bad cell", module_name="TableStructureModel", page_no=2), "table"),
        (NS(error_message="layout failed", module_name="LayoutModel", page_no=2), "page"),
        (NS(error_message="cannot open", component_type=NS(value="document_backend")), "corrupt"),
        (NS(error_message="?"), "other"),
    ]:
        assert worker.categorize(err) == category, err


def test_text_chars_ignore_image_markers_and_whitespace():
    assert worker.text_chars("<!-- image -->\n\n") == 0
    assert worker.text_chars("# Cím\n\nőrző <!-- x -->") == 8


def test_backends_fetch_nothing_and_check_archive_limits():
    from knowledge_hub.processing import formats

    values = worker.backend_option_values()
    assert set(values) == {"html", "docx", "pptx", "xlsx"}
    for options in values.values():
        assert options["enable_remote_fetch"] is False and options["enable_local_fetch"] is False
    assert values["html"]["fetch_images"] is False and values["html"]["render_page"] is False
    for kind in ("docx", "pptx", "xlsx"):
        limits = values[kind]
        assert limits["max_member_count"] <= formats.MAX_MEMBERS
        assert limits["max_file_bytes"] <= formats.MAX_MEMBER_BYTES
        assert limits["max_total_bytes"] <= formats.MAX_TOTAL_BYTES
