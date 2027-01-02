from __future__ import annotations

import gzip
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from knowledge_hub.processing import fingerprints
from knowledge_hub.processing.contract_v2 import (
    ChunkV2,
    DerivedV2,
    ErrorV2,
    EvidenceV2,
    InfoV2,
    ReadyV2,
    RecognitionV2,
    ResolvedV2,
)
from knowledge_hub.processing.frames import Part, encode
from knowledge_hub.processing.stage_client import (
    StageBusy,
    StageClient,
    StageLimits,
    StageRejected,
    StageUnavailable,
)
from tests.support.fake_stages import CONFIGURATION_HASH, INFO, TOKEN, FakeStages, chunk

pytestmark = pytest.mark.unit

H = "a" * 64
ORIGINAL = b"%PDF original"


# -- answer models against malformed input --------------------------------------------------------------


def _chunk(**kw: Any) -> dict[str, Any]:
    return {**chunk("some text"), **kw}


def _recognition(**kw: Any) -> dict[str, Any]:
    base = {
        "state": "succeeded",
        "pages": [{"page": 1, "outcome": "ok"}],
        "diagnostics": [],
        "versions": {"docling": "1"},
        "native_sha256": H,
    }
    return {**base, **kw}


def _derived(**kw: Any) -> dict[str, Any]:
    base = {"markdown_sha256": H, "chunks_sha256": H, "chunk_count": 1, "tokenizer": "t", "token_budget": 512}
    return {**base, **kw}


def _evidence(**kw: Any) -> dict[str, Any]:
    item = {"reason": "cell_mismatch", "page": 1, "box": [1.0, 2.0, 3.0, 4.0], "numbers": [1.0]}
    measurement = {"check": "tables", "version": 1, "status": "pass", "items": [item], **kw}
    return {"measurements": [measurement]}


def _failed(message: str) -> dict[str, Any]:
    return {"ok": False, "errors": [{"path": "a", "code": "x", "message": message}]}


def _resolved(**kw: Any) -> dict[str, Any]:
    return {"ok": True, **kw}


MALFORMED: list[tuple[str, Any, dict[str, Any]]] = [
    ("info unknown key", InfoV2, {**INFO, "extra": 1}),
    ("info wrong contract", InfoV2, {**INFO, "contract": 1}),
    ("info bad hash", InfoV2, {**INFO, "catalog_hash": "XYZ"}),
    ("info long list", InfoV2, {**INFO, "stages": ["s"] * 17}),
    ("ready unknown key", ReadyV2, {"ready": True, "x": 1}),
    ("ready bad hash", ReadyV2, {"ready": True, "configuration_hash": "abc"}),
    ("resolved unknown key", ResolvedV2, _resolved(x=1)),
    ("resolved ok with errors", ResolvedV2, _resolved(errors=[{"path": "a", "code": "x", "message": "m"}])),
    ("resolved failed without errors", ResolvedV2, {"ok": False}),
    ("resolved long message", ResolvedV2, _failed("m" * 301)),
    ("recognition unknown key", RecognitionV2, _recognition(x=1)),
    ("recognition answered above sent", RecognitionV2, _recognition(model_requests_answered=2)),
    ("recognition negative count", RecognitionV2, _recognition(model_requests_sent=-1)),
    ("recognition failed with native", RecognitionV2, _recognition(state="failed", failure_code="corrupt")),
    ("recognition done without native", RecognitionV2, _recognition(native_sha256=None)),
    ("recognition failed without a code", RecognitionV2, _recognition(state="failed", native_sha256=None)),
    ("recognition page twice", RecognitionV2, _recognition(pages=[{"page": 1, "outcome": "ok"}] * 2)),
    ("recognition page zero", RecognitionV2, _recognition(pages=[{"page": 0, "outcome": "ok"}])),
    ("recognition free text code", RecognitionV2, _recognition(failure_code="Some text", state="failed")),
    ("derived unknown key", DerivedV2, _derived(x=1)),
    ("derived too many chunks", DerivedV2, _derived(chunk_count=5001)),
    ("derived bad hash", DerivedV2, _derived(markdown_sha256="no")),
    ("chunk unknown key", ChunkV2, _chunk(x=1)),
    ("chunk long text", ChunkV2, _chunk(text="x" * 20001)),
    ("chunk empty text", ChunkV2, _chunk(text="")),
    ("chunk infinite box", ChunkV2, _chunk(boxes=[[1, float("inf"), 0.0, 1.0, 1.0]])),
    ("chunk nan box", ChunkV2, _chunk(boxes=[[1, float("nan"), 0.0, 1.0, 1.0]])),
    ("chunk many boxes", ChunkV2, _chunk(boxes=[[1, 0.0, 0.0, 1.0, 1.0]] * 21)),
    ("chunk reversed pages", ChunkV2, _chunk(page_from=3, page_to=2)),
    ("chunk half a range", ChunkV2, _chunk(page_to=None)),
    ("chunk many headings", ChunkV2, _chunk(headings=["h"] * 33)),
    ("chunk zero tokens", ChunkV2, _chunk(tokens=0)),
    ("evidence unknown key", EvidenceV2, {**_evidence(), "x": 1}),
    ("evidence text in an item", EvidenceV2, _evidence(items=[{"reason": "r", "text": "leak"}])),
    ("evidence infinite number", EvidenceV2, _evidence(items=[{"reason": "r", "numbers": [float("inf")]}])),
    ("evidence free text reason", EvidenceV2, _evidence(items=[{"reason": "A cell says 7"}])),
    ("evidence bad status", EvidenceV2, _evidence(status="maybe")),
    ("error free text", ErrorV2, {"code": "The model said: secret"}),
    ("error extra key", ErrorV2, {"code": "corrupt", "message": "text"}),
]


@pytest.mark.parametrize(("model", "value"), [pytest.param(m, v, id=i) for i, m, v in MALFORMED])
def test_answer_model_refuses_malformed_input(model: Any, value: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(value)


def test_answer_models_accept_the_well_formed() -> None:
    assert InfoV2.model_validate(INFO)
    assert ReadyV2.model_validate({"ready": True, "configuration_hash": H})
    assert ResolvedV2.model_validate(_resolved(sends_pages=True))
    assert RecognitionV2.model_validate(_recognition())
    failed = _recognition(state="failed", native_sha256=None, failure_code="corrupt")
    assert RecognitionV2.model_validate(failed)
    assert DerivedV2.model_validate(_derived())
    assert ChunkV2.model_validate(_chunk())
    assert EvidenceV2.model_validate(_evidence())


# -- the client against the fake ------------------------------------------------------------------------


async def test_every_route_and_a_counter_each(tmp_path: Path) -> None:
    fake = FakeStages()
    client = fake.client(tmp_path)
    assert (await client.info()).contract == 2
    ready = await client.ready()
    assert ready.ready and ready.configuration_hash == CONFIGURATION_HASH
    assert "formats" in await client.catalog()
    assert (await client.resolve({"name": "x"})).ok
    rec = await client.recognize(ORIGINAL, "application/pdf", "default", job_id="job-recognize-1")
    assert rec.answer.state == "succeeded"
    assert rec.native is not None and fingerprints.sha256_hex(rec.native) == rec.native_sha256
    der = await client.derive(rec.native, "default", 512, job_id="job-derive-0001")
    assert len(der.chunks) == 2 and der.markdown.startswith("# Report")
    assert der.markdown_sha256 == fingerprints.markdown_sha256(der.markdown)
    ev = await client.evidence(ORIGINAL, [rec.native], der.markdown, [c.model_dump() for c in der.chunks])
    assert ev.answer.measurements[0].status == "pass"
    await client.renew_lease("job-recognize-1")
    assert await client.cancel("job-recognize-1") is True
    assert dict(fake.counts) == {
        "info": 1, "ready": 1, "catalog": 1, "resolve": 1, "recognize": 1, "derive": 1, "evidence": 1,
        "lease": 1, "cancel": 1,
    }


async def test_a_job_id_per_call_and_the_token_is_sent(tmp_path: Path) -> None:
    fake = FakeStages()
    client = fake.client(tmp_path)
    first = await client.recognize(ORIGINAL, "application/pdf", "default")
    second = await client.recognize(ORIGINAL, "application/pdf", "default")
    assert first.job_id != second.job_id
    assert fake.jobs == [first.job_id, second.job_id]
    with pytest.raises(ValueError):
        await client.recognize(ORIGINAL, "application/pdf", "default", job_id="../../x")


async def test_a_wrong_token_is_rejected_and_a_missing_token_file_is_unavailable(tmp_path: Path) -> None:
    fake = FakeStages()
    client = fake.client(tmp_path)
    (tmp_path / "stage.token").write_text("wrong")
    with pytest.raises(StageRejected) as exc:
        await client.info()
    assert exc.value.code == "unauthorized"
    (tmp_path / "stage.token").unlink()
    with pytest.raises(StageUnavailable):
        await client.info()
    assert TOKEN not in str(exc.value)


async def test_busy_is_its_own_error(tmp_path: Path) -> None:
    fake = FakeStages()
    fake.script("recognize", "busy")
    with pytest.raises(StageBusy):
        await fake.client(tmp_path).recognize(ORIGINAL, "application/pdf", "default")
    assert fake.counts["recognize"] == 1


async def test_gone_and_unknown_job_are_rejections_the_caller_sees(tmp_path: Path) -> None:
    fake = FakeStages()
    client = fake.client(tmp_path)
    with pytest.raises(StageRejected) as unknown:
        await client.renew_lease("job-never-seen")
    assert unknown.value.code == "unknown_job"
    fake.script("derive", "gone")
    with pytest.raises(StageRejected) as gone:
        await client.derive(b"{}", "default", 512)
    assert gone.value.code == "job_gone"
    assert fake.counts["lease"] == 1


async def test_a_converter_without_v2(tmp_path: Path) -> None:
    fake = FakeStages(v2=False)
    with pytest.raises(StageRejected) as exc:
        await fake.client(tmp_path).ready()
    assert exc.value.code == "not_found"


async def test_a_wrong_hash_is_refused(tmp_path: Path) -> None:
    fake = FakeStages()
    client = fake.client(tmp_path)
    fake.script("recognize", "wrong_hash")
    with pytest.raises(StageRejected) as rec:
        await client.recognize(ORIGINAL, "application/pdf", "default")
    assert rec.value.code == "hash_mismatch"
    fake.script("derive", "wrong_hash")
    with pytest.raises(StageRejected) as der:
        await client.derive(b"{}", "default", 512)
    assert der.value.code == "hash_mismatch"


async def test_a_part_that_does_not_match_the_frame_is_refused(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = bytearray(_derive_body())
        body[-1] ^= 1  # one changed byte of the last part
        return httpx.Response(200, content=bytes(body))

    with pytest.raises(StageRejected) as exc:
        await _client(tmp_path, handler).derive(b"{}", "default", 512)
    assert exc.value.code == "frame_hash"


async def test_oversize_answers_are_refused(tmp_path: Path) -> None:
    fake = FakeStages()
    limits = StageLimits(json_bytes=1024, manifest_bytes=1024, native_gz_bytes=1024)
    client = fake.client(tmp_path, limits=limits)
    fake.script("info", "oversize")
    with pytest.raises(StageRejected) as exc:
        await client.info()
    assert exc.value.code == "too_large"
    fake.script("recognize", "oversize")
    with pytest.raises(StageRejected) as rec:
        await client.recognize(ORIGINAL, "application/pdf", "default")
    assert rec.value.code == "too_large"


async def test_an_original_above_the_limit_is_not_sent(tmp_path: Path) -> None:
    fake = FakeStages()
    client = fake.client(tmp_path, limits=StageLimits(original_bytes=10))
    with pytest.raises(StageRejected) as exc:
        await client.recognize(b"x" * 11, "application/pdf", "default")
    assert exc.value.code == "original_too_large"
    assert fake.counts["recognize"] == 0


class _Unread(httpx.AsyncByteStream):
    """A body that must never be read."""

    read = False

    async def __aiter__(self):
        _Unread.read = True
        yield b"{}"


async def test_the_declared_length_is_checked_before_reading(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-length": "999999"}, stream=_Unread())

    with pytest.raises(StageRejected) as exc:
        await _client(tmp_path, handler, limits=StageLimits(json_bytes=1024)).info()
    assert exc.value.code == "too_large"
    assert not _Unread.read


class _Inflated(httpx.AsyncByteStream):
    """A gzip body whose inflated size is far above every cap; records how much was handed out."""

    def __init__(self, data: bytes) -> None:
        self.data = data

    async def __aiter__(self):
        yield self.data


def _bomb(size: int = 64 * 1024 * 1024) -> bytes:
    return gzip.compress(b"\0" * size, compresslevel=9)


async def test_an_oversized_compressed_answer_is_refused_before_it_is_inflated(tmp_path: Path) -> None:
    import tracemalloc

    bomb = _bomb()
    assert len(bomb) < 1024 * 1024
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, headers={"content-encoding": "gzip"}, stream=_Inflated(bomb))

    client = _client(tmp_path, handler, limits=StageLimits(json_bytes=1024))
    tracemalloc.start()
    try:
        with pytest.raises(StageRejected) as exc:
            await client.info()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert exc.value.code == "bad_answer"
    assert peak < 16 * 1024 * 1024
    assert sent[0].headers["accept-encoding"] == "identity"


@pytest.mark.parametrize("encoding", ["gzip", "br", "deflate", "zstd", "x-unknown", "gzip, identity"])
async def test_an_answer_with_an_unsupported_encoding_is_refused(tmp_path: Path, encoding: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-encoding": encoding}, stream=_Inflated(b"{}"))

    with pytest.raises(StageRejected) as exc:
        await _client(tmp_path, handler).info()
    assert exc.value.code == "bad_answer"


async def test_a_framed_answer_with_a_compressed_encoding_is_refused(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = gzip.compress(_derive_body())
        return httpx.Response(200, headers={"content-encoding": "gzip"}, stream=_Inflated(body))

    with pytest.raises(StageRejected) as exc:
        await _client(tmp_path, handler).derive(b"{}", "default", 512)
    assert exc.value.code == "bad_answer"


async def test_an_identity_encoding_is_read(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-encoding": "identity"}, content=_derive_body())

    derived = await _client(tmp_path, handler).derive(b"{}", "default", 512)
    assert derived is not None


@pytest.mark.parametrize("number", ["1e999", "-1e999"])
async def test_a_json_answer_with_a_number_that_parses_to_infinity_is_refused(
    tmp_path: Path, number: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=('{"ready": true, "x": ' + number + "}").encode())

    with pytest.raises(StageRejected) as exc:
        await _client(tmp_path, handler).ready()
    assert exc.value.code == "bad_answer"


async def test_a_framed_answer_with_a_number_that_parses_to_infinity_is_refused(tmp_path: Path) -> None:
    body = _derive_body()
    mlen = int.from_bytes(body[:8], "big")
    manifest = body[8 : 8 + mlen].replace(b'"token_budget":512', b'"token_budget":512,"x":1e999')
    forged = len(manifest).to_bytes(8, "big") + manifest + body[8 + mlen :]
    with pytest.raises(StageRejected) as exc:
        await _derive(tmp_path, forged)
    assert exc.value.code == "frame_manifest"


async def test_no_redirect_is_followed_and_errors_never_carry_text(tmp_path: Path) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/v2/info":
            return httpx.Response(302, headers={"location": "http://elsewhere.test/v2/info"})
        if request.url.path == "/v2/ready":
            return httpx.Response(400, json={"code": "The model said: secret"})
        if request.url.path == "/v2/catalog":
            return httpx.Response(503, json={"code": "internal"})
        raise httpx.ConnectError("refused")

    client = _client(tmp_path, handler)
    with pytest.raises(StageRejected) as redirect:
        await client.info()
    assert redirect.value.code == "redirect" and seen == ["/v2/info"]
    with pytest.raises(StageRejected) as text:
        await client.ready()
    assert text.value.code == "rejected" and "secret" not in str(text.value)
    with pytest.raises(StageUnavailable) as unavailable:
        await client.catalog()
    assert unavailable.value.code == "internal"
    with pytest.raises(StageUnavailable):
        await client.resolve({})


async def test_timeout_is_unavailable(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    with pytest.raises(StageUnavailable) as exc:
        await _client(tmp_path, handler).info()
    assert exc.value.code == "timeout_total"


async def test_the_environment_proxy_is_not_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kwargs: dict[str, Any] = {}
    real = httpx.AsyncClient

    def spy(**kw: Any) -> httpx.AsyncClient:
        kwargs.update(kw)
        return real(**kw)

    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.test:3128")
    monkeypatch.setattr(httpx, "AsyncClient", spy)
    await FakeStages().client(tmp_path).info()
    assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False


async def test_cancel_reports_only_what_the_converter_says(tmp_path: Path) -> None:
    fake = FakeStages()
    fake.terminated = False
    assert await fake.client(tmp_path).cancel("job-cancel-0001") is False


async def test_a_failed_recognition_has_no_native_document(tmp_path: Path) -> None:
    manifest = {"state": "failed", "pages": [], "diagnostics": [], "versions": {}, "failure_code": "corrupt"}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=encode(manifest, []))

    rec = await _client(tmp_path, handler).recognize(ORIGINAL, "application/pdf", "default")
    assert rec.native is None and rec.answer.failure_code == "corrupt"


async def test_partial_and_another_valid_answer(tmp_path: Path) -> None:
    fake = FakeStages()
    client = fake.client(tmp_path)
    fake.script("recognize", "success", "partial", "other")
    ok = await client.recognize(ORIGINAL, "application/pdf", "default")
    partial = await client.recognize(ORIGINAL, "application/pdf", "default")
    other = await client.recognize(ORIGINAL, "application/pdf", "default")
    assert partial.answer.state == "partial" and partial.native_sha256 == ok.native_sha256
    assert other.native_sha256 != ok.native_sha256


# -- derive: what the hub refuses in a chunk file --------------------------------------------------------


def _derive_body(
    chunks: list[dict[str, Any]] | None = None, budget: int = 512, count: int | None = None
) -> bytes:
    chunks = [chunk("one two three")] if chunks is None else chunks
    markdown = b"# Report\n"
    raw = fingerprints.canonical(chunks)
    manifest = {
        "markdown_sha256": fingerprints.sha256_hex(markdown),
        "chunks_sha256": fingerprints.sha256_hex(raw),
        "chunk_count": len(chunks) if count is None else count,
        "tokenizer": "t",
        "token_budget": budget,
    }
    return encode(manifest, [Part("markdown", markdown), Part("chunks", gzip.compress(raw))])


def _client(tmp_path: Path, handler: Any, **kw: Any) -> StageClient:
    token = tmp_path / "t.token"
    token.write_text(TOKEN)
    return StageClient("http://stages.test", token, transport=httpx.MockTransport(handler), **kw)


async def _derive(tmp_path: Path, body: bytes, budget: int = 512) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    return await _client(tmp_path, handler).derive(b"{}", "default", budget)


async def test_a_chunk_that_is_not_its_own_normalization_is_refused(tmp_path: Path) -> None:
    for field in ("text", "embed_text"):
        bad = chunk("one two")
        bad[field] += "\u200b"
        with pytest.raises(StageRejected) as exc:
            await _derive(tmp_path, _derive_body([bad]))
        assert exc.value.code == "chunk_not_normalized"
    heading = chunk("one two")
    heading["headings"] = ["<b>x</b>"]
    with pytest.raises(StageRejected) as exc:
        await _derive(tmp_path, _derive_body([heading]))
    assert exc.value.code == "chunk_not_normalized"


async def test_a_token_count_above_the_budget_is_refused(tmp_path: Path) -> None:
    big = chunk("one two three")
    big["tokens"] = 513
    with pytest.raises(StageRejected) as exc:
        await _derive(tmp_path, _derive_body([big]))
    assert exc.value.code == "token_budget"
    assert await _derive(tmp_path, _derive_body([big], budget=600), budget=600)


async def test_a_chunk_count_or_a_budget_that_disagrees_is_refused(tmp_path: Path) -> None:
    with pytest.raises(StageRejected) as count:
        await _derive(tmp_path, _derive_body(count=2))
    assert count.value.code == "bad_answer"
    with pytest.raises(StageRejected) as budget:
        await _derive(tmp_path, _derive_body(budget=256))
    assert budget.value.code == "bad_answer"


async def test_the_hub_computes_the_chunk_file_hash_itself(tmp_path: Path) -> None:
    result = await _derive(tmp_path, _derive_body())
    assert result.chunks_sha256 == fingerprints.chunks_sha256([chunk("one two three")])


async def test_the_evidence_manifest_names_the_content_type_and_the_reading_only_when_given(
    tmp_path: Path,
) -> None:
    fake = FakeStages()
    client = fake.client(tmp_path)
    rec = await client.recognize(ORIGINAL, "application/pdf", "default")
    der = await client.derive(rec.native, "default", 512)
    chunks = [c.model_dump() for c in der.chunks]
    reading = {"pipeline": "standard", "ocr_engine": "tesseract"}
    await client.evidence(ORIGINAL, [rec.native], der.markdown, chunks, content_type="application/pdf",
                          reading=reading)
    await client.evidence(ORIGINAL, [rec.native], der.markdown, chunks)
    given, plain = [r["manifest"] for r in fake.requests if r["route"] == "evidence"]
    assert given["content_type"] == "application/pdf" and given["reading"] == reading
    assert "content_type" not in plain and "reading" not in plain


# -- the resolved configuration of a recognition (IR05) -------------------------------------------------

ROUTE_MODEL = {
    "configured": {"repo_id": "ibm-granite/granite-docling-258M", "revision": None},
    "approved": {"name": "model-a", "revision": "1188de9c73d1944d15bbd03ea8691fffe9d1ac09", "runtime": None},
    "selected": "approved",
    "attestation": "none",
}


async def test_the_resolved_input_hash_is_sent_and_a_changed_configuration_is_a_retry(
    tmp_path: Path,
) -> None:
    from knowledge_hub.processing import stages as staged

    fake = FakeStages()
    fake.recognition_input = {**fake.recognition_input, "route_model": ROUTE_MODEL}
    client = fake.client(tmp_path)
    res = await staged.resolve(client, "default", "application/pdf", None, for_enhancement=True)
    assert res.route_model == ROUTE_MODEL
    got = await client.recognize(
        ORIGINAL, "application/pdf", "default",
        recognition_input_sha256=res.recognition_input_sha256, route_model=res.route_model,
    )
    assert got.answer.route_model == ROUTE_MODEL
    sent = [r["manifest"] for r in fake.requests if r["route"] == "recognize"]
    assert sent[-1]["recognition_input_sha256"] == res.recognition_input_sha256
    # the route's model changed after the resolve: the converter refuses before any page, and it is a retry
    renamed = {**ROUTE_MODEL, "approved": {**ROUTE_MODEL["approved"], "name": "model-b"}}
    fake.recognition_input = {**fake.recognition_input, "route_model": renamed}
    with pytest.raises(StageUnavailable) as exc:
        await client.recognize(
            ORIGINAL, "application/pdf", "default",
            recognition_input_sha256=res.recognition_input_sha256, route_model=res.route_model,
        )
    assert exc.value.code == "configuration_changed"
    again = await staged.resolve(client, "default", "application/pdf", None, for_enhancement=True)
    assert again.recognition_fingerprint != res.recognition_fingerprint


async def test_an_answer_that_names_another_route_model_is_refused(tmp_path: Path) -> None:
    fake = FakeStages()
    fake.answered_route_model = {**ROUTE_MODEL, "selected": "configured"}
    client = fake.client(tmp_path)
    with pytest.raises(StageRejected) as exc:
        await client.recognize(ORIGINAL, "application/pdf", "default", route_model=ROUTE_MODEL)
    assert exc.value.code == "configuration_changed"
    with pytest.raises(StageRejected):
        await client.recognize(ORIGINAL, "application/pdf", "default")  # none was expected, one came



async def test_a_result_without_a_route_model_is_refused_when_one_was_resolved(tmp_path: Path) -> None:
    """fix-9 I: a converter that answers a result without naming its model cannot claim the resolved one."""
    fake = FakeStages()  # its answer names no route model
    client = fake.client(tmp_path)
    with pytest.raises(StageRejected) as exc:
        await client.recognize(ORIGINAL, "application/pdf", "default", route_model=ROUTE_MODEL)
    assert exc.value.code == "configuration_changed"
    got = await client.recognize(ORIGINAL, "application/pdf", "default")  # none resolved, none named
    assert got.answer.route_model is None
