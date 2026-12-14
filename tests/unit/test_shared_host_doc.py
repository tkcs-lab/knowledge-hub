"""The complete deployment.yaml of docs/guides/shared-host.md loads and renders (plan 118, p13)."""

import re
from pathlib import Path

import pytest
import yaml

from knowledge_hub.config import parse_config
from knowledge_hub.distribution import versions
from knowledge_hub.distribution.config import load_deployment
from knowledge_hub.distribution.render import render

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "guides" / "shared-host.md"
SAMPLE_IMAGE = "ghcr.io/x/y:1@sha256:" + "0" * 64


def _block() -> str:
    found = re.findall(r"^```yaml deployment-dell\n(.*?)^```$", GUIDE.read_text(), re.S | re.M)
    assert len(found) == 1, "the guide must hold exactly one 'yaml deployment-dell' block"
    return found[0]


def _render(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setattr(versions, "CONVERT_IMAGE", SAMPLE_IMAGE)
    deployment = load_deployment(_block())
    example = ROOT / "src" / "knowledge_hub" / "distribution" / "bundle" / "kh.example.yaml"
    kh = parse_config(yaml.safe_load(example.read_text()))
    return render(deployment, kh)


def _env(text: str) -> dict[str, str]:
    pairs = (line.split("=", 1) for line in text.splitlines() if line and not line.startswith("#"))
    return {k: v.strip("'") for k, v in pairs}


def test_dell_example_renders_in_external_mode(monkeypatch):
    compose = _env(_render(monkeypatch)["compose.env"])
    assert "managed-ollama" not in compose["COMPOSE_PROFILES"].split(",")
    assert "convert" in compose["COMPOSE_PROFILES"].split(",")
    assert compose["KH_CONVERTER_IMAGE"] == SAMPLE_IMAGE


def test_dell_example_values(monkeypatch):
    files = _render(monkeypatch)
    hub = _env(files["hub.env"])
    assert hub["KH_OLLAMA_URL"] == "http://192.168.121.100:11434"
    assert hub["KH_EMBED_MODEL"] == "bge-m3"
    compose = _env(files["compose.env"])
    assert (compose["KH_HUB_PORT"], compose["KH_PANEL_PORT"]) == ("8480", "8481")
