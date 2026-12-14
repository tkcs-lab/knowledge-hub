"""The external embedding check (plan 118, 3.4) against a mock Ollama."""

import json

import httpx
import pytest

from knowledge_hub.distribution import cli, embedcheck

pytestmark = pytest.mark.unit

URL = "http://x"


def server(models, dim=4, calls=None, tags_status=200):
    calls = calls if calls is not None else []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/api/tags":
            return httpx.Response(tags_status, json={"models": models})
        if request.url.path == "/api/pull":
            models.append({"name": "bge-m3:latest", "digest": "d1"})
            return httpx.Response(200, json={"status": "success"})
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.1] * dim]})
        return httpx.Response(404)

    return httpx.MockTransport(handler), calls


async def run(transport, **kw):
    kw.setdefault("pull", False)
    return await embedcheck.check(URL, "bge-m3", 4, transport=transport, **kw)


async def test_ok():
    transport, _ = server([{"name": "bge-m3", "digest": "d1"}])
    assert await run(transport) == {
        "id": "embedding-external",
        "status": "ok",
        "detail": "http://x bge-m3 4 dimensions",
    }


async def test_unreachable():
    def handler(request):
        raise httpx.ConnectError("refused")

    r = await run(httpx.MockTransport(handler))
    assert (r["status"], r["detail"]) == ("fail", "cannot reach http://x: ConnectError")


async def test_tags_not_200():
    transport, _ = server([], tags_status=503)
    assert (await run(transport))["detail"] == "http://x answered 503 on /api/tags"


async def test_missing_without_pull():
    transport, calls = server([])
    r = await run(transport)
    assert r["status"] == "fail"
    assert r["detail"] == (
        'model bge-m3 is not on http://x; run "ollama pull bge-m3" there, or set embedding.pull_missing: true'
    )
    assert "/api/pull" not in calls


async def test_missing_with_pull():
    transport, calls = server([])
    r = await run(transport, pull=True)
    assert r["status"] == "ok"
    assert calls.count("/api/pull") == 1


async def test_wrong_dimension():
    transport, _ = server([{"name": "bge-m3"}], dim=3)
    assert (await run(transport))["detail"] == "model bge-m3 answers 3 dimensions, expected 4"


async def test_latest_alias():
    transport, _ = server([{"name": "bge-m3:latest"}])
    assert (await run(transport))["status"] == "ok"


async def test_digest_mismatch():
    transport, calls = server([{"name": "bge-m3", "digest": "aaa"}])
    r = await run(transport, digest="bbb")
    assert r["status"] == "fail"
    assert r["detail"] == "model bge-m3 on http://x has digest aaa, expected bbb: the model was replaced"
    assert "/api/embed" not in calls


async def test_digest_match():
    transport, _ = server([{"name": "bge-m3", "digest": "aaa"}])
    assert (await run(transport, digest="aaa"))["status"] == "ok"


async def test_digest_short_and_full_forms_match():
    full = "a1b2c3d4e5f6" + "0" * 52
    transport, _ = server([{"name": "bge-m3", "digest": full}])
    assert (await run(transport, digest="A1B2C3D4E5F6"))["status"] == "ok"
    transport, _ = server([{"name": "bge-m3", "digest": "a1b2c3d4e5f6"}])
    assert (await run(transport, digest=f"sha256:{full}"))["status"] == "ok"
    transport, _ = server([{"name": "bge-m3", "digest": full}])
    assert (await run(transport, digest="a1b2c3d4e5f7"))["status"] == "fail"


async def test_malformed_bodies_fail_the_check():
    def tags_garbage(request):
        return httpx.Response(200, content=b"not json")

    r = await run(httpx.MockTransport(tags_garbage))
    assert (r["status"], r["detail"]) == ("fail", "http://x answered a malformed body on /api/tags")

    def embed_garbage(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "bge-m3"}]})
        return httpx.Response(200, content=b"<html>")

    r = await run(httpx.MockTransport(embed_garbage))
    assert (r["status"], r["detail"]) == ("fail", "http://x answered a malformed body on /api/embed")

    def embed_list(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "bge-m3"}]})
        return httpx.Response(200, json=["x"])

    assert (await run(httpx.MockTransport(embed_list)))["status"] == "fail"


async def test_reported_digest_is_sanitised():
    hostile = "aaa\x1b[31m\nforged" + "z" * 100
    transport, _ = server([{"name": "bge-m3", "digest": hostile}])
    detail = (await run(transport, digest="bbb"))["detail"]
    assert "\x1b" not in detail and "\n" not in detail
    assert len(detail) < 200


@pytest.fixture
def env(monkeypatch):
    for name in ("KH_OLLAMA_URL", "KH_EMBED_MODEL", "KH_OLLAMA_PULL", "KH_EMBED_MODEL_DIGEST"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def fake_check(result, seen):
    async def check(url, model, dim, *, pull, digest=None, transport=None):
        seen.update(url=url, model=model, dim=dim, pull=pull, digest=digest)
        return result

    return check


def test_cli_exit_0_and_1(env, capsys):
    env.setenv("KH_OLLAMA_URL", URL)
    env.setenv("KH_EMBED_MODEL", "bge-m3")
    seen = {}
    ok = {"id": "embedding-external", "status": "ok", "detail": "d"}
    env.setattr(embedcheck, "check", fake_check(ok, seen))
    assert cli.main(["embed-check"]) == 0
    assert capsys.readouterr().out == "ok embedding-external: d\n"
    assert seen["dim"] == 1024 and seen["pull"] is False
    bad = {**ok, "status": "fail"}
    env.setattr(embedcheck, "check", fake_check(bad, seen))
    assert cli.main(["embed-check", "--json"]) == 1
    assert json.loads(capsys.readouterr().out) == bad


def test_cli_missing_env_exit_2(env, capsys):
    assert cli.main(["embed-check"]) == 2
    assert capsys.readouterr().err == "distribution: KH_OLLAMA_URL is not set\n"


def test_cli_pull_needs_permission(env, capsys):
    env.setenv("KH_OLLAMA_URL", URL)
    env.setenv("KH_EMBED_MODEL", "bge-m3")
    assert cli.main(["embed-check", "--pull"]) == 2
    assert capsys.readouterr().err == "distribution: --pull needs KH_OLLAMA_PULL=true\n"
