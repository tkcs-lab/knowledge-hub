"""Image self-test: convert the bundled PDF through the server's child path (plan 111, 3.8).

Run as ``python -m kh_convert.selftest`` (CI: ``docker run --network none --entrypoint python``). Exits 0 and
prints ``selftest: ok``, the /v1/info JSON and the peak resident memory, or exits with a message.
``--stages`` runs the self-test of the stages (``selftest_stages``) after this one and prints the v1 result of
``legacy-v1`` for the table file next to the numbers of ``selftest_expected``.
"""

from __future__ import annotations

import base64
import gzip
import io
import json
import os
import re
import sys
import tempfile
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from kh_convert import server, table_chunks, tables, worker
from kh_convert.chunks import tokenizer_dir
from kh_convert.selftest_expected import (
    TABLES,
    WIDE_CODES,
    WIDE_SIDE,
    WIDE_TERMS,
    WIDE_TOKENS,
    WIDE_WORD,
    WIDE_WORDS,
    Cell,
)
from kh_convert.settings import DEFAULT_ARTIFACTS_PATH, DescribeSettings, load_describe

PDF = Path(__file__).with_name("selftest.pdf")
BROKEN_PDF = Path(__file__).with_name("selftest-broken.pdf")
SYMBOLS_PDF = Path(__file__).with_name("selftest-symbols.pdf")
V1_RESULTS: dict[str, dict[str, Any]] = {}  # the v1 conversions that --stages compares with (by mode)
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


def box_rules_problem() -> str | None:
    """Plan 154, 3.4: the checkbox rules on drawn pictures, for the cases no synthetic page holds: adjacent
    cells, a box between two columns, boxed numbers, text beside a box, a solid square, a merged cell and a
    table that could not be read to its end."""
    import time
    from types import SimpleNamespace as NS

    import numpy as np

    from kh_convert import table_marks
    from kh_convert.tables import View

    S = table_marks.SCALE

    class Box:
        def __init__(s, *edges):
            s.l, s.t, s.r, s.b = edges

        def to_top_left_origin(s, h):
            return s

    def cell(r, c, text, box):
        return NS(
            start_row_offset_idx=r,
            end_row_offset_idx=r + 1,
            start_col_offset_idx=c,
            end_col_offset_idx=c + 1,
            text=text,
            bbox=Box(*box) if box else None,
            model_copy=lambda update=None, _a=(r, c, text, box): cell(*_a[:3], _a[3]),
        )

    def page(typed=""):
        return NS(get_height=lambda: 800, get_textpage=lambda: NS(get_text_bounded=lambda **k: typed))

    def draw(ink, x, y, fill=""):
        a, b, d = int(x * S), int(y * S), int(11 * S)
        ink[b : b + d, a : a + 2] = ink[b : b + d, a + d - 2 : a + d] = True
        ink[b : b + 2, a : a + d] = ink[b + d - 2 : b + d, a : a + d] = True
        if fill == "cross":
            for i in range(d):
                ink[b + i, a + i : min(a + i + 3, a + d)] = True
                ink[b + i, max(a, a + d - i - 3) : a + d - i] = True

    def item(cells):
        grid = [
            [
                next(c for c in cells if (c.start_row_offset_idx, c.start_col_offset_idx) == (r, k))
                for k in range(3)
            ]
            for r in range(3)
        ]
        return NS(
            data=NS(table_cells=cells, num_cols=3, num_rows=3, grid=grid),
            prov=[NS(page_no=1, bbox=Box(10, 10, 310, 100))],
        )

    def cells(second=""):
        return [
            cell(0, 0, "Item", (20, 15, 60, 25)),
            cell(0, 1, "First", (120, 15, 160, 25)),
            cell(0, 2, "Second", (220, 15, 270, 25)),
            cell(1, 0, "a", (20, 40, 60, 50)),
            cell(1, 1, second, None),
            cell(1, 2, "", None),
            cell(2, 0, "b", (20, 70, 60, 80)),
            cell(2, 1, "", None),
            cell(2, 2, "", None),
        ]

    def run(ink, cs, typed="", budget=100, deadline=None, found=None):
        view = View("t", 1, ["Item", "First", "Second"], [["a", "", ""], ["b", "", ""]])
        ok = table_marks._table(
            item(cs),
            view,
            page(typed),
            ink,
            [budget],
            deadline or time.monotonic() + 5,
            [] if found is None else found,
        )
        return ok, view.marks

    ink = np.zeros((400, 1000), bool)
    # adjacent cells: each box to its own column
    draw(ink, 125, 40, "cross")
    draw(ink, 225, 40)
    assert run(ink, cells()) == (True, {(1, 1): "[x]", (1, 2): "[ ]"}), run(ink, cells())
    # a box between two columns is given to neither
    ink = np.zeros((400, 1000), bool)
    draw(ink, 190, 40, "cross")
    assert run(ink, cells()) == (False, {})
    # a boxed number typed in the file is left alone; read by OCR it is kept beside an unclear mark
    ink = np.zeros((400, 1000), bool)
    draw(ink, 125, 40)
    assert run(ink, cells("7"), typed="7") == (True, {})
    ink[int(43 * S) : int(48 * S), int(129 * S) : int(131 * S)] = True
    assert run(ink, cells("7"))[1] == {(1, 1): "7 [unclear mark]"}
    # mixed native and OCR: text beside the box, not from it, is kept
    ink = np.zeros((400, 1000), bool)
    draw(ink, 125, 40)
    assert run(ink, cells("Yes"))[1] == {(1, 1): "Yes [ ]"}
    # partially processed table: the limit is an error, so read_marks drops every mark and says so
    ink = np.zeros((400, 1000), bool)
    draw(ink, 125, 40)
    draw(ink, 225, 40)
    for kw in (dict(budget=1), dict(deadline=time.monotonic() - 1)):
        try:
            run(ink, cells(), **kw)
            raise AssertionError("no stop")
        except table_marks.Incomplete:
            pass
    # a number read from the square itself is never replaced, whatever the square looks like
    assert (
        table_marks.settle("[x]", "25", True) == "25 [unclear mark]"
        and table_marks.settle("[ ]", "7", True) == "7 [unclear mark]"
        and table_marks.settle("[x]", "4", True) == "[x]"
    )
    assert (
        table_marks.settle("[x]", "4", False) == "4 [unclear mark]"
        and table_marks.settle("[unclear mark]", "4", True) == "4 [unclear mark]"
    )
    assert (
        table_marks.settle("[x]", "AB", True) == "AB [x]"
        and table_marks.settle("[ ]", "A", True) == "A [ ]"
        and table_marks.settle("[ ]", "L]", True) == "[ ]"
        and table_marks.settle("[x]", "Xx", True) == "[x]"
    )
    # a solid square may be white signs on a dark field
    ink = np.zeros((400, 1000), bool)
    x, y, d = int(125 * S), int(40 * S), int(11 * S)
    ink[y : y + d, x : x + d] = True
    ink[y + 10 : y + 22, x + 14 : x + 18] = False
    assert run(ink, cells())[1] == {(1, 1): "[unclear mark]"}, run(ink, cells())
    # a merged cell shows its mark in every row it covers
    cs = cells()
    tall = cs[4]
    tall.end_row_offset_idx = 3
    cs = [c for c in cs if (c.start_row_offset_idx, c.start_col_offset_idx) != (2, 1)]

    def spanning(cs):
        grid = [
            [
                next(
                    (
                        c
                        for c in cs
                        if c.start_row_offset_idx <= r < c.end_row_offset_idx and c.start_col_offset_idx == k
                    ),
                    None,
                )
                for k in range(3)
            ]
            for r in range(3)
        ]
        return NS(
            data=NS(table_cells=cs, num_cols=3, num_rows=3, grid=grid),
            prov=[NS(page_no=1, bbox=Box(10, 10, 310, 100))],
        )

    ink = np.zeros((400, 1000), bool)
    draw(ink, 125, 40, "cross")
    view = View("t", 1, ["Item", "First", "Second"], [["a", "", ""], ["b", "", ""]])
    found = []
    for c in cs:
        c.model_copy = lambda update=None, _c=c: _c
    assert (
        table_marks._table(spanning(cs), view, page(), ink, [10], time.monotonic() + 5, found)
        and view.marks == {(1, 1): "[x]", (2, 1): "[x]"}
        and found == ["[x]"]
    ), (view.marks, found)
    return None


TABLES_PDF = Path(__file__).with_name("selftest-tables.pdf")
WIDE_PDF = Path(__file__).with_name("selftest-wide.pdf")
SCANNED_DPI_SCALE = 200 / 72


def _scanned(data: bytes) -> bytes:
    """The pages of a PDF as pictures without a text layer, made at run time so none is stored."""
    import pypdfium2

    source = pypdfium2.PdfDocument(data)
    images = [page.render(scale=SCANNED_DPI_SCALE).to_pil().convert("L") for page in source]
    out = io.BytesIO()
    images[0].save(out, format="PDF", save_all=True, append_images=images[1:], resolution=200)
    return out.getvalue()


def _tables(text: str) -> list[tuple[list[str], list[list[str]]]]:
    """Every Markdown table of a text: its headings and rows without blanks."""
    out = []
    rest = text
    while (found := tables.parse(rest)) is not None:
        headings = [_squeezed(h) for h in found[1]]
        out.append((headings, [[_squeezed(c) for c in r] for r in found[2]]))
        rest = found[3]
    return out


def _cells(rows: list[list[Cell]], got: list[list[str]], scanned: bool) -> list[list[str]]:
    """The expected cells of one mode; a pattern takes the cell it matches."""
    out = [[c[scanned] if isinstance(c, tuple) else c for c in r] for r in rows]
    for i, row in enumerate(out):
        for j, want in enumerate(row):
            if isinstance(want, re.Pattern):
                read = got[i][j] if i < len(got) and j < len(got[i]) else ""
                row[j] = read if want.fullmatch(read) else want.pattern
    return out


def tables_problem(result: dict[str, Any], scanned: bool) -> str | None:
    """Plan 154, 3.7: what is wrong with the answer for the table file, or None. Every table is compared
    cell by cell in document order, in the Markdown and in its chunks."""
    if result.get("status") != "success":
        return f"status {result.get('status')!r}: {result.get('errors')}"
    written = _tables(result["markdown"])
    if len(written) != len(TABLES):
        return f"the markdown holds {len(written)} tables, expected {len(TABLES)}"
    refs: list[str] = list(dict.fromkeys(c["table"] for c in result["chunks"] if c.get("table")))
    if len(refs) != len(TABLES):
        return f"the chunks name {len(refs)} tables, expected {len(TABLES)}"
    for number, ((page, headings, rows, uncertain), got, ref) in enumerate(
        zip(TABLES, written, refs, strict=True)
    ):
        where = f"table {number} (page {page})"
        expected = _cells(rows, got[1], scanned)
        headings = _cells([headings], [got[0]], scanned)[0]
        if got[0] != headings:
            return f"{where}: headings {got[0]}, expected {headings}"
        if got[1] != expected:
            wrong = [(i, g, e) for i, (g, e) in enumerate(zip(got[1], expected, strict=False)) if g != e]
            return f"{where}: {len(got[1])} rows for {len(expected)}, first difference {wrong[:2]}"
        seen: list[list[str]] = []
        for chunk in (c for c in result["chunks"] if c.get("table") == ref):
            if chunk["page_from"] != page:
                return f"{where}: a chunk says page {chunk['page_from']}"
            if bool(chunk.get("table_uncertain")) != uncertain:
                return f"{where}: a chunk says table_uncertain={chunk.get('table_uncertain')}"
            for part_headings, part_rows in _tables(chunk["text"])[:1]:
                if part_headings != headings:
                    return f"{where}: a chunk has the headings {part_headings}"
                seen.extend(r for r in part_rows if r not in seen)
        if sorted(seen) != sorted(expected if number not in (14, 15) else _unique(expected)):
            return f"{where}: the chunks hold other rows than the table"
    for chunk in result["chunks"]:
        for text in (chunk["text"], chunk["embed_text"]):
            if tables.escape_tags(text) != text:
                return f"a chunk of page {chunk['page_from']} holds a tag opener the hub would strip"
    figures = result.get("tables") or {}
    wanted = {
        "unclear": 5,
        "skipped": 1,
        "failures": 0,
        "not_split": 0,
        "unclear_pages": [13, 15, 16, 17, 18],
    }
    wrong = {k: figures.get(k) for k, v in wanted.items() if figures.get(k) != v}
    if wrong:
        return f"the table figures are {figures}, expected {wanted}"
    return None


def _unique(rows: list[list[str]]) -> list[list[str]]:
    return [r for i, r in enumerate(rows) if r not in rows[:i]]


def clean_markdown_problem(result: dict[str, Any]) -> str | None:
    """Plan 154, 3.3: a document with clear tables keeps the Markdown of Docling's own export."""
    from docling_core.types.doc import DoclingDocument

    raw = gzip.decompress(base64.b64decode(result["document_gz_b64"]))
    plain = DoclingDocument.model_validate(json.loads(raw)).export_to_markdown()
    return None if plain == result["markdown"] else "the markdown of clear tables differs from Docling's"


_PART = re.compile(
    r"^\[Table on page (\d+); rows ([\d, -]+) of (\d+)(?:; columns ([\d, -]+) of (\d+))?"
    r"(?:; part (\d+) of (\d+) of this row)?\]"
)


def _numbers(said: str) -> list[int]:
    """ "1, 4-6" as [1, 4, 5, 6]."""
    out: list[int] = []
    for run in said.split(", "):
        first, _, last = run.partition("-")
        out.extend(range(int(first), int(last or first) + 1))
    return out


def wide_problem(
    result: dict[str, Any], scanned: bool, count: Callable[[str], int] | None = None
) -> str | None:
    """Plan 154, 3.1: what is wrong with the answer for the wide tables, or None. Each piece is checked by
    the rows and columns its label names; ``count`` also checks the token budget."""
    if result.get("status") != "success":
        return f"status {result.get('status')!r}: {result.get('errors')}"
    pieces: dict[int, list[dict[str, Any]]] = {}
    for chunk in result["chunks"]:
        if count and count(chunk["embed_text"]) > WIDE_TOKENS:
            return f"a chunk of page {chunk['page_from']} has more than {WIDE_TOKENS} tokens"
        if chunk.get("table"):
            pieces.setdefault(chunk["page_from"], []).append(chunk)
    if sorted(pieces) != [1, 2, 3, 4, 5]:
        return f"tables on pages {sorted(pieces)}"

    def flags(page: int) -> set[bool]:
        return {bool(c.get("table_uncertain")) for c in pieces[page]}

    for page in (1, 3):  # lists side by side: recognised on page 1, not on page 3
        seen: set[tuple[int, int]] = set()
        marked = page == 3
        if flags(page) != {marked}:
            return f"page {page}: table_uncertain {flags(page)}"
        for chunk in pieces[page]:
            said, found = _PART.match(chunk["text"]), _tables(chunk["text"])
            if not said or not said[4] or len(found) != 1:
                return f"page {page}: a piece without its rows and columns: {chunk['text'][:80]!r}"
            rows, columns = _numbers(said[2]), _numbers(said[4])
            if (tables.NOTE_COLUMNS in chunk["text"]) != marked:
                return f"page {page}: the note about the columns is {'missing' if marked else 'there'}"
            if not marked and columns not in ([1, 2], [3, 4], [5, 6]):
                return f"page {page}: a piece mixes the lists: columns {columns}"
            want = [[WIDE_SIDE[r - 1][c - 1] for c in columns] for r in rows]
            if found[0][1] != want:
                return f"page {page}: rows {rows} columns {columns} hold {found[0][1]}"
            seen.update((r, c) for r in rows for c in columns)
        if len(seen) != len(WIDE_SIDE) * 6:
            return f"page {page}: cells are missing"
    text = "".join(c["text"] for c in pieces[2])
    for chunk in pieces[2]:
        if "|" in chunk["text"] and not _PART.match(chunk["text"]):
            return "page 2: a piece without its rows"
    if flags(2) == {False}:  # headings detected: the long one is cut, marked and written out once
        full = [c["text"] for c in pieces[2] if "full heading of column 2 of 2]" in c["text"]]
        if _squeezed("".join(t.split("\n", 1)[1] for t in full)) != WIDE_CODES:
            return "page 2: the full heading is not written out"
        if any(not _tables(c["text"])[0][0][1].endswith("…") for c in pieces[2] if "| - |" in c["text"]):
            return "page 2: a cut heading is not marked"
    elif tables.NOTE_NO_HEADINGS not in text or flags(2) != {True}:
        return "page 2: neither headings nor the note that none were detected"
    rows = [r for c in pieces[2] for _h, part in _tables(c["text"]) for r in part]
    if any(term not in rows for term in WIDE_TERMS):
        return "page 2: a row is missing"
    words: list[str] = []
    for chunk in pieces[4]:
        said, found = _PART.match(chunk["text"]), _tables(chunk["text"])
        if not said:
            return "page 4: a piece without its rows"
        for row in re.findall(r"^\| L1 \| (.*) \|$", chunk["text"], re.M):
            if not said[6]:
                return "page 4: a partial row is not labelled"
            words.extend(row.split())
    if len(words) != WIDE_WORDS or not all(WIDE_WORD.fullmatch(w) for w in words):
        return f"page 4: {len(words)} words of the long row, expected {WIDE_WORDS}"
    if not scanned and words != [f"condition{i:02d}" for i in range(1, WIDE_WORDS + 1)]:
        return "page 4: the words of the long row are out of order"
    if flags(4) != {False}:
        return "page 4: a partial row alone makes no table uncertain"
    if flags(5) != {True} or any(tables.NOTE_NO_HEADINGS not in c["text"] for c in pieces[5]):
        return "page 5: a table without detected headings is not marked"
    return None


def check_wide_tables(artifacts: Path) -> str | None:
    """Plan 154: wide tables and long rows, cut at the smallest chunk budget, text layer and OCR."""
    from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer

    from kh_convert.chunks import tokenizer_dir

    folder = tokenizer_dir(artifacts)
    tokenizer = HuggingFaceTokenizer.from_pretrained(folder, max_tokens=WIDE_TOKENS, local_files_only=True)
    data = WIDE_PDF.read_bytes()
    for name, file, scanned in (("wide text", data, False), ("wide scan", _scanned(data), True)):
        options = {**OPTIONS, "max_tokens": WIDE_TOKENS}
        result = server.run_child(
            worker.convert, (file, "application/pdf", options, str(artifacts)), MEMORY_BYTES, 630
        )
        problem = wide_problem(result, scanned, tokenizer.count_tokens)
        if problem:
            return f"{name}: {problem}"
    return None


def check_tables(artifacts: Path) -> str | None:
    """Plan 154: every value keeps its row and headings, in the text layer and by OCR."""
    from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
    from docling_core.transforms.serializer import markdown as serializer

    missing = [name for name in table_chunks.HOOKS if not hasattr(HybridChunker, name)]
    if not hasattr(serializer, "_count_header_rows"):
        missing.append("_count_header_rows")
    if missing:
        return f"docling-core no longer has {missing}"
    data = TABLES_PDF.read_bytes()
    for name, file, scanned in (("text", data, False), ("scan", _scanned(data), True)):
        options = {**OPTIONS, "max_pages": 20}
        result = server.run_child(
            worker.convert, (file, "application/pdf", options, str(artifacts)), MEMORY_BYTES, 630
        )
        V1_RESULTS[name] = result
        problem = tables_problem(result, scanned)
        if problem:
            return f"{name}: {problem}"
        stats, chunks = result["stats"], result["chunks"]
        figures = {
            "tables": name,
            "seconds": stats["seconds"],
            "peak_rss_bytes": stats["peak_rss_bytes"],
            "chunks": len(chunks),
            "chunk_chars": sum(len(c["text"]) for c in chunks),
            "largest_chunk_chars": max(len(c["text"]) for c in chunks),
        }
        print(json.dumps(figures, sort_keys=True))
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
    problem = clean_markdown_problem(result)
    if problem:
        return fail(problem)
    problem = check_broken_font(artifacts)
    if problem:
        return fail(f"broken font: {problem}")
    problem = check_symbols(artifacts)
    if problem:
        return fail(f"symbols: {problem}")
    problem = box_rules_problem() or check_tables(artifacts) or check_wide_tables(artifacts)
    if problem:
        return fail(f"tables: {problem}")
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


def main(argv: list[str]) -> int:
    artifacts = Path(os.environ.get("KHC_ARTIFACTS_PATH") or DEFAULT_ARTIFACTS_PATH)
    if argv == ["--benchmark"]:
        return benchmark(artifacts)
    if argv not in ([], ["--stages"]):
        return fail(f"unknown arguments {argv}; use --benchmark or --stages")
    code = run()
    if code != 0 or argv != ["--stages"]:
        return code
    from kh_convert import selftest_stages

    return selftest_stages.run(artifacts, V1_RESULTS.get("text"))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
