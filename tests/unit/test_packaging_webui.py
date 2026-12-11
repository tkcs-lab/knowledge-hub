"""Packaging of the built web application (plan 115, 3.17)."""

import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.unit


def test_package_data_globs() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]["package-data"]
    assert data["knowledge_hub.webui"] == ["dist/**/*"]
    assert data["knowledge_hub.panel.webui"] == ["dist/**/*"]


def test_webui_packages_exist() -> None:
    assert (ROOT / "src/knowledge_hub/webui/__init__.py").is_file()
    assert (ROOT / "src/knowledge_hub/panel/webui/__init__.py").is_file()


def test_gitignore_lines() -> None:
    lines = set((ROOT / ".gitignore").read_text().splitlines())
    assert {
        "web/node_modules/",
        "web/dist/",
        "web/test-results/",
        "web/playwright-report/",
        "src/knowledge_hub/webui/dist/",
        "src/knowledge_hub/panel/webui/dist/",
    } <= lines


def test_dockerfile_web_stage() -> None:
    text = (ROOT / "Dockerfile").read_text()
    assert "AS web" in text
    assert "--from=web /web/dist/reader" in text
    assert "--from=web /web/dist/admin" in text
