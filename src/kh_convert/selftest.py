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
SYMBOLS_PDF = Path(__file__).with_name("selftest-symbols.pdf")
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


def check_symbols(artifacts: Path) -> str | None:
    """Plan 144, 3.5: symbol-font codes of sound pages come out as the signs their fonts draw."""
    result = _convert(SYMBOLS_PDF.read_bytes(), "application/pdf", artifacts, None)
    if result.get("status") != "success":
        return f"status {result.get('status')!r}: {result.get('errors')}"
    if (result.get("pages") or {}).get("ocr_replaced"):
        return f"pages were replaced: {result['pages']['ocr_replaced']}"
    markdown = result.get("markdown", "")
    if "Díj változása" not in markdown:
        return "the table header is missing from the markdown"
    lines = [_squeezed(line) for line in markdown.splitlines()]
    for pair in ("12,5% → 14,0%", "8,0% → 9,5%", "20,0% → 18,0%"):
        if not any(_squeezed(pair) in line for line in lines):
            return f"no markdown line holds {pair!r}"
    joined = _squeezed(" ".join(c.get("text", "") for c in result.get("chunks") or []))
    for number in ("12,5%", "14,0%", "8,0%", "9,5%", "20,0%", "18,0%"):
        if number not in joined:
            return f"the chunks lack {number!r}"
    if joined.count("→") < 3:
        return f"the chunks hold {joined.count('→')} arrows, expected at least 3"
    if "A Minta ® név" not in markdown or markdown.count("\uf0d2") != 1:
        return "the registered sign or the unknown font's code is wrong in the markdown"
    repair = result.get("text_repair") or {}
    if repair.get("symbols") != 4 or repair.get("failures") != 0:
        return f"the repair counts are {repair}, expected 4 symbols and no failures"
    private = (result.get("stats") or {}).get("document_private_use_chars")
    if private != 1:
        return f"document_private_use_chars is {private}, expected 1"
    if repair.get("hyphens") != 2 or repair.get("soft_hyphens") != 1:
        return f"the repair counts are {repair}, expected 2 hyphens and 1 soft hyphen"
    for word in ("ügyfél-azonosító", "díj-fizetés", "jegyzökönyvet"):
        if word not in markdown:
            # plan 144, Risks: report the Markdown of the synthetic file (it holds no real document)
            return f"the markdown lacks {word!r}; markdown of the synthetic file: {markdown!r}"
    if "2024\ufffd2025" not in markdown or "és\ufffdvagy" not in markdown:
        return "a lost character next to a number or a slash was changed"
    if "nem\u00adkotelezo" not in markdown:
        return "the struck-through blank is no longer a soft hyphen"
    if "12-500" in markdown:
        return "a lost character inside a number became a hyphen"
    untouched = server.run_child(
        worker.convert,
        (SYMBOLS_PDF.read_bytes(), "application/pdf", {**OPTIONS, "repair": False}, str(artifacts)),
        MEMORY_BYTES,
        OPTIONS["timeout"] + 30,
    )
    if (untouched.get("pages") or {}).get("ocr_replaced"):
        return f"without repair pages were replaced: {untouched['pages']['ocr_replaced']}"
    return None


def check_repair_failure() -> str | None:
    """Plan 144: a repair that raises leaves the page's text as it was and is counted (no models needed)."""
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.document import InputDocument

    from kh_convert import text_repair
    from kh_convert.pdf_backend import PdfBackend

    def broken(*args: Any) -> Any:
        raise RuntimeError("injected")

    original = text_repair.resolve_symbols
    text_repair.resolve_symbols = broken
    try:
        document = InputDocument(
            path_or_stream=io.BytesIO(SYMBOLS_PDF.read_bytes()),
            format=InputFormat.PDF,
            backend=PdfBackend,
            filename="selftest.pdf",
        )
        backend = document._backend
        pages = list(backend.iter_pages())
        text = " ".join(c.text for p in pages for c in p.get_segmented_page().textline_cells)
        failures = backend.repairs["failures"]
        for page in pages:
            page.unload()
        backend.unload()
    finally:
        text_repair.resolve_symbols = original
    if failures < 1:
        return "the injected failure was not counted"
    if "\uf0d2" not in text:
        return "the text of a page whose repair failed has changed"
    return None


def _repeated(data: bytes, times: int) -> bytes:
    """The pages of one PDF, repeated ``times`` times in a new document."""
    import pypdfium2

    source = pypdfium2.PdfDocument(data)
    target = pypdfium2.PdfDocument.new()
    for _ in range(times):
        target.import_pages(source)
    out = io.BytesIO()
    target.save(out)
    return out.getvalue()


def benchmark_problem(off: dict[str, Any], on: dict[str, Any]) -> str | None:
    """Plan 144, 3.6: what is wrong with a pair of benchmark runs (repair off, repair on), or None."""
    for name, run_ in (("off", off), ("on", on)):
        if run_["status"] != "success":
            return f"the run with repair {name} has status {run_['status']!r}"
        if run_["ocr_pages"] > 0 or run_["replaced_pages"] > 0:
            return f"the run with repair {name} used OCR or replaced pages"
    if on["seconds"] > off["seconds"] * 1.25 + 30:
        return f"repair took {on['seconds']} s against {off['seconds']} s"
    if on["peak_rss_bytes"] > off["peak_rss_bytes"] + 512 * 1024 * 1024:
        return "repair needs more than 512 MiB of memory over the run without it"
    if on["private_use_chars"] >= off["private_use_chars"]:
        return "repair did not reduce the private-use characters"
    if on["replacement_chars"] >= off["replacement_chars"]:
        return "repair did not reduce the replacement characters"
    return None


def benchmark(artifacts: Path) -> int:
    """Convert a 48-page PDF without and with the repair and print one JSON line for each run."""
    data = _repeated(SYMBOLS_PDF.read_bytes(), 12)
    runs = []
    for repair in (False, True):
        options = {**OPTIONS, "max_pages": 100, "timeout": 900, "repair": repair}
        result = server.run_child(
            worker.convert, (data, "application/pdf", options, str(artifacts)), MEMORY_BYTES, 930
        )
        pages = result.get("pages") or {}
        markdown = result.get("markdown") or ""
        stats = result.get("stats") or {}
        run_ = {
            "repair": repair,
            "status": result.get("status"),
            "pages": pages.get("count"),
            "seconds": stats.get("seconds"),
            "peak_rss_bytes": stats.get("peak_rss_bytes"),
            "ocr_pages": len(pages.get("ocr") or []),
            "replaced_pages": len(pages.get("ocr_replaced") or []),
            "replacement_chars": markdown.count("\ufffd"),
            "private_use_chars": sum(1 for c in markdown if "\ue000" <= c <= "\uf8ff"),
            "text_repair": result.get("text_repair"),
        }
        print(json.dumps(run_, ensure_ascii=False, sort_keys=True))
        runs.append(run_)
    problem = benchmark_problem(*runs)
    if problem:
        return fail(f"benchmark: {problem}")
    print("benchmark: ok")
    return 0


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
    if "text_repair" in result:
        return fail(f"the healthy file reports a repair: {result['text_repair']}")
    problem = check_broken_font(artifacts)
    if problem:
        return fail(f"broken font: {problem}")
    problem = check_symbols(artifacts)
    if problem:
        return fail(f"symbols: {problem}")
    problem = check_repair_failure()
    if problem:
        return fail(f"repair failure: {problem}")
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
    if sys.argv[1:] == ["--benchmark"]:
        raise SystemExit(benchmark(Path(os.environ.get("KHC_ARTIFACTS_PATH") or DEFAULT_ARTIFACTS_PATH)))
    raise SystemExit(run())
