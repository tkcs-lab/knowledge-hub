"""The REST API contract: models, route list and the committed OpenAPI file (plan 115, 3.8)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from knowledge_hub.api import models
from knowledge_hub.api.contract import ROUTES_ADMIN, ROUTES_HUB
from knowledge_hub.api.openapi import build_openapi

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
TITLE = "Knowledge Hub API"


def _render(doc: dict) -> str:
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


def test_committed_openapi_is_current():
    committed = (ROOT / "web" / "openapi.json").read_text(encoding="utf-8")
    assert committed == _render(build_openapi(ROUTES_HUB, TITLE)), (
        "web/openapi.json is stale: run `kh api openapi --which hub --out web/openapi.json`"
    )
    admin = (ROOT / "web" / "openapi-admin.json").read_text(encoding="utf-8")
    assert admin == _render(build_openapi(ROUTES_ADMIN, "Knowledge Hub admin API")), (
        "web/openapi-admin.json is stale: run `kh api openapi --which admin --out web/openapi-admin.json`"
    )


def test_every_hub_route_has_models():
    seen = set()
    for route in ROUTES_HUB:
        key = (route.method, route.path)
        assert key not in seen
        seen.add(key)
        assert route.summary
        if route.method == "POST":
            assert route.body_model is not None
        if route.path.endswith("/original"):
            assert route.answer_model is None
        else:
            assert route.answer_model is not None
    assert ("GET", "/api/v1/records/{id}") in seen
    assert ("POST", "/api/v1/reviews/{rev}/decision") in seen


def test_requests_forbid_extra_fields():
    request_models = [r.params_model for r in ROUTES_HUB if r.params_model] + [
        r.body_model for r in ROUTES_HUB if r.body_model
    ]
    assert request_models
    for model in request_models:
        assert model.model_config.get("extra") == "forbid", model.__name__
        assert model.model_json_schema().get("additionalProperties") is False
    with pytest.raises(ValueError):
        models.DecisionRequest.model_validate({"decision": "approve", "digest": "d", "extra": 1})
    with pytest.raises(ValueError):
        models.DocumentListParams.model_validate({"limit": 101})
    with pytest.raises(ValueError):
        models.SearchParams.model_validate({"q": "x", "limit": 51})


def test_openapi_is_deterministic():
    first = _render(build_openapi(ROUTES_HUB, TITLE))
    second = _render(build_openapi(list(reversed(ROUTES_HUB)), TITLE))
    assert first == second
    doc = json.loads(first)
    assert doc["openapi"] == "3.1.0"
    binary = doc["paths"]["/api/v1/documents/{id}/original"]["get"]["responses"]["200"]["content"]
    assert list(binary) == ["application/octet-stream"]


def test_paths_use_bare_uuid_parameters():
    doc = build_openapi(ROUTES_HUB, TITLE)
    for path, item in doc["paths"].items():
        assert path.startswith("/api/v1/")
        for operation in item.values():
            by_name = {p["name"]: p for p in operation["parameters"] if p["in"] == "path"}
            assert set(by_name) == set(re.findall(r"\{([^}]+)\}", path))
            for name, param in by_name.items():
                if name in ("id", "rev"):
                    assert param["schema"] == {"format": "uuid", "type": "string"}


def test_answers_carry_the_retrieval_fields_and_forbid_others():
    fields = {"assessment", "assessment_reasons", "recognition", "provisional"}
    assert fields <= set(models.SearchHit.model_fields) & set(models.DocumentDetail.model_fields)
    assert fields <= set(models.DocumentRow.model_fields)
    assert {"form_uncertain"} <= set(models.SearchHit.model_fields) & set(models.DocumentDetail.model_fields)
    for model in (models.SearchHit, models.DocumentDetail, models.DocumentRow):
        assert model.model_config.get("extra") == "forbid"
        for name in fields:  # optional: an older answer without them still validates
            assert not model.model_fields[name].is_required()
    assert models.SearchHit.model_fields["assessment"].annotation == models.AssessmentValue | None
    assert set(models.AssessmentValue.__args__) == {"not_assessed", "clear", "uncertain", "failed"}
    assert set(models.RecognitionKind.__args__) == {"native", "enhanced", "legacy"}


def test_the_document_answer_carries_findings_with_page_and_box():
    field = models.DocumentDetail.model_fields["findings"]
    assert not field.is_required() and field.annotation == list[models.FindingPlace] | None
    place = models.FindingPlace
    assert place.model_config.get("extra") == "forbid"
    assert set(place.model_fields) == {"check", "reason", "page", "box"}
    assert place.model_fields["page"].annotation == int | None
    assert place.model_fields["box"].annotation == list[float] | None
    assert not place.model_fields["page"].is_required() and not place.model_fields["box"].is_required()
    assert "findings" not in models.SearchHit.model_fields  # findings stay beside the document, not the hit


def test_the_review_answer_carries_the_candidate_and_the_decisions_the_ids_they_need():
    detail = models.ReviewDetail
    assert {"candidate", "index_ready", "hold_reason"} <= set(detail.model_fields)
    for name in ("candidate", "index_ready", "hold_reason"):
        assert not detail.model_fields[name].is_required()
    cand = models.ReviewCandidate
    assert {"rendition", "build", "assessment", "differences", "allowed_decisions"} <= set(cand.model_fields)
    assert set(models.DecisionValue.__args__) >= {
        "promote_candidate", "reject_candidate", "rollback", "verify", "override", "accept_native"}
    req = models.DecisionRequest
    assert {"build", "assessment", "derivation", "accept", "unmet", "accepted_findings"} <= set(
        req.model_fields)
    assert req.model_config.get("extra") == "forbid"
    with pytest.raises(ValidationError):
        req.model_validate({"decision": "override", "digest": "d", "unmet": ["not_a_rule"]})
    with pytest.raises(ValidationError):
        req.model_validate({"decision": "verify", "digest": "d", "accepted_findings": [{}] * 201})
    assert models.CandidateFinding.model_fields.keys() == {"check", "reason", "page", "box"}


def test_every_error_code_the_rest_api_answers_is_in_the_contract():
    """Review finding F9: the codes of web/reviews.py and the guard, and the reason fields of a held text."""
    codes = set(models.ErrorCode.__args__)
    for name in ("guard.py", "reviews.py", "content.py", "routes.py"):
        text = (ROOT / "src" / "knowledge_hub" / "web" / name).read_text(encoding="utf-8")
        for found in re.findall(r'error_response\(\d+, "([a-z_]+)"', text):
            assert found in codes, (name, found)
    assert {"publication_held", "index_not_ready", "override_refused"} <= codes
    held = models.ErrorAnswer.model_validate({"error": "publication_held", "message": "m",
                                              "reason": "awaiting_enhancement",
                                              "reasons": ["awaiting_enhancement"]})
    assert held.reason == "awaiting_enhancement"
    errors = (ROOT / "web" / "src" / "shared" / "api" / "errors.ts").read_text(encoding="utf-8")
    assert all(f'"{c}"' in errors for c in codes)
