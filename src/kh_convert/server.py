"""The converter's HTTP service: GET /v1/info and POST /v1/convert (plan 111, 3.7 and 3.8).

Every conversion runs in a fresh ``spawn`` child process. The parent watches the child's resident memory
and its time, kills it (with its process group) past either limit, and answers contract v1 itself then.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import hashlib
import hmac
import importlib.metadata
import json
import multiprocessing
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from kh_convert import __version__, worker
from kh_convert.chunks import TOKENIZER
from kh_convert.settings import Settings, load_or_exit

POLL_SECONDS = 1.0
GRACE_SECONDS = 30.0
MAX_RESULT_BYTES = 256 * 1024 * 1024

OCR_LANG = re.compile(r"^[a-z]{3}(\+[a-z]{3})*$")
# name: (default, low, high). The hub sends every value; the defaults serve manual calls.
INT_PARAMS: dict[str, tuple[int, int, int]] = {
    "max_pages": (1000, 1, 5000),
    "timeout": (600, 1, 7200),
    "max_tokens": (512, 128, 2048),
}

ChildFn = Callable[[bytes, str, dict[str, Any], str], dict[str, Any]]


# --- the child ---------------------------------------------------------------------------------------


def _child_main(conn: Connection, fn: ChildFn, args: tuple[Any, ...], tmpdir: str) -> None:
    """Entry point of the spawned child: its own process group, one conversion, one answer."""
    with contextlib.suppress(OSError):
        os.setpgrp()  # the parent kills the whole group, including OCR subprocesses
    # temporary files (page images, Tesseract input) go to the parent's fresh directory for this child,
    # which the parent removes after the child ended, also when it killed it; OCR subprocesses inherit it
    os.environ["TMPDIR"] = tmpdir
    tempfile.tempdir = tmpdir
    # the child never authenticates anything, so it is not told where the token is (it runs as the same
    # uid and could still read the file: an accepted residual in design.md)
    os.environ.pop("KHC_TOKEN_FILE", None)
    try:
        try:
            result = fn(*args)
            payload = json.dumps(result, ensure_ascii=False).encode("utf-8")
        except Exception as exc:  # the answer must still be contract v1
            result = worker.failure(
                "other", f"conversion error: {type(exc).__name__}", peak_rss_bytes=worker.own_peak_rss_bytes()
            )
            payload = json.dumps(result).encode("utf-8")
        conn.send_bytes(payload)
    finally:
        conn.close()


# --- the parent's watch over one child ----------------------------------------------------------------


def read_rss(pid: int) -> int | None:
    """Resident memory of a process in bytes, from /proc/<pid>/status; None when it is gone."""
    try:
        with open(f"/proc/{pid}/status", encoding="ascii", errors="replace") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    return int(parts[1]) * 1024  # the value is in kB
    except (OSError, ValueError, IndexError):
        return None
    return None


def read_group_rss(pgid: int) -> int | None:
    """Resident memory in bytes of every process in group ``pgid`` (the child and its OCR subprocesses),
    from /proc/<pid>/stat; None when the group has no process."""
    page = os.sysconf("SC_PAGE_SIZE")
    total = 0
    found = False
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            with open(f"/proc/{entry.name}/stat", encoding="ascii", errors="replace") as fh:
                stat = fh.read()
            # the fields after the command name, which is in parentheses and may hold spaces
            fields = stat[stat.rindex(")") + 2 :].split()
            if int(fields[2]) != pgid:  # pgrp
                continue
            total += int(fields[21]) * page  # rss, in pages
            found = True
        except (OSError, ValueError, IndexError):
            continue
    return total if found else None


def _kill(proc: multiprocessing.process.BaseProcess) -> None:
    pid = proc.pid
    if pid is None:
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)
    with contextlib.suppress(Exception):
        proc.kill()


def run_child(
    fn: ChildFn,
    args: tuple[Any, ...],
    memory_bytes: int,
    deadline_seconds: float,
    poll_seconds: float = POLL_SECONDS,
) -> dict[str, Any]:
    """Run ``fn(*args)`` in a fresh spawn child under the memory and time limits; return contract v1."""
    ctx = multiprocessing.get_context("spawn")
    started = time.monotonic()
    tmpdir = tempfile.mkdtemp(prefix="khc-")  # mode 0700, one per conversion
    recv_conn, send_conn = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_child_main, args=(send_conn, fn, args, tmpdir), daemon=True)
    proc.start()
    send_conn.close()  # the child holds the only writer, so its death ends the read with EOF

    box: dict[str, Any] = {}

    def read() -> None:
        try:
            box["data"] = recv_conn.recv_bytes(maxlength=MAX_RESULT_BYTES)
        except (EOFError, OSError) as exc:
            box["error"] = exc

    reader = threading.Thread(target=read, name="kh-convert-reader", daemon=True)
    reader.start()
    peak = 0
    outcome: str | None = None
    try:
        while True:
            reader.join(poll_seconds)
            if not reader.is_alive():
                break
            # the child leads its own group (setpgrp) as soon as it runs; until then only it counts
            rss = (read_group_rss(proc.pid) or read_rss(proc.pid)) if proc.pid is not None else None
            if rss is not None:
                peak = max(peak, rss)
                if rss > memory_bytes:
                    outcome = "memory"
                    break
            if time.monotonic() - started >= deadline_seconds:
                outcome = "timeout"
                break
    finally:
        _kill(proc)
        proc.join(10)
        reader.join(5)
        recv_conn.close()
        shutil.rmtree(tmpdir, ignore_errors=True)

    seconds = time.monotonic() - started
    if outcome == "memory":
        return worker.failure("other", "memory limit", seconds, peak)
    if outcome == "timeout":
        return worker.failure("timeout", f"conversion exceeded {deadline_seconds:g} s", seconds, peak)
    data = box.get("data")
    if data is None:
        return worker.failure(
            "other", f"conversion process ended without an answer (exit code {proc.exitcode})", seconds, peak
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


# --- /v1/info -----------------------------------------------------------------------------------------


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


def build_info(artifacts_path: Path) -> dict[str, Any]:
    version_lines = _tesseract("--version")
    tesseract = "missing"
    if version_lines and len(version_lines[0].split()) >= 2:
        tesseract = version_lines[0].split()[1]
    langs = sorted(
        line.strip() for line in _tesseract("--list-langs")[1:] if OCR_LANG.match(line.strip())
    )
    return {
        "contract": worker.CONTRACT,
        "kh_convert": __version__,
        "docling": _dist_version("docling-slim", "docling"),
        "docling_core": _dist_version("docling-core"),
        "models_digest": models_digest(artifacts_path),
        "tesseract": tesseract,
        "ocr_langs": langs,
        "tokenizer": TOKENIZER,
    }


# --- the app ------------------------------------------------------------------------------------------


def parse_params(query: Any) -> dict[str, Any] | None:
    """The conversion options from the query string; None when one is invalid."""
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
    return params


def create_app(
    cfg: Settings,
    *,
    child: ChildFn = worker.convert,
    poll_seconds: float = POLL_SECONDS,
    grace_seconds: float = GRACE_SECONDS,
) -> Starlette:
    busy = asyncio.Semaphore(1)
    info_cache: dict[str, Any] = {}

    def authorized(request: Request) -> bool:
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not value:
            return False
        return hmac.compare_digest(value.strip().encode("utf-8", "surrogateescape"), cfg.token)

    async def info(request: Request) -> Response:
        if not authorized(request):
            return Response(status_code=401)
        if "info" not in info_cache:
            info_cache["info"] = await asyncio.to_thread(build_info, cfg.artifacts_path)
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
        params = parse_params(request.query_params)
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
            result = await asyncio.to_thread(
                run_child, child, args, cfg.memory_bytes, params["timeout"] + grace_seconds, poll_seconds
            )
            return JSONResponse(result)

    return Starlette(
        routes=[
            Route("/v1/info", info, methods=["GET"]),
            Route("/v1/convert", convert, methods=["POST"]),
        ]
    )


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
