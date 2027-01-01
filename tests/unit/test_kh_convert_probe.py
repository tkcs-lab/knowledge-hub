"""The conformance probe of the enhancement route (plan 163, 3.10), against a fake gate on loopback.

The fake gate speaks the two calls of the real one (``GET /v1/ready`` and ``POST /v1/chat/completions``) and
checks the bearer token. The request the probe sends is also run through the real gate's request check, so a
change of either side that the other refuses fails here. Scenarios "Separation" and "Endpoint check".
"""

from __future__ import annotations

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

from kh_convert import probe, server
from kh_convert.profiles.security import SecurityPolicy
from kh_convert.settings import Settings
from knowledge_hub.docvlm_gate import server as gate_server
from knowledge_hub.docvlm_gate.settings import Settings as GateSettings

pytestmark = pytest.mark.unit

MODEL = "granite-docling"
CONVERTER_TOKEN = b"c" * 40
GATE_TOKEN = "g" * 40
HASH = "a" * 64
CANARY = "CANARY-5d1e-page-text-of-the-model"
GOOD = "<doclang><loc_12><loc_30><otsl><fcel>a<nl></otsl><text>" + CANARY + "</text></doclang>"


class FakeGate:
    """A gate on loopback: its answers are set by the test; ``seen`` keeps what it was sent."""

    def __init__(self) -> None:
        self.token = GATE_TOKEN
        self.hash: str | None = HASH
        self.ready = True
        self.text = GOOD
        self.finish = "stop"
        self.model = MODEL
        self.status = 200
        self.error: str | None = None
        self.change_hash_after_page: str | None = None
        self.seen: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _send(self, status: int, body: dict[str, Any]) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _allowed(self) -> bool:
                return self.headers.get("Authorization") == "Bearer " + outer.token

            def do_GET(self) -> None:  # noqa: N802
                if not self._allowed():
                    return self._send(401, {"error": "unauthorized"})
                self._send(
                    200 if outer.ready else 503,
                    {"ready": outer.ready, "reason": "ok" if outer.ready else "unreachable",
                     "configuration_hash": outer.hash},
                )

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                if not self._allowed():
                    return self._send(401, {"error": "unauthorized"})
                outer.seen.append(json.loads(body))
                if outer.change_hash_after_page is not None:
                    outer.hash = outer.change_hash_after_page
                if outer.error is not None:
                    return self._send(outer.status, {"error": outer.error})
                self._send(outer.status, {
                    "object": "chat.completion", "model": outer.model,
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": outer.text},
                                 "finish_reason": outer.finish}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                })

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1/chat/completions"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def gate():
    fake = FakeGate()
    yield fake
    fake.close()


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    path = tmp_path / "gate.token"
    path.write_text(GATE_TOKEN + "\n")
    return path


def run(gate: FakeGate, token_file: Path, model: str = MODEL) -> dict[str, Any]:
    return probe.run(gate.url, token_file, model, server.gate_ready)


# --- the probe ----------------------------------------------------------------------------------------


def test_a_good_gate_passes_and_the_result_holds_no_text(gate, token_file):
    result = run(gate, token_file)
    assert result["passed"] is True and result["code"] == "ok" and result["configuration_hash"] == HASH
    assert set(result) == {"passed", "code", "configuration_hash", "checked_at"}
    assert CANARY not in json.dumps(result)
    assert result["checked_at"].endswith("+00:00")


def test_the_page_and_the_request_are_what_the_gate_accepts(gate, token_file):
    run(gate, token_file)
    (sent,) = gate.seen
    prompts = frozenset({hashlib.sha256(probe.PROMPT.encode()).hexdigest()})
    settings = GateSettings(endpoint="https://model.internal:8443/v1/chat/completions", model=MODEL,
                            prompt_hashes=prompts)
    page = gate_server.parse_page(json.dumps(sent).encode(), settings)
    assert page["png"].startswith(b"\x89PNG") and page["png"] == probe.synthetic_page()
    assert page["params"]["skip_special_tokens"] is False
    assert page["params"]["include_stop_str_in_output"] is True
    assert page["params"]["stop"] == ["</doclang>", "<|end_of_text|>"]


def test_the_synthetic_page_is_a_png_of_a_table_and_a_check_box():
    png = probe.synthetic_page()
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and len(png) < 4096
    assert probe.synthetic_page() == png  # the same page every time


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"text": "<loc_12><otsl><fcel>a<nl></otsl></doclang>"}, "open_tag_missing"),
        ({"text": "<doclang><loc_12><otsl><fcel>a<nl></otsl>"}, "close_tag_missing"),
        ({"text": "<doclang>plain words only</doclang>"}, "special_tokens_missing"),
        ({"text": "<doclang><loc_12><otsl><fcel>a", "finish": "length"}, "cut"),
        ({"model": "another-model"}, "model_mismatch"),
        ({"status": 424, "error": "upstream_status"}, "gate_upstream_status"),
        ({"status": 400, "error": "model_mismatch"}, "gate_model_mismatch"),
    ],
    ids=["no opening tag", "no closing tag", "special tokens removed", "a cut answer", "another model",
         "the endpoint failed", "the gate knows another model"],
)
def test_a_wrong_answer_fails_with_its_code(gate, token_file, change, code):
    for name, value in change.items():
        setattr(gate, name, value)
    result = run(gate, token_file)
    assert (result["passed"], result["code"]) == (False, code)
    assert CANARY not in json.dumps(result)


def test_a_cut_answer_without_the_closing_tag_is_cut_not_a_tag_problem(gate, token_file):
    gate.text, gate.finish = "<doclang><loc_1><text>abc", "length"
    assert run(gate, token_file)["code"] == "cut"


def test_a_gate_that_is_not_ready_is_not_probed(gate, token_file):
    gate.ready = False
    result = run(gate, token_file)
    assert (result["passed"], result["code"], result["configuration_hash"]) == (False, "gate_not_ready", None)
    assert gate.seen == []  # no page was sent


def test_a_gate_without_a_configuration_hash_fails(gate, token_file):
    gate.hash = None
    result = run(gate, token_file)
    assert (result["passed"], result["code"]) == (False, "no_configuration_hash")
    assert gate.seen == []


def test_two_different_hashes_fail_the_probe(gate, token_file):
    gate.change_hash_after_page = "b" * 64
    result = run(gate, token_file)
    assert (result["passed"], result["code"], result["configuration_hash"]) == (
        False, "configuration_changed", None)


def test_an_unreachable_gate_fails(token_file):
    closed = FakeGate()
    url = closed.url
    closed.close()
    result = probe.run(url, token_file, MODEL, lambda route, token: {"ready": True, "reason": "ok",
                                                                    "configuration_hash": HASH})
    assert (result["passed"], result["code"]) == (False, "gate_unreachable")


def test_the_gate_refuses_the_token_of_the_converter(gate, tmp_path):
    other = tmp_path / "converter.token"
    other.write_bytes(CONVERTER_TOKEN)
    result = probe.run(gate.url, other, MODEL, lambda route, token: {"ready": True, "reason": "ok",
                                                                    "configuration_hash": HASH})
    assert (result["passed"], result["code"]) == (False, "gate_unauthorized")


# --- the service --------------------------------------------------------------------------------------


def _settings(tmp_path: Path, route: str | None, token_file: Path | None) -> Settings:
    policy = SecurityPolicy(vlm_available=True, gate_route=route) if route else None
    return Settings(token=CONVERTER_TOKEN, artifacts_path=tmp_path / "models", max_bytes=1024,
                    memory_bytes=6 * 1024**3, port=8090, security=policy, gate_token_file=token_file)


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://kh-convert")


AUTH = {"Authorization": f"Bearer {CONVERTER_TOKEN.decode()}"}


async def test_post_probe_runs_the_probe_through_the_gate(tmp_path, gate, token_file):
    app = server.create_app(_settings(tmp_path, gate.url, token_file))
    async with _client(app) as client:
        r = await client.post("/v2/probe", headers=AUTH, json={"model": MODEL})
    assert r.status_code == 200
    body = r.json()
    assert (body["passed"], body["code"], body["configuration_hash"]) == (True, "ok", HASH)
    assert len(gate.seen) == 1


async def test_post_probe_reads_the_hash_before_and_after(tmp_path, gate, token_file):
    gate.change_hash_after_page = "b" * 64
    app = server.create_app(_settings(tmp_path, gate.url, token_file))
    async with _client(app) as client:
        r = await client.post("/v2/probe", headers=AUTH, json={"model": MODEL})
    assert (r.json()["passed"], r.json()["code"]) == (False, "configuration_changed")


async def test_post_probe_without_a_gate_route_answers_501(tmp_path, token_file):
    app = server.create_app(_settings(tmp_path, None, None))
    async with _client(app) as client:
        r = await client.post("/v2/probe", headers=AUTH, json={"model": MODEL})
    assert (r.status_code, r.json()) == (501, {"code": "stage_unavailable"})


@pytest.mark.parametrize("body", [{}, {"model": ""}, {"model": 5}, {"model": "a b"}, {"model": "m\n"},
                                  {"model": MODEL, "extra": 1}, {"model": "m" * 201}],
                         ids=["empty", "blank", "number", "space", "newline", "extra key", "long"])
async def test_post_probe_takes_only_a_model_name(tmp_path, gate, token_file, body):
    app = server.create_app(_settings(tmp_path, gate.url, token_file))
    async with _client(app) as client:
        r = await client.post("/v2/probe", headers=AUTH, json=body)
    assert (r.status_code, r.json()) == (400, {"code": "bad_request"})
    assert gate.seen == []


async def test_post_probe_needs_json(tmp_path, gate, token_file):
    app = server.create_app(_settings(tmp_path, gate.url, token_file))
    async with _client(app) as client:
        r = await client.post("/v2/probe", headers=AUTH, content=b"not json")
    assert r.status_code == 400


async def test_post_probe_answers_one_at_a_time(tmp_path, gate, token_file):
    import asyncio

    release = threading.Event()
    entered = threading.Event()

    def slow_post(route: str, token: str, body: bytes, timeout: float):
        entered.set()
        release.wait(10)
        return probe.post_page(route, token, body, timeout)

    app = server.create_app(_settings(tmp_path, gate.url, token_file), probe_post=slow_post)
    async with _client(app) as client:
        first = asyncio.ensure_future(client.post("/v2/probe", headers=AUTH, json={"model": MODEL}))
        while not entered.is_set():
            await asyncio.sleep(0.01)
        second = await client.post("/v2/probe", headers=AUTH, json={"model": MODEL})
        release.set()
        assert (await first).status_code == 200
    assert (second.status_code, second.json()) == (429, {"code": "stage_unavailable"})


async def test_the_converter_refuses_the_token_of_the_gate(tmp_path, gate, token_file):
    app = server.create_app(_settings(tmp_path, gate.url, token_file))
    async with _client(app) as client:
        r = await client.post("/v2/probe", headers={"Authorization": "Bearer " + GATE_TOKEN},
                              json={"model": MODEL})
    assert (r.status_code, r.json()) == (401, {"code": "unauthorized"})
    assert gate.seen == []


def _real_gate(token: str):
    settings = GateSettings(endpoint="https://model.internal:8443/v1/chat/completions", model=MODEL,
                            token=token.encode(), prompt_hashes=frozenset())
    httpd = gate_server.Gate(("127.0.0.1", 0), settings)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def test_the_real_gate_refuses_the_token_of_the_converter(tmp_path):
    httpd = _real_gate(GATE_TOKEN)
    try:
        url = f"http://127.0.0.1:{httpd.server_address[1]}/v1/chat/completions"
        converter_token = tmp_path / "converter.token"
        converter_token.write_bytes(CONVERTER_TOKEN)
        ready = server.gate_ready(url, converter_token)
        assert (ready["ready"], ready["reason"]) == (False, "gate_status")  # 401 is no readiness answer
        status, _ = probe.post_page(url, CONVERTER_TOKEN.decode(), probe.request_body(MODEL), 5)
        assert status == 401
        own = tmp_path / "gate.token"
        own.write_text(GATE_TOKEN)
        status, raw = probe.post_page(url, GATE_TOKEN, probe.request_body(MODEL), 5)
        assert status == 400 and json.loads(raw) == {"error": "prompt_not_allowed"}  # past the token
    finally:
        httpd.shutdown()
        httpd.server_close()
