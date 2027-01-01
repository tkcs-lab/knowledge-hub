"""The consolidated status (plan 112, 3.12) with fake probes; no database, no network."""

import json

import httpx
import pytest

from knowledge_hub.config import KhConfig
from knowledge_hub.distribution import cli, status, versions
from knowledge_hub.setup.steps import Change

pytestmark = pytest.mark.unit

IMAGE = "ghcr.io/tkcs-lab/knowledge-hub:9.9.9"
ENV = {
    "KH_DISTRIBUTION_IMAGE": IMAGE,
    "KH_DISTRIBUTION_PANEL": "false",
    "KH_DISTRIBUTION_PUBLIC_BIND": "false",
    "KH_DISTRIBUTION_INTERFACES": "web=off,read=on,mcp=on",
}
LOCAL_ENV = {
    **ENV,
    "KH_DISTRIBUTION_LOCAL": "true",
    "KH_DISTRIBUTION_LOCAL_INTERFACES": "web=on,read=on,mcp=on",
}
READY = {
    "knowledge-hub": {"web": "off", "read": "on", "mcp": "on"},
    "knowledge-hub-local": {"web": "on", "read": "on", "mcp": "on"},
}
STEPS = ("postgres", "labels", "governance", "ollama", "s3")


class Settings:
    ollama_url = "http://ollama:11434"
    embed_model = "bge-m3:567m"

    def dsn(self, role):
        return "host=x"


class FakeStep:
    def __init__(self, lines=()):
        self.lines = lines

    async def plan(self):
        return list(self.lines)


class FakeGarage:
    async def plan(self):
        return []

    async def health(self):
        return "healthy"


def ps(**overrides):
    rows = []
    for name in ("postgres", "garage", "ollama", "knowledge-hub", "knowledge-hub-jobs"):
        image = IMAGE if name.startswith("knowledge-hub") else "other"
        row = {"Service": name, "State": "running", "Health": "healthy", "Image": image}
        row.update(overrides.get(name, {}))
        rows.append(row)
    return "\n".join(json.dumps(r) for r in rows)


def web(dims=1024, ready=None):
    ready = READY if ready is None else ready

    def handler(request):
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.0] * dims]})
        if request.url.path == "/readyz":
            answer = ready.get(request.url.host)
            if answer is None:
                raise httpx.ConnectError("no route", request=request)
            return httpx.Response(503, json={"status": "not ready", "checks": answer})
        return httpx.Response(200, text="ok")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def _db():
    return {"id": "database", "status": "ok", "detail": ""}


async def _no_stale():
    return 0


async def run(ps_json=None, dims=1024, env=None, steps=None, models=_no_stale, ready=None):
    return await status.run_status(
        Settings(),
        KhConfig(),
        ps_json if ps_json is not None else ps(),
        web(dims, ready),
        env=env or ENV,
        garage=FakeGarage(),
        steps=steps or {n: (lambda: FakeStep()) for n in STEPS},
        pending=lambda dsn: [],
        database=_db,
        models=models,
    )


def by_id(checks):
    return {c["id"]: c for c in checks}


async def test_all_ok_exit_0():
    checks = await run()
    assert [c["id"] for c in checks] == [
        "containers", "images", "database", "migrations", "setup",
        "embedding", "embedding-models", "garage", "hub", "panel", "capabilities", "enhancement",
        "exposure",
    ]
    assert all(c["status"] == "ok" for c in checks)
    assert status.exit_code(checks) == 0
    assert "ok panel: disabled" in status.render_text(checks)
    assert "ok enhancement: off" in status.render_text(checks)


async def test_failing_container_exit_1():
    """Scenario: Failing component sets exit 1."""
    checks = await run(ps(postgres={"State": "exited"}, garage={"Health": "unhealthy"}))
    c = by_id(checks)["containers"]
    assert c["status"] == "fail"
    assert c["detail"] == "postgres exited, garage unhealthy"
    assert status.exit_code(checks) == 1
    assert status.render_text(checks).splitlines()[0].startswith("fail containers: postgres exited")


async def test_image_mismatch_fails():
    checks = await run(ps(**{"knowledge-hub": {"Image": "old:1"}}))
    assert by_id(checks)["images"]["detail"] == "knowledge-hub runs old:1"


async def test_json_output_shape():
    """Scenario: Machine-readable status."""
    checks = await run()
    data = json.loads(status.render_json(checks))
    assert set(data) == {"product_version", "checks"}
    assert data["product_version"] == versions.PRODUCT
    assert all(set(c) == {"id", "status", "detail"} for c in data["checks"])


async def test_public_bind_warns():
    checks = await run(env={**ENV, "KH_DISTRIBUTION_PUBLIC_BIND": "true"})
    c = by_id(checks)["exposure"]
    assert c["status"] == "warn"
    assert "non-loopback" in c["detail"]
    assert status.exit_code(checks) == 0


async def test_embedding_dimension_checked():
    checks = await run(dims=768)
    c = by_id(checks)["embedding"]
    assert c["status"] == "fail"
    assert c["detail"] == "model bge-m3:567m answers 768 dimensions, expected 1024"
    assert status.exit_code(checks) == 1


async def test_setup_drift_fails():
    steps = {n: (lambda: FakeStep()) for n in STEPS}
    steps["labels"] = lambda: FakeStep([Change("+", "label x")])
    c = by_id(await run(steps=steps))["setup"]
    assert c["status"] == "fail" and "labels: + label x" in c["detail"]


async def test_exception_becomes_fail_with_redacted_detail():
    async def boom():
        raise RuntimeError("connect failed password=hunter2 " + "x" * 400)

    async def fine():
        return {"id": "b", "status": "ok", "detail": ""}

    out = await status.run_checks([("a", boom), ("b", fine)])
    assert out[0]["status"] == "fail"
    assert out[0]["detail"].startswith("RuntimeError: connect failed password=***")
    assert "hunter2" not in out[0]["detail"]
    assert len(out[0]["detail"]) <= 200 + len("RuntimeError: ")
    assert out[1]["status"] == "ok"


def test_status_needs_garage_settings(monkeypatch, capsys):
    for k in ("KH_DISTRIBUTION_SUPERUSER_PASSWORD_FILE", "KH_DISTRIBUTION_GARAGE_ADMIN_URL"):
        monkeypatch.delenv(k, raising=False)
    assert cli.main(["status"]) == 2
    assert "KH_DISTRIBUTION_SUPERUSER_PASSWORD_FILE is not set" in capsys.readouterr().err


EXTERNAL = {**ENV, "KH_DISTRIBUTION_EMBEDDING": "external"}


def ext_env(result):
    return {**EXTERNAL, **({"KH_EMBED_CHECK_RESULT": result} if result is not None else {})}


def ps_external():
    return "\n".join(row for row in ps().splitlines() if '"ollama"' not in row)


def test_managed_services_keep_ollama():
    assert "ollama" in status.expected_services(KhConfig(), ENV)
    assert "ollama" not in status.expected_services(KhConfig(), EXTERNAL)


async def test_external_has_embedding_external_not_embedding():
    ok = json.dumps({"id": "embedding-external", "status": "ok", "detail": "http://x bge-m3 1024 dimensions"})
    checks = await run(ps_external(), env=ext_env(ok))
    ids = [c["id"] for c in checks]
    assert "embedding-external" in ids and "embedding" not in ids
    assert by_id(checks)["embedding-external"]["detail"] == "http://x bge-m3 1024 dimensions"
    assert by_id(checks)["containers"]["status"] == "ok"
    assert status.exit_code(checks) == 0


async def test_external_fail_exits_1():
    detail = "cannot reach http://x: ConnectError"
    bad = json.dumps({"id": "embedding-external", "status": "fail", "detail": detail})
    checks = await run(ps_external(), env=ext_env(bad))
    assert by_id(checks)["embedding-external"]["status"] == "fail"
    assert status.exit_code(checks) == 1


@pytest.mark.parametrize(
    "raw",
    [None, "", "not json", "[]", '{"id": "x"}', json.dumps({"id": "a", "status": "warn", "detail": ""}),
     json.dumps({"id": "a", "status": "ok", "detail": "", "extra": 1})],
)
async def test_external_missing_or_invalid_result_fails(raw):
    c = by_id(await run(ps_external(), env=ext_env(raw)))["embedding-external"]
    assert (c["status"], c["detail"]) == ("fail", "no result from the embedding check")


async def test_external_result_is_sanitised():
    raw = json.dumps({"id": "a", "status": "ok", "detail": "a\x1b[31mb\n" + "z" * 400})
    c = by_id(await run(ps_external(), env=ext_env(raw)))["embedding-external"]
    assert "\x1b" not in c["detail"] and "\n" not in c["detail"]
    assert len(c["detail"]) == 300


async def test_external_setup_skips_ollama_step():
    steps = {n: (lambda: FakeStep()) for n in STEPS}
    steps["ollama"] = lambda: FakeStep([Change("!", "model missing")])
    ok = json.dumps({"id": "a", "status": "ok", "detail": ""})
    assert by_id(await run(ps_external(), env=ext_env(ok), steps=steps))["setup"]["status"] == "ok"
    assert by_id(await run(steps=steps))["setup"]["status"] == "fail"


async def test_embedding_models_ok_for_zero():
    c = by_id(await run())["embedding-models"]
    assert (c["status"], c["detail"]) == ("ok", "bge-m3:567m")


async def test_embedding_models_warns_with_count_and_keeps_exit_code():
    """Scenario: Chunks of another model."""
    async def stale():
        return 7

    checks = await run(models=stale)
    c = by_id(checks)["embedding-models"]
    assert c["status"] == "warn"
    assert c["detail"] == (
        '7 chunks were embedded with another model; run "kh requeue-embeddings --stale-model"'
    )
    assert status.exit_code(checks) == 0


async def test_embedding_models_runs_in_external_mode():
    ok = json.dumps({"id": "embedding-external", "status": "ok", "detail": "x"})
    ids = [c["id"] for c in await run(ps_external(), env=ext_env(ok))]
    assert ids.index("embedding-models") == ids.index("embedding-external") + 1


def test_local_service_expected_only_when_enabled():
    assert "knowledge-hub-local" in status.KH_SERVICES
    assert "knowledge-hub-local" not in status.expected_services(KhConfig(), ENV)
    on = {**ENV, "KH_DISTRIBUTION_LOCAL": "true"}
    assert "knowledge-hub-local" in status.expected_services(KhConfig(), on)


def test_gate_is_expected_only_when_enabled():
    assert "kh-vlm-gate" not in status.expected_services(KhConfig(), ENV)
    on = {**ENV, "KH_DISTRIBUTION_VLM_GATE": "true"}
    assert "kh-vlm-gate" in status.expected_services(KhConfig(), on)


def local_ps():
    rows = [json.loads(line) for line in ps().splitlines()]
    rows.append({"Service": "knowledge-hub-local", "State": "running", "Health": "healthy", "Image": IMAGE})
    return "\n".join(json.dumps(r) for r in rows)


async def test_capabilities_lists_the_interfaces_of_each_enabled_instance():
    """Scenario: Interfaces listed."""
    only_hub = by_id(await run())["capabilities"]
    assert only_hub == {"id": "capabilities", "status": "ok", "detail": "hub: web=off read=on mcp=on"}
    both = by_id(await run(ps_json=local_ps(), env=LOCAL_ENV))["capabilities"]
    assert both["status"] == "ok"
    assert both["detail"] == "hub: web=off read=on mcp=on; local_hub: web=on read=on mcp=on"


async def test_capabilities_fails_when_an_instance_runs_other_interfaces_than_configured():
    """Scenario: Interfaces listed (compared with what each instance answers)."""
    ready = {**READY, "knowledge-hub": {"web": "on", "read": "on", "mcp": "on"}}
    c = by_id(await run(ready=ready))["capabilities"]
    assert c["status"] == "fail"
    assert c["detail"] == "hub runs web=on read=on mcp=on, configured web=off read=on mcp=on"
    ready = {**READY, "knowledge-hub-local": {"web": "on", "read": "off", "mcp": "on"}}
    c = by_id(await run(ps_json=local_ps(), env=LOCAL_ENV, ready=ready))["capabilities"]
    assert c["status"] == "fail"
    assert c["detail"] == "local_hub runs web=on read=off mcp=on, configured web=on read=on mcp=on"


async def test_capabilities_fails_when_an_instance_does_not_answer():
    """Scenario: Interfaces listed (an instance that does not answer /readyz)."""
    checks = await run(ps_json=local_ps(), env=LOCAL_ENV, ready={"knowledge-hub": READY["knowledge-hub"]})
    c = by_id(checks)["capabilities"]
    assert (c["status"], c["detail"]) == ("fail", "local_hub does not answer /readyz")
    assert status.exit_code(checks) == 1


async def test_capabilities_warns_when_mcp_is_off_on_an_enabled_instance():
    """Scenario: Interfaces listed (workflows write through /mcp)."""
    env = {**ENV, "KH_DISTRIBUTION_INTERFACES": "web=off,read=on,mcp=off"}
    ready = {"knowledge-hub": {"web": "off", "read": "on", "mcp": "off"}}
    checks = await run(env=env, ready=ready)
    c = by_id(checks)["capabilities"]
    assert (c["status"], c["detail"]) == ("warn", "MCP is off on hub: workflows write through /mcp")
    assert status.exit_code(checks) == 0
    local_env = {**LOCAL_ENV, "KH_DISTRIBUTION_LOCAL_INTERFACES": "web=on,read=on,mcp=off"}
    ready = {**READY, "knowledge-hub-local": {"web": "on", "read": "on", "mcp": "off"}}
    c = by_id(await run(ps_json=local_ps(), env=local_env, ready=ready))["capabilities"]
    assert (c["status"], c["detail"]) == ("warn", "MCP is off on local_hub: workflows write through /mcp")


# --- the enhancement route (plan 163, 3.10): the state that khctl got from the hub -------------------------


@pytest.mark.parametrize(
    ("state", "check_status"),
    [("ready", "ok"), ("off", "ok"), ("waiting", "warn"), ("probe needed", "warn")],
)
async def test_the_enhancement_state_is_printed_as_khctl_got_it(state, check_status):
    checks = await run(env={**ENV, "KH_ENHANCEMENT_STATE": state})
    assert by_id(checks)["enhancement"] == {"id": "enhancement", "status": check_status, "detail": state}
    assert f"{check_status} enhancement: {state}" in status.render_text(checks)
    assert status.exit_code(checks) == 0  # a route that waits or needs its probe is no failure of setup


@pytest.mark.parametrize("raw", ["", "READY", "ready; rm -rf /", "probe  needed", "garbage"])
async def test_an_unknown_enhancement_state_is_no_pass(raw):
    c = by_id(await run(env={**ENV, "KH_ENHANCEMENT_STATE": raw}))["enhancement"]
    assert (c["status"], c["detail"]) == ("warn", "unknown")  # never "ok", never echoed


async def test_no_enhancement_state_means_off():
    c = by_id(await run())["enhancement"]
    assert (c["status"], c["detail"]) == ("ok", "off")
