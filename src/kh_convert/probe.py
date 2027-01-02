"""The conformance probe of the enhancement route (plan 163, 3.10).

``run`` sends one synthetic page (a table and a check box, drawn here, no document and no text) through the
full page gate and checks what comes back: the model name, the opening and the closing document tag, that the
special tokens of the format survived, and that the answer was not cut. It answers
``{passed, code, configuration_hash, checked_at}``: a fixed code, never page content and never the model's
text.

The gate reports its configuration hash on ``/v1/ready``. The probe asks for it before and after the page and
passes only when both answers are the same: a gate that was reconfigured while the probe ran has proved
nothing about either configuration. The hub adds the hash of its own route file when it stores the result.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import re
import struct
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

OK = "ok"
GATE_NOT_READY = "gate_not_ready"
NO_HASH = "no_configuration_hash"
CONFIGURATION_CHANGED = "configuration_changed"
MODEL_MISMATCH = "model_mismatch"
OPEN_TAG_MISSING = "open_tag_missing"
CLOSE_TAG_MISSING = "close_tag_missing"
SPECIAL_TOKENS_MISSING = "special_tokens_missing"
CUT = "cut"
BAD_ANSWER = "bad_answer"
GATE_STATUS = "gate_status"
GATE_UNREACHABLE = "gate_unreachable"

# The request of the granite-full preset (profiles/reference.py GRANITE_REQUEST) with a smaller token limit:
# the page is small. The gate accepts only a prompt whose hash is on its list, and this is that prompt.
PROMPT = "<doclang>"
OPEN_TAG = "<doclang>"
CLOSE_TAG = "</doclang>"
STOP = [CLOSE_TAG, "<|end_of_text|>"]
MAX_TOKENS = 4096
TEMPERATURE = 0.0
# above the gate's own limit for one call (180 seconds by default), so the gate answers before this gives up
TIMEOUT_SECONDS = 240.0
MAX_ANSWER_BYTES = 1024 * 1024

# The opening tag as Docling's own parser finds it (vlm_pipeline ``_DOCLANG_OPEN_RE``): docling-core 2.110
# writes ``<doclang version="0.11">``, so attributes are allowed (p32b).
OPEN_TAG_RE = re.compile(r"<doclang(?:\s[^<>]*)?>")
# A token of the format other than the two document tags: location, table structure, text, also with
# attributes or self-closing as docling-core 2.110 writes them (``<location value="42"/>``, ``<ched/>``). An
# answer that lost its special tokens (``skip_special_tokens`` applied somewhere on the way) holds none.
# Unverified against a real model: which of these the model emits as special tokens.
SPECIAL_TOKEN = re.compile(r"<(?!/?doclang[\s/>])/?[a-z][a-z0-9_]*(?:\s[^<>]*)?/?>")
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

Ready = Callable[[str, Path | None], dict[str, Any]]
Post = Callable[[str, str, bytes, float], tuple[int, bytes]]


# --- the synthetic page -------------------------------------------------------------------------------

WIDTH, HEIGHT = 320, 200


def synthetic_page() -> bytes:
    """A PNG (grey, 320 by 200) with a table of three columns and three rows, and a ticked check box."""
    rows = [bytearray(b"\xff" * WIDTH) for _ in range(HEIGHT)]

    def hline(y: int, x0: int, x1: int) -> None:
        for x in range(x0, x1 + 1):
            rows[y][x] = 0

    def vline(x: int, y0: int, y1: int) -> None:
        for y in range(y0, y1 + 1):
            rows[y][x] = 0

    left, top, cell_w, cell_h = 20, 20, 90, 30
    for i in range(4):
        hline(top + i * cell_h, left, left + 3 * cell_w)
        vline(left + i * cell_w, top, top + 3 * cell_h)
    # a few marks in the header row so the cells are not empty
    for i in range(3):
        hline(top + 15, left + i * cell_w + 10, left + i * cell_w + 50)
    box_x, box_y, side = 20, 140, 24
    hline(box_y, box_x, box_x + side)
    hline(box_y + side, box_x, box_x + side)
    vline(box_x, box_y, box_y + side)
    vline(box_x + side, box_y, box_y + side)
    for i in range(side - 6):  # the tick: two diagonals
        rows[box_y + 3 + i][box_x + 3 + i] = 0
        rows[box_y + side - 3 - i][box_x + 3 + i] = 0
    raw = b"".join(b"\x00" + bytes(row) for row in rows)

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 0, 0, 0, 0)
    idat = zlib.compress(raw, 9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def request_body(model: str) -> bytes:
    """The one request shape of the gate (3.10): the model, one message with the prompt and the page."""
    url = "data:image/png;base64," + base64.b64encode(synthetic_page()).decode("ascii")
    body = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": PROMPT},
                    {"type": "image_url", "image_url": {"url": url}},
                ],
            }
        ],
        "temperature": TEMPERATURE,
        "max_tokens": MAX_TOKENS,
        "stop": STOP,
        "skip_special_tokens": False,
        "include_stop_str_in_output": True,
    }
    return json.dumps(body, separators=(",", ":")).encode("utf-8")


# --- the call -----------------------------------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # a redirect answers as the 3xx it is


def post_page(route: str, token: str, body: bytes, timeout: float) -> tuple[int, bytes]:
    """``POST`` to the gate's route: no proxy, no redirect. Raises ``OSError`` when it cannot be reached."""
    parts = urlsplit(route)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise OSError("route")
    request = urllib.request.Request(  # noqa: S310 - the scheme was checked just above
        route,
        data=body,
        method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as resp:
            return resp.status, resp.read(MAX_ANSWER_BYTES + 1)
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.read(MAX_ANSWER_BYTES + 1)
        finally:
            exc.close()
    except ValueError as exc:
        raise OSError("request") from exc


def judge(model: str, status: int, raw: bytes) -> str:
    """``ok`` or the code of the first thing that is wrong with the gate's answer to the page."""
    if len(raw) > MAX_ANSWER_BYTES:
        return BAD_ANSWER
    if status != 200:
        try:
            value = json.loads(raw)
            error = value.get("error") if isinstance(value, dict) else None
        except ValueError:
            error = None
        if isinstance(error, str) and _CODE.match(error):
            return f"gate_{error}"[:64]
        return GATE_STATUS
    try:
        data = json.loads(raw)
        answered = data["model"]
        choice = data["choices"][0]
        text = choice["message"]["content"]
        finish = choice["finish_reason"]
    except (ValueError, KeyError, IndexError, TypeError):
        return BAD_ANSWER
    if not isinstance(text, str) or not isinstance(answered, str):
        return BAD_ANSWER
    if answered != model:
        return MODEL_MISMATCH
    text = text.strip()
    opening = OPEN_TAG_RE.match(text)
    if opening is None:
        return OPEN_TAG_MISSING
    if finish != "stop":  # "length": the model was cut by its token limit
        return CUT
    if not text.endswith(CLOSE_TAG):
        return CLOSE_TAG_MISSING
    if SPECIAL_TOKEN.search(text[opening.end() : -len(CLOSE_TAG)]) is None:
        return SPECIAL_TOKENS_MISSING
    return OK


def _result(passed: bool, code: str, digest: str | None, when: dt.datetime) -> dict[str, Any]:
    return {
        "passed": passed,
        "code": code,
        "configuration_hash": digest,
        "checked_at": when.astimezone(dt.UTC).isoformat(timespec="seconds"),
    }


def run(
    route: str,
    token_file: Path | None,
    model: str,
    ready: Ready,
    *,
    post: Post = post_page,
    clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
) -> dict[str, Any]:
    """Probe the gate at ``route``. ``ready`` is the gate's readiness call (``server.gate_ready``): it is
    asked before and after the page, and the two configuration hashes must be the same."""
    before = ready(route, token_file)
    first = before.get("configuration_hash")
    if not before.get("ready"):
        return _result(False, GATE_NOT_READY, None, clock())
    if not isinstance(first, str) or not first:
        return _result(False, NO_HASH, None, clock())
    try:
        token = token_file.read_bytes().strip().decode("latin-1") if token_file is not None else ""
    except OSError:
        token = ""
    if not token:
        return _result(False, "gate_token", None, clock())
    try:
        status, raw = post(route, token, request_body(model), TIMEOUT_SECONDS)
    except OSError:
        return _result(False, GATE_UNREACHABLE, None, clock())
    code = judge(model, status, raw)
    after = ready(route, token_file).get("configuration_hash")
    if after != first:
        return _result(False, CONFIGURATION_CHANGED, None, clock())
    return _result(code == OK, code, first, clock())
