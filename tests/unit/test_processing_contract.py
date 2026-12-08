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
