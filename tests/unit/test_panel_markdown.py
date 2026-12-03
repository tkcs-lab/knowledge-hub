"""The Markdown renderer of the dashboard: grammar cases run under node, source checks always run."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "tests" / "support" / "md_cases.json"
RUNNER = ROOT / "tests" / "support" / "md_run.mjs"
MD_JS = ROOT / "src" / "knowledge_hub" / "panel" / "static" / "md.js"


def _cases():
    return json.loads(CASES.read_text(encoding="utf-8"))


def test_case_file_covers_the_grammar():
    cases = _cases()
    assert len(cases) >= 25
    names = {c["name"] for c in cases}
    assert len(names) == len(cases)
    for needed in ("script tag as text", "javascript link as text", "html tag as text", "unclosed fence"):
        assert needed in names


@pytest.fixture(scope="module")
def results():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed; the renderer cases need it")
    done = subprocess.run(
        [node, str(RUNNER), str(CASES)], capture_output=True, text=True, timeout=60, check=True, cwd=ROOT
    )
    return {r["name"]: r for r in json.loads(done.stdout)}


@pytest.mark.parametrize("case", _cases(), ids=lambda c: c["name"])
def test_renderer_case(case, results):
    got = results[case["name"]]
    if "expect" in case:
        assert got["blocks"] == case["expect"]
    if "expect_raw_length" in case:
        assert got["blocks"] == [{"t": "raw", "length": case["expect_raw_length"]}]
    if "expect_type" in case:
        assert [b["t"] for b in got["blocks"]] == [case["expect_type"]]
    if "max_ms" in case:
        assert got["ms"] < case["max_ms"]


def test_md_js_has_no_dom_or_html_parsing():
    text = MD_JS.read_text(encoding="utf-8")
    banned = ("innerHTML", "outerHTML", "document.", "createElementNS", "DOMParser", "insertAdjacent")
    for bad in banned:
        assert bad not in text, bad
    assert "import " not in text


def test_md_js_exports_parse_and_render():
    text = MD_JS.read_text(encoding="utf-8")
    assert "export function parse(" in text
    assert "export function render(" in text
    assert 'rel: "noopener noreferrer"' in text
