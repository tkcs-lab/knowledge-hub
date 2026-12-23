import json

import httpx
import pytest

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.embed.factory import make_embedder
from knowledge_hub.embed.http import HttpEmbedder
from knowledge_hub.embed.ollama import EmbeddingError, EmbeddingUnavailable, OllamaEmbedder
from knowledge_hub.settings import Settings

DIM = 4


def _ollama(dim=DIM, status=200, seen=None):
    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        if seen is not None:
            seen.append((req.url.path, body))
        return httpx.Response(status, json={"embeddings": [[0.1] * dim for _ in body["input"]]})

    return OllamaEmbedder("http://ollama:11434/", "m", DIM, transport=httpx.MockTransport(handler))


async def test_ollama_batches_of_32():
    seen = []
    out = await _ollama(seen=seen).embed([f"t{i}" for i in range(70)])
    assert len(out) == 70
    assert [len(b["input"]) for _, b in seen] == [32, 32, 6]
    assert seen[0][0] == "/api/embed" and seen[0][1]["model"] == "m"


async def test_ollama_errors():
    with pytest.raises(EmbeddingError):
        await _ollama(dim=DIM + 1).embed(["a"])
    with pytest.raises(EmbeddingError):
        await _ollama(status=500).embed(["a"])


def _http(dim=DIM, status=200, seen=None, allowed=("eng", "all")):
    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        if seen is not None:
            seen.append((req.headers.get("authorization"), body))
        return httpx.Response(status, json={"data": [{"embedding": [0.1] * dim} for _ in body["input"]]})

    return HttpEmbedder(
        "http://emb/v1", "tok", "m", DIM, set(allowed), transport=httpx.MockTransport(handler)
    )


async def test_http_batches_auth_and_dimension():
    seen = []
    out = await _http(seen=seen).embed([f"t{i}" for i in range(33)])
    assert len(out) == 33
    assert [len(b["input"]) for _, b in seen] == [32, 1]
    assert seen[0][0] == "Bearer tok"
    with pytest.raises(EmbeddingError):
        await _http(dim=DIM - 1).embed(["a"])
    with pytest.raises(EmbeddingError):
        await _http(status=401).embed(["a"])


@pytest.mark.parametrize(
    ("audience", "expected"),
    [("eng", True), ("all", True), ("hr", False), ("", False), ("ENG", False)],
)
def test_http_may_embed_truth_table(audience, expected):
    assert _http().may_embed(audience) is expected


def test_ollama_and_fake_may_embed_always():
    assert _ollama().may_embed("hr") is True
    assert FakeEmbedder().may_embed("hr") is True


def test_factory_selection(tmp_path):
    assert isinstance(make_embedder(Settings(env="test", embed_provider="fake")), FakeEmbedder)
    assert isinstance(
        make_embedder(Settings(env="test", embed_provider="ollama", ollama_url="http://o")), OllamaEmbedder
    )
    tok = tmp_path / "tok"
    tok.write_text("secret-for-test\n")
    e = make_embedder(
        Settings(
            env="test",
            embed_provider="http",
            embed_http_url="http://e",
            embed_http_token_file=tok,
            embed_http_allowed_audiences="eng, ops",
        )
    )
    assert isinstance(e, HttpEmbedder) and e.allowed_audiences == {"eng", "ops"}
    with pytest.raises(ValueError):
        make_embedder(Settings(env="test", embed_provider="ollama"))
    with pytest.raises(ValueError):
        make_embedder(Settings(env="test", embed_provider="http"))


def _outage(kind):
    def handler(req: httpx.Request) -> httpx.Response:
        if kind == "connect":
            raise httpx.ConnectError("refused", request=req)
        if kind == "timeout":
            raise httpx.ReadTimeout("slow", request=req)
        if isinstance(kind, int):
            return httpx.Response(kind, json={})
        if kind == "html":
            return httpx.Response(200, content=b"<html>")
        if kind == "short":
            return httpx.Response(
                200, json={"embeddings": [[0.1] * (DIM - 1)], "data": [{"embedding": [0.1] * (DIM - 1)}]}
            )
        raise AssertionError(kind)

    return httpx.MockTransport(handler)


def _providers(kind):
    return [
        OllamaEmbedder("http://o", "m", DIM, transport=_outage(kind)),
        HttpEmbedder("http://e/v1", "t", "m", DIM, {"all"}, transport=_outage(kind)),
    ]


@pytest.mark.parametrize("kind", ["connect", "timeout", 503, 500, 404, 429, 401, 403])
async def test_outage_is_unavailable(kind):
    for p in _providers(kind):
        with pytest.raises(EmbeddingUnavailable):
            await p.embed(["a"])


@pytest.mark.parametrize("kind", [400, 422, "html", "short"])
async def test_permanent_errors_are_not_unavailable(kind):
    for p in _providers(kind):
        with pytest.raises(EmbeddingError) as info:
            await p.embed(["a"])
        assert not isinstance(info.value, EmbeddingUnavailable)


async def test_unavailable_messages_name_no_url():
    o, h = _providers("connect")
    with pytest.raises(EmbeddingUnavailable, match=r"^ollama unreachable: ConnectError$"):
        await o.embed(["a"])
    with pytest.raises(EmbeddingUnavailable, match=r"^embedding endpoint unreachable: ConnectError$"):
        await h.embed(["a"])
    o, h = _providers(503)
    with pytest.raises(EmbeddingUnavailable, match=r"^ollama returned status 503$"):
        await o.embed(["a"])
    with pytest.raises(EmbeddingUnavailable, match=r"^embedding endpoint returned status 503$"):
        await h.embed(["a"])


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
async def test_non_finite_values_are_refused(bad):
    def handler(req):
        return httpx.Response(200, content=json.dumps({"embeddings": [[bad] * DIM]}).encode())

    e = OllamaEmbedder("http://o", "m", DIM, transport=httpx.MockTransport(handler))
    with pytest.raises(EmbeddingError) as info:
        await e.embed(["a"])
    assert not isinstance(info.value, EmbeddingUnavailable)


def test_ollama_default_timeout_has_a_short_connect():
    e = OllamaEmbedder("http://o", "m", DIM)
    assert e._client.timeout.connect == 5 and e._client.timeout.read == 120


@pytest.mark.parametrize(
    ("allowed", "audience", "expected"),
    [(None, "hr", True), ({"eng", "all"}, "eng", True), ({"eng", "all"}, "hr", False)],
)
def test_ollama_may_embed_follows_allowed_audiences(allowed, audience, expected):
    e = OllamaEmbedder("http://o", "m", DIM, allowed_audiences=allowed)
    assert e.may_embed(audience) is expected


def test_factory_wires_ollama_allowed_audiences():
    base = {"env": "test", "embed_provider": "ollama", "ollama_url": "http://o"}
    assert make_embedder(Settings(**base)).allowed_audiences is None
    e = make_embedder(Settings(**base, embed_allowed_audiences="eng, ops"))
    assert e.allowed_audiences == {"eng", "ops"} and e.may_embed("hr") is False


def test_http_provider_refuses_a_local_only_audience(tmp_path):
    """Remote embedding never receives local-only text (plan 128, 3.3)."""
    from knowledge_hub.config import parse_config

    config = parse_config(
        {
            "people": {"a": "a@example.com"},
            "groups": {
                "eng": {"members": ["a"], "approvers": ["a"]},
                "hr": {"members": ["a"], "approvers": ["a"], "local_only": True},
            },
        }
    )
    tok = tmp_path / "tok"
    tok.write_text("secret-for-test\n")
    base = dict(env="test", embed_provider="http", embed_http_url="http://e", embed_http_token_file=tok)
    e = make_embedder(Settings(**base, embed_http_allowed_audiences="eng, hr"), config)
    assert e.allowed_audiences == {"eng"}
    assert e.may_embed("eng") is True and e.may_embed("hr") is False
    # without a config the list is the operator's own
    assert make_embedder(Settings(**base, embed_http_allowed_audiences="eng, hr")).allowed_audiences == {
        "eng", "hr"}
    # the other providers are unchanged
    assert make_embedder(Settings(env="test", embed_provider="fake"), config).may_embed("hr") is True


def test_http_provider_also_refuses_a_group_marked_in_the_database(tmp_path):
    """A mark applied to ``kh.groups`` holds even when kh.yaml no longer carries it (before --declassify)."""
    from knowledge_hub.config import parse_config

    config = parse_config(
        {
            "people": {"a": "a@example.com"},
            "groups": {g: {"members": ["a"], "approvers": ["a"]} for g in ("eng", "hr")},
        }
    )
    tok = tmp_path / "tok"
    tok.write_text("secret-for-test\n")
    base = dict(env="test", embed_provider="http", embed_http_url="http://e", embed_http_token_file=tok)
    settings = Settings(**base, embed_http_allowed_audiences="eng, hr")
    e = make_embedder(settings, config, applied_local=frozenset({"hr"}))
    assert e.allowed_audiences == {"eng"}
    assert make_embedder(settings, config).allowed_audiences == {"eng", "hr"}


def test_http_provider_embeds_nothing_in_the_local_zone(tmp_path):
    """Query text of a local chat can carry confidential content: search and similar items never send it."""
    tok = tmp_path / "tok"
    tok.write_text("secret-for-test\n")
    base = dict(env="test", embed_provider="http", embed_http_url="http://e", embed_http_token_file=tok)
    allowed = "eng, ops"
    public = make_embedder(Settings(**base, embed_http_allowed_audiences=allowed))
    assert public.may_embed("eng") is True
    zone = dict(trust_zone="local", oauth_dcr=False)
    local = make_embedder(Settings(**base, **zone, embed_http_allowed_audiences=allowed))
    # a public group asked for with ``audience=``, a caller without a marked group: no group may be embedded
    assert not any(local.may_embed(g) for g in ("eng", "ops", "all", "hr"))
    # the private providers are unchanged
    ollama = Settings(env="test", embed_provider="ollama", ollama_url="http://o", **zone)
    assert make_embedder(ollama).may_embed("eng") is True
