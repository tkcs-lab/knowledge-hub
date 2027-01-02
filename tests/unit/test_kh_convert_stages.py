"""kh-convert stage contract v2 (plan 163, 3.5): the routes, the watched child of every stage, slots, cancel,
leases and content-free errors. The fake stages are module-level functions that the child imports by name
(``<this module>:<function>``), in place of ``kh_convert.<module>:run``.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from kh_convert import child, server, stages
from kh_convert.frames import Part, encode
from kh_convert.settings import Settings

TOKEN = b"t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN.decode()}"}
CANARY = "CANARY-7f3a9c-the-document-said-this"
STAGES = ("recognize", "derive", "evidence")
# the parts each stage takes (the least a request needs) and the parts its answer may hold
PARTS_IN = {
    "recognize": {"original": b"%PDF-1.7 test"},
    "derive": {"native": gzip.compress(b"{}")},
    "evidence": {
        "original": b"%PDF-1.7 test",
        "markdown": b"# Report\n",
        "chunks": gzip.compress(b"[]"),
        "native0": gzip.compress(b"{}"),
    },
}
PARTS_OUT = {"recognize": ["native"], "derive": ["markdown", "chunks"], "evidence": []}


def target(name: str) -> str:
    return f"{__name__}:{name}"


# --- fake stages (run in the child) -------------------------------------------------------------------


def stage_echo(manifest: dict, parts: dict, settings: stages.StageSettings) -> tuple[dict, list[Part]]:
    out = [Part(name, b"answer-" + name.encode()) for name in manifest.get("out", [])]
    seen = {
        "job_id": manifest["job_id"],
        "got": sorted(parts),
        "artifacts_path": settings.artifacts_path,
        "security_file": settings.security_file,
        "token_file_env": os.environ.get("KHC_TOKEN_FILE", "unset"),
    }
    return seen, out


def stage_canary(manifest: dict, parts: dict, settings: stages.StageSettings) -> tuple[dict, list[Part]]:
    print(CANARY)
    print(CANARY, file=sys.stderr)
    os.write(1, CANARY.encode())
    os.write(2, CANARY.encode())
    for name in ("docling", "docling.models.page", "pydantic", "urllib3.connectionpool", "", "kh_convert"):
        logging.getLogger(name).error("model answered: %s", CANARY)
    logging.basicConfig()
    logging.getLogger("docling.pipeline").error(CANARY)
    logging.getLogger("stage").error(CANARY)
    warnings.warn(CANARY, stacklevel=1)
    subprocess.run(["sh", "-c", f"echo {CANARY}; echo {CANARY} >&2"], check=False)
    raise RuntimeError(f"page 3: {CANARY}")


def stage_canary_code(manifest: dict, parts: dict, settings: stages.StageSettings) -> tuple[dict, list[Part]]:
    print(CANARY)
    raise child.StageFailure(f"bad {CANARY}")  # not a fixed code: internal


def stage_loggers(manifest: dict, parts: dict, settings: stages.StageSettings) -> tuple[dict, list[Part]]:
    names = ("docling", "docling.models.page_model", "pydantic", "urllib3.connectionpool", "kh_convert")
    return {"enabled": {name: logging.getLogger(name).isEnabledFor(logging.CRITICAL) for name in names}}, []


def stage_password(manifest: dict, parts: dict, settings: stages.StageSettings) -> tuple[dict, list[Part]]:
    raise child.StageFailure("document_password")


def stage_crash(manifest: dict, parts: dict, settings: stages.StageSettings) -> tuple[dict, list[Part]]:
    os.kill(os.getpid(), signal.SIGSEGV)
    time.sleep(30)
    return {}, []


def stage_allocates(manifest: dict, parts: dict, settings: stages.StageSettings) -> tuple[dict, list[Part]]:
    block = bytearray(512 * 1024 * 1024)
    for i in range(0, len(block), 4096):
        block[i] = 1
    time.sleep(60)
    return {}, []


def stage_bad_answer(manifest: dict, parts: dict, settings: stages.StageSettings) -> tuple[dict, list[Part]]:
    return {"x": 1}, [Part("not_a_route_part", b"x")]


def stage_waits(manifest: dict, parts: dict, settings: stages.StageSettings) -> tuple[dict, list[Part]]:
    """Starts a subprocess in its group, records both pids, declares a page job if asked, and waits."""
    helper = subprocess.Popen(["sleep", "120"])  # noqa: S607
    if manifest.get("sends_pages"):
        child.declare_sends_pages()
    Path(manifest["pids"]).write_text(f"{os.getpid()} {helper.pid}")
    time.sleep(120)
    return {}, []


def stage_derive(manifest: dict, parts: dict, settings: stages.StageSettings) -> tuple[dict, list[Part]]:
    """A valid derive answer in the hub's wire shape."""
    text = "first paragraph"
    embed = f"Report\n{text}"
    chunk = {
        "text": text,
        "embed_text": embed,
        "headings": ["Report"],
        "page_from": 1,
        "page_to": 1,
        "table": None,
        "boxes": [],
        "tokens": len(embed.split()),
    }
    markdown = f"# Report\n\n{text}\n".encode()
    raw = json.dumps([chunk], sort_keys=True, separators=(",", ":")).encode()
    answer = {
        "markdown_sha256": hashlib.sha256(markdown).hexdigest(),
        "chunks_sha256": hashlib.sha256(raw).hexdigest(),
        "chunk_count": 1,
        "tokenizer": "fake",
        "token_budget": manifest["token_budget"],
    }
    return answer, [Part("markdown", markdown), Part("chunks", gzip.compress(raw, mtime=0))]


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


def _app(tmp_path: Path, fake: str = "stage_echo", stages_: tuple[str, ...] = STAGES, **kw):
    kw.setdefault("poll_seconds", 0.05)
    return server.create_app(
        _settings(tmp_path, **kw.pop("settings", {})),
        stage_targets={name: target(fake) for name in stages_},
        **kw,
    )


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://kh-convert", timeout=60)


def _frame(stage: str, job: str, **manifest) -> bytes:
    parts = [Part(name, data) for name, data in PARTS_IN[stage].items()]
    return encode({"job_id": job, **manifest}, parts)


async def _post(
    client, stage: str, job: str = "job-0001", body: bytes | None = None, headers=None, **manifest
):
    h = {**AUTH, "X-KH-Job": job, "Content-Type": "application/octet-stream", **(headers or {})}
    return await client.post(f"/v2/{stage}", content=_frame(stage, job, **manifest) if body is None else body,
                             headers=h)


def _running(pid: int) -> bool:
    """Whether ``pid`` runs; a zombie does not."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat[stat.rindex(")") + 2] not in "ZX"


async def _pids(path: Path, seconds: float = 30) -> tuple[int, int]:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if path.exists() and len(path.read_text().split()) == 2:
            own, helper = path.read_text().split()
            return int(own), int(helper)
        await asyncio.sleep(0.05)
    raise AssertionError("the stage did not start")


# --- the route table ----------------------------------------------------------------------------------


def test_route_table_names_parts_caps_and_slots():
    assert set(stages.ROUTES) == set(STAGES)
    for name in STAGES:
        route = stages.ROUTES[name]
        assert route.target == f"kh_convert.{name}:run"
        assert route.required <= set(route.parts_in) and len(route.parts_in) <= 5
        assert set(route.parts_out) == set(PARTS_OUT[name])
        assert route.body_cap() == 8 + stages.MANIFEST_BYTES + sum(route.parts_in.values())
    assert stages.ROUTES["recognize"].slot == stages.RECOGNIZE_SLOT
    assert stages.ROUTES["derive"].slot == stages.ROUTES["evidence"].slot == stages.LIGHT_SLOT
    assert stages.SLOTS == {stages.RECOGNIZE_SLOT: 1, stages.LIGHT_SLOT: 2}


def test_load_answers_none_only_for_a_missing_module():
    assert stages.load("kh_convert.no_such_stage:run") is None
    assert stages.load(target("stage_echo")) is stage_echo
    assert not stages.available("kh_convert.no_such_stage:run")
    assert stages.available(target("stage_echo"))


def test_stage_failure_keeps_only_fixed_codes():
    assert child.StageFailure("page_truncated").code == "page_truncated"
    assert child.StageFailure("the model said: x").code == "internal"
    assert child.CODES == {
        "recognition_failed", "document_password", "document_invalid", "page_inference_error",
        "page_truncated", "page_repetition", "timeout", "memory", "stage_unavailable", "profile_invalid",
        "token_budget", "configuration_changed", "internal",
    }


# --- the token ----------------------------------------------------------------------------------------

V2_ROUTES = [
    ("GET", "/v2/ready"),
    ("POST", "/v2/recognize"),
    ("POST", "/v2/derive"),
    ("POST", "/v2/evidence"),
    ("POST", "/v2/jobs/job-0001/lease"),
    ("DELETE", "/v2/jobs/job-0001"),
    ("GET", "/v2/info"),
    ("GET", "/v2/catalog"),
    ("POST", "/v2/resolve"),
    ("POST", "/v2/probe"),
]


@pytest.mark.parametrize(("method", "path"), V2_ROUTES)
@pytest.mark.parametrize("auth", [None, "Bearer " + "x" * 40, "Basic " + TOKEN.decode(), "Bearer "])
async def test_token_is_required_on_every_v2_route(tmp_path, monkeypatch, method, path, auth):
    monkeypatch.setattr(server.child_process, "watch", _no_child)
    headers = {"X-KH-Job": "job-0001"} | ({"Authorization": auth} if auth else {})
    async with _client(_app(tmp_path)) as client:
        r = await client.request(method, path, headers=headers, content=b"")
    assert r.status_code == 401
    assert r.json() == {"code": "unauthorized"}


async def test_unwired_json_routes_answer_501(tmp_path):
    async with _client(_app(tmp_path)) as client:
        for method, path in stages.UNWIRED:
            r = await client.request(method, path, headers=AUTH)
            assert (r.status_code, r.json()) == (501, {"code": "stage_unavailable"})


async def test_a_missing_stage_module_answers_501_without_a_child(tmp_path, monkeypatch):
    monkeypatch.setattr(server.child_process, "watch", _no_child)
    app = server.create_app(_settings(tmp_path), poll_seconds=0.05,
                            stage_targets={"derive": "kh_convert.no_such_stage:run"})
    async with _client(app) as client:
        r = await _post(client, "derive")
    assert (r.status_code, r.json()) == (501, {"code": "stage_unavailable"})


# --- a call that works --------------------------------------------------------------------------------


@pytest.mark.parametrize("stage", STAGES)
async def test_stage_answers_its_frame_from_the_child(tmp_path, monkeypatch, stage):
    from kh_convert.frames import FrameLimits, decode

    monkeypatch.setenv("KHC_TOKEN_FILE", "/run/secrets/kh_convert_token")
    async with _client(_app(tmp_path)) as client:
        r = await _post(client, stage, out=PARTS_OUT[stage])
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/octet-stream"
    limits = FrameLimits(1 << 20, 5, 1 << 20, 1 << 22)
    manifest, parts = decode(r.content, limits, frozenset(PARTS_OUT[stage]))
    assert manifest == {
        "job_id": "job-0001",
        "got": sorted(PARTS_IN[stage]),
        "artifacts_path": str(tmp_path / "models"),
        "security_file": None,
        "token_file_env": "unset",  # the child is not told where the token is
    }
    assert sorted(parts) == sorted(PARTS_OUT[stage])


async def test_an_answer_outside_the_routes_frame_is_internal(tmp_path):
    async with _client(_app(tmp_path, "stage_bad_answer")) as client:
        r = await _post(client, "derive")
    assert (r.status_code, r.json()) == (500, {"code": "internal"})


async def test_the_hubs_client_reads_the_answers(tmp_path):
    from knowledge_hub.processing.stage_client import StageClient, StageRejected

    token_file = tmp_path / "token"
    token_file.write_bytes(TOKEN)
    app = _app(tmp_path, "stage_derive", ("derive",))
    hub = StageClient("http://kh-convert", token_file, transport=httpx.ASGITransport(app=app))
    derived = await hub.derive(b"{}", "default", 512, job_id="job-derive-1")
    assert derived.answer.chunk_count == 1 and derived.chunks[0].text == "first paragraph"
    ready = await hub.ready()
    assert ready.ready and ready.configuration_hash is None and ready.reason == "no_route"
    assert await hub.cancel("job-not-running") is True
    with pytest.raises(StageRejected) as exc:
        await hub.renew_lease("job-not-running")
    assert exc.value.code == "unknown_job"


# --- no content leaves the child ----------------------------------------------------------------------


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("fake", ["stage_canary", "stage_canary_code"])
async def test_canary_of_a_stage_leaks_nowhere(tmp_path, capfd, caplog, stage, fake):
    caplog.set_level(logging.DEBUG)
    async with _client(_app(tmp_path, fake)) as client:
        r = await _post(client, stage)
    # the answer: a fixed code and nothing else
    assert (r.status_code, r.json()) == (500, {"code": "internal"})
    assert CANARY not in r.text and CANARY not in str(r.headers)
    # the log of the service: content-free, and it counted what the child wrote
    lines = [record.getMessage() for record in caplog.records]
    assert not any(CANARY in line for line in lines)
    line = next(line for line in lines if line.startswith(f"stage={stage} job=job-0001"))
    assert "code=internal" in line
    assert int(line.rsplit("output_bytes=", 1)[1]) >= len(CANARY)
    # the error output and standard output that the child inherited
    out, err = capfd.readouterr()
    assert CANARY not in out and CANARY not in err


async def test_the_child_drops_the_records_of_docling_pydantic_and_urllib3(tmp_path):
    from kh_convert.frames import FrameLimits, decode

    async with _client(_app(tmp_path, "stage_loggers")) as client:
        r = await _post(client, "evidence")
    manifest, _ = decode(r.content, FrameLimits(1 << 20, 0, 0, 1 << 20), frozenset())
    assert manifest["enabled"] == {
        "docling": False,
        "docling.models.page_model": False,
        "pydantic": False,
        "urllib3.connectionpool": False,
        "kh_convert": True,
    }


async def test_a_fixed_code_of_the_stage_is_answered(tmp_path):
    async with _client(_app(tmp_path, "stage_password")) as client:
        r = await _post(client, "recognize")
    assert (r.status_code, r.json()) == (422, {"code": "document_password"})


# --- crash, memory, time: a contract failure, and the next call works ----------------------------------


@pytest.mark.parametrize("stage", STAGES)
async def test_crash_of_a_stage_is_a_contract_failure_and_the_next_call_works(tmp_path, stage):
    async with _client(_app(tmp_path, "stage_crash")) as client:
        r = await _post(client, stage)
    assert (r.status_code, r.json()) == (500, {"code": "internal"})
    async with _client(_app(tmp_path)) as client:
        r = await _post(client, stage, job="job-0002")
    assert r.status_code == 200


@pytest.mark.parametrize("stage", STAGES)
async def test_memory_overrun_of_a_stage_is_a_contract_failure_and_the_next_call_works(tmp_path, stage):
    app = server.create_app(
        _settings(tmp_path, memory_bytes=256 * 1024 * 1024),
        poll_seconds=0.05,
        stage_targets={stage: target("stage_allocates")},
    )
    started = time.monotonic()
    async with _client(app) as client:
        r = await _post(client, stage)
        assert (r.status_code, r.json()) == (500, {"code": "memory"})
        assert time.monotonic() - started < 30
    app = server.create_app(_settings(tmp_path, memory_bytes=256 * 1024 * 1024), poll_seconds=0.05,
                            stage_targets={stage: target("stage_echo")})
    async with _client(app) as client:
        assert (await _post(client, stage, job="job-0002")).status_code == 200


async def test_stage_past_its_time_is_killed_with_its_group(tmp_path):
    pids = tmp_path / "pids"
    app = _app(tmp_path, "stage_waits", stage_seconds=1.0)
    async with _client(app) as client:
        r = await _post(client, "derive", pids=str(pids))
    assert (r.status_code, r.json()) == (500, {"code": "timeout"})
    own, helper = await _pids(pids)
    assert not _running(own) and not _running(helper)


# --- slots --------------------------------------------------------------------------------------------


async def test_busy_slots_answer_429(tmp_path):
    pids = [tmp_path / f"pids{i}" for i in range(3)]
    async with _client(_app(tmp_path, "stage_waits")) as client:
        recognize = asyncio.create_task(_post(client, "recognize", job="job-rec-1", pids=str(pids[0])))
        light = [
            asyncio.create_task(_post(client, "derive", job="job-der-1", pids=str(pids[1]))),
            asyncio.create_task(_post(client, "evidence", job="job-evi-1", pids=str(pids[2]))),
        ]
        for path in pids:
            await _pids(path)
        busy = await _post(client, "recognize", job="job-rec-2", pids=str(tmp_path / "x"))
        assert (busy.status_code, busy.json()) == (429, {"code": "stage_unavailable"})
        assert busy.headers["retry-after"] == "10"
        for stage in ("derive", "evidence"):  # derive and evidence share two slots, both taken
            busy = await _post(client, stage, job="job-light-3", pids=str(tmp_path / "x"))
            assert busy.status_code == 429
        for job in ("job-rec-1", "job-der-1", "job-evi-1"):
            r = await client.delete(f"/v2/jobs/{job}", headers={**AUTH, "X-KH-Job": job})
            assert r.json() == {"terminated": True}
        for task in (recognize, *light):
            assert (await task).json() == {"code": "job_gone"}
    assert not (tmp_path / "x").exists()


# --- cancel -------------------------------------------------------------------------------------------


async def test_cancel_answers_terminated_only_after_the_whole_group_is_gone(tmp_path):
    pids = tmp_path / "pids"
    async with _client(_app(tmp_path, "stage_waits")) as client:
        job = asyncio.create_task(_post(client, "recognize", job="job-cancel-1", pids=str(pids)))
        own, helper = await _pids(pids)
        assert _running(own) and _running(helper)
        r = await client.delete("/v2/jobs/job-cancel-1", headers={**AUTH, "X-KH-Job": "job-cancel-1"})
        assert (r.status_code, r.json()) == (200, {"terminated": True})
        assert not _running(own) and not _running(helper)
        answer = await job
    assert (answer.status_code, answer.json()) == (410, {"code": "job_gone"})


async def test_cancel_needs_the_job_id_in_the_request(tmp_path):
    async with _client(_app(tmp_path)) as client:
        for headers in ({}, {"X-KH-Job": "job-other-1"}):
            r = await client.delete("/v2/jobs/job-cancel-1", headers={**AUTH, **headers})
            assert (r.status_code, r.json()) == (400, {"code": "bad_request"})
        r = await client.delete("/v2/jobs/x", headers={**AUTH, "X-KH-Job": "x"})
        assert r.status_code == 400
        r = await client.delete("/v2/jobs/job-unknown-1", headers={**AUTH, "X-KH-Job": "job-unknown-1"})
        assert r.json() == {"terminated": True}  # nothing of that id runs


# --- leases -------------------------------------------------------------------------------------------


async def test_page_job_without_renewal_ends_with_its_whole_group(tmp_path):
    pids = tmp_path / "pids"
    async with _client(_app(tmp_path, "stage_waits", lease_seconds=1.0)) as client:
        started = time.monotonic()
        request = _post(client, "recognize", job="job-lease-1", pids=str(pids), sends_pages=True)
        job = asyncio.create_task(request)
        own, helper = await _pids(pids)
        answer = await job
        assert time.monotonic() - started < 20
    assert (answer.status_code, answer.json()) == (410, {"code": "lease_expired"})
    assert not _running(own) and not _running(helper)


async def test_renewals_keep_a_page_job_alive(tmp_path):
    pids = tmp_path / "pids"
    async with _client(_app(tmp_path, "stage_waits", lease_seconds=1.0)) as client:
        request = _post(client, "recognize", job="job-lease-2", pids=str(pids), sends_pages=True)
        job = asyncio.create_task(request)
        own, helper = await _pids(pids)
        for _ in range(8):  # 2.4 s, well past the lease of 1 s
            r = await client.post("/v2/jobs/job-lease-2/lease", headers=AUTH)
            assert (r.status_code, r.json()) == (200, {"ok": True})
            await asyncio.sleep(0.3)
        assert not job.done() and _running(own) and _running(helper)
        r = await client.delete("/v2/jobs/job-lease-2", headers={**AUTH, "X-KH-Job": "job-lease-2"})
        assert r.json() == {"terminated": True}
        assert (await job).json() == {"code": "job_gone"}


async def test_a_job_without_pages_needs_no_renewal(tmp_path):
    pids = tmp_path / "pids"
    async with _client(_app(tmp_path, "stage_waits", lease_seconds=0.5)) as client:
        job = asyncio.create_task(_post(client, "derive", job="job-lease-3", pids=str(pids)))
        own, _ = await _pids(pids)
        await asyncio.sleep(1.5)
        assert not job.done() and _running(own)
        await client.delete("/v2/jobs/job-lease-3", headers={**AUTH, "X-KH-Job": "job-lease-3"})
        await job


async def test_renewal_of_an_unknown_job_is_404(tmp_path):
    async with _client(_app(tmp_path)) as client:
        r = await client.post("/v2/jobs/job-unknown-1/lease", headers=AUTH)
        assert (r.status_code, r.json()) == (404, {"code": "unknown_job"})
        r = await client.post("/v2/jobs/bad/lease", headers=AUTH)
        assert (r.status_code, r.json()) == (400, {"code": "bad_request"})


async def test_dropped_connection_ends_the_whole_group(tmp_path):
    pids = tmp_path / "pids"
    app = _app(tmp_path, "stage_waits")
    body = _frame("recognize", "job-drop-1", pids=str(pids), sends_pages=True)
    headers = {**AUTH, "X-KH-Job": "job-drop-1", "Content-Length": str(len(body))}
    dropped = asyncio.Event()
    state = {"sent": False}
    sent: list[dict] = []

    async def receive() -> dict:
        if not state["sent"]:
            state["sent"] = True
            return {"type": "http.request", "body": body, "more_body": False}
        if not dropped.is_set():
            await dropped.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
        "path": "/v2/recognize", "raw_path": b"/v2/recognize", "query_string": b"", "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("127.0.0.1", 40000), "server": ("kh-convert", 8090),
    }
    call = asyncio.create_task(app(scope, receive, send))
    own, helper = await _pids(pids)
    assert _running(own) and _running(helper)
    dropped.set()
    await asyncio.wait_for(call, 20)
    assert not _running(own) and not _running(helper)


# --- malformed requests: 400 and no child --------------------------------------------------------------


def _no_child(*args, **kwargs):
    raise AssertionError("a child was started")


def _raw(manifest: bytes, *datas: bytes) -> bytes:
    return len(manifest).to_bytes(8, "big") + manifest + b"".join(datas)


def _manifest(job: str = "job-0001", parts=None, **extra) -> bytes:
    data = b"%PDF-1.7 test"
    described = parts if parts is not None else [
        {"name": "original", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    ]
    return json.dumps({"job_id": job, "parts": described, **extra}).encode()


GOOD = b"%PDF-1.7 test"
GOOD_PART = {"name": "original", "size": len(GOOD), "sha256": hashlib.sha256(GOOD).hexdigest()}
MALFORMED = {
    "empty": (b"", "frame_length"),
    "short header": (b"\x00\x00\x01", "frame_length"),
    "length past the body": ((10**6).to_bytes(8, "big") + b"{}", "frame_length"),
    "not json": (_raw(b"{not json"), "frame_manifest"),
    "duplicate key": (_raw(b'{"job_id":"job-0001","job_id":"job-0001","parts":[]}'), "frame_manifest"),
    "nan": (_raw(b'{"job_id":"job-0001","x":NaN,"parts":[]}'), "frame_manifest"),
    "too deep": (
        _raw(b'{"job_id":"job-0001","parts":[],"x":' + b"[" * 40 + b"]" * 40 + b"}"), "frame_manifest"
    ),
    "not an object": (_raw(b"[]"), "frame_manifest"),
    "no parts list": (_raw(b'{"job_id":"job-0001"}'), "frame_parts"),
    "unknown part": (_raw(_manifest(parts=[{**GOOD_PART, "name": "native"}]), GOOD), "frame_parts"),
    "part twice": (_raw(_manifest(parts=[GOOD_PART, GOOD_PART]), GOOD, GOOD), "frame_parts"),
    "bad part entry": (_raw(_manifest(parts=[{"name": "original"}]), GOOD), "frame_parts"),
    "part above its cap": (
        _raw(_manifest(parts=[{**GOOD_PART, "size": stages.ORIGINAL_BYTES + 1}]), GOOD), "frame_size"
    ),
    "body shorter than parts": (_raw(_manifest(), GOOD[:-1]), "frame_size"),
    "trailing data": (_raw(_manifest(), GOOD, b"x"), "frame_trailing"),
    "wrong hash": (_raw(_manifest(parts=[{**GOOD_PART, "sha256": "0" * 64}]), GOOD), "frame_hash"),
    "required part missing": (_raw(_manifest(parts=[])), "frame_parts"),
    "job id differs": (_raw(_manifest(job="job-other-1"), GOOD), "bad_request"),
    "job id missing": (_raw(json.dumps({"parts": [GOOD_PART]}).encode(), GOOD), "bad_request"),
}


@pytest.mark.parametrize("case", sorted(MALFORMED))
async def test_malformed_frame_answers_400_without_a_child(tmp_path, monkeypatch, case):
    monkeypatch.setattr(server.child_process, "watch", _no_child)
    body, code = MALFORMED[case]
    async with _client(_app(tmp_path)) as client:
        r = await _post(client, "recognize", body=body)
    assert (r.status_code, r.json()) == (400, {"code": code})


@pytest.mark.parametrize("job", ["", "short", "job/../../x", "j" * 65, "job id 0001"])
async def test_invalid_job_header_answers_400_without_a_child(tmp_path, monkeypatch, job):
    monkeypatch.setattr(server.child_process, "watch", _no_child)
    async with _client(_app(tmp_path)) as client:
        body = _frame("derive", "job-0001")
        r = await client.post("/v2/derive", content=body, headers={**AUTH, "X-KH-Job": job})
    assert (r.status_code, r.json()) == (400, {"code": "bad_request"})


async def test_declared_body_above_the_cap_answers_413_unread(tmp_path, monkeypatch):
    monkeypatch.setattr(server.child_process, "watch", _no_child)
    cap = stages.ROUTES["derive"].body_cap()
    async with _client(_app(tmp_path)) as client:
        r = await _post(client, "derive", headers={"Content-Length": str(cap + 1)}, body=b"x" * 16)
        assert (r.status_code, r.json()) == (413, {"code": "too_large"})
        r = await _post(client, "derive", headers={"Content-Length": "12x"}, body=b"x" * 16)
        assert (r.status_code, r.json()) == (400, {"code": "bad_request"})


async def test_a_job_id_that_already_runs_answers_409(tmp_path):
    pids = tmp_path / "pids"
    async with _client(_app(tmp_path, "stage_waits")) as client:
        job = asyncio.create_task(_post(client, "derive", job="job-twice-1", pids=str(pids)))
        await _pids(pids)
        r = await _post(client, "evidence", job="job-twice-1", pids=str(tmp_path / "x"))
        assert (r.status_code, r.json()) == (409, {"code": "bad_request"})
        await client.delete("/v2/jobs/job-twice-1", headers={**AUTH, "X-KH-Job": "job-twice-1"})
        await job


# --- /v2/ready ----------------------------------------------------------------------------------------


def _policy(tmp_path: Path, **values):
    from kh_convert.profiles.security import SecurityPolicy

    return SecurityPolicy.model_validate(values)


async def test_ready_without_an_approved_route_is_ready_with_a_null_hash(tmp_path):
    from knowledge_hub.processing.contract_v2 import ReadyV2

    for security in (None, _policy(tmp_path)):
        async with _client(_app(tmp_path, settings={"security": security})) as client:
            r = await client.get("/v2/ready", headers=AUTH)
        assert r.json() == {"ready": True, "reason": "no_route", "configuration_hash": None}
        ReadyV2.model_validate(r.json())


async def test_ready_relays_the_gate(tmp_path):
    from knowledge_hub.processing.contract_v2 import ReadyV2

    calls = []
    route = "http://kh-docvlm-gate:8092/v1/chat/completions"
    token_file = tmp_path / "gate.token"

    def check(gate_route, gate_token_file):
        calls.append((gate_route, gate_token_file))
        return {"ready": False, "reason": "model_missing", "configuration_hash": "c" * 64}

    settings = {"security": _policy(tmp_path, vlm_available=True, gate_route=route),
                "gate_token_file": token_file}
    async with _client(_app(tmp_path, settings=settings, ready_check=check)) as client:
        r = await client.get("/v2/ready", headers=AUTH)
    assert r.json() == {"ready": False, "reason": "model_missing", "configuration_hash": "c" * 64}
    assert calls == [(route, token_file)]
    ReadyV2.model_validate(r.json())


class _Gate(BaseHTTPRequestHandler):
    answer: tuple[int, bytes] = (200, b"{}")
    seen: list = []

    def do_GET(self) -> None:  # noqa: N802
        type(self).seen.append((self.path, self.headers.get("Authorization")))
        status, body = type(self).answer
        self.send_response(status)
        if status in (301, 302):
            self.send_header("Location", "http://127.0.0.1:1/elsewhere")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def gate():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Gate)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    _Gate.seen = []
    yield httpd
    httpd.shutdown()
    httpd.server_close()


H = "e" * 64
GATE_CASES = [
    ((200, json.dumps({"ready": True, "reason": "ok", "configuration_hash": H}).encode()),
     {"ready": True, "reason": "ok", "configuration_hash": H}),
    ((503, json.dumps({"ready": False, "reason": "upstream_status", "configuration_hash": H}).encode()),
     {"ready": False, "reason": "upstream_status", "configuration_hash": H}),
    ((503, json.dumps({"ready": False, "reason": "tls", "configuration_hash": None}).encode()),
     {"ready": False, "reason": "tls", "configuration_hash": None}),
    ((503, json.dumps({"ready": True, "reason": "ok", "configuration_hash": H}).encode()),
     {"ready": False, "reason": "gate_answer", "configuration_hash": None}),
    ((200, json.dumps({"ready": True, "reason": "ok", "configuration_hash": "abc"}).encode()),
     {"ready": False, "reason": "gate_answer", "configuration_hash": None}),
    ((200, json.dumps({"ready": True, "reason": f"said {CANARY}", "configuration_hash": H}).encode()),
     {"ready": False, "reason": "gate_answer", "configuration_hash": None}),
    ((200, b"not json"), {"ready": False, "reason": "gate_answer", "configuration_hash": None}),
    ((401, b'{"error": "unauthorized"}'),
     {"ready": False, "reason": "gate_status", "configuration_hash": None}),
    ((302, b""), {"ready": False, "reason": "gate_status", "configuration_hash": None}),
]


@pytest.mark.parametrize(("answer", "expected"), GATE_CASES)
def test_gate_ready_relays_only_the_gates_shape(tmp_path, gate, answer, expected):
    _Gate.answer = answer
    token_file = tmp_path / "gate.token"
    token_file.write_bytes(b"g" * 40 + b"\n")
    route = f"http://127.0.0.1:{gate.server_port}/v1/chat/completions?x=1"
    assert server.gate_ready(route, token_file) == expected
    assert _Gate.seen[0] == ("/v1/ready", "Bearer " + "g" * 40)
    assert len(_Gate.seen) == 1  # no redirect is followed


def test_gate_ready_without_a_token_or_a_gate(tmp_path):
    missing = server.gate_ready("http://127.0.0.1:9/v1/chat/completions", tmp_path / "missing")
    assert missing == {"ready": False, "reason": "gate_token", "configuration_hash": None}
    token_file = tmp_path / "gate.token"
    token_file.write_bytes(b"g" * 40)
    result = server.gate_ready("http://127.0.0.1:9/v1/chat/completions", token_file, timeout=2)
    assert result == {"ready": False, "reason": "gate_unreachable", "configuration_hash": None}
