"""The isolated Open WebUI profile (plan 128, 3.8): no other way out than the gateway."""

import re
import subprocess
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2] / "deploy" / "open-webui-local"

ENV_VALUES = {
    "ENABLE_PERSISTENT_CONFIG": "false",
    "ENABLE_SIGNUP": "false",
    "ENABLE_OPENAI_API": "false",
    "ENABLE_WEB_SEARCH": "false",
    "ENABLE_CODE_EXECUTION": "false",
    "ENABLE_CODE_INTERPRETER": "false",
    "ENABLE_IMAGE_GENERATION": "false",
    "ENABLE_COMMUNITY_SHARING": "false",
    "ENABLE_VERSION_UPDATE_CHECK": "false",
    "OFFLINE_MODE": "true",
    "RAG_EMBEDDING_ENGINE": "ollama",
    "TOOL_SERVER_CONNECTIONS": "[]",
    "ENABLE_DIRECT_CONNECTIONS": "false",
}


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load((ROOT / "compose.yaml").read_text())


def env_file(name: str = "env.example") -> dict[str, str]:
    out = {}
    for line in (ROOT / name).read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            out[key.strip()] = value.strip()
    return out


def test_two_services_with_pinned_images(compose):
    assert set(compose["services"]) == {"open-webui", "gateway"}
    assert compose["services"]["open-webui"]["image"] == "ghcr.io/open-webui/open-webui:v0.14.3"
    assert compose["services"]["gateway"]["image"] == "nginx:1.28-alpine"


def test_application_only_on_internal_network(compose):
    assert compose["networks"]["inside"]["internal"] is True
    assert not compose["networks"]["outside"].get("internal")
    app = compose["services"]["open-webui"]
    assert list(app["networks"]) == ["inside"]
    assert "ports" not in app
    assert app.get("network_mode") is None
    assert "extra_hosts" not in app


def test_gateway_networks_and_ports(compose):
    gw = compose["services"]["gateway"]
    assert set(gw["networks"]) == {"inside", "outside"}
    assert "${HUB_PRIVATE_HOST}" in gw["networks"]["inside"]["aliases"]
    for port in gw["ports"]:
        assert str(port).startswith("127.0.0.1:")


def test_own_volume(compose):
    app = compose["services"]["open-webui"]
    assert any(str(v).startswith("open-webui-local-data:") for v in app["volumes"])
    assert "open-webui-local-data" in compose["volumes"]


def test_gateway_forwards_to_exactly_two_destinations():
    text = (ROOT / "gateway.conf.template").read_text()
    proxied = re.findall(r"^\s*proxy_pass\s+(\S+);", text, re.M)
    streams = [p for p in proxied if "open-webui" not in p]
    assert sorted(streams) == sorted(["${OLLAMA_HOST}:${OLLAMA_PORT}", "${HUB_UPSTREAM}:443"])
    # the only other forward is the web UI to the application itself
    assert [p for p in proxied if "open-webui" in p] == ["http://open-webui:8080"]
    assert "stream {" in text
    assert "resolver" not in text


def test_env_values_of_the_profile():
    env = env_file()
    for key, value in ENV_VALUES.items():
        assert env.get(key) == value, key
    assert env["WEBUI_URL"].startswith("https://")
    assert env["OLLAMA_BASE_URL"].startswith("http://gateway:")
    assert "WEBUI_SECRET_KEY" not in env


def test_upstream_is_not_the_alias(compose):
    """The alias resolves to the gateway itself, so forwarding to it would loop."""
    env = env_file()
    assert env["HUB_UPSTREAM"] and env["HUB_UPSTREAM"] != env["HUB_PRIVATE_HOST"]
    gw = compose["services"]["gateway"]
    assert gw["networks"]["inside"]["aliases"] == ["${HUB_PRIVATE_HOST}"]
    assert gw["environment"]["HUB_UPSTREAM"] == "${HUB_UPSTREAM}"
    assert "HUB_PRIVATE_HOST" not in gw["environment"]
    assert "$$HUB_UPSTREAM" in " ".join(gw["command"])


def test_check_script_syntax_and_probes():
    script = ROOT / "check.sh"
    subprocess.run(["bash", "-n", str(script)], check=True)
    text = script.read_text()
    for probe in (
        "1.1.1.1 443",
        "8.8.8.8 53",
        "api.openai.com 443",
        "huggingface.co 443",
        "github.com 443",
    ):
        assert probe in text
    assert "HUB_PUBLIC_HOST" in text and "HUB_PRIVATE_HOST" in text
    assert '"$HUB_UPSTREAM" = "$HUB_PRIVATE_HOST"' in text
    assert "https://" in text and ".well-known/oauth-authorization-server" in text
    assert "exit 1" in text
