"""Image self-test: convert the bundled PDF through the server's child path (plan 111, 3.8).

Run as ``python -m kh_convert.selftest`` (CI: ``docker run --network none --entrypoint python``). Exits 0 and
prints ``selftest: ok``, the /v1/info JSON and the peak resident memory, or exits with a message.
"""

from __future__ import annotations

import base64
import gzip
import io
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from kh_convert import server, worker
from kh_convert.chunks import tokenizer_dir
from kh_convert.settings import DEFAULT_ARTIFACTS_PATH, DescribeSettings, load_describe

PDF = Path(__file__).with_name("selftest.pdf")
BROKEN_PDF = Path(__file__).with_name("selftest-broken.pdf")
OPTIONS = {"timeout": 600, "max_pages": 10, "max_tokens": 512, "ocr_lang": "eng+hun"}
MEMORY_BYTES = 6442450944
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
GATE_TOKEN = "selftest-gate-token-" + "x" * 24
GATE_TEXT = "A red rectangle and a blue circle. The values are unknown."


class _StubGate(BaseHTTPRequestHandler):
    """A loopback stand-in for the picture description gate: one fixed answer, no network beyond 127.0.0.1."""

    requests = 0

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        ok = (
            self.path == "/v1/describe"
            and self.headers.get("Authorization") == f"Bearer {GATE_TOKEN}"
            and body.startswith(b"\x89PNG\r\n\x1a\n")
        )
        if not ok:
            self.send_response(401)
            self.end_headers()
            return
        type(self).requests += 1
        answer = {
            "text": GATE_TEXT,
            "finish_reason": "stop",
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "model": "stub-model",
        }
        data = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: Any) -> None:  # silent
        pass


def _picture_png() -> bytes:
    """A text-free PNG: a chart-like drawing of boxes and a circle."""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (800, 600), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((60, 60, 300, 260), outline="red", width=8)
    draw.ellipse((380, 220, 720, 540), fill="blue")
    draw.polygon([(100, 540), (260, 340), (340, 540)], fill="green")
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _pptx(picture: bytes) -> bytes:
    """A slide with a text box and an inserted picture, built at run time."""
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    box = slide.shapes.add_textbox(Inches(0.5), Inches(0.3), Inches(8), Inches(1))
    box.text_frame.text = "Quarterly overview of the plant"
    slide.shapes.add_picture(io.BytesIO(picture), Inches(1), Inches(1.5), Inches(6), Inches(4.5))
    out = io.BytesIO()
    presentation.save(out)
    return out.getvalue()


def _describe_settings(url: str, token_file: Path) -> DescribeSettings:
    env = {
        "KHC_DESCRIBE_URL": url,
        "KHC_DESCRIBE_TOKEN_FILE": str(token_file),
        "KHC_DESCRIBE_MODEL": "stub-model",
        "KHC_DESCRIBE_MODEL_REVISION": "",
        "KHC_DESCRIBE_PROMPT_SHA256": "0" * 64,
        "KHC_DESCRIBE_TIMEOUT_SECONDS": "30",
        "KHC_DESCRIBE_MAX_PICTURES": "5",
        "KHC_DESCRIBE_MIN_AREA": "0",
        "KHC_DESCRIBE_MAX_SECONDS": "60",
        "KHC_DESCRIBE_MAX_OUTPUT_TOKENS": "256",
        "KHC_DESCRIBE_MAX_TOTAL_TOKENS": "10000",
        "KHC_DESCRIBE_REASONING_EFFORT": "none",
    }
    settings = load_describe(env)
    assert settings is not None
    os.environ.update(env)  # the spawned child reads its describe settings from the environment
    return settings


def _convert(
    data: bytes, content_type: str, artifacts: Path, describe: DescribeSettings | None
) -> dict[str, Any]:
    options: dict[str, Any] = dict(OPTIONS)
    if describe is not None:
        options["describe"] = True
    args = (data, content_type, options, str(artifacts))
    return server.run_child(
        worker.convert, args, MEMORY_BYTES, OPTIONS["timeout"] + 30, describe=describe
    )


def check_descriptions(artifacts: Path) -> str | None:
    """Plan 130, 3.3: with a stub gate the native chunks are those without describe, plus AI chunks."""
    picture = _picture_png()
    with tempfile.TemporaryDirectory(prefix="khc-selftest-") as tmp:
        token_file = Path(tmp) / "gate-token"
        token_file.write_text(GATE_TOKEN)
        stub = HTTPServer(("127.0.0.1", 0), _StubGate)
        thread = threading.Thread(target=stub.serve_forever, daemon=True)
        thread.start()
        try:
            describe = _describe_settings(f"http://127.0.0.1:{stub.server_address[1]}", token_file)
            pptx = _pptx(picture)
            plain = _convert(pptx, PPTX, artifacts, None)
            described = _convert(pptx, PPTX, artifacts, describe)
            png = _convert(picture, "image/png", artifacts, describe)
        finally:
            stub.shutdown()
            stub.server_close()
    for name, result in (("pptx", plain), ("pptx with describe", described), ("png with describe", png)):
        if result.get("status") != "success":
            return f"{name}: status {result.get('status')!r}: {result.get('errors')}"
    if "enrichment" in plain:
        return "pptx without describe has an enrichment field"
    native = [c for c in described["chunks"] if not c.get("ai")]
    ai = [c for c in described["chunks"] if c.get("ai")]
    if native != plain["chunks"]:
        return "pptx: native chunks differ with describe"
    if described["stats"]["chars"] != plain["stats"]["chars"]:
        return "pptx: stats.chars differ with describe"
    if len(ai) != 1 or GATE_TEXT not in ai[0]["text"]:
        return f"pptx: expected one ai chunk with the description, got {len(ai)}"
    enrichment = described.get("enrichment") or {}
    if enrichment.get("status") != "complete" or enrichment.get("described") != 1:
        return f"pptx: enrichment {enrichment.get('status')!r}, described {enrichment.get('described')!r}"
    if GATE_TEXT not in described["markdown"] or GATE_TEXT in plain["markdown"]:
        return "pptx: the description is not at the picture's place in the markdown"
    stored = gzip.decompress(base64.b64decode(described["document_gz_b64"])).decode("utf-8")
    if "data:image" in stored or GATE_TEXT not in stored:
        return "pptx: the stored document holds picture data or lacks the description"
    if png["stats"]["chars"] != 0:
        return f"png: expected no text of its own, got {png['stats']['chars']} chars"
    png_ai = [c for c in png["chunks"] if c.get("ai")]
    png_enrichment = png.get("enrichment") or {}
    if len(png_ai) != 1 or png_enrichment.get("described") != 1:
        return f"png: expected one description, got {len(png_ai)} chunks, enrichment {png_enrichment}"
    return None


def _squeezed(text: str) -> str:
    return "".join(text.split())


def check_broken_font(artifacts: Path) -> str | None:
    """Plan 142, 3.3: pages 1 and 2 of the broken-font file are read by OCR, page 3 keeps its text."""
    result = _convert(BROKEN_PDF.read_bytes(), "application/pdf", artifacts, None)
    if result.get("status") != "success":
        return f"status {result.get('status')!r}: {result.get('errors')}"
    replaced = (result.get("pages") or {}).get("ocr_replaced") or []
    if [entry.get("page") for entry in replaced] != [1, 2]:
        return f"the replaced pages are {[entry.get('page') for entry in replaced]}, expected [1, 2]"
    for entry in replaced:
        if entry["chars_before"] <= 0:  # a lost backend count would hide an incomplete recovery
            return f"page {entry['page']}: the count of characters before is {entry['chars_before']}"
        if entry["chars_after"] < 0.7 * entry["chars_before"]:
            return (
                f"page {entry['page']}: OCR read {entry['chars_after']} of {entry['chars_before']} characters"
            )
    markdown = result.get("markdown", "")
    chunks = result.get("chunks") or []
    if "\ufffd" in markdown or any("\ufffd" in json.dumps(c, ensure_ascii=False) for c in chunks):
        return "the markdown or a chunk holds U+FFFD"
    squeezed = _squeezed(markdown)
    for expected in ("Azőrzőésatűzoltó", "2026-03-15", "2026-11-30"):
        if expected not in squeezed:
            return f"the text {expected!r} is missing from the markdown"
    rows = {
        "Portas": ("1250000Ft", "ejszakaimuszak"),
        "Gondnok": ("640500Ft", "kulsoszolgalat"),
        "Takarito": ("385200Ft", "napimuszak"),
    }
    for name, (amount, note) in rows.items():
        lines = [line for line in markdown.splitlines() if name in line]
        if not lines:
            return f"no markdown line has {name}"
        line = _squeezed(lines[0])
        if amount not in line or note not in line:
            return f"the {name} line lacks {amount} or {note}: {lines[0]!r}"
        others = [a[:-2] for n, (a, _) in rows.items() if n != name]
        if any(other in line for other in others):
            return f"the {name} line holds the amount of another row: {lines[0]!r}"
    for chunk in chunks:
        if not chunk.get("table"):
            continue
        # the chunker merges the table with the short text that follows it, so the chunk may end on page 2
        pages = (chunk.get("page_from"), chunk.get("page_to"))
        text = _squeezed(chunk.get("text", ""))  # holds text of page 2 when the two were merged
        last = 2 if "secondbrokenpage" in text or "2026-11-30" in text else 1
        if pages != (1, last):
            return f"a table chunk is on pages {pages[0]} to {pages[1]}, expected 1 to {last}"
    for sentence in (
        "The converter must read a text layer on every page.",
        "Plain English text follows the Hungarian line on page one.",
    ):
        if sentence not in markdown:
            return f"the sentence {sentence!r} of page 3 is missing or changed"
    return None


def run() -> int:
    artifacts = Path(os.environ.get("KHC_ARTIFACTS_PATH") or DEFAULT_ARTIFACTS_PATH)
    if not tokenizer_dir(artifacts).is_dir():
        return fail(f"tokenizer folder missing: {tokenizer_dir(artifacts)}")
    args = (PDF.read_bytes(), "application/pdf", OPTIONS, str(artifacts))
    result = server.run_child(worker.convert, args, MEMORY_BYTES, OPTIONS["timeout"] + 30)
    if result.get("status") != "success":
        return fail(f"status {result.get('status')!r}: {result.get('errors')}")
    if "őrző" not in result.get("markdown", ""):
        return fail("the Hungarian text őrző is missing from the markdown")
    if not result.get("chunks"):
        return fail("no chunks were produced")
    if (result.get("pages") or {}).get("ocr_replaced"):
        return fail(f"the ordinary file has replaced pages: {result['pages']['ocr_replaced']}")
    problem = check_broken_font(artifacts)
    if problem:
        return fail(f"broken font: {problem}")
    problem = check_descriptions(artifacts)
    if problem:
        return fail(f"picture descriptions: {problem}")
    print("selftest: ok")
    print(json.dumps(server.build_info(artifacts), ensure_ascii=False, sort_keys=True))
    print(f"peak resident memory: {result['stats']['peak_rss_bytes']} bytes")
    return 0


def fail(text: str) -> int:
    print(f"selftest: FAILED: {text}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(run())
