from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from knowledge_hub.processing.contract import ConvertResponse

FIXTURE = Path(__file__).parent.parent / "fixtures" / "convert" / "response-v1.json"


def _load() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_fixture_parses() -> None:
    resp = ConvertResponse.model_validate(_load())
    assert resp.pages.count == 2
    assert "őrző" in resp.markdown
    assert resp.chunks[1].table == "#/tables/0"


def test_extra_field_is_refused() -> None:
    data = _load()
    data["surprise"] = 1
    with pytest.raises(ValidationError):
        ConvertResponse.model_validate(data)


def test_oversize_chunk_text_is_refused() -> None:
    data = _load()
    data["chunks"][0]["text"] = "x" * 20001
    with pytest.raises(ValidationError):
        ConvertResponse.model_validate(data)


def test_contract_2_is_refused() -> None:
    data = _load()
    data["contract"] = 2
    with pytest.raises(ValidationError):
        ConvertResponse.model_validate(data)


def test_enrichment_and_ai_are_optional() -> None:
    data = _load()
    resp = ConvertResponse.model_validate(data)
    assert resp.enrichment is None and resp.chunks[0].ai is False
    data["enrichment"] = {
        "status": "limited",
        "pictures": 2,
        "described": 1,
        "skipped": 1,
        "failed": 0,
        "model": "m",
        "model_revision": "",
        "prompt_sha256": "a" * 64,
        "items": [
            {
                "ref": "#/pictures/0",
                "image_sha256": "b" * 64,
                "page": 1,
                "outcome": "described",
                "seconds": 1.5,
                "prompt_tokens": 10,
                "completion_tokens": 5,
            }
        ],
    }
    data["chunks"][0]["ai"] = True
    resp = ConvertResponse.model_validate(data)
    assert resp.enrichment.items[0].outcome == "described" and resp.chunks[0].ai is True


def test_enrichment_is_strict_and_bounded() -> None:
    base = {"status": "none", "pictures": 0, "described": 0, "skipped": 0, "failed": 0, "items": []}
    data = _load()
    data["enrichment"] = {**base, "surprise": 1}
    with pytest.raises(ValidationError):
        ConvertResponse.model_validate(data)
    data["enrichment"] = {**base, "status": "weird"}
    with pytest.raises(ValidationError):
        ConvertResponse.model_validate(data)
    item = {"ref": "r", "outcome": "described"}
    data["enrichment"] = {**base, "items": [item] * 201}
    with pytest.raises(ValidationError):
        ConvertResponse.model_validate(data)


def test_ocr_replaced_is_optional_and_strict() -> None:
    data = _load()
    assert "ocr_replaced" not in data["pages"]  # an old converter
    assert ConvertResponse.model_validate(data).pages.ocr_replaced == []
    data["pages"]["ocr_replaced"] = [{"page": 2, "chars_before": 100, "chars_after": 98}]
    assert ConvertResponse.model_validate(data).pages.ocr_replaced[0].page == 2
    data["pages"]["ocr_replaced"] = [{"page": 2, "chars_before": 100}]
    with pytest.raises(ValidationError):
        ConvertResponse.model_validate(data)
    data["pages"]["ocr_replaced"] = [{"page": 2, "chars_before": 1, "chars_after": 1, "x": 1}]
    with pytest.raises(ValidationError):
        ConvertResponse.model_validate(data)


def test_replaced_pages_are_bounded():
    from pydantic import ValidationError

    from knowledge_hub.processing.contract import MAX_PAGE, MAX_REPLACED_PAGES, ConvertPages, ReplacedPage

    with pytest.raises(ValidationError):
        ReplacedPage(page=MAX_PAGE + 1, chars_before=1, chars_after=1)
    rows = [ReplacedPage(page=1, chars_before=1, chars_after=1)] * (MAX_REPLACED_PAGES + 1)
    with pytest.raises(ValidationError):
        ConvertPages(count=1, without_text=[], ocr=[], ocr_replaced=rows)


def test_text_repair_is_optional_and_strict():
    data = _load()
    assert "text_repair" not in data and "document_replacement_chars" not in data["stats"]
    resp = ConvertResponse.model_validate(data)
    assert resp.text_repair is None
    assert resp.stats.document_replacement_chars is None and resp.stats.document_private_use_chars is None
    data["text_repair"] = {"symbols": 3, "pages": [1]}
    data["stats"]["document_replacement_chars"] = 2
    data["stats"]["document_private_use_chars"] = 0
    resp = ConvertResponse.model_validate(data)
    assert resp.text_repair.symbols == 3 and resp.text_repair.hyphens == 0 and resp.text_repair.pages == [1]
    assert resp.stats.document_replacement_chars == 2
    data["text_repair"] = {"symbols": 1, "surprise": 1}
    with pytest.raises(ValidationError):
        ConvertResponse.model_validate(data)
    for bad in ({"symbols": -1}, {"failures": -1}, {"pages": [0]}):
        data["text_repair"] = bad
        with pytest.raises(ValidationError):
            ConvertResponse.model_validate(data)
    data["text_repair"] = {}
    data["stats"]["document_private_use_chars"] = -1
    with pytest.raises(ValidationError):
        ConvertResponse.model_validate(data)


def test_table_figures_and_the_chunk_flag_are_optional_and_strict() -> None:
    from knowledge_hub.processing.contract import ConvertChunk, TableFigures

    assert TableFigures().unclear == 0
    huge = ({"unclear": 10**12}, {"not_split": 10**12})
    for bad in (*huge, {"unclear": -1}, {"unclear_pages": [0]}, {"carried": 1}):
        with pytest.raises(ValueError):
            TableFigures(**bad)
    base = {"text": "t", "embed_text": "t", "headings": [], "page_from": 1, "page_to": 1, "table": None,
            "boxes": []}
    assert ConvertChunk(**base).table_uncertain is None
    assert ConvertChunk(**base, table_uncertain=False).table_uncertain is False
