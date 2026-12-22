"""The admin API models: the answers of the existing panel routes validate; the new ones leak nothing."""

from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from knowledge_hub.api import admin_models as a
from knowledge_hub.api.contract import ROUTES_ADMIN
from knowledge_hub.panel import api_read, stats
from tests.unit.test_panel_read_api import _config, setup  # noqa: F401  (the fixture and its config)

pytestmark = pytest.mark.unit


def test_existing_panel_answers_validate(setup, monkeypatch):  # noqa: F811
    client, _, _ = setup

    async def load_authority(pool):
        return [{"name": "T0", "rank": 0, "weight": 1.0, "description": "canonical"}]

    monkeypatch.setattr(api_read, "load_authority", load_authority)
    client = TestClient(client.app, base_url="http://panel.test")

    me = a.AdminMe.model_validate(client.get("/api/me").json())
    assert me.email == "admin@example.test"
    labels = a.LabelList.model_validate(client.get("/api/labels").json())
    assert [row.name for row in labels.labels] == ["ember", "old"]
    authority = a.AuthorityAnswer.model_validate(client.get("/api/authority").json())
    assert authority.authority[0].name == "T0"
    groups = a.GroupList.model_validate(client.get("/api/groups").json())
    assert {g.name for g in groups.groups} == {"all", "ops", "dir"}
    assert all(g.local_only is False and g.local_only_applied is False for g in groups.groups)
    assert stats.empty_group_stats().keys() == a.GroupStats.model_fields.keys()


def _keys(node) -> set[str]:
    """Every property name at any depth of a JSON schema."""
    found: set[str] = set()
    if isinstance(node, dict):
        found |= set(node.get("properties", {}))
        for value in node.values():
            found |= _keys(value)
    elif isinstance(node, list):
        for value in node:
            found |= _keys(value)
    return found


def test_usage_answer_has_no_query_field():
    schema = a.UsageAnswer.model_json_schema()
    names = _keys(schema)
    assert names  # the walk found the fields
    assert not names & {"query", "query_norm", "who"}
    assert "who" not in json.dumps(schema)


def test_key_row_has_no_secret():
    for model in (a.KeyRow, a.KeyList):
        assert "secret_sha256" not in json.dumps(model.model_json_schema())
    assert "secret_sha256" not in a.KeyRow.model_fields


def test_admin_routes_are_unique_and_complete():
    seen = [(r.method, r.path) for r in ROUTES_ADMIN]
    assert len(seen) == len(set(seen))
    for needed in [
        ("GET", "/api/me"),
        ("POST", "/api/ops"),
        ("GET", "/api/ops/{id}"),
        ("GET", "/api/renditions"),
        ("GET", "/api/usage"),
    ]:
        assert needed in seen


