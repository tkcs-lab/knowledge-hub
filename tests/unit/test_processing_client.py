from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from knowledge_hub.processing.client import (
    ConverterClient,
    ConverterRejected,
    ConverterTimeout,
    ConverterUnavailable,
)
from knowledge_hub.processing.config import ProcessingConfig

FIXTURE = Path(__file__).parent.parent / "fixtures" / "convert" / "response-v1.json"
CFG = ProcessingConfig(ocr_lang="eng+hun", max_pages=100, max_tokens=512, document_timeout=600)


def _client(handler, max_bytes: int = 67108864) -> ConverterClient:
    return ConverterClient("http://conv:8090", "tok", 30, max_bytes, transport=httpx.MockTransport(handler))


async def _convert(handler, max_bytes: int = 67108864):
    return await _client(handler, max_bytes).convert(b"%PDF", "application/pdf", CFG)


async def test_success_sends_token_and_parameters() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["ct"] = request.headers["content-type"]
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, content=FIXTURE.read_bytes())

    resp = await _convert(handler)
    assert resp.status == "success"
    assert seen["auth"] == "Bearer tok"
    assert seen["ct"] == "application/pdf"
    assert seen["params"] == {
        "ocr_lang": "eng+hun",
        "max_pages": "100",
        "timeout": "600",
        "max_tokens": "512",
    }


@pytest.mark.parametrize("status", [503, 429, 500])
async def test_unavailable_statuses(status: int) -> None:
    with pytest.raises(ConverterUnavailable):
        await _convert(lambda r: httpx.Response(status))


async def test_connection_error_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(ConverterUnavailable):
        await _convert(handler)


@pytest.mark.parametrize("status", [400, 401, 413])
async def test_client_errors_are_rejected(status: int) -> None:
    with pytest.raises(ConverterRejected):
        await _convert(lambda r: httpx.Response(status))


async def test_invalid_json_is_rejected() -> None:
    with pytest.raises(ConverterRejected):
        await _convert(lambda r: httpx.Response(200, content=b"not json"))


async def test_contract_violation_is_rejected() -> None:
    with pytest.raises(ConverterRejected):
        await _convert(lambda r: httpx.Response(200, json={"contract": 2}))


async def test_oversize_body_is_rejected() -> None:
    with pytest.raises(ConverterRejected):
        await _convert(lambda r: httpx.Response(200, content=FIXTURE.read_bytes()), max_bytes=100)


async def test_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    with pytest.raises(ConverterTimeout):
        await _convert(handler)


async def test_redirect_is_not_followed() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://elsewhere/x"})

    with pytest.raises(ConverterRejected):
        await _convert(handler)
    assert calls == [
        "http://conv:8090/v1/convert?ocr_lang=eng%2Bhun&max_pages=100&timeout=600&max_tokens=512"
    ]


async def test_info() -> None:
    info = {
        "contract": 1,
        "kh_convert": "1",
        "docling": "2",
        "docling_core": "3",
        "models_digest": "ab",
        "tesseract": "5",
        "ocr_langs": ["eng", "hun"],
        "tokenizer": "BAAI/bge-m3",
    }
    got = await _client(lambda r: httpx.Response(200, json=info)).info()
    assert got.ocr_langs == ["eng", "hun"]



async def test_proxy_settings_of_the_environment_are_ignored(monkeypatch) -> None:
    # a proxy from HTTP(S)_PROXY or ALL_PROXY would receive the bearer token and the original's bytes
    seen: list[bool] = []

    class Spy(httpx.AsyncClient):
        def __init__(self, **kwargs) -> None:
            seen.append(kwargs.get("trust_env", True))
            super().__init__(**kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", Spy)
    resp = await _convert(lambda request: httpx.Response(200, content=FIXTURE.read_bytes()))
    assert resp.status == "success" and seen == [False]


async def test_describe_parameter_only_when_asked() -> None:
    urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(200, content=FIXTURE.read_bytes())

    client = _client(handler)
    await client.convert(b"%PDF", "application/pdf", CFG)
    await client.convert(b"%PDF", "application/pdf", CFG, describe=True)
    assert "describe" not in urls[0]
    assert urls[1].endswith("&describe=1")


# --- an answer with bad text (plan 142) ---

from knowledge_hub.processing.client import ConverterBadEncoding  # noqa: E402


async def test_body_with_byte_ff_is_bad_encoding() -> None:
    body = b'{"contract": 1, "markdown": "SECRETTEXT \xff"}'
    with pytest.raises(ConverterBadEncoding) as info:
        await _convert(lambda r: httpx.Response(200, content=body))
    assert isinstance(info.value, ConverterRejected)
    assert "SECRETTEXT" not in str(info.value)


async def test_body_with_lone_surrogate_is_bad_encoding() -> None:
    body = FIXTURE.read_text().replace("Jelentés", "Jelent\\ud800s", 1).encode("utf-8")
    assert b"\\ud800" in body
    with pytest.raises(ConverterBadEncoding) as info:
        await _convert(lambda r: httpx.Response(200, content=body))
    assert "ud800" not in str(info.value)


async def test_body_with_valid_replacement_character_is_accepted() -> None:
    body = FIXTURE.read_text().replace("Jelentés", "Jelent\ufffds", 1).encode("utf-8")
    resp = await _convert(lambda r: httpx.Response(200, content=body))
    assert "\ufffd" in resp.markdown


async def test_invalid_json_is_rejected_but_not_bad_encoding() -> None:
    with pytest.raises(ConverterRejected) as info:
        await _convert(lambda r: httpx.Response(200, content=b"not json at all"))
    assert not isinstance(info.value, ConverterBadEncoding)
    assert "not json" not in str(info.value)


async def test_valid_utf8_json_with_wrong_shape_is_rejected_but_not_bad_encoding() -> None:
    with pytest.raises(ConverterRejected) as info:
        await _convert(lambda r: httpx.Response(200, content=b'{"contract": 2}'))
    assert not isinstance(info.value, ConverterBadEncoding)


async def test_deeply_nested_answer_is_rejected_not_retried() -> None:
    body = b"[" * 100000 + b"]" * 100000
    with pytest.raises(ConverterRejected) as info:
        await _convert(lambda r: httpx.Response(200, content=body))
    assert not isinstance(info.value, ConverterBadEncoding)


async def test_a_compressed_answer_is_refused_before_it_is_inflated() -> None:
    """fix-9 I: the v1 client reads raw identity bytes, as the stage client does; httpx never inflates."""
    import gzip

    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["accept"] = request.headers.get("accept-encoding")
        return httpx.Response(200, content=gzip.compress(FIXTURE.read_bytes()),
                              headers={"Content-Encoding": "gzip"})

    with pytest.raises(ConverterRejected):
        await _convert(handler)
    assert seen["accept"] == "identity"
