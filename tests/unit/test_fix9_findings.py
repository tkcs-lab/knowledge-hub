"""Findings of the fix-9 review that a unit test can prove (plan 163): each test fails without its fix."""

from __future__ import annotations

from typing import Any

import pytest

from knowledge_hub.processing import builds

pytestmark = pytest.mark.unit


class _Cursor:
    def __init__(self, row: Any) -> None:
        self._row = row

    async def fetchone(self) -> Any:
        return self._row


class _Conn:
    def __init__(self, row: Any) -> None:
        self._row = row

    async def execute(self, *_: Any) -> _Cursor:
        return _Cursor(self._row)

    async def __aenter__(self) -> _Conn:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None


class _Pool:
    def __init__(self, row: Any) -> None:
        self._row = row

    def connection(self) -> _Conn:
        return _Conn(self._row)


# --- I: a staged rendition whose assessment names no derivation never builds ------------------------------


async def test_a_staged_rendition_whose_assessment_has_no_derivation_does_not_pass() -> None:
    pool = _Pool(("derivation-x", "assessment", "file", None))
    with pytest.raises(builds.IndexMismatch, match="another derivation"):
        await builds._check_artifact(pool, "r", "file")


async def test_the_exact_derivation_and_a_legacy_text_without_assessment_still_pass() -> None:
    await builds._check_artifact(_Pool(("derivation-x", "assessment", "file", "derivation-x")), "r", "file")
    await builds._check_artifact(_Pool((None, None, None, None)), "r", "file")
    with pytest.raises(builds.IndexMismatch, match="without an assessment"):
        await builds._check_artifact(_Pool(("derivation-x", None, None, None)), "r", "file")


# --- B: a changed route model identity recreates the hub, whose start writes kh.profile_state ---------------


def test_a_changed_model_revision_changes_the_hub_environment() -> None:
    import yaml

    from knowledge_hub.distribution.config import DeploymentConfig
    from knowledge_hub.distribution.render import render
    from tests.unit.test_model_host_example import FIXTURE, _kh

    raw = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    before = render(DeploymentConfig.model_validate(raw), _kh())["hub.env"]
    raw["converter"]["enhancement"]["model_revision"] = "rev-2"
    after = render(DeploymentConfig.model_validate(raw), _kh())
    assert "KH_ENHANCEMENT_SECURITY_SHA256=" in after["hub.env"] and after["hub.env"] != before
    assert after["enhancement-route.json"] == render(
        DeploymentConfig.model_validate({**raw, "converter": {**raw["converter"], "enhancement": {
            k: v for k, v in raw["converter"]["enhancement"].items() if k != "model_revision"}}}), _kh()
    )["enhancement-route.json"]  # the route file alone would not have recreated the hub
