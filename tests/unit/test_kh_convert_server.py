"""kh-convert server: token, size cap, one conversion at a time, and the child's time and memory limits.

The child function is replaced by the doubles below (no Docling). They run in real spawn children, so they
are module-level functions that the child imports by name.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest

from kh_convert import server, worker
from kh_convert.settings import DescribeSettings, Settings, SettingsError, load, load_or_exit
from knowledge_hub.processing.contract import ConverterInfo, ConvertResponse

pytestmark = pytest.mark.unit

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "convert" / "response-v1.json"
TOKEN = b"t" * 40
PDF = "application/pdf"


# --- child doubles (run in the spawn child) -----------------------------------------------------------


def child_ok(data: bytes, content_type: str, options: dict, artifacts_path: str) -> dict:
    answer = json.loads(FIXTURE.read_text(encoding="utf-8"))
    answer["stats"]["chars"] = len(data)
    answer["stats"]["peak_rss_bytes"] = 1
    return answer


def child_sleeps(data: bytes, content_type: str, options: dict, artifacts_path: str) -> dict:
    time.sleep(120)
    return child_ok(data, content_type, options, artifacts_path)


def child_slow_ok(data: bytes, content_type: str, options: dict, artifacts_path: str) -> dict:
    time.sleep(1.5)
    return child_ok(data, content_type, options, artifacts_path)


def child_allocates(data: bytes, content_type: str, options: dict, artifacts_path: str) -> dict:
    hog = b"x" * (512 * 1024 * 1024)  # written, so resident
    time.sleep(120)
    return {"never": len(hog)}


def child_raises(data: bytes, content_type: str, options: dict, artifacts_path: str) -> dict:
    raise RuntimeError("secret text from the document")


def child_echo(data: bytes, content_type: str, options: dict, artifacts_path: str, emit=None) -> dict:
    answer = worker.failure("other", json.dumps({"ct": content_type, "options": options, "n": len(data)}))
    return answer


def child_token_path(data: bytes, content_type: str, options: dict, artifacts_path: str) -> dict:
    import os

    return worker.failure("other", os.environ.get("KHC_TOKEN_FILE", "unset"))


def child_temp_file(data: bytes, content_type: str, options: dict, artifacts_path: str) -> dict:
    import tempfile

    fd, path = tempfile.mkstemp()
    os.write(fd, b"page image")
    os.close(fd)
    return worker.failure("other", path)


def child_temp_file_sleeps(data: bytes, content_type: str, options: dict, artifacts_path: str) -> dict:
    child_temp_file(data, content_type, options, artifacts_path)
    time.sleep(120)
    return {}


def child_spawns_a_hog(data: bytes, content_type: str, options: dict, artifacts_path: str) -> dict:
    hog = "b = b'x' * (512 * 1024 * 1024); import time; time.sleep(120)"
    subprocess.Popen([sys.executable, "-c", hog])  # in the child's group, like a Tesseract run
    time.sleep(120)
    return {}


def child_describes(data: bytes, content_type: str, options: dict, artifacts_path: str, emit=None) -> dict:
    native = child_ok(data, content_type, options, artifacts_path)
    emit(native)
    final = json.loads(json.dumps(native))
    final["chunks"].append({**native["chunks"][0], "text": "ai", "ai": True})
    final["enrichment"] = _enrichment("complete")
    return final


def child_killed_while_describing(
    data: bytes, content_type: str, options: dict, artifacts_path: str, emit=None
) -> dict:
    import signal

    emit(child_ok(data, content_type, options, artifacts_path))
    os.kill(os.getpid(), signal.SIGKILL)
    return {}


def child_hangs_while_describing(
    data: bytes, content_type: str, options: dict, artifacts_path: str, emit=None
) -> dict:
    emit(child_ok(data, content_type, options, artifacts_path))
    time.sleep(120)
    return {}


def child_raises_while_describing(
    data: bytes, content_type: str, options: dict, artifacts_path: str, emit=None
) -> dict:
    emit(child_ok(data, content_type, options, artifacts_path))
    raise RuntimeError("secret text from the picture")


def child_allocates_while_describing(
    data: bytes, content_type: str, options: dict, artifacts_path: str, emit=None
) -> dict:
    emit(child_ok(data, content_type, options, artifacts_path))
    hog = b"x" * (512 * 1024 * 1024)
    time.sleep(120)
    return {"never": len(hog)}


def _enrichment(status: str) -> dict:
    return {
        "status": status,
        "pictures": 1,
        "described": 1,
        "skipped": 0,
        "failed": 0,
        "model": "m",
        "model_revision": "",
        "prompt_sha256": "a" * 64,
        "items": [],
    }


# --- helpers ------------------------------------------------------------------------------------------


def _settings(tmp_path: Path, **kw) -> Settings:
    values = {
        "token": TOKEN,
        "artifacts_path": tmp_path / "models",
        "max_bytes": 1024,
        "memory_bytes": 6 * 1024**3,
        "port": 8090,
    }
    values.update(kw)
    return Settings(**values)


DESCRIBE_TOKEN = b"gate-token-" + b"g" * 30


def _describe(**kw) -> DescribeSettings:
    values = {
        "url": "http://kh-private-vlm-gate:8091",
        "token": DESCRIBE_TOKEN,
        "model": "local-vlm",
        "model_revision": "",
        "prompt_sha256": "a" * 64,
        "timeout_seconds": 60,
        "max_pictures": 10,
        "min_area": 0.05,
        "max_seconds": 1,
        "max_output_tokens": 1024,
        "max_total_tokens": 10000,
        "reasoning_effort": "none",
    }
    values.update(kw)
    return DescribeSettings(**values)


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://kh-convert")


AUTH = {"Authorization": f"Bearer {TOKEN.decode()}"}


async def _convert(client, body=b"%PDF-1.7 test", headers=None, params=None):
    h = {**AUTH, "Content-Type": PDF}
    h.update(headers or {})
    return await client.post("/v1/convert", content=body, headers=h, params=params or {})


# --- settings -----------------------------------------------------------------------------------------


def test_settings_read_token_file(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_bytes(TOKEN + b"\n")
    cfg = load({"KHC_TOKEN_FILE": str(token_file), "KHC_PORT": "9000"})
    assert cfg.token == TOKEN
    assert cfg.port == 9000
    assert cfg.max_bytes == 52428800
    assert cfg.memory_bytes == 6442450944
    assert str(cfg.artifacts_path) == "/opt/kh-convert/models"
    assert TOKEN.decode() not in repr(cfg)


def test_settings_require_token_file(tmp_path):
    with pytest.raises(SettingsError, match="KHC_TOKEN_FILE is required"):
        load({})
    with pytest.raises(SettingsError, match="cannot be read"):
        load({"KHC_TOKEN_FILE": str(tmp_path / "missing")})


def test_short_token_exits_with_message(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_bytes(b"short\n")
    with pytest.raises(SystemExit) as exc:
        load_or_exit({"KHC_TOKEN_FILE": str(token_file)})
    assert "at least 32 bytes" in str(exc.value.code)


def test_settings_refuse_bad_numbers(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_bytes(TOKEN)
    with pytest.raises(SettingsError, match="KHC_MAX_BYTES"):
        load({"KHC_TOKEN_FILE": str(token_file), "KHC_MAX_BYTES": "lots"})
    with pytest.raises(SettingsError, match="KHC_PORT"):
        load({"KHC_TOKEN_FILE": str(token_file), "KHC_PORT": "0"})


# --- token --------------------------------------------------------------------------------------------


async def test_token_required(tmp_path):
    app = server.create_app(_settings(tmp_path), child=child_ok)
    async with _client(app) as client:
        r = await client.post("/v1/convert", content=b"x", headers={"Content-Type": PDF})
        assert r.status_code == 401
        assert r.content == b""
        r = await client.get("/v1/info")
        assert r.status_code == 401
        assert r.content == b""


async def test_wrong_token_401(tmp_path):
    app = server.create_app(_settings(tmp_path), child=child_ok)
    async with _client(app) as client:
        for header in (f"Bearer {'u' * 40}", f"Basic {TOKEN.decode()}", "Bearer", TOKEN.decode()):
            r = await _convert(client, headers={"Authorization": header})
            assert r.status_code == 401, header
            assert r.content == b""
        r = await client.get("/v1/info", headers={"Authorization": "Bearer nope"})
        assert r.status_code == 401


# --- size, parameters, busy ---------------------------------------------------------------------------


async def test_body_over_cap_413(tmp_path):
    app = server.create_app(_settings(tmp_path, max_bytes=16), child=child_ok)
    async with _client(app) as client:
        r = await _convert(client, body=b"x" * 17)
        assert r.status_code == 413

        async def chunked():  # no Content-Length: the cap applies while reading
            for _ in range(4):
                yield b"x" * 8

        r = await client.post("/v1/convert", content=chunked(), headers={**AUTH, "Content-Type": PDF})
        assert r.status_code == 413
        r = await _convert(client, body=b"x" * 16)
        assert r.status_code == 200


async def test_invalid_parameters_400(tmp_path):
    app = server.create_app(_settings(tmp_path), child=child_ok)
    async with _client(app) as client:
        for params in ({"ocr_lang": "eng;rm"}, {"max_pages": "0"}, {"timeout": "-1"}, {"max_tokens": "x"}):
            r = await _convert(client, params=params)
            assert r.status_code == 400, params


async def test_parameters_reach_the_child(tmp_path):
    app = server.create_app(_settings(tmp_path), child=child_echo)
    params = {"ocr_lang": "eng+hun", "max_pages": "7", "timeout": "60", "max_tokens": "256"}
    async with _client(app) as client:
        r = await _convert(client, body=b"abc", params=params, headers={"Content-Type": f"{PDF}; x=y"})
    seen = json.loads(r.json()["errors"][0]["message"])
    assert seen == {
        "ct": PDF,
        "options": {"ocr_lang": "eng+hun", "max_pages": 7, "timeout": 60, "max_tokens": 256},
        "n": 3,
    }


async def test_unsupported_content_type_answers_failure(tmp_path):
    app = server.create_app(_settings(tmp_path), child=child_ok)
    async with _client(app) as client:
        r = await _convert(client, headers={"Content-Type": "application/msword"})
    assert r.status_code == 200
    resp = ConvertResponse.model_validate(r.json())
    assert resp.status == "failure"
    assert resp.errors[0].category == "unsupported"


async def test_busy_429(tmp_path):
    app = server.create_app(_settings(tmp_path), child=child_slow_ok, poll_seconds=0.05)
    async with _client(app) as client:
        first = asyncio.create_task(_convert(client))
        await asyncio.sleep(0.5)
        second = await _convert(client)
        assert second.status_code == 429
        assert (await first).status_code == 200
        third = await _convert(client, params={"timeout": "60"})
        assert third.status_code == 200  # free again after the first finished


# --- the child ----------------------------------------------------------------------------------------


async def test_success_parses_as_contract(tmp_path):
    app = server.create_app(_settings(tmp_path), child=child_ok, poll_seconds=0.05)
    async with _client(app) as client:
        r = await _convert(client, body=b"%PDF-1.7 hello")
    assert r.status_code == 200
    resp = ConvertResponse.model_validate(r.json())
    assert resp.status == "success"
    assert resp.stats.chars == len(b"%PDF-1.7 hello")  # computed in the child
    assert resp.stats.peak_rss_bytes > 1  # the parent's VmRSS reading replaces a smaller child value
    assert resp.stats.seconds > 0
    assert [c.page_from for c in resp.chunks] == [1, 2]


async def test_child_past_timeout_is_killed(tmp_path):
    app = server.create_app(_settings(tmp_path), child=child_sleeps, poll_seconds=0.05, grace_seconds=0.5)
    started = time.monotonic()
    async with _client(app) as client:
        r = await _convert(client, params={"timeout": "1"})
    elapsed = time.monotonic() - started
    assert r.status_code == 200
    resp = ConvertResponse.model_validate(r.json())
    assert resp.status == "failure"
    assert [e.category for e in resp.errors] == ["timeout"]
    assert elapsed < 20


async def test_child_past_memory_limit_is_killed(tmp_path):
    cfg = _settings(tmp_path, memory_bytes=256 * 1024 * 1024)
    app = server.create_app(cfg, child=child_allocates, poll_seconds=0.05)
    started = time.monotonic()
    async with _client(app) as client:
        r = await _convert(client, params={"timeout": "60"})
    assert time.monotonic() - started < 30
    resp = ConvertResponse.model_validate(r.json())
    assert resp.status == "failure"
    assert [(e.category, e.message) for e in resp.errors] == [("other", "memory limit")]
    assert resp.stats.peak_rss_bytes > 256 * 1024 * 1024


async def test_child_exception_answers_failure_without_its_text(tmp_path):
    app = server.create_app(_settings(tmp_path), child=child_raises, poll_seconds=0.05)
    async with _client(app) as client:
        r = await _convert(client)
    resp = ConvertResponse.model_validate(r.json())
    assert resp.status == "failure"
    assert resp.errors[0].category == "other"
    assert "secret" not in resp.errors[0].message


def test_read_rss_of_this_process_and_of_a_missing_one():
    import os

    assert (server.read_rss(os.getpid()) or 0) > 0
    assert server.read_rss(2**22 + 12345) is None


# --- /v1/info -----------------------------------------------------------------------------------------


async def test_info_answers_contract_with_models_digest(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    listing = b"abc  /opt/kh-convert/models/x\n"
    (tmp_path / "models.sha256").write_bytes(listing)
    app = server.create_app(_settings(tmp_path), child=child_ok)
    async with _client(app) as client:
        r = await client.get("/v1/info", headers=AUTH)
    assert r.status_code == 200
    info = ConverterInfo.model_validate(r.json())
    assert info.models_digest == hashlib.sha256(listing).hexdigest()
    assert info.tokenizer == "BAAI/bge-m3"
    assert info.contract == 1


def test_kh_convert_never_imports_knowledge_hub():
    src = Path(server.__file__).resolve().parent
    for path in src.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "import knowledge_hub" not in text and "from knowledge_hub" not in text, path


def test_child_is_not_told_where_the_token_is(monkeypatch):
    monkeypatch.setenv("KHC_TOKEN_FILE", "/run/secrets/kh_convert_token")
    result = server.run_child(child_token_path, (b"", PDF, {}, "/nowhere"), 2**30, 60, 0.05)
    assert result["errors"][0]["message"] == "unset"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="prctl is Linux only")
def test_parent_makes_itself_not_dumpable():
    code = ("import ctypes; from kh_convert import server; ok = server.not_dumpable();"
            " print(ok, ctypes.CDLL(None).prctl(3, 0, 0, 0, 0))")  # 3 = PR_GET_DUMPABLE
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["True", "0"]


def test_each_child_has_its_own_temp_dir_removed_after_it(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    result = server.run_child(child_temp_file, (b"", PDF, {}, "/nowhere"), 2**30, 60, 0.05)
    path = Path(result["errors"][0]["message"])
    assert path.parent.parent == tmp_path and path.parent.name.startswith("khc-")
    assert list(tmp_path.iterdir()) == []  # removed with the file in it


def test_temp_dir_of_a_killed_child_is_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))  # what a child would use without a directory of its own
    result = server.run_child(child_temp_file_sleeps, (b"", PDF, {}, "/nowhere"), 2**30, 2, 0.05)
    assert result["errors"][0]["category"] == "timeout"
    assert list(tmp_path.iterdir()) == []


def test_memory_of_the_childs_subprocesses_counts():
    started = time.monotonic()
    result = server.run_child(child_spawns_a_hog, (b"", PDF, {}, "/nowhere"), 256 * 1024 * 1024, 30, 0.05)
    assert time.monotonic() - started < 25
    assert [(e["category"], e["message"]) for e in result["errors"]] == [("other", "memory limit")]
    assert result["stats"]["peak_rss_bytes"] > 256 * 1024 * 1024


def test_read_group_rss_of_this_group_and_of_a_missing_one():
    assert (server.read_group_rss(os.getpgrp()) or 0) >= (server.read_rss(os.getpid()) or 0) > 0
    assert server.read_group_rss(2**22 + 12345) is None


# --- picture descriptions (plan 130, 3.3) ---------------------------------------------------------------


async def test_describe_parameter_is_validated_and_ignored_when_inactive(tmp_path):
    app = server.create_app(_settings(tmp_path), child=child_echo)
    async with _client(app) as client:
        assert (await _convert(client, params={"describe": "yes"})).status_code == 400
        r = await _convert(client, body=b"abc", params={"describe": "1"})
    seen = json.loads(r.json()["errors"][0]["message"])
    assert "describe" not in seen["options"]  # the converter has no gate: the answer is as without it


async def test_describe_reaches_the_child_only_when_asked_and_active(tmp_path):
    app = server.create_app(_settings(tmp_path, describe=_describe()), child=child_echo)
    async with _client(app) as client:
        off = await _convert(client, body=b"abc", params={"describe": "0"})
        none = await _convert(client, body=b"abc")
        on = await _convert(client, body=b"abc", params={"describe": "1"})
    for r in (off, none):
        assert "describe" not in json.loads(r.json()["errors"][0]["message"])["options"]
    assert json.loads(on.json()["errors"][0]["message"])["options"]["describe"] is True


async def test_disabled_output_is_unchanged(tmp_path):
    expected = ConvertResponse.model_validate(child_ok(b"abc", PDF, {}, "")).model_dump()
    for cfg in (_settings(tmp_path), _settings(tmp_path, describe=_describe())):
        app = server.create_app(cfg, child=child_ok)
        async with _client(app) as client:
            r = await _convert(client, body=b"abc")
        got = r.json()
        assert "enrichment" not in got
        assert all("ai" not in c for c in got["chunks"])
        assert ConvertResponse.model_validate(got).model_dump()["chunks"] == expected["chunks"]


async def test_described_answer_replaces_the_native_one(tmp_path):
    app = server.create_app(_settings(tmp_path, describe=_describe()), child=child_describes)
    async with _client(app) as client:
        r = await _convert(client, body=b"abc", params={"describe": "1"})
    answer = ConvertResponse.model_validate(r.json())
    assert answer.enrichment is not None and answer.enrichment.status == "complete"
    assert [c.ai for c in answer.chunks] == [False, False, True]


@pytest.mark.parametrize(
    "child", [child_killed_while_describing, child_raises_while_describing], ids=["killed", "raised"]
)
async def test_native_answer_stands_when_the_child_dies_while_describing(tmp_path, child):
    app = server.create_app(_settings(tmp_path, describe=_describe()), child=child)
    async with _client(app) as client:
        r = await _convert(client, body=b"abc", params={"describe": "1"})
    answer = ConvertResponse.model_validate(r.json())
    assert answer.status == "success"
    assert [c.ai for c in answer.chunks] == [False] * len(answer.chunks)
    assert answer.enrichment is not None
    assert answer.enrichment.status == "failed" and answer.enrichment.described == 0
    assert "secret text" not in r.text


async def test_native_answer_stands_after_the_describe_time(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "GRACE_SECONDS", 0.0)
    app = server.create_app(
        _settings(tmp_path, describe=_describe(max_seconds=1)),
        child=child_hangs_while_describing,
        poll_seconds=0.1,
        grace_seconds=300,  # the time before the native answer is long; after it only max_seconds + 30
    )
    async with _client(app) as client:
        started = time.monotonic()
        r = await _convert(client, body=b"abc", params={"describe": "1"})
    assert time.monotonic() - started < 30
    answer = ConvertResponse.model_validate(r.json())
    assert answer.status == "success" and answer.enrichment.status == "failed"


async def test_memory_limit_while_describing_keeps_the_native_answer(tmp_path):
    app = server.create_app(
        _settings(tmp_path, describe=_describe(), memory_bytes=200 * 1024 * 1024),
        child=child_allocates_while_describing,
        poll_seconds=0.1,
    )
    async with _client(app) as client:
        r = await _convert(client, body=b"abc", params={"describe": "1"})
    answer = ConvertResponse.model_validate(r.json())
    assert answer.status == "success" and answer.enrichment.status == "failed"


async def test_info_has_picture_description_without_url_or_token(tmp_path):
    (tmp_path / "models").mkdir()
    off = server.create_app(_settings(tmp_path), child=child_ok)
    on = server.create_app(_settings(tmp_path, describe=_describe()), child=child_ok)
    async with _client(off) as client:
        assert "picture_description" not in (await client.get("/v1/info", headers=AUTH)).json()
    async with _client(on) as client:
        r = await client.get("/v1/info", headers=AUTH)
    info = r.json()
    block = info["picture_description"]
    assert block["version"] == 1 and block["model"] == "local-vlm"
    assert block["max_image_side"] == 1536 and block["images_scale"] == 2.0
    assert "kh-private-vlm-gate" not in r.text and DESCRIBE_TOKEN.decode() not in r.text
    assert "url" not in block and "token" not in block
    assert ConverterInfo.model_validate(info).picture_description == block


# --- the security policy (plan 163, 3.6) ----------------------------------------------------------------


def _security_env(tmp_path: Path, policy: bytes | None, **extra: str) -> dict[str, str]:
    token_file = tmp_path / "token"
    token_file.write_bytes(TOKEN)
    env = {"KHC_TOKEN_FILE": str(token_file), "KHC_SECURITY_FILE": str(tmp_path / "security.json")}
    if policy is not None:
        (tmp_path / "security.json").write_bytes(policy)
    return {**env, **extra}


def test_settings_without_a_security_file_use_the_default_policy(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_bytes(TOKEN)
    cfg = load({"KHC_TOKEN_FILE": str(token_file)})
    assert cfg.security is None and cfg.security_file is None and cfg.gate_route is None


def test_settings_read_the_security_file(tmp_path):
    cfg = load(_security_env(tmp_path, b'{"ceilings": {"pages": 100}}'))
    assert cfg.security is not None and cfg.security.ceilings.pages == 100
    assert cfg.security_file == tmp_path / "security.json"
    assert cfg.gate_route is None and cfg.gate_token_file is None


@pytest.mark.parametrize(
    "policy",
    [None, b"", b"{not json", b'{"unknown": 1}', b'{"vlm_available": "yes"}', b"[]", b'{"gate_route": ""}'],
)
def test_service_does_not_start_with_an_unreadable_or_invalid_security_file(tmp_path, policy):
    env = _security_env(tmp_path, policy)
    with pytest.raises(SettingsError, match="KHC_SECURITY_FILE"):
        load(env)
    with pytest.raises(SystemExit) as exc:
        load_or_exit(env)
    assert str(exc.value.code).startswith("kh-convert: KHC_SECURITY_FILE")
    assert "unknown" not in str(exc.value.code) and "yes" not in str(exc.value.code)  # no file content


def test_a_gate_route_needs_an_http_url_and_a_gate_token_file(tmp_path):
    route = b'{"vlm_available": true, "gate_route": "%s"}'
    gate_token = tmp_path / "gate.token"
    with pytest.raises(SettingsError, match="KHC_GATE_TOKEN_FILE is required"):
        load(_security_env(tmp_path, route % b"http://kh-docvlm-gate:8092/v1/chat/completions"))
    with pytest.raises(SettingsError, match="gate_route must be an http or https URL"):
        load(_security_env(tmp_path, route % b"file:///etc/passwd", KHC_GATE_TOKEN_FILE=str(gate_token)))
    with pytest.raises(SettingsError, match="KHC_GATE_TOKEN_FILE cannot be read"):
        load(_security_env(tmp_path, route % b"http://gate:8092/v1/chat/completions",
                           KHC_GATE_TOKEN_FILE=str(gate_token)))
    gate_token.write_bytes(b"short")
    with pytest.raises(SettingsError, match="at least 32 bytes"):
        load(_security_env(tmp_path, route % b"http://gate:8092/v1/chat/completions",
                           KHC_GATE_TOKEN_FILE=str(gate_token)))
    gate_token.write_bytes(b"g" * 40)
    cfg = load(_security_env(tmp_path, route % b"https://gate:8092/v1/chat/completions",
                             KHC_GATE_TOKEN_FILE=str(gate_token)))
    assert cfg.gate_route == "https://gate:8092/v1/chat/completions"
    assert cfg.gate_token_file == gate_token
    assert "g" * 40 not in repr(cfg)


def stage_settings_echo(manifest: dict, parts: dict, settings) -> tuple[dict, list]:
    return {
        "security_file": settings.security_file,
        "artifacts_path": settings.artifacts_path,
        "tessdata_path": settings.tessdata_path,
        "ocr_data_path": settings.ocr_data_path,
    }, []


async def test_stage_children_get_the_policy_path_and_never_the_token(tmp_path):
    from kh_convert.frames import Part, encode

    cfg = load(_security_env(tmp_path, b"{}"))
    targets = {"derive": f"{__name__}:stage_settings_echo"}
    app = server.create_app(cfg, poll_seconds=0.05, stage_targets=targets)

    body = encode({"job_id": "job-0001"}, [Part("native", b"x")])
    async with _client(app) as client:
        r = await client.post("/v2/derive", content=body, headers={**AUTH, "X-KH-Job": "job-0001"})
    assert r.status_code == 200
    assert str(tmp_path / "security.json").encode() in r.content
    assert cfg.tessdata_path.as_posix().encode() in r.content  # the evidence OCR reads the best data
    assert cfg.ocr_data_path.as_posix().encode() in r.content  # recognition reads the pinned system data
    assert TOKEN not in r.content
