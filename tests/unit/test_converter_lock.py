"""The converter lock file, its inputs hash and the publish workflow (plan 118, 3.7)."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest
import yaml

from kh_convert import __version__ as convert_version
from knowledge_hub.distribution import versions

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
LOCK_PATH = ROOT / "src" / "knowledge_hub" / "distribution" / "converter.lock.json"
WORKFLOW = ROOT / ".github" / "workflows" / "convert-release.yml"


def _lock() -> dict:
    return json.loads(LOCK_PATH.read_text(encoding="utf-8"))


def test_lock_has_the_keys() -> None:
    lock = _lock()
    assert set(lock) == {"image", "version", "digest", "docling", "platforms", "inputs_sha256"}
    assert lock["platforms"] == ["linux/amd64", "linux/arm64"]


def test_lock_version_equals_converter_version() -> None:
    assert _lock()["version"] == convert_version


def test_docling_matches_requirements() -> None:
    pins = re.findall(r"^docling-slim==(\S+)", (ROOT / "convert" / "requirements.txt").read_text(), re.M)
    assert pins == [_lock()["docling"]]


def test_digest_is_null_or_sha256() -> None:
    digest = _lock()["digest"]
    assert digest is None or re.fullmatch(r"sha256:[0-9a-f]{64}", digest)


def test_inputs_hash_matches_lock() -> None:
    script = ROOT / "scripts" / "convert_inputs_hash.py"
    spec = importlib.util.spec_from_file_location("convert_inputs_hash", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.compute() == _lock()["inputs_sha256"], module.MESSAGE


def test_convert_image_is_none_exactly_when_digest_is_null() -> None:
    assert (versions.CONVERT_IMAGE is None) == (_lock()["digest"] is None)
    assert versions.as_dict()["converter_image"] == versions.CONVERT_IMAGE
    assert versions.as_dict()["docling_version"] == _lock()["docling"]


def test_workflow_actions_are_pinned() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    uses = re.findall(r"^\s*(?:-\s*)?uses:\s*(\S+)", text, re.M)
    assert uses
    for ref in uses:
        if re.fullmatch(r"actions/[\w-]+@v4", ref):
            continue
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", ref), ref


def test_workflow_runs_the_offline_self_test() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "--network none" in text
    assert "kh_convert.selftest" in text
    assert "pull_request" not in text


def test_workflow_permission_split() -> None:
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert wf["permissions"] == {"contents": "read"}
    jobs = wf["jobs"]
    assert jobs["build"]["permissions"] == {"contents": "read"}
    assert "environment" not in jobs["build"]
    for name in ("push", "publish"):
        assert jobs[name]["permissions"] == {"contents": "read", "packages": "write"}, name
        assert jobs[name]["environment"] == "release", name
        assert "inputs.dry_run == false" in jobs[name]["if"], name
    assert [n for n, j in jobs.items() if "packages" in j.get("permissions", {})] == ["push", "publish"]
