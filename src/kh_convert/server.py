"""The converter's HTTP service: contract v1 (plan 111, 3.7, 3.8) and stage contract v2 (plan 163, 3.5).

v1: GET /v1/info and POST /v1/convert. v2: the framed stages ``recognize``, ``derive`` and ``evidence``,
``GET /v2/ready``, ``POST /v2/jobs/{id}/lease``, ``DELETE /v2/jobs/{id}`` and the JSON routes
``GET /v2/info``, ``GET /v2/catalog`` and ``POST /v2/resolve`` (``control.py``, run in the same watched
child). Every conversion and every stage runs in a fresh ``spawn`` child process (``child.py``). The parent
watches the child's resident memory and its time, kills it (with its process group) past either limit, and
answers itself then.

v2 errors are ``{"code": ...}`` with a fixed code, never a text: 400 for a malformed request or frame (no
child is started), 401 without the token, 404 ``unknown_job``, 409 for a job id that already runs, 410
``job_gone`` or ``lease_expired`` for a job that was stopped, 413 ``too_large``, 429 when the stage's slot is
busy, 422 for a code about the document, 500 ``internal``, ``timeout`` or ``memory``, 501
``stage_unavailable``.
"""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import hmac
import importlib.metadata
import json
import logging
import multiprocessing
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from starlette.applications import Starlette
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from kh_convert import __version__, frames, probe, stages, worker
from kh_convert import child as child_process
from kh_convert.chunks import TOKENIZER
from kh_convert.describe import failed_enrichment
from kh_convert.profiles.model import ProfileError
from kh_convert.settings import DescribeSettings, Settings, load_or_exit

log = logging.getLogger("kh_convert.server")

POLL_SECONDS = 1.0
GRACE_SECONDS = 30.0
MAX_RESULT_BYTES = child_process.MAX_RESULT_BYTES
LEASE_SECONDS = 90.0
CANCEL_SECONDS = 30.0
READY_SECONDS = 5.0
DEFAULT_STAGE_SECONDS = 7200.0  # the default policy's ceiling of document_timeout
CONTROL_SECONDS = 300.0  # info, catalog and resolve read no document: they never need a stage's time

OCR_LANG = re.compile(r"^[a-z]{3}(\+[a-z]{3})*$")
# name: (default, low, high). The hub sends every value; the defaults serve manual calls.
INT_PARAMS: dict[str, tuple[int, int, int]] = {
    "max_pages": (1000, 1, 5000),
    "timeout": (600, 1, 7200),
    "max_tokens": (512, 128, 2048),
}

# The child answers with an optional first message, the native answer (N), and a last one (F); a conversion
# without picture descriptions sends only F.
NATIVE = b"N"
FINAL = b"F"

ChildFn = Callable[..., dict[str, Any]]


# --- the v1 child -------------------------------------------------------------------------------------

# the watcher lives in child.py; these names stay here for the callers of v1
read_rss = child_process.read_rss
read_group_rss = child_process.read_group_rss


def _child_main(conn: Connection, fn: ChildFn, args: tuple[Any, ...]) -> None:
    """The v1 conversion in the spawned child: one conversion, one answer in contract v1."""
    sent_native = False

    def emit(native: dict[str, Any]) -> None:
        nonlocal sent_native
        conn.send_bytes(NATIVE + json.dumps(native, ensure_ascii=False).encode("utf-8"))
        sent_native = True

    try:
        result = fn(*args, emit=emit) if args[2].get("describe") else fn(*args)
        payload = json.dumps(result, ensure_ascii=False).encode("utf-8")
    except Exception as exc:  # the answer must still be contract v1
        if sent_native:  # the parent answers with the native answer it holds
            return
        result = worker.failure(
            "other", f"conversion error: {type(exc).__name__}", peak_rss_bytes=worker.own_peak_rss_bytes()
        )
        payload = json.dumps(result).encode("utf-8")
    conn.send_bytes(FINAL + payload)


def run_child(
    fn: ChildFn,
    args: tuple[Any, ...],
    memory_bytes: int,
    deadline_seconds: float,
    poll_seconds: float = POLL_SECONDS,
    describe: DescribeSettings | None = None,
) -> dict[str, Any]:
    """Run ``fn(*args)`` in a fresh spawn child under the memory and time limits; return contract v1.

    With ``describe`` the child may first send the native answer. After it the child has ``max_seconds + 30``
    more; when that time, the memory limit or the child fails then, the native answer is returned with
    ``enrichment.status = "failed"`` (plan 130, 3.3, step 1).
    """
    box: dict[str, Any] = {}

    def on_message(tag: bytes, payload: bytes) -> None:
        if tag == NATIVE:
            box["native"] = payload
            box["native_at"] = time.monotonic()

    def stop(elapsed: float) -> str | None:
        native_at = box.get("native_at")
        if native_at is not None and describe is not None:
            if time.monotonic() - native_at >= describe.max_seconds + GRACE_SECONDS:
                return "timeout"
        elif elapsed >= deadline_seconds:
            return "timeout"
        return None

    watched = child_process.watch(
        _child_main,
        (fn, args),
        memory_bytes,
        stop,
        final_tags=frozenset({FINAL}),
        on_message=on_message,
        poll_seconds=poll_seconds,
    )
    seconds = watched.seconds
    peak = watched.peak
    native = box.get("native")
    data = watched.final[1] if watched.final is not None else None
    if native is not None and data is None and describe is not None:
        return _native_fallback(native, describe, seconds, peak)
    if watched.reason == "memory":
        return worker.failure("other", "memory limit", seconds, peak)
    if watched.reason == "timeout":
        return worker.failure("timeout", f"conversion exceeded {deadline_seconds:g} s", seconds, peak)
    if data is None:
        return worker.failure(
            "other",
            f"conversion process ended without an answer (exit code {watched.exitcode})",
            seconds,
            peak,
        )
    try:
        result = json.loads(data)
    except ValueError:
        return worker.failure("other", "conversion process answered invalid JSON", seconds, peak)
    stats = result.get("stats") if isinstance(result, dict) else None
    if not isinstance(stats, dict):
        return worker.failure("other", "conversion process answered an invalid result", seconds, peak)
    stats["seconds"] = round(seconds, 3)
    child_peak = stats.get("peak_rss_bytes")
    stats["peak_rss_bytes"] = max(peak, child_peak if isinstance(child_peak, int) else 0)
    return result


# --- v2: jobs, errors and the gate's readiness ---------------------------------------------------------

JOB_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
MODEL_NAME = re.compile(r"^[\x21-\x7e]{1,200}$")  # printable ASCII without a space, as the gate compares it
# the status of each fixed code of a stage child (child_process.CODES)
CODE_STATUS: Mapping[str, int] = {
    "recognition_failed": 422,
    "document_password": 422,
    "document_invalid": 422,
    "page_inference_error": 422,
    "page_truncated": 422,
    "page_repetition": 422,
    "timeout": 500,
    "memory": 500,
    "internal": 500,
    "stage_unavailable": 501,
    "profile_invalid": 422,
    "token_budget": 422,
    # the configuration changed since the hub's resolve: 503, so the hub retries and resolves again
    "configuration_changed": 503,
}
# why the parent stopped a child, and what the request then answers
STOPPED: Mapping[str, tuple[int, str]] = {
    "cancelled": (410, "job_gone"),
    "disconnected": (410, "job_gone"),
    "lease_expired": (410, "lease_expired"),
    "timeout": (500, "timeout"),
    "memory": (500, "memory"),
}


def error(status: int, code: str, headers: Mapping[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"code": code}, status_code=status, headers=dict(headers or {}))


@dataclass
class Job:
    """One running v2 stage child: its lease, why it was stopped, and whether its group is gone."""

    id: str
    lease_at: float = field(default_factory=time.monotonic)  # the request is the first permission
    leased: bool = False  # the child said it sends pages
    reason: str | None = None
    proc: multiprocessing.process.BaseProcess | None = None
    gone: bool = False
    output_bytes: int = 0
    done: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def started(self, proc: multiprocessing.process.BaseProcess) -> None:
        with self.lock:
            self.proc = proc
            stopped = self.reason is not None
        if stopped:
            child_process.kill(proc)

    def stop(self, reason: str) -> None:
        with self.lock:
            if self.reason is None:
                self.reason = reason
            proc = self.proc
        if proc is not None:
            child_process.kill(proc)

    def renew(self) -> None:
        self.lease_at = time.monotonic()

    def message(self, tag: bytes, payload: bytes) -> None:
        if tag == child_process.LEASED:
            self.leased = True
        elif tag == child_process.OUTPUT and len(payload) == 8:
            self.output_bytes = int.from_bytes(payload, "big")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # a redirect answers as the 3xx it is


def gate_ready(route: str, token_file: Path | None, timeout: float = READY_SECONDS) -> dict[str, Any]:
    """``{ready, reason, configuration_hash}`` of the gate at ``route``, from its ``GET /v1/ready``.

    No proxy, no redirect, a short limit; an answer that is not the gate's shape is not relayed.
    """
    unready: dict[str, Any] = {"ready": False, "configuration_hash": None}
    try:
        token = token_file.read_bytes().strip() if token_file is not None else b""
    except OSError:
        token = b""
    if not token:
        return {**unready, "reason": "gate_token"}
    parts = urlsplit(route)
    url = urlunsplit((parts.scheme, parts.netloc, "/v1/ready", "", ""))
    request = urllib.request.Request(  # noqa: S310 - the scheme was checked at start: http or https
        url, headers={"Authorization": "Bearer " + token.decode("latin-1")}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as resp:
            status, raw = resp.status, resp.read(65537)
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read(65537)
        exc.close()
    except (OSError, ValueError):
        return {**unready, "reason": "gate_unreachable"}
    if status not in (200, 503) or len(raw) > 65536:
        return {**unready, "reason": "gate_status"}
    try:
        value = json.loads(raw)
    except ValueError:
        value = None
    if not isinstance(value, dict):
        return {**unready, "reason": "gate_answer"}
    ready, reason, digest = value.get("ready"), value.get("reason"), value.get("configuration_hash")
    if (
        not isinstance(ready, bool)
        or not isinstance(reason, str)
        or not CODE.match(reason)
        or not (digest is None or (isinstance(digest, str) and HEX64.match(digest)))
        or (ready and status != 200)
    ):
        return {**unready, "reason": "gate_answer"}
    return {"ready": ready, "reason": reason, "configuration_hash": digest}


# --- /v1/info -----------------------------------------------------------------------------------------


def _native_fallback(native: bytes, describe: DescribeSettings, seconds: float, peak: int) -> dict[str, Any]:
    """The native answer of a child that was cut short while describing, marked as not enriched."""
    try:
        result = json.loads(native)
        pictures = int(result["stats"]["pictures"])
    except (ValueError, KeyError, TypeError):
        return worker.failure("other", "conversion process answered an invalid result", seconds, peak)
    result["enrichment"] = failed_enrichment(describe, pictures)
    stats = result["stats"]
    stats["seconds"] = round(seconds, 3)
    child_peak = stats.get("peak_rss_bytes")
    stats["peak_rss_bytes"] = max(peak, child_peak if isinstance(child_peak, int) else 0)
    return result


def _dist_version(*names: str) -> str:
    for name in names:
        try:
            return importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
    return "missing"


def _tesseract(*args: str) -> list[str]:
    try:
        out = subprocess.run(
            ["tesseract", *args], capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    # Older releases print --version to stderr.
    return (out.stdout or out.stderr).splitlines()


def models_digest(artifacts_path: Path) -> str:
    listing = artifacts_path.parent / "models.sha256"
    try:
        return hashlib.sha256(listing.read_bytes()).hexdigest()
    except OSError:
        return "missing"


def build_info(artifacts_path: Path, describe: DescribeSettings | None = None) -> dict[str, Any]:
    version_lines = _tesseract("--version")
    tesseract = "missing"
    if version_lines and len(version_lines[0].split()) >= 2:
        tesseract = version_lines[0].split()[1]
    langs = sorted(
        line.strip() for line in _tesseract("--list-langs")[1:] if OCR_LANG.match(line.strip())
    )
    info: dict[str, Any] = {
        "contract": worker.CONTRACT,
        "kh_convert": __version__,
        "docling": _dist_version("docling-slim", "docling"),
        "docling_core": _dist_version("docling-core"),
        "models_digest": models_digest(artifacts_path),
        "tesseract": tesseract,
        "ocr_langs": langs,
        "tokenizer": TOKENIZER,
    }
    if describe is not None:  # no URL and no secret
        info["picture_description"] = describe.info()
    return info


# --- the app ------------------------------------------------------------------------------------------


def parse_params(query: Any, describe_active: bool = False) -> dict[str, Any] | None:
    """The conversion options from the query string; None when one is invalid.

    ``describe=1`` sets the option only when picture descriptions are configured; otherwise it is ignored.
    """
    ocr_lang = query.get("ocr_lang", "eng+hun")
    if not OCR_LANG.match(ocr_lang):
        return None
    params: dict[str, Any] = {"ocr_lang": ocr_lang}
    for name, (default, low, high) in INT_PARAMS.items():
        raw = query.get(name)
        if raw is None:
            params[name] = default
            continue
        if not raw.isdigit():
            return None
        value = int(raw)
        if not low <= value <= high:
            return None
        params[name] = value
    describe = query.get("describe", "0")
    if describe not in ("0", "1"):
        return None
    if describe == "1" and describe_active:
        params["describe"] = True
    return params


async def _json_body(request: Request) -> dict[str, Any] | None:
    """The JSON object of a request, at most ``stages.JSON_BYTES``; None when it is not one."""
    length = request.headers.get("content-length")
    if length is not None and (not length.isdigit() or int(length) > stages.JSON_BYTES):
        return None
    body = bytearray()
    try:
        async for chunk in request.stream():
            body += chunk
            if len(body) > stages.JSON_BYTES:
                return None
    except ClientDisconnect:
        return None
    try:
        value = json.loads(bytes(body))
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def verify_models(cfg: Settings) -> None:
    """Verify every model file against the manifest in the artifacts folder, at start (3.6, "Models"). A
    folder without a manifest (a test, a development run) has no inventory to verify; any difference in an
    image that has one raises ``ProfileError`` and the service does not start."""
    from kh_convert.profiles import ocr_data
    from kh_convert.profiles.inventory import MANIFEST_NAME, load_inventory
    from kh_convert.profiles.model import ProfileError

    manifest = cfg.artifacts_path / MANIFEST_NAME
    if manifest.is_file():
        load_inventory(manifest, cfg.artifacts_path, cfg.tessdata_path, cfg.security)
        if problems := ocr_data.verify(cfg.ocr_data_path):  # the data that recognition reads
            raise ProfileError(problems)


def create_app(
    cfg: Settings,
    *,
    child: ChildFn = worker.convert,
    poll_seconds: float = POLL_SECONDS,
    grace_seconds: float = GRACE_SECONDS,
    stage_targets: Mapping[str, str] | None = None,
    stage_seconds: float | None = None,
    lease_seconds: float = LEASE_SECONDS,
    ready_check: Callable[[str, Path | None], dict[str, Any]] = gate_ready,
    probe_post: probe.Post = probe.post_page,
) -> Starlette:
    """The app. ``stage_targets`` replaces the ``module:function`` of a stage (tests); ``stage_seconds`` is
    the time limit of a stage child, by default the policy's ``document_timeout`` and the grace."""
    busy = asyncio.Semaphore(1)
    info_cache: dict[str, Any] = {}
    slots = {name: asyncio.Semaphore(size) for name, size in stages.SLOTS.items()}
    jobs: dict[str, Job] = {}
    targets = {name: route.target for name, route in stages.ROUTES.items()}
    targets[stages.CONTROL.name] = stages.CONTROL.target
    targets.update(stage_targets or {})
    probe_slot = asyncio.Semaphore(1)  # one probe at a time: it makes a model call
    control_slot = asyncio.Semaphore(stages.SLOTS[stages.LIGHT_SLOT])  # waits: a resolve is never busy
    control_cache: dict[str, bytes] = {}  # info and catalog: the policy and the inventory do not change
    if stage_seconds is None:
        ceiling = DEFAULT_STAGE_SECONDS
        if cfg.security is not None:
            ceiling = cfg.security.ceilings.document_timeout
        stage_seconds = ceiling + grace_seconds
    stage_settings = stages.StageSettings(
        artifacts_path=str(cfg.artifacts_path),
        security_file=str(cfg.security_file) if cfg.security_file is not None else None,
        gate_token_file=str(cfg.gate_token_file) if cfg.gate_token_file is not None else None,
        tesseract_cmd=cfg.tesseract_cmd,
        ocr_lang=cfg.ocr_lang,
        tessdata_path=str(cfg.tessdata_path),
        ocr_data_path=str(cfg.ocr_data_path),
    )

    def authorized(request: Request) -> bool:
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not value:
            return False
        return hmac.compare_digest(value.strip().encode("utf-8", "surrogateescape"), cfg.token)

    async def info(request: Request) -> Response:
        if not authorized(request):
            return Response(status_code=401)
        if "info" not in info_cache:
            info_cache["info"] = await asyncio.to_thread(build_info, cfg.artifacts_path, cfg.describe)
        return JSONResponse(info_cache["info"])

    async def convert(request: Request) -> Response:
        if not authorized(request):
            return Response(status_code=401)
        length = request.headers.get("content-length")
        if length is not None:
            if not length.isdigit():
                return JSONResponse({"error": "invalid Content-Length"}, status_code=400)
            if int(length) > cfg.max_bytes:
                return Response(status_code=413)
        params = parse_params(request.query_params, cfg.describe is not None)
        if params is None:
            return JSONResponse({"error": "invalid parameters"}, status_code=400)
        if busy.locked():  # no await between this check and the acquire below
            return Response(status_code=429, headers={"Retry-After": "10"})
        async with busy:
            body = bytearray()
            async for part in request.stream():
                body += part
                if len(body) > cfg.max_bytes:
                    return Response(status_code=413)
            content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
            if content_type not in worker.EXTENSIONS:
                return JSONResponse(worker.failure("unsupported", "the content type is not supported"))
            args = (bytes(body), content_type, params, str(cfg.artifacts_path))
            del body
            describe = cfg.describe if params.get("describe") else None
            result = await asyncio.to_thread(
                run_child,
                child,
                args,
                cfg.memory_bytes,
                params["timeout"] + grace_seconds,
                poll_seconds,
                describe,
            )
            return JSONResponse(result)

    # -- v2 ------------------------------------------------------------------------------------------

    def run_job(
        job: Job,
        route: stages.StageRoute,
        manifest: dict[str, Any],
        parts: dict[str, bytes],
        seconds: float | None = None,
    ) -> Response:
        """Run one stage child to its end; the answer of the request. Called in a worker thread."""
        limit = stage_seconds if seconds is None else seconds

        def stop(elapsed: float) -> str | None:
            if job.reason is not None:
                return job.reason
            if job.leased and time.monotonic() - job.lease_at > lease_seconds:
                return "lease_expired"
            if elapsed >= limit:
                return "timeout"
            return None

        try:
            watched = child_process.watch(
                child_process.stage_main,
                (targets[route.name], manifest, parts, stage_settings),
                cfg.memory_bytes,
                stop,
                final_tags=child_process.FINAL_TAGS,
                on_message=job.message,
                on_start=job.started,
                poll_seconds=poll_seconds,
            )
        finally:
            proc = job.proc
            job.gone = proc is None or proc.pid is None or not child_process.group_alive(proc.pid)
            job.done.set()
        reason = job.reason or watched.reason
        if reason is not None:
            status, code = STOPPED.get(reason, (500, "internal"))
        elif watched.final is None:
            status, code = 500, "internal"  # the child died without an answer
        elif watched.final[0] == child_process.ERROR:
            code = watched.final[1].decode("ascii", "replace")
            code = code if code in child_process.CODES else "internal"
            status = CODE_STATUS[code]
        else:
            answer = watched.final[1]
            try:
                frames.decode(answer, route.limits_out(), frozenset(route.parts_out))
            except frames.FrameError:
                status, code = 500, "internal"  # the stage's answer breaks the route's frame
            else:
                status, code = 200, "ok"
                response: Response = Response(answer, media_type="application/octet-stream")
        log.info(
            "stage=%s job=%s status=%d code=%s seconds=%.1f peak_rss_bytes=%d output_bytes=%d",
            route.name,
            job.id,
            status,
            code,
            watched.seconds,
            watched.peak,
            job.output_bytes,
        )
        if status == 200:
            return response
        return error(status, code)

    def framed(route: stages.StageRoute) -> Callable[[Request], Any]:
        async def handler(request: Request) -> Response:
            if not authorized(request):
                return error(401, "unauthorized")
            job_id = request.headers.get("x-kh-job", "")
            if not JOB_ID.match(job_id):
                return error(400, "bad_request")
            length = request.headers.get("content-length")
            if length is not None:
                if not length.isdigit():
                    return error(400, "bad_request")
                if int(length) > route.body_cap():
                    return error(413, "too_large")
            target = targets[route.name]
            if not stages.available(target):
                return error(501, "stage_unavailable")
            slot = slots[route.slot]
            if slot.locked():  # no await between this check and the acquire below
                return error(429, "stage_unavailable", {"Retry-After": "10"})
            async with slot:
                body = bytearray()
                try:
                    async for chunk in request.stream():
                        body += chunk
                        if len(body) > route.body_cap():
                            return error(413, "too_large")
                except ClientDisconnect:
                    return error(400, "bad_request")
                try:
                    manifest, parts = frames.decode(bytes(body), route.limits_in(), frozenset(route.parts_in))
                except frames.FrameError as exc:
                    return error(400, exc.code)
                del body
                if not route.required <= set(parts):
                    return error(400, "frame_parts")
                if manifest.get("job_id") != job_id:
                    return error(400, "bad_request")
                if job_id in jobs:
                    return error(409, "bad_request")
                job = Job(job_id)
                jobs[job_id] = job
                try:
                    task = asyncio.ensure_future(asyncio.to_thread(run_job, job, route, manifest, parts))
                    del parts
                    while True:
                        done, _ = await asyncio.wait({task}, timeout=poll_seconds)
                        if done:
                            break
                        if await request.is_disconnected():
                            job.stop("disconnected")  # nobody reads the answer: the child must not go on
                    return task.result()
                finally:
                    jobs.pop(job_id, None)

        return handler

    async def ready(request: Request) -> Response:
        if not authorized(request):
            return error(401, "unauthorized")
        route = cfg.gate_route
        if route is None:  # no approved route: nothing to wait for, and no gate to relay
            return JSONResponse({"ready": True, "reason": "no_route", "configuration_hash": None})
        return JSONResponse(await asyncio.to_thread(ready_check, route, cfg.gate_token_file))

    async def probe_route(request: Request) -> Response:
        """``POST /v2/probe`` ``{"model": ...}``: the conformance probe of 3.10 through the approved gate.
        Answers ``{passed, code, configuration_hash, checked_at}``; the gate's hash is read before and after
        the page and the two must be equal. Without a gate route there is nothing to probe."""
        if not authorized(request):
            return error(401, "unauthorized")
        route = cfg.gate_route
        if route is None:
            return error(501, "stage_unavailable")
        body = await _json_body(request)
        model = body.get("model") if body is not None else None
        if (
            body is None
            or body.keys() != {"model"}
            or not isinstance(model, str)
            or not MODEL_NAME.fullmatch(model)
        ):
            return error(400, "bad_request")
        if probe_slot.locked():
            return error(429, "stage_unavailable", {"Retry-After": "10"})
        async with probe_slot:
            result = await asyncio.to_thread(
                probe.run, route, cfg.gate_token_file, model, ready_check, post=probe_post
            )
        return JSONResponse(result)

    def path_job(request: Request) -> str | None:
        job_id = request.path_params.get("job", "")
        return job_id if JOB_ID.match(job_id) else None

    async def lease(request: Request) -> Response:
        if not authorized(request):
            return error(401, "unauthorized")
        job_id = path_job(request)
        if job_id is None:
            return error(400, "bad_request")
        job = jobs.get(job_id)
        if job is None:
            return error(404, "unknown_job")
        if job.reason is not None:
            return error(410, "job_gone")
        job.renew()
        return JSONResponse({"ok": True})

    async def cancel(request: Request) -> Response:
        if not authorized(request):
            return error(401, "unauthorized")
        job_id = path_job(request)
        if job_id is None or request.headers.get("x-kh-job") != job_id:
            return error(400, "bad_request")
        job = jobs.get(job_id)
        if job is None:
            return JSONResponse({"terminated": True})  # no child of that id runs
        job.stop("cancelled")
        finished = await asyncio.to_thread(job.done.wait, CANCEL_SECONDS)
        return JSONResponse({"terminated": bool(finished and job.gone)})

    def control(op: str) -> Callable[[Request], Any]:
        async def handler(request: Request) -> Response:
            if not authorized(request):
                return error(401, "unauthorized")
            manifest: dict[str, Any] = {}
            if op == "resolve":
                body = await _json_body(request)
                if body is None:
                    return error(400, "bad_request")
                manifest = body
            manifest["op"] = op
            if op in control_cache:
                return Response(control_cache[op], media_type="application/json")
            if not stages.available(targets[stages.CONTROL.name]):
                return error(501, "stage_unavailable")
            async with control_slot:
                job = Job(f"control-{op}")
                response = await asyncio.to_thread(
                    run_job, job, stages.CONTROL, manifest, {}, min(stage_seconds, CONTROL_SECONDS)
                )
            if response.status_code != 200:
                return response
            try:
                _, parts = frames.decode(
                    bytes(response.body), stages.CONTROL.limits_out(), frozenset(stages.CONTROL.parts_out)
                )
            except frames.FrameError:
                return error(500, "internal")
            if set(parts) != {"json"}:
                return error(500, "internal")
            if op != "resolve":
                control_cache[op] = parts["json"]
            return Response(parts["json"], media_type="application/json")

        return handler

    async def unwired(request: Request) -> Response:
        if not authorized(request):
            return error(401, "unauthorized")
        return error(501, "stage_unavailable")

    routes = [
        Route("/v1/info", info, methods=["GET"]),
        Route("/v1/convert", convert, methods=["POST"]),
        Route("/v2/ready", ready, methods=["GET"]),
        Route("/v2/probe", probe_route, methods=["POST"]),
        Route("/v2/jobs/{job}/lease", lease, methods=["POST"]),
        Route("/v2/jobs/{job}", cancel, methods=["DELETE"]),
    ]
    routes += [Route(route.path, framed(route), methods=["POST"]) for route in stages.ROUTES.values()]
    routes += [Route(path, control(op), methods=[method]) for method, path, op in stages.CONTROL_ROUTES]
    routes += [
        Route(path, unwired, methods=[method]) for method, path in stages.UNWIRED if path != "/v2/probe"
    ]  # the probe is wired above
    return Starlette(routes=routes)


PR_SET_DUMPABLE = 4


def not_dumpable() -> bool:
    """Make this process non-dumpable (Linux), so a same-uid child can neither ptrace it nor read its
    /proc memory and environment; True when it worked."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def main() -> None:
    not_dumpable()  # before the token is read into memory of a server that spawns conversion children
    cfg = load_or_exit()
    try:
        verify_models(cfg)
    except ProfileError as exc:
        sys.exit(f"kh-convert: the models do not match their manifest: {exc}")
    import uvicorn

    uvicorn.run(
        create_app(cfg),
        host="0.0.0.0",  # noqa: S104 - the container is reachable only on the internal network `convert`
        port=cfg.port,
        workers=1,
        server_header=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
