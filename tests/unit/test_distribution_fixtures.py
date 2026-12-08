"""The CI job fixtures must pass the same validation khctl runs before setup (plan 112, p7)."""
from pathlib import Path

import pytest

from knowledge_hub.config import load_config
from knowledge_hub.distribution.config import load_deployment
from knowledge_hub.distribution.render import render

pytestmark = pytest.mark.unit

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "distribution"


def test_ci_fixtures_validate_and_render() -> None:
    deployment = load_deployment((FIXTURES / "deployment.ci.yaml").read_text())
    kh = load_config(FIXTURES / "kh.ci.yaml")
    assert "compose.env" in render(deployment, kh, image_override="knowledge-hub:ci")
