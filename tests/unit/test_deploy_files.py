"""Static checks of the deployment files (the image build itself is a manual step)."""

from __future__ import annotations

import re
from pathlib import Path

from knowledge_hub.config import load_config

ROOT = Path(__file__).resolve().parents[2]


def test_example_config_loads():
    cfg = load_config(ROOT / "deploy" / "kh.example.yaml")
    assert set(cfg.groups) == {"all", "mgmt"}
    assert len(cfg.labels) == 2
    assert {m for g in cfg.groups.values() for m in g.members} <= set(cfg.people)


def test_dockerfile():
    text = (ROOT / "Dockerfile").read_text()
    users = re.findall(r"^USER\s+(\S+)", text, re.M)
    assert users and users[-1] not in ("root", "0")
    assert "latest" not in text.lower()
    assert re.search(r'^ENTRYPOINT\s+\["kh"\]', text, re.M)
    assert re.search(r'^CMD\s+\["serve"\]', text, re.M)


def test_convert_image_pip_ignores_pip_config_and_environment():
    text = (ROOT / "Dockerfile.convert").read_text().replace("\\\n", " ")
    installs = re.findall(r"[^&\n]*pip install[^&\n]*", text)
    assert len(installs) == 2
    for command in installs:
        assert "PIP_CONFIG_FILE=/dev/null python -m pip install --isolated " in command, command


def test_example_config_documents_pdf_policy():
    text = (ROOT / "deploy" / "kh.example.yaml").read_text()
    assert "application/pdf" in text
    assert all(line.lstrip().startswith("#") for line in text.splitlines() if "application/pdf" in line)


def test_example_config_has_admins():
    cfg = load_config(ROOT / "deploy" / "kh.example.yaml")
    assert isinstance(cfg.admins, list) and cfg.admins
