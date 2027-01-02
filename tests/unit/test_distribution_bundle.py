"""Static checks of the compose bundle and the export (plan 112, 3.2 and 3.6)."""

from __future__ import annotations

import io
import re
import tarfile
from importlib import resources
from pathlib import Path

import pytest
import yaml

from knowledge_hub import app, cli
from knowledge_hub.distribution import versions
from knowledge_hub.distribution.cli import WRAPPER, export_tar

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "src" / "knowledge_hub" / "distribution" / "bundle"
KH_SERVICES = (
    "knowledge-hub",
    "knowledge-hub-panel",
    "knowledge-hub-directory",
    "knowledge-hub-jobs",
    "knowledge-hub-local",
    "kh-convert",
    "kh-vlm-gate",
    "kh-convert-enhance",
    "kh-docvlm-gate",
)


def _compose() -> dict:
    return yaml.safe_load((BUNDLE / "compose.yaml").read_text())


def test_internal_networks():
    nets = _compose()["networks"]
    assert set(nets) == {
        "db",
        "s3",
        "kh",
        "convert",
        "vlm",
        "convert-enhance",
        "docvlm",
        "docvlm-out",
        "egress",
    }
    for name, spec in nets.items():
        assert bool((spec or {}).get("internal")) is (name not in ("egress", "docvlm-out")), name
    used = {n for s in _compose()["services"].values() for n in s.get("networks", [])}
    assert used <= set(nets)


def test_no_secret_values():
    text = (BUNDLE / "compose.yaml").read_text()
    for name, svc in _compose()["services"].items():
        for key, value in (svc.get("environment") or {}).items():
            if re.search(r"(PASSWORD|TOKEN|KEY|HMAC|SECRET|CREDENTIALS)", key):
                assert key.endswith("_FILE"), (name, key)
                assert str(value).startswith("/run/secrets/"), (name, key)
    assert not re.search(r"(?i)(password|token|secret)\s*[:=]\s*[\"']?[A-Za-z0-9+/]{16,}", text)


def test_hub_stop_grace_is_above_the_exit_deadline():
    # request grace, one drain for all workers and three pools of 5 s each fit into the exit deadline
    assert cli.REQUEST_GRACE_SECONDS + app.DRAIN_SECONDS + 15 < cli.EXIT_DEADLINE_SECONDS
    services = _compose()["services"]
    for name in ("knowledge-hub", "knowledge-hub-local"):
        grace = services[name]["stop_grace_period"]
        assert re.fullmatch(r"\d+s", grace), (name, grace)
        assert int(grace[:-1]) > cli.EXIT_DEADLINE_SECONDS, (name, grace)


def test_compose_has_no_version_literal():
    for name, svc in _compose()["services"].items():
        image = svc["image"]
        assert re.fullmatch(r"\$\{[A-Z_]+\}", image), (name, image)
        assert not re.search(r":\d", image), (name, image)


def test_superuser_and_admin_token_only_in_init():
    services = _compose()["services"]
    for secret, allowed in (
        ("pg_superuser_password", {"kh-init", "postgres"}),
        ("garage_admin_token", {"kh-init", "garage"}),
    ):
        holders = {n for n, s in services.items() if secret in s.get("secrets", [])}
        assert holders == allowed, secret
    assert "pg_superuser_password" not in services["knowledge-hub-panel"]["secrets"]
    assert "garage_admin_token" not in services["knowledge-hub-panel"]["secrets"]


def test_tools_profile():
    services = _compose()["services"]
    for name, profiles in (
        ("kh-init", ["tools"]),
        ("kh-embed-check", ["tools"]),
        ("ollama-pull", ["managed-tools"]),
    ):
        assert services[name]["profiles"] == profiles
        assert "restart" not in services[name]


def test_ollama_is_managed_only_and_optional_for_the_hub():
    services = _compose()["services"]
    assert services["ollama"]["profiles"] == ["managed-ollama"]
    dep = services["knowledge-hub"]["depends_on"]["ollama"]
    assert dep == {"condition": "service_healthy", "required": False}


def test_embed_check_holds_nothing_but_egress():
    svc = _compose()["services"]["kh-embed-check"]
    assert svc["networks"] == ["egress"]
    assert "secrets" not in svc and "volumes" not in svc
    assert svc["cap_drop"] == ["ALL"]


def test_embed_check_has_memory_and_pid_limits():
    svc = _compose()["services"]["kh-embed-check"]
    assert svc["mem_limit"] == "512m" and svc["pids_limit"] == 128


def test_ports_templated():
    services = _compose()["services"]
    assert services["knowledge-hub"]["ports"] == ["${KH_BIND_ADDRESS}:${KH_HUB_PORT}:8080"]
    assert services["knowledge-hub-panel"]["ports"] == ["${KH_BIND_ADDRESS}:${KH_PANEL_PORT}:8081"]
    for name, svc in services.items():
        if name not in ("knowledge-hub", "knowledge-hub-panel", "knowledge-hub-local"):
            assert "ports" not in svc, name


def test_every_secret_declared():
    data = _compose()
    declared = data["secrets"]
    for name, spec in declared.items():
        assert spec == {"file": f"./secrets/{name}"}
    used = {s for svc in data["services"].values() for s in svc.get("secrets", [])}
    assert used <= set(declared)
    assert set(declared) == {
        *("pg_superuser_password", "pg_kh_migrator", "pg_kh_app", "pg_kh_indexer", "pg_kh_review"),
        *("garage_rpc_secret", "garage_admin_token", "kh_s3_access_key", "kh_s3_secret_key"),
        *("kh_cursor_key", "kh_session_key", "kh_panel_session_key", "kh_metrics_token"),
        *("kh_convert_token", "kh_oidc_client_secret", "kh_panel_oidc_client_secret"),
        *("kh_directory_google_key", "kh_directory_keycloak_secret", "kh_local_session_key"),
        *("kh_vlm_gate_token", "kh_vlm_api_key"),
        *("kh_convert_enhance_token", "kh_docvlm_gate_token", "kh_docvlm_api_key"),
    }


def test_session_key_replaces_the_review_key():
    services = _compose()["services"]
    assert "kh_session_key" in services["knowledge-hub"]["secrets"]
    assert not any("kh_review_key" in svc.get("secrets", []) for svc in services.values())
    khctl = (BUNDLE / "khctl").read_text()
    assert "kh_session_key:token" in khctl and "kh_review_key" not in khctl


def test_local_service_mounts_no_migrator_password():
    """Scenario: Local service starts only when enabled (profile local, which local_hub.enabled sets)."""
    services = _compose()["services"]
    hub, local = services["knowledge-hub"], services["knowledge-hub-local"]
    assert local["profiles"] == ["local"]
    assert local["image"] == hub["image"] and local.get("command") == hub.get("command")
    assert local["env_file"] == "./generated/local.env"
    assert local["ports"] == ["${KH_LOCAL_BIND_ADDRESS}:${KH_LOCAL_PORT}:8080"]
    assert local["networks"] == ["db", "s3", "kh", "convert", "egress"]
    assert "pg_kh_migrator" not in local["secrets"]
    assert "kh_session_key" not in local["secrets"] and "kh_local_session_key" in local["secrets"]
    expected = {s for s in hub["secrets"] if s not in ("pg_kh_migrator", "kh_session_key")}
    assert set(local["secrets"]) == expected | {"kh_local_session_key"}
    assert "kh_local_session_key" in services["kh-init"]["secrets"]
    holders = {n for n, s in services.items() if "kh_local_session_key" in s.get("secrets", [])}
    assert holders == {"knowledge-hub-local", "kh-init"}
    assert local["read_only"] is True and local["cap_drop"] == ["ALL"]


def test_kh_services_are_hardened():
    services = _compose()["services"]
    for name in KH_SERVICES:
        svc = services[name]
        assert svc["read_only"] is True and svc["cap_drop"] == ["ALL"], name
        assert svc["security_opt"] == ["no-new-privileges:true"], name
        assert svc["restart"] == "unless-stopped", name


def test_kh_example_copy_identical():
    assert (BUNDLE / "kh.example.yaml").read_bytes() == (ROOT / "deploy" / "kh.example.yaml").read_bytes()


def test_deployment_example_loads():
    from knowledge_hub.distribution.config import load_deployment

    load_deployment((BUNDLE / "deployment.example.yaml").read_text())


def test_deployment_example_names_local_hub_and_the_interface_switches():
    """The example holds no ``local`` block, active or commented; the commented ``local_hub`` block loads."""
    from knowledge_hub.distribution.config import load_deployment

    text = (BUNDLE / "deployment.example.yaml").read_text()
    assert not re.search(r"^#? ?local:", text, re.M)
    assert "# local_hub:" in text
    cfg = load_deployment(text)
    assert (cfg.hub.web_app, cfg.hub.read_page, cfg.hub.mcp) == (False, None, True)
    block = text[text.index("# local_hub:") : text.index("\npublic_bind:")]
    uncommented = "\n".join(line.removeprefix("# ").removeprefix("#") for line in block.splitlines())
    local = yaml.safe_load(uncommented)["local_hub"]
    assert {k: local[k] for k in ("web_app", "read_page", "mcp")} == {
        "web_app": True,
        "read_page": True,
        "mcp": True,
    }
    assert "local_hub.enabled" in (BUNDLE / "compose.yaml").read_text()


def test_bundle_is_package_data():
    assert (resources.files("knowledge_hub.distribution") / "bundle" / "compose.yaml").is_file()
    assert "distribution/bundle/*" in (ROOT / "pyproject.toml").read_text()


def test_export_tar_members():
    out = io.BytesIO()
    export_tar(out)
    out.seek(0)
    with tarfile.open(fileobj=out) as tar:
        members = {m.name: m for m in tar.getmembers()}
        prefix = f"releases/{versions.PRODUCT}/"
        assert "current" not in members
        assert members["khctl"].mode == 0o755
        assert tar.extractfile("khctl").read().decode() == WRAPPER
        for name in ("compose.yaml", "deployment.example.yaml", "kh.example.yaml", "VERSIONS.json"):
            assert members[prefix + name].mode == 0o644, name
        assert tar.extractfile(prefix + "compose.yaml").read() == (BUNDLE / "compose.yaml").read_bytes()
        if (BUNDLE / "khctl").is_file():
            assert members[prefix + "khctl"].mode == 0o755
        else:
            assert prefix + "khctl" not in members
        assert all(n == "khctl" or n.startswith(prefix) for n in members)
        text = tar.extractfile(prefix + "VERSIONS.json").read().decode()
        assert f'"product": "{versions.PRODUCT}"' in text


def test_tool_services_are_hardened():
    services = _compose()["services"]
    for name in ("kh-init", "kh-embed-check", "ollama-pull"):
        assert services[name]["cap_drop"] == ["ALL"], name
        assert services[name]["security_opt"] == ["no-new-privileges:true"], name
    assert services["kh-init"]["read_only"] is True
    assert services["kh-init"]["tmpfs"] == ["/tmp"]


def test_wrapper_runs_the_release_before_current_exists(tmp_path):
    import subprocess

    out = io.BytesIO()
    export_tar(out)
    out.seek(0)
    with tarfile.open(fileobj=out) as tar:
        tar.extractall(tmp_path, filter="data")
    stub = tmp_path / "releases" / versions.PRODUCT / "khctl"
    stub.write_text('#!/bin/sh\necho "ran $*"\n')
    stub.chmod(0o755)
    assert not (tmp_path / "current").exists()
    r = subprocess.run([str(tmp_path / "khctl"), "setup"], capture_output=True, text=True)
    assert (r.returncode, r.stdout) == (0, "ran setup\n"), r.stderr
    (tmp_path / "current").symlink_to(f"releases/{versions.PRODUCT}")
    r = subprocess.run([str(tmp_path / "khctl"), "status"], capture_output=True, text=True)
    assert (r.returncode, r.stdout) == (0, "ran status\n"), r.stderr


def test_kh_convert_has_a_health_check():
    hc = _compose()["services"]["kh-convert"]["healthcheck"]
    cmd = " ".join(hc["test"])
    assert "/v1/info" in cmd
    assert "kh_convert_token" in cmd
    assert (hc["interval"], hc["timeout"], hc["retries"], hc["start_period"]) == ("30s", "20s", 3, "60s")


def test_resource_limits_are_templated():
    services = _compose()["services"]
    assert services["knowledge-hub"]["mem_limit"] == "${KH_HUB_MEMORY}"
    assert services["postgres"]["mem_limit"] == "${KH_POSTGRES_MEMORY}"
    assert services["garage"]["mem_limit"] == "${KH_GARAGE_MEMORY}"
    assert services["kh-convert"]["cpus"] == "${KH_CONVERTER_CPUS}"
    assert "cpus: 6" not in (BUNDLE / "compose.yaml").read_text()


def test_converter_has_no_way_out():
    services = _compose()["services"]
    convert, gate = services["kh-convert"], services["kh-vlm-gate"]
    assert set(convert["networks"]) == {"convert", "vlm"}
    assert convert["networks"]["convert"] == {"aliases": ["kh-private-convert"]}
    assert "egress" not in convert["networks"]
    assert "kh_vlm_api_key" not in convert["secrets"]
    assert "kh_vlm_gate_token" in convert["secrets"]
    assert convert["env_file"] == "./generated/convert.env"
    assert _compose()["networks"]["vlm"] == {"internal": True}
    assert set(gate["networks"]) == {"vlm", "egress"}
    assert gate["networks"]["vlm"] == {"aliases": ["kh-private-vlm-gate"]}
    assert set(gate["secrets"]) == {"kh_vlm_gate_token", "kh_vlm_api_key"}
    for name, svc in services.items():
        if name not in ("kh-convert", "kh-vlm-gate"):
            assert "vlm" not in svc.get("networks", []), name
            assert "kh-private-vlm-gate" not in str(svc.get("networks", "")), name
            assert "kh_vlm_api_key" not in svc.get("secrets", []), name


def test_vlm_gate_service():
    gate = _compose()["services"]["kh-vlm-gate"]
    assert gate["profiles"] == ["vlm"]
    assert gate["image"] == "${KH_IMAGE}"
    assert gate["entrypoint"] == ["kh", "distribution", "vlm-gate"]
    assert gate["mem_limit"] == "256m"
    assert gate["pids_limit"] == 64
    assert gate["env_file"] == "./generated/vlm-gate.env"
    assert "/healthz" in gate["healthcheck"]["test"][-1]


def test_gate_token_is_recreatable_not_generated():
    khctl = (BUNDLE / "khctl").read_text()
    generated = khctl.split('GENERATED_SECRETS="', 1)[1].split('"', 1)[0]
    assert "kh_vlm_gate_token" not in generated
    recreatable = khctl.split('RECREATABLE_SECRETS="', 1)[1].split('"', 1)[0].split()
    assert recreatable == [
        "kh_vlm_gate_token:token",
        "kh_convert_enhance_token:token",
        "kh_docvlm_gate_token:token",
    ]
    external = khctl.split('EXTERNAL_SECRETS="', 1)[1].split('"', 1)[0].split()
    assert {"kh_vlm_api_key", "kh_docvlm_api_key"} <= set(external)
    for name in ("kh_convert_enhance_token", "kh_docvlm_gate_token", "kh_docvlm_api_key"):
        assert name not in generated


def test_example_picture_description_block_is_commented():
    text = (BUNDLE / "deployment.example.yaml").read_text()
    assert "picture_description" in text
    assert yaml.safe_load(text)["converter"] == {"enabled": False, "image": None}


def test_private_aliases_are_declared_on_the_private_networks():
    svc = _compose()["services"]
    assert svc["postgres"]["networks"] == {"db": {"aliases": ["kh-private-postgres"]}}
    assert svc["garage"]["networks"] == {"s3": {"aliases": ["kh-private-garage"]}}
    assert svc["ollama"]["networks"] == {"kh": {"aliases": ["kh-private-ollama"]}}
    assert svc["kh-convert"]["networks"]["convert"] == {"aliases": ["kh-private-convert"]}
    assert svc["kh-vlm-gate"]["networks"]["vlm"] == {"aliases": ["kh-private-vlm-gate"]}


def _on(svc: dict) -> set[str]:
    return set(svc.get("networks", []))


def test_enhancement_services_are_in_their_own_profile_with_the_limits_of_the_present_ones():
    services = _compose()["services"]
    convert, gate = services["kh-convert"], services["kh-vlm-gate"]
    enhance, docgate = services["kh-convert-enhance"], services["kh-docvlm-gate"]
    assert enhance["profiles"] == docgate["profiles"] == ["enhancement"]
    assert enhance["image"] == convert["image"] == "${KH_CONVERTER_IMAGE}"
    assert docgate["image"] == "${KH_IMAGE}"
    for key in ("mem_limit", "pids_limit", "cpus", "tmpfs"):
        assert enhance[key] == convert[key], key
    for key in ("mem_limit", "pids_limit"):
        assert docgate[key] == gate[key], key
    assert enhance["env_file"] == "./generated/convert-enhance.env"
    assert docgate["env_file"] == "./generated/docvlm-gate.env"
    assert docgate["entrypoint"] == ["python", "-m", "knowledge_hub.docvlm_gate"]
    assert docgate["extra_hosts"] == ["host.docker.internal:host-gateway"]
    assert "extra_hosts" not in enhance
    assert "/healthz" in docgate["healthcheck"]["test"][-1]


def test_the_two_converters_share_no_network_and_no_secret():
    services = _compose()["services"]
    convert, gate = services["kh-convert"], services["kh-vlm-gate"]
    enhance, docgate = services["kh-convert-enhance"], services["kh-docvlm-gate"]
    assert _on(enhance) == {"convert-enhance", "docvlm"}
    assert enhance["networks"]["convert-enhance"] == {"aliases": ["kh-private-convert-enhance"]}
    assert _on(docgate) == {"docvlm", "docvlm-out"}
    assert docgate["networks"]["docvlm"] == {"aliases": ["kh-private-docvlm-gate"]}
    native = [convert, gate]
    for svc in native:
        assert not _on(svc) & (_on(enhance) | _on(docgate))
        assert not set(svc["secrets"]) & (set(enhance["secrets"]) | set(docgate["secrets"]))
    assert set(enhance["secrets"]) == {"kh_convert_enhance_token", "kh_docvlm_gate_token"}
    assert set(docgate["secrets"]) == {"kh_docvlm_gate_token", "kh_docvlm_api_key"}
    assert "kh_docvlm_api_key" not in enhance["secrets"]
    assert "kh_convert_enhance_token" not in docgate["secrets"]


def test_only_the_document_gate_is_on_docvlm_out_and_the_hub_is_not_on_docvlm():
    services = _compose()["services"]
    nets = _compose()["networks"]
    assert nets["docvlm"] == {"internal": True}
    assert nets["convert-enhance"] == {"internal": True}
    assert nets["docvlm-out"] == {}
    for name, svc in services.items():
        if name != "kh-docvlm-gate":
            assert "docvlm-out" not in _on(svc), name
        if name not in ("kh-docvlm-gate", "kh-convert-enhance"):
            assert "docvlm" not in _on(svc), name
            assert "convert-enhance" not in _on(svc), name
            assert not {"kh_docvlm_api_key", "kh_docvlm_gate_token"} & set(svc.get("secrets", [])), name
    assert "egress" not in _on(services["kh-docvlm-gate"])


def test_the_enhancement_additions_to_the_hub_are_rendered_not_static():
    # the hub joins convert-enhance and mounts its route file only through compose.enhancement.yaml
    hub = _compose()["services"]["knowledge-hub"]
    assert "convert-enhance" not in hub["networks"]
    assert "kh_convert_enhance_token" not in hub["secrets"]
    local = _compose()["services"]["knowledge-hub-local"]
    assert _on(local).isdisjoint({"convert-enhance", "docvlm", "docvlm-out"})
    assert "kh_convert_enhance_token" not in local["secrets"]
    assert not any("enhancement" in v for v in hub["volumes"])


def test_enhancement_files_name_no_model_and_no_address():
    # the model is the administrator's: no default name and no address anywhere in the product's files
    for name in ("compose.yaml", "khctl", "deployment.example.yaml"):
        text = (BUNDLE / name).read_text().lower()
        assert "granite" not in text and "docling" not in text, name
    example = (BUNDLE / "deployment.example.yaml").read_text()
    assert "#   model: your-model-name" in example
    assert yaml.safe_load(example)["converter"] == {"enabled": False, "image": None}
