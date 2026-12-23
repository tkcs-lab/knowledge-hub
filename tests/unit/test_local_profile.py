"""The isolated Open WebUI profile (plan 128, 3.8): no other way out than the gateway."""

import os
import re
import shutil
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


# --- check.sh against a fake docker: each probe is answered from a list of what "connects" ---------------

FAKE_DOCKER = """#!/usr/bin/env bash
# compose --env-file E --env-file S exec -T open-webui python3 -c CODE ARGS...: answer by the ARGS
while [ "$1" != "-c" ]; do shift; done
shift 2
echo "$*" >> "$FAKE_LOG"
grep -qxF -- "$*" "$FAKE_REACH"
"""

GOOD = (
    "gateway 11434",
    "http://gateway:11434/api/version",
    "kb-local.example.internal 443",
    "https://kb-local.example.internal/.well-known/oauth-authorization-server",
)


def run_check(tmp_path: Path, reach, env_text: str | None = None) -> subprocess.CompletedProcess:
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    shutil.copy(ROOT / "check.sh", deploy / "check.sh")
    (deploy / "env").write_text(env_text if env_text is not None else (ROOT / "env.example").read_text())
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    (tmp_path / "reach").write_text("".join(f"{line}\n" for line in reach))
    (tmp_path / "log").write_text("")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "FAKE_REACH": str(tmp_path / "reach"),
        "FAKE_LOG": str(tmp_path / "log"),
    }
    return subprocess.run(
        ["bash", str(deploy / "check.sh")], env=env, capture_output=True, text=True, timeout=60
    )


def test_check_passes_when_only_the_two_destinations_answer(tmp_path):
    done = run_check(tmp_path, GOOD)
    assert done.returncode == 0, done.stdout
    assert "check: ok" in done.stdout


def test_check_needs_ollama_behind_the_gateway(tmp_path):
    """nginx listens even when Ollama is stopped: only an answer to /api/version proves the model host."""
    done = run_check(tmp_path, [g for g in GOOD if "api/version" not in g])
    assert done.returncode == 1
    assert "FAIL" in done.stdout and "api/version" in done.stdout


def test_check_fails_when_an_outside_name_resolves(tmp_path):
    done = run_check(tmp_path, [*GOOD, "api.openai.com"])
    assert done.returncode == 1
    assert "FAIL" in done.stdout and "resolves api.openai.com" in done.stdout
    assert "api.openai.com" in (tmp_path / "log").read_text().splitlines()


def test_check_reads_the_env_file_as_data_not_as_shell(tmp_path):
    marker = tmp_path / "ran"
    text = (ROOT / "env.example").read_text().replace(
        "HUB_PUBLIC_HOST=kh.example.com", f"HUB_PUBLIC_HOST=$(touch {marker})"
    )
    done = run_check(tmp_path, GOOD, text)
    assert not marker.exists()
    assert done.returncode == 0, done.stdout + done.stderr
    # the value is one argument: host and port are two, never split by the shell
    assert f"$(touch {marker}) 443" in (tmp_path / "log").read_text().splitlines()
    assert done.stdout.count("blocked $(touch") == 1


def test_check_refuses_an_env_file_without_a_required_name(tmp_path):
    text = "".join(
        line + "\n" for line in (ROOT / "env.example").read_text().splitlines() if "HUB_UPSTREAM" not in line
    )
    done = run_check(tmp_path, GOOD, text)
    assert done.returncode != 0 and "HUB_UPSTREAM is not set" in done.stderr
    assert (tmp_path / "log").read_text() == ""


def test_check_script_is_strict():
    text = (ROOT / "check.sh").read_text()
    assert "set -euo pipefail" in text
    assert not re.search(r"^\s*(\.|source)\s", text, re.M)
    assert 'probe "$1" "$2"' in text and "probe $" not in text


def test_the_secret_key_exception_is_documented():
    guide = (ROOT.parents[1] / "docs" / "guides" / "local-confidential.md").read_text()
    assert "WEBUI_SECRET_KEY" in guide and "docker inspect" in guide
    assert "docker inspect" in (ROOT / "env.example").read_text()


def test_check_fails_when_the_docker_host_answers(tmp_path):
    """An internal network can still reach services on the host's bridge address (port 22 here)."""
    done = run_check(tmp_path, [*GOOD, "22"])
    assert done.returncode == 1
    assert "FAIL" in done.stdout and "reaches the Docker host on 22" in done.stdout
    for port in ("22", "80", "443"):
        assert port in (tmp_path / "log").read_text().splitlines()


def test_check_fails_when_a_lan_host_answers(tmp_path):
    done = run_check(tmp_path, [*GOOD, "192.168.1.1 443"])
    assert done.returncode == 1
    assert "FAIL  reaches 192.168.1.1 443" in done.stdout


def test_check_needs_a_lan_probe_host(tmp_path):
    lines = (ROOT / "env.example").read_text().splitlines()
    text = "".join(line + "\n" for line in lines if "LAN_PROBE_HOST" not in line)
    done = run_check(tmp_path, GOOD, text)
    assert done.returncode != 0 and "LAN_PROBE_HOST is not set" in done.stderr


def test_the_guide_documents_the_host_firewall_rule():
    guide = (ROOT.parents[1] / "docs" / "guides" / "local-confidential.md").read_text()
    assert "LAN_PROBE_HOST" in guide and "iptables" in guide and "INPUT" in guide
    assert "LAN_PROBE_HOST" in (ROOT / "env.example").read_text()
