"""The model machine of the two machine arrangement (plan 163, 3.10, p32b), without Docker.

``deploy/model-host/Caddyfile`` is the documented TLS proxy in front of the model server: TLS on, the key
required, the loopback address as the only target, no body in a log. ``scripts/fake_model_server.py`` is the
model server and router stand-in of checkpoint 4; its answer must be what Docling's parser and the conformance
probe take. With a router the gate checks the second hop on every readiness call, so a second hop without
encryption or without a key check sends no page. Scenarios "Two machines" and "Plain text to another machine".
"""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from kh_convert import probe
from knowledge_hub.config import KhConfig
from knowledge_hub.distribution.config import DeploymentConfig
from knowledge_hub.distribution.render import render
from knowledge_hub.docvlm_gate import upstream
from knowledge_hub.docvlm_gate.settings import Settings

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
CADDYFILE = ROOT / "deploy" / "model-host" / "Caddyfile"
FIXTURE = ROOT / "tests" / "fixtures" / "distribution" / "deployment.enhancement.yaml"
MODEL = "granite-docling-ci"
PRIVATE = "10.0.0.5"  # the model machine's private address; connections to it go to loopback here
NAME = "model.internal"
KEY = "-".join(("model", "host", "key", "0123456789"))
GOOD_KEY = "0123456789abcdef0123456789abcdef"
ROUTER_KEY = "-".join(("router", "virtual", "key", "0123456789"))


def _load_fake() -> Any:
    spec = importlib.util.spec_from_file_location(
        "fake_model_server", ROOT / "scripts" / "fake_model_server.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fake = _load_fake()


# --- the Caddyfile ----------------------------------------------------------------------------------------


def _directives() -> list[str]:
    """The Caddyfile without comments and blank lines, one stripped line each."""
    lines = []
    for raw in CADDYFILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return lines


def _site_blocks() -> list[str]:
    return [line for line in _directives() if line.endswith("{") and "://" in line]


def test_the_proxy_listens_with_tls_only() -> None:
    sites = _site_blocks()
    assert sites == ["https://{$MODEL_HOST_ADDRESS}:{$MODEL_HOST_PORT:8443} {"]
    lines = _directives()
    assert (
        "tls {$MODEL_HOST_CERT} {$MODEL_HOST_CERT_KEY} {" in lines
    )  # a certificate of the private authority
    assert "protocols tls1.2 tls1.3" in lines
    assert "auto_https off" in lines and "admin off" in lines
    assert not any(line.startswith("http://") or line.startswith(":80") for line in lines)


def _expression() -> str:
    lines = [line for line in _directives() if line.startswith("@with_key expression `")]
    assert len(lines) == 1
    return lines[0].removeprefix("@with_key expression `").removesuffix("`")


def test_a_request_without_the_key_is_refused_and_the_key_is_read_from_a_file() -> None:
    lines = _directives()
    expr = _expression()
    assert 'ph(req, "file.{$MODEL_HOST_KEY_FILE}")' in expr  # read from its file at each request
    assert "header Authorization" not in CADDYFILE.read_text(encoding="utf-8")  # no any-value matcher (fix-9 A)
    assert "header_regexp" not in CADDYFILE.read_text(encoding="utf-8")
    forward = lines.index("handle @with_key {")
    assert lines[forward + 1].startswith("reverse_proxy")
    refuse = lines.index("handle {")
    assert lines[refuse + 1] == "respond 401 {"
    assert sum(1 for line in lines if line.startswith("reverse_proxy")) == 1  # only the keyed handle forwards
    text = CADDYFILE.read_text(encoding="utf-8")
    assert "basic_auth" not in text and "Bearer " + "{$" not in text  # no key in a variable or in the file


def _passes(key: str | None, fields: list[str]) -> bool:
    """A model of the expression as Caddy evaluates it: a missing file reads as null, the file loses one
    trailing newline, and the Authorization placeholder joins all field values with a comma."""
    expr = _expression()
    pattern = re.search(r'key\.matches\("([^"]+)"\)', expr)
    assert pattern is not None and "type(key) == string" in expr
    assert 'ph(req, "http.request.header.Authorization") == "Bearer " + key' in expr
    if key is None:
        return False
    key = key.removesuffix("\n")
    return re.search(pattern.group(1), key) is not None and ",".join(fields) == "Bearer " + key


@pytest.mark.parametrize(
    ("key", "fields", "passes"),
    [
        (GOOD_KEY + "\n", ["Bearer " + GOOD_KEY], True),
        (GOOD_KEY, ["Bearer " + GOOD_KEY, "Bearer x"], False),  # two fields never pass
        (GOOD_KEY, ["Bearer x", "Bearer " + GOOD_KEY], False),
        (GOOD_KEY, [], False),
        (GOOD_KEY, ["Bearer " + GOOD_KEY[:-1]], False),
        ("", ["Bearer "], False),  # an empty key file
        ("", ["Bearer ", "Bearer x"], False),  # the review's case: each field matched one old matcher
        (None, ["Bearer "], False),  # an absent key file
        (None, ["Bearer ", "Bearer x"], False),
        ("short", ["Bearer short"], False),  # a key the check refuses is refused by Caddy too
        (GOOD_KEY + "*", ["Bearer " + GOOD_KEY + "*"], False),
    ],
)
def test_one_credential_semantics_the_key_itself_is_checked(
    key: str | None, fields: list[str], passes: bool
) -> None:
    assert _passes(key, fields) is passes


def test_the_ci_script_runs_the_empty_and_absent_key_and_two_fields_against_a_real_caddy() -> None:
    script = (ROOT / "scripts" / "ci_enhancement_route.sh").read_text()
    assert 'MODEL_HOST_KEY_FILE="/certs/$kind.key"' in script and "for kind in empty absent" in script
    assert '-H "Authorization: Bearer " -H "Authorization: Bearer x"' in script
    assert "for proto in --http1.1 --http2" in script


def test_the_only_target_is_the_loopback_address() -> None:
    lines = _directives()
    proxies = [line for line in lines if line.startswith("reverse_proxy")]
    assert proxies == ["reverse_proxy 127.0.0.1:{$MODEL_SERVER_PORT:8000} {"]
    assert "header_up -Authorization" in lines  # the model server never sees the key
    assert not any(line.split()[0] in ("to", "dynamic", "redir", "forward_auth") for line in lines)


def test_no_body_is_logged() -> None:
    lines = _directives()
    assert not any(line.split()[0] in ("log", "log_append", "log_skip", "log_name") for line in lines)
    text = CADDYFILE.read_text(encoding="utf-8")
    assert "log_credentials" not in text and "request.body" not in text and "response.body" not in text


# --- the fake model server --------------------------------------------------------------------------------


@pytest.fixture
def serve(tmp_path: Path) -> Iterator[Any]:
    servers: list[Any] = []

    def start(handler: Any, cfg: dict[str, Any], tls: ssl.SSLContext | None = None) -> int:
        server = fake.make_server(handler, "127.0.0.1", 0, cfg, tls)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return int(server.server_address[1])

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _model_cfg(state: Path, key: str | None = None) -> dict[str, Any]:
    state.mkdir(parents=True, exist_ok=True)
    return {"model": MODEL, "state": state, "key": key}


def _call(
    url: str, body: dict[str, Any] | None = None, key: str | None = None, context: Any = None
) -> tuple[int, Any]:
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode())
    if body is not None:
        request.add_header("Content-Type", "application/json")
    if key is not None:
        request.add_header("Authorization", f"Bearer {key}")
    try:
        with urllib.request.urlopen(request, timeout=20, context=context) as resp:  # noqa: S310 - loopback
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, json.loads(exc.read() or b"{}")


PAGE = {"model": MODEL, "messages": [{"role": "user", "content": [{"type": "text", "text": "<doclang>"}]}]}


def test_the_fake_answer_is_doclang_that_docling_parses_and_the_probe_passes() -> None:
    from docling_core.transforms.deserializer.doclang import DocLangDocDeserializer

    text, finish = fake.answer_text("normal")
    markdown = DocLangDocDeserializer().deserialize_str(text).export_to_markdown()
    assert "Synthetic quarterly figures" in markdown and "| Alpha" in markdown
    raw = json.dumps(fake.completion(MODEL, "normal")).encode()
    assert (finish, probe.judge(MODEL, 200, raw)) == ("stop", "ok")


@pytest.mark.parametrize(("mode", "code"), [("cut", "cut"), ("strip", "special_tokens_missing")])
def test_a_cut_or_stripped_answer_fails_the_probe(mode: str, code: str) -> None:
    assert probe.judge(MODEL, 200, json.dumps(fake.completion(MODEL, mode)).encode()) == code


def test_the_probe_takes_the_opening_tag_with_attributes_as_docling_does() -> None:
    answer = {
        "model": MODEL,
        "choices": [
            {
                "message": {"content": '<doclang version="0.11"><text>a</text></doclang>'},
                "finish_reason": "stop",
            }
        ],
    }
    assert probe.judge(MODEL, 200, json.dumps(answer).encode()) == "ok"
    answer["choices"][0]["message"]["content"] = "<doclangx><text>a</text></doclang>"
    assert probe.judge(MODEL, 200, json.dumps(answer).encode()) == "open_tag_missing"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("<text>a</text></doclang>", "open_tag_missing"),  # no opening tag at all
        ("<doclang><text>a</text>", "close_tag_missing"),  # no closing tag, not cut
        ('<doclang version="0.11"><text>a</text>', "close_tag_missing"),  # attributes change nothing there
        ('<doclang version="0.11">a b c</doclang>', "special_tokens_missing"),
    ],
)
def test_the_probe_still_refuses_an_answer_without_its_tags_or_tokens(text: str, code: str) -> None:
    answer = {"model": MODEL, "choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
    assert probe.judge(MODEL, 200, json.dumps(answer).encode()) == code


def test_the_model_server_refuses_a_request_without_its_key_and_counts_only_pages(
    tmp_path: Path, serve: Any
) -> None:
    port = serve(fake.ModelHandler, _model_cfg(tmp_path / "state", KEY))
    base = f"http://127.0.0.1:{port}/v1"
    assert _call(f"{base}/models")[0] == 401
    assert _call(f"{base}/chat/completions", PAGE)[0] == 401
    status, models = _call(f"{base}/models", key=KEY)
    assert (status, [m["id"] for m in models["data"]]) == (200, [MODEL])
    status, answer = _call(f"{base}/chat/completions", PAGE, KEY)
    assert status == 200 and answer["choices"][0]["finish_reason"] == "stop"
    # each page request is one line without a byte of the request; a listing is no page
    assert (tmp_path / "state" / "pages.log").read_text().splitlines() == ["page mode=normal"]


def test_a_slow_answer_ends_when_the_mode_changes(tmp_path: Path, serve: Any) -> None:
    state = tmp_path / "state"
    port = serve(fake.ModelHandler, _model_cfg(state))
    (state / "mode").write_text("slow\n")
    (state / "slow_seconds").write_text("60\n")
    timer = threading.Timer(1.0, lambda: (state / "mode").write_text("normal\n"))
    timer.start()
    started = time.monotonic()
    status, _ = _call(f"http://127.0.0.1:{port}/v1/chat/completions", PAGE)
    assert status == 200 and time.monotonic() - started < 20
    assert (state / "pages.log").read_text().splitlines() == ["page mode=slow"]


# --- a private authority, made at test time ----------------------------------------------------------------


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


@pytest.fixture(scope="module")
def pki(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    d = tmp_path_factory.mktemp("model-host-pki")
    now = dt.datetime.now(dt.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    usage = x509.KeyUsage(True, False, False, False, False, True, True, False, False)
    ca = (
        x509.CertificateBuilder()
        .subject_name(_name("model authority"))
        .issuer_name(_name("model authority"))
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(usage, critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    names = [x509.DNSName(NAME), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    leaf = (
        x509.CertificateBuilder()
        .subject_name(_name(NAME))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=2))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    (d / "ca.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (d / "cert.pem").write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    (d / "key.pem").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    return {"ca": d / "ca.pem", "cert": d / "cert.pem", "key": d / "key.pem"}


def _tls(pki: dict[str, Path]) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pki["cert"], pki["key"])
    return context


def test_the_router_stand_in_forwards_over_tls_and_meets_the_gates_router_checks(
    tmp_path: Path, serve: Any, pki: dict[str, Path]
) -> None:
    model_port = serve(fake.ModelHandler, _model_cfg(tmp_path / "model", KEY), _tls(pki))
    cfg = _model_cfg(tmp_path / "router", ROUTER_KEY)
    cfg.update(
        fake.router_config(
            f"https://127.0.0.1:{model_port}/v1/chat/completions", str(pki["ca"]), KEY, "ci-local", 20.0
        )
    )
    router_port = serve(fake.RouterHandler, cfg)
    url = f"http://127.0.0.1:{router_port}/v1/chat/completions"
    assert _call(url, PAGE, KEY)[0] == 401  # the router's own key only
    status, answer = _call(url, {**PAGE, "fallbacks": []}, ROUTER_KEY)
    assert status == 200
    settings = Settings(
        endpoint=url, model=MODEL, router="bifrost", router_provider="ci-local", same_host=True
    )
    checked = upstream.answer(settings, json.dumps(answer).encode())
    from docling.datamodel.base_models import OpenAiApiResponse

    # the gate's answer is what Docling's API engine takes: without id and created every page failed (p32b)
    assert OpenAiApiResponse.model_validate(checked).choices[0].finish_reason == "stop"
    assert checked["id"] == upstream.ANSWER_ID and "chatcmpl-fake" not in json.dumps(checked)
    assert checked["choices"][0]["message"]["content"] == fake.ANSWER
    assert (tmp_path / "model" / "pages.log").read_text().splitlines() == ["page mode=normal"]


# --- the gate checks the router's second hop on every readiness call ---------------------------------------


@pytest.fixture
def to_loopback(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Connections to the model machine's private address go to a port on loopback."""
    ports: dict[str, int] = {}
    original = socket.create_connection

    def connect(address: tuple[str, int], *args: Any, **kwargs: Any) -> socket.socket:
        host, port = address
        if host == PRIVATE:
            return original(("127.0.0.1", ports[str(port)]), *args, **kwargs)
        return original(address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", connect)
    return ports


def _router_settings(router_port: int) -> Settings:
    return Settings(
        endpoint=f"http://127.0.0.1:{router_port}/v1/chat/completions",
        api_key=ROUTER_KEY,
        token=b"t" * 40,
        model=MODEL,
        same_host=True,
        router="bifrost",
        router_provider="ci-local",
        prompt_hashes=frozenset({"a" * 64}),
    )


def _resolver(host: str, port: int) -> list[str]:
    return ["127.0.0.1"] if host == "127.0.0.1" else [PRIVATE]


def _second_hop(tmp_path: Path, serve: Any, pki: dict[str, Path], key: str | None) -> tuple[Path, int]:
    state = tmp_path / "second"
    return state, serve(fake.ModelHandler, _model_cfg(state, key), _tls(pki))


def _environ(endpoint: str, pki: dict[str, Path]) -> dict[str, str]:
    return {upstream.UPSTREAM_ENDPOINT_ENV: endpoint, upstream.UPSTREAM_CA_ENV: str(pki["ca"])}


def test_two_machines_a_router_with_a_protected_second_hop_is_ready(
    tmp_path: Path, serve: Any, pki: dict[str, Path], to_loopback: dict[str, int]
) -> None:
    """Scenario "Two machines": TLS with the pinned authority and a key check on the second hop."""
    state, port = _second_hop(tmp_path, serve, pki, KEY)
    to_loopback["8443"] = port
    router_port = serve(fake.ModelHandler, _model_cfg(tmp_path / "router", ROUTER_KEY))
    settings = _router_settings(router_port)
    environ = _environ(f"https://{NAME}:8443/v1/chat/completions", pki)
    result = upstream.ready(settings, _resolver, upstream.Pin(), environ)
    assert result == {
        "ready": True,
        "reason": "ok",
        "configuration_hash": upstream.configuration_hash(settings, "127.0.0.1", environ),
    }
    assert not (state / "pages.log").exists()  # the check sends no page


@pytest.mark.parametrize(
    ("second", "code"),
    [
        ("without_key", "upstream_key_not_required"),
        ("plain", "upstream_plaintext_route"),
        ("unnamed", "upstream_not_named"),
    ],
)
def test_plain_text_to_another_machine_a_second_hop_without_tls_or_key_check_is_not_ready(
    tmp_path: Path, serve: Any, pki: dict[str, Path], to_loopback: dict[str, int], second: str, code: str
) -> None:
    """Scenario "Plain text to another machine": the gate is not ready, so no probe and no lane sends a page,
    and the router is not asked."""
    state, port = _second_hop(tmp_path, serve, pki, None)
    to_loopback["8443"] = port
    router_state = tmp_path / "router"
    router_port = serve(fake.ModelHandler, _model_cfg(router_state, ROUTER_KEY))
    endpoint = {
        "without_key": f"https://{NAME}:8443/v1/chat/completions",
        "plain": f"http://{NAME}:8443/v1/chat/completions",
        "unnamed": "",
    }[second]
    result = upstream.ready(_router_settings(router_port), _resolver, upstream.Pin(), _environ(endpoint, pki))
    assert (result["ready"], result["reason"]) == (False, code)
    assert len(result["configuration_hash"]) == 64
    assert not (state / "pages.log").exists() and not (router_state / "pages.log").exists()


def test_the_second_hop_is_part_of_the_configuration_hash(pki: dict[str, Path], tmp_path: Path) -> None:
    settings = _router_settings(8095)
    first = upstream.configuration_hash(
        settings, "127.0.0.1", _environ(f"https://{NAME}:8443/v1/chat/completions", pki)
    )
    moved = upstream.configuration_hash(
        settings, "127.0.0.1", _environ(f"https://{NAME}:8444/v1/chat/completions", pki)
    )
    other_ca = tmp_path / "other.pem"
    other_ca.write_text("another authority\n")
    changed_ca = upstream.configuration_hash(
        settings,
        "127.0.0.1",
        {
            upstream.UPSTREAM_ENDPOINT_ENV: f"https://{NAME}:8443/v1/chat/completions",
            upstream.UPSTREAM_CA_ENV: str(other_ca),
        },
    )
    assert len({first, moved, changed_ca}) == 3
    direct = Settings(endpoint=f"https://{NAME}:8443/v1/chat/completions", model=MODEL)
    assert upstream.configuration_hash(direct, PRIVATE, {}) == upstream.configuration_hash(
        direct, PRIVATE, _environ("https://x:1/v1/chat/completions", pki)
    )  # without a router nothing of a second hop counts


# --- the example deployment of the checkpoint -----------------------------------------------------------


def _kh() -> KhConfig:
    return KhConfig.model_validate(
        {
            "org": "kh",
            "admins": ["admin@example.com"],
            "people": {"alice": "alice@example.com"},
            "groups": {"all": {"members": ["alice"], "approvers": ["alice"], "local_only": True}},
        }
    )


def test_the_checkpoint_deployment_renders_the_direct_route_and_the_router_route_gets_its_second_hop() -> (
    None
):
    raw = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    files = render(DeploymentConfig.model_validate(raw), _kh())
    route = json.loads(files["enhancement-route.json"])
    assert route["endpoint"].startswith("https://") and route["tls_pinned_ca"] and route["confidential"]
    assert "KHD_UPSTREAM_ENDPOINT" not in files["docvlm-gate.env"]
    # every page of the route names the route's model (p32b), not the name of Docling's preset
    assert json.loads(files["docvlm-security.json"])["gate_model"] == raw["converter"]["enhancement"]["model"]
    e = raw["converter"]["enhancement"]
    router = "http://host.docker.internal:8095/v1/chat/completions"
    e.update(
        endpoint=router,
        same_host=True,
        router="bifrost",
        router_provider="ci-local",
        router_local_only=True,
        confidential_endpoints=[router],
        upstream={"endpoint": e["endpoint"], "ca_file": e.pop("ca_file")},
    )
    routed = render(DeploymentConfig.model_validate(raw), _kh())
    gate = routed["docvlm-gate.env"]
    # a changed route file changes the hub's environment, so khctl's compose up recreates the hub, which
    # otherwise keeps the route file it mounted at its start (p32b)
    digest = hashlib.sha256(routed["enhancement-route.json"].encode()).hexdigest()
    assert f"KH_ENHANCEMENT_ROUTE_SHA256='{digest}'" in routed["hub.env"]
    assert digest not in files["hub.env"]
    security = hashlib.sha256(routed["docvlm-security.json"].encode()).hexdigest()
    assert f"KHC_SECURITY_SHA256='{security}'" in routed["convert-enhance.env"]
    assert "KH_ENHANCEMENT" not in routed["local.env"]
    assert "KHD_UPSTREAM_ENDPOINT='https://10.213.7.1:8443/v1/chat/completions'" in gate
    assert "KHD_UPSTREAM_CA_FILE='/etc/kh-docvlm/upstream-ca.pem'" in gate


@pytest.mark.parametrize("same_host", [False, True])
def test_plain_text_to_another_machine_is_refused_by_the_configuration_check(same_host: bool) -> None:
    """Scenario "Plain text to another machine": http to the model machine, with or without same_host."""
    raw = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    e = raw["converter"]["enhancement"]
    plain = "http://10.213.7.1:8000/v1/chat/completions"
    e.update(endpoint=plain, confidential_endpoints=[plain], same_host=same_host)
    del e["ca_file"]
    with pytest.raises(
        ValueError, match=re.escape("converter.enhancement.endpoint is refused (plaintext_route)")
    ):
        DeploymentConfig.model_validate(raw)


# --- the key file (F15): what Caddy's header matcher would read as a wildcard never passes check-key ----


def _caddy_header_matches(expected: str, actual: str) -> bool:
    """A model of Caddy's `header` matcher as documented (leading/trailing `*`); unproven in a real Caddy."""
    if expected.startswith("*") and expected.endswith("*") and len(expected) > 1:
        return expected[1:-1] in actual
    if expected.startswith("*"):
        return actual.endswith(expected[1:])
    if expected.endswith("*"):
        return actual.startswith(expected[:-1])
    return actual == expected


def _check_key(tmp_path: Path, content: bytes) -> int:
    import subprocess

    f = tmp_path / "k"
    f.write_bytes(content)
    r = subprocess.run([str(ROOT / "deploy" / "model-host" / "check-key"), str(f)], capture_output=True)
    return r.returncode


GOOD = "0123456789abcdef0123456789abcdef"


@pytest.mark.parametrize(
    "content",
    [
        GOOD.encode() + b"\n",
        GOOD.encode(),
        b"aB3._~-" * 5,
        b"",
        b"\n",
        b"short\n",
        b"x" * 129,
        (GOOD + "*").encode(),
        ("*" + GOOD).encode(),
        b"*",
        b"**",
        (GOOD[:10] + "*" + GOOD[10:]).encode(),
        (GOOD + " ").encode(),
        (GOOD + "\r\n").encode(),
        (GOOD + "\n\n").encode(),
        (GOOD + "\nsecond").encode(),
        (GOOD + "{").encode(),
        (GOOD + '"').encode(),
        (GOOD + "\\").encode(),
        (GOOD + "\u00e9").encode(),
        GOOD.encode() + b"\x00",
        b" " + GOOD.encode(),
    ],
)
def test_check_key_accepts_only_plain_keys(tmp_path: Path, content: bytes) -> None:
    accepted = _check_key(tmp_path, content) == 0
    key = content.decode("utf-8", "replace").rstrip("\n")
    one_line = content.count(b"\n") == (1 if content.endswith(b"\n") else 0)
    assert accepted == (re.fullmatch(r"[A-Za-z0-9._~-]{32,128}", key) is not None and one_line)
    if accepted:
        # an accepted key has no `*`, so the matcher compares exactly: another value never matches
        expected = "Bearer " + key
        assert "*" not in key
        assert _caddy_header_matches(expected, expected)
        assert not _caddy_header_matches(expected, expected + "x")
        assert not _caddy_header_matches(expected, "Bearer ")


def test_check_key_missing_file_and_directory(tmp_path: Path) -> None:
    import subprocess

    script = str(ROOT / "deploy" / "model-host" / "check-key")
    assert subprocess.run([script, str(tmp_path / "none")], capture_output=True).returncode == 1
    assert subprocess.run([script, str(tmp_path)], capture_output=True).returncode == 1
    assert subprocess.run([script], capture_output=True).returncode == 1


def test_the_model_shows_why_a_star_key_is_refused() -> None:
    assert _caddy_header_matches("Bearer abc*", "Bearer abcANYTHING")  # a key ending in `*` is a prefix match
    assert _caddy_header_matches("Bearer abc", "Bearer abc")


def test_the_ci_script_and_the_guide_use_the_check() -> None:
    assert "check-key" in (ROOT / "scripts" / "ci_enhancement_route.sh").read_text()
    guide = (ROOT / "docs" / "guides" / "document-enhancement.md").read_text()
    assert "check-key" in guide and "unproven" in guide.lower()
