"""The watched child of the converter (plan 111, 3.7; plan 163, 3.5).

Every conversion and every stage runs in a fresh ``spawn`` child that leads its own process group. The
parent watches the resident memory of the whole group and the time, and kills the group past either limit
or when its caller says stop (a cancel, an expired lease, a dropped connection). ``watch`` is that watcher;
the v1 answer of ``server.run_child`` and the v2 stages both use it.

A v2 stage child (``stage_main``) shows nothing of what it reads: it drops the log records of ``docling``,
``pydantic`` and ``urllib3``, sends its standard output and error output (its subprocesses' included) to a
byte counter, and answers either with one frame or with one of the fixed codes of ``CODES``. An exception
text never leaves the child.
"""

from __future__ import annotations

import contextlib
import logging
import multiprocessing
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from multiprocessing.connection import Connection
from typing import Any

from kh_convert import frames, stages

POLL_SECONDS = 1.0
MAX_RESULT_BYTES = 256 * 1024 * 1024
GONE_SECONDS = 10.0

# the fixed codes of a v2 stage that did not answer with a frame
CODES = frozenset(
    {
        "recognition_failed",
        "document_password",
        "document_invalid",
        "page_inference_error",
        "page_truncated",
        "page_repetition",
        "timeout",
        "memory",
        "stage_unavailable",
        "profile_invalid",
        "token_budget",
        "configuration_changed",
        "internal",
    }
)
# the loggers whose records may hold parts of model answers or of the document (plan 163, 3.5)
DROPPED_LOGGERS = ("docling", "pydantic", "urllib3")

# v2 messages from the child: L (the job sends pages and needs a living lease), O (8-byte count of the
# bytes written to standard output and error), then the last one: A (the answer frame) or E (a code)
LEASED = b"L"
OUTPUT = b"O"
ANSWER = b"A"
ERROR = b"E"
FINAL_TAGS = frozenset({ANSWER, ERROR})


class StageFailure(Exception):  # noqa: N818 - the name of 3.14
    """Raised by a stage's ``run`` to answer with one of ``CODES``; any other code becomes ``internal``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code if code in CODES else "internal"


# --- reading the group --------------------------------------------------------------------------------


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


def _group_stats(pgid: int) -> tuple[int, bool, bool]:
    """(resident bytes, any process found, any process that is not a zombie) of group ``pgid``."""
    page = os.sysconf("SC_PAGE_SIZE")
    total = 0
    found = False
    living = False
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
            if fields[0] not in ("Z", "X"):
                living = True
        except (OSError, ValueError, IndexError):
            continue
    return total, found, living


def read_group_rss(pgid: int) -> int | None:
    """Resident memory in bytes of every process in group ``pgid`` (the child and its OCR subprocesses),
    from /proc/<pid>/stat; None when the group has no process."""
    total, found, _ = _group_stats(pgid)
    return total if found else None


def group_alive(pgid: int) -> bool:
    """Whether a process of group ``pgid`` still runs. A zombie runs nothing and holds no memory: an orphan
    killed in a container whose first process does not reap stays one, and it does not count."""
    return _group_stats(pgid)[2]


def kill(proc: multiprocessing.process.BaseProcess) -> None:
    """SIGKILL to the child's whole process group, and to the child itself if it has none yet."""
    pid = proc.pid
    if pid is None:
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)
    with contextlib.suppress(Exception):
        proc.kill()


def wait_gone(pgid: int, seconds: float = GONE_SECONDS) -> bool:
    """Kill group ``pgid`` until no process of it runs; True when it is gone within ``seconds``."""
    end = time.monotonic() + seconds
    while True:
        if not group_alive(pgid):
            return True
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pgid, signal.SIGKILL)
        if time.monotonic() >= end:
            return False
        time.sleep(0.02)


# --- the watcher --------------------------------------------------------------------------------------


@dataclass
class Watched:
    """What the watcher saw: the last message, why it stopped the child, the peak and the time."""

    final: tuple[bytes, bytes] | None  # (tag, payload) of the last message
    reason: str | None  # memory, or the reason ``stop`` gave; None when the child answered
    peak: int
    seconds: float
    exitcode: int | None


def _bootstrap(conn: Connection, tmpdir: str, entry: Callable[..., None], args: tuple[Any, ...]) -> None:
    """Entry point of the spawned child: its own process group, its own temporary directory, no token."""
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
        entry(conn, *args)
    finally:
        conn.close()


def watch(
    entry: Callable[..., None],
    args: tuple[Any, ...],
    memory_bytes: int,
    stop: Callable[[float], str | None],
    *,
    final_tags: frozenset[bytes],
    on_message: Callable[[bytes, bytes], None] | None = None,
    on_start: Callable[[multiprocessing.process.BaseProcess], None] | None = None,
    poll_seconds: float = POLL_SECONDS,
) -> Watched:
    """Run ``entry(conn, *args)`` in a fresh spawn child and watch it until its last message or a limit.

    ``stop(elapsed)`` is asked at every poll and names a reason to kill the child (``timeout``, ``cancelled``,
    ...); the group's memory above ``memory_bytes`` is ``memory``. A message whose first byte is in
    ``final_tags`` ends the watch; the others go to ``on_message``. The child's group is killed at the end
    in every case, and its temporary directory removed.
    """
    ctx = multiprocessing.get_context("spawn")
    started = time.monotonic()
    tmpdir = tempfile.mkdtemp(prefix="khc-")  # mode 0700, one per child
    recv_conn, send_conn = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_bootstrap, args=(send_conn, tmpdir, entry, args), daemon=True)
    proc.start()
    send_conn.close()  # the child holds the only writer, so its death ends the read with EOF
    if on_start is not None:
        on_start(proc)

    box: dict[str, Any] = {}

    def read() -> None:
        try:
            while True:
                message = recv_conn.recv_bytes(maxlength=MAX_RESULT_BYTES)
                tag, payload = message[:1], message[1:]
                if tag in final_tags:
                    box["final"] = (tag, payload)
                    return
                if on_message is not None:
                    on_message(tag, payload)
        except (EOFError, OSError) as exc:
            box["error"] = exc

    reader = threading.Thread(target=read, name="kh-convert-reader", daemon=True)
    reader.start()
    peak = 0
    reason: str | None = None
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
                    reason = "memory"
                    break
            reason = stop(time.monotonic() - started)
            if reason is not None:
                break
    finally:
        kill(proc)
        proc.join(10)
        if proc.pid is not None:
            wait_gone(proc.pid)
        reader.join(5)
        recv_conn.close()
        shutil.rmtree(tmpdir, ignore_errors=True)
    return Watched(box.get("final"), reason, peak, time.monotonic() - started, proc.exitcode)


# --- the v2 stage child -------------------------------------------------------------------------------

_conn: Connection | None = None


def declare_sends_pages() -> None:
    """Called by a stage before it sends a page out: from now on the job lives only while its lease does."""
    if _conn is not None:
        _conn.send_bytes(LEASED)


class _Counter:
    """Standard output and error output (file descriptors 1 and 2) go into a pipe that is only counted."""

    def __init__(self) -> None:
        self.count = 0
        read_fd, write_fd = os.pipe()
        for stream in (sys.stdout, sys.stderr):
            with contextlib.suppress(Exception):
                stream.flush()
        os.dup2(write_fd, 1)
        os.dup2(write_fd, 2)
        os.close(write_fd)
        self._fd = read_fd
        self._thread = threading.Thread(target=self._read, name="kh-convert-output", daemon=True)
        self._thread.start()

    def _read(self) -> None:
        while True:
            try:
                data = os.read(self._fd, 65536)
            except OSError:
                return
            if not data:
                return
            self.count += len(data)

    def close(self) -> int:
        for stream in (sys.stdout, sys.stderr):
            with contextlib.suppress(Exception):
                stream.flush()
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, 1)
        os.dup2(null, 2)
        os.close(null)
        self._thread.join(1)  # a subprocess that still holds the pipe only makes the count lower
        return self.count


def _quiet_loggers() -> None:
    for name in DROPPED_LOGGERS:
        logger = logging.getLogger(name)
        logger.handlers = [logging.NullHandler()]
        logger.propagate = False
        logger.setLevel(logging.CRITICAL + 1)


def stage_main(
    conn: Connection,
    target: str,
    manifest: dict[str, Any],
    parts: dict[str, bytes],
    settings: stages.StageSettings,
) -> None:
    """Run the stage ``target`` (``module:function``) and answer with a frame or a fixed code."""
    global _conn
    counter = _Counter()
    _quiet_loggers()
    _conn = conn
    answer: bytes | None = None
    code = "internal"
    try:
        run = stages.load(target)
        if run is None:
            code = "stage_unavailable"
        else:
            manifest_out, parts_out = run(manifest, parts, settings)
            answer = frames.encode(manifest_out, list(parts_out))
    except StageFailure as exc:
        code = exc.code
    except MemoryError:
        code = "memory"
    except Exception:  # noqa: BLE001 - every other failure is one fixed code; its text stays here
        code = "internal"
    written = counter.close()
    conn.send_bytes(OUTPUT + written.to_bytes(8, "big"))
    if answer is not None:
        conn.send_bytes(ANSWER + answer)
    else:
        conn.send_bytes(ERROR + code.encode("ascii"))
