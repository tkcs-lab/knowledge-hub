"""The conversion child: Docling with the options of plan 111, 3.8, answering contract v1 (3.7).

This module runs in a fresh ``spawn`` child per conversion. Docling is imported only inside ``convert``,
so the server and the unit tests import this module without Docling installed.
"""

from __future__ import annotations

import base64
import gzip
import io
import json
import os
import re
import resource
import time
from collections.abc import Callable
from typing import Any

CONTRACT = 1
MAX_MESSAGE = 500

# The processed content types (the hub's PROCESSED_TYPES) and the file name Docling detects them by.
EXTENSIONS: dict[str, str] = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "text/html": ".html",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/tiff": ".tiff",
}


# Limits on the decompressed members of an Office archive (DOCX, PPTX, XLSX), set explicitly so Docling
# checks them again after the hub's own check; never looser than the hub's (processing/formats.py).
ARCHIVE_LIMITS: dict[str, int] = {
    "max_member_count": 10_000,
    "max_file_bytes": 128 * 1024 * 1024,
    "max_total_bytes": 512 * 1024 * 1024,
}
# No backend fetches anything: the network `convert` also holds the hub, and a local file is not the
# original's. The HTML backend neither fetches images nor renders the page in a browser.
NO_FETCH: dict[str, bool] = {"enable_remote_fetch": False, "enable_local_fetch": False}


def backend_option_values() -> dict[str, dict[str, Any]]:
    """The keyword arguments of the Docling backend options of each declarative format."""
    return {
        "html": {**NO_FETCH, "fetch_images": False, "render_page": False},
        "docx": {**NO_FETCH, **ARCHIVE_LIMITS},
        "pptx": {**NO_FETCH, **ARCHIVE_LIMITS},
        "xlsx": {**NO_FETCH, **ARCHIVE_LIMITS},
    }


# The types whose pictures are described (plan 130, 3.3): PDF, PowerPoint and the raster image formats.
DESCRIBED_TYPES = frozenset(
    {
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "image/png",
        "image/jpeg",
        "image/tiff",
    }
)
IMAGES_SCALE = 2.0


_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def text_chars(markdown: str) -> int:
    """Characters of extracted text: the Markdown without comments (image markers) and whitespace."""
    return sum(1 for ch in _COMMENT.sub("", markdown) if not ch.isspace())


def message(text: object) -> str:
    return str(text)[:MAX_MESSAGE]


def failure(category: str, text: str, seconds: float = 0.0, peak_rss_bytes: int = 0) -> dict[str, Any]:
    """A complete contract v1 answer for a conversion that produced nothing."""
    return {
        "contract": CONTRACT,
        "status": "failure",
        "errors": [{"category": category, "message": message(text)}],
        "pages": {"count": 0, "without_text": [], "ocr": [], "ocr_replaced": []},
        "stats": {
            "chars": 0,
            "tables": 0,
            "pictures": 0,
            "table_errors": 0,
            "seconds": round(max(seconds, 0.0), 3),
            "peak_rss_bytes": max(int(peak_rss_bytes), 0),
        },
        "markdown": "",
        "document_gz_b64": "",
        "chunks": [],
    }


def own_peak_rss_bytes() -> int:
    # ru_maxrss is in KiB on Linux.
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024


def _enum_value(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def categorize(error: Any) -> str:
    """The contract category of one Docling ErrorItem."""
    text = str(getattr(error, "error_message", "")).lower()
    module = str(getattr(error, "module_name", "")).lower()
    category = _enum_value(getattr(error, "category", ""))
    component = _enum_value(getattr(error, "component_type", ""))
    if category == "timeout" or "timeout" in text:
        return "timeout"
    if "password" in text or "encrypt" in text:
        return "password_protected"
    if "max_num_pages" in text:
        return "too_many_pages"
    if "not allowed" in text or (component == "user_input" and category == "policy"):
        return "unsupported"
    if "table" in module:
        return "table"
    if getattr(error, "page_no", None) is not None:
        return "page"
    if component in ("document_backend", "user_input") or category == "backend_failure":
        return "corrupt"
    return "other"


def _page_numbers(
    result: Any, document: Any
) -> tuple[int, list[int], list[int], list[dict[str, int]]]:
    """Page count, pages without text, pages where OCR produced text, and pages whose text layer was replaced.

    The replaced pages are those Docling flagged as having a broken text layer (plan 142, 3.3), each as
    ``{page, chars_before, chars_after}``: the characters of the dropped layer, which the backend counted,
    and the non-whitespace characters of the OCR cells that took its place.
    """
    numbers = sorted(int(n) for n in (getattr(document, "pages", None) or {}))
    count = len(numbers) or int(getattr(getattr(result, "input", None), "page_count", 0) or 0)
    with_text: set[int] = set()
    for item, _level in document.iterate_items():
        data = getattr(item, "data", None)  # a table holds its text in its cells
        cells = getattr(data, "table_cells", None) or []
        if getattr(item, "text", None) or any(str(c.text).strip() for c in cells):
            for prov in getattr(item, "prov", None) or []:
                with_text.add(int(prov.page_no))
    backend = getattr(getattr(result, "input", None), "_backend", None)
    before = getattr(backend, "broken_chars", None) or {}
    ocr: set[int] = set()
    replaced: dict[int, dict[str, int]] = {}
    for page in getattr(result, "pages", None) or []:
        number = int(page.page_no)  # Page.page_no starts at 1, like the provenance
        elements = getattr(getattr(page, "assembled", None), "elements", None) or []
        cells = {id(c): c for el in elements for c in el.cluster.cells if getattr(c, "from_ocr", False)}
        if cells:
            ocr.add(number)
        if getattr(page, "_broken_text_layer", False):
            after = sum(len("".join(str(c.text).split())) for c in cells.values())
            replaced[number] = {
                "page": number,
                "chars_before": int(before.get(number, 0)),
                "chars_after": after,
            }
    without_text = [n for n in numbers if n not in with_text]
    return count, without_text, sorted(ocr), [replaced[n] for n in sorted(replaced)]


def _status(result: Any) -> str:
    status = _enum_value(getattr(result, "status", ""))
    if status in ("success", "partial_success"):
        return status
    return "failure"


def _document_json(document: Any) -> str:
    raw = json.dumps(document.export_to_dict(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(gzip.compress(raw, mtime=0)).decode("ascii")


def convert(
    data: bytes,
    content_type: str,
    options: dict[str, Any],
    artifacts_path: str,
    emit: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Convert one original. Runs in the child process; the parent enforces time and memory.

    With ``options["describe"]`` (and ``emit``) the native answer is sent through ``emit`` first, then the
    pictures are described and the answer with the AI chunks is returned (plan 130, 3.3).
    """
    started = time.monotonic()
    extension = EXTENSIONS.get(content_type)
    if extension is None:
        return failure("unsupported", "the content type is not supported")

    from docling.datamodel.backend_options import (
        HTMLBackendOptions,
        MsExcelBackendOptions,
        MsPowerpointBackendOptions,
        MsWordBackendOptions,
    )
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TesseractCliOcrOptions
    from docling.document_converter import (
        DocumentConverter,
        ExcelFormatOption,
        HTMLFormatOption,
        ImageFormatOption,
        PdfFormatOption,
        PowerpointFormatOption,
        WordFormatOption,
    )
    from docling_core.types.doc import PictureItem, TableItem
    from docling_core.types.io import DocumentStream

    from kh_convert import table_chunks, table_marks
    from kh_convert.chunks import chunk_document
    from kh_convert.pdf_backend import configured

    timeout = int(options["timeout"])
    describing = bool(options.get("describe")) and content_type in DESCRIBED_TYPES and emit is not None
    picture_options: dict[str, Any] = {"generate_picture_images": False}
    if describing:  # only then are picture images made; otherwise the output is exactly as before
        picture_options = {"generate_picture_images": True, "images_scale": IMAGES_SCALE}
    pdf_options = PdfPipelineOptions(
        do_ocr=True,
        ocr_options=TesseractCliOcrOptions(
            lang=str(options["ocr_lang"]).split("+"), replace_broken_text_layer=True
        ),
        do_table_structure=True,
        document_timeout=timeout,
        artifacts_path=artifacts_path,
        enable_remote_services=False,
        allow_external_plugins=False,
        generate_page_images=False,
        **picture_options,
    )
    backend = backend_option_values()
    converter = DocumentConverter(
        allowed_formats=[
            InputFormat.PDF,
            InputFormat.IMAGE,
            InputFormat.DOCX,
            InputFormat.PPTX,
            InputFormat.XLSX,
            InputFormat.HTML,
        ],
        format_options={
            InputFormat.PDF: PdfFormatOption(
                pipeline_options=pdf_options, backend=configured(bool(options.get("repair", True)))
            ),
            InputFormat.IMAGE: ImageFormatOption(pipeline_options=pdf_options),
            InputFormat.HTML: HTMLFormatOption(backend_options=HTMLBackendOptions(**backend["html"])),
            InputFormat.DOCX: WordFormatOption(backend_options=MsWordBackendOptions(**backend["docx"])),
            InputFormat.PPTX: PowerpointFormatOption(
                backend_options=MsPowerpointBackendOptions(**backend["pptx"])
            ),
            InputFormat.XLSX: ExcelFormatOption(backend_options=MsExcelBackendOptions(**backend["xlsx"])),
        },
    )
    source = DocumentStream(name=f"original{extension}", stream=io.BytesIO(data))
    result = converter.convert(source, raises_on_error=False, max_num_pages=int(options["max_pages"]))

    errors = [{"category": categorize(e), "message": message(e.error_message)} for e in result.errors]
    status = _status(result)
    document = getattr(result, "document", None)
    if status == "failure" or document is None:
        answer = failure("other", "conversion failed")
        answer["errors"] = errors[:50] or answer["errors"]
        answer["stats"]["seconds"] = round(time.monotonic() - started, 3)
        answer["stats"]["peak_rss_bytes"] = own_peak_rss_bytes()
        return answer

    views = table_chunks.build_views(document, content_type)
    marks = table_marks.read_marks(data, document, views) if content_type == "application/pdf" else {}
    markdown = table_chunks.export_markdown(document, views)
    count, without_text, ocr, replaced = _page_numbers(result, document)
    tables = sum(1 for item, _ in document.iterate_items() if isinstance(item, TableItem))
    pictures = sum(1 for item, _ in document.iterate_items() if isinstance(item, PictureItem))
    table_errors = sum(1 for e in errors if e["category"] == "table")
    chunks = chunk_document(document, artifacts_path, int(options["max_tokens"]), views)
    # picture images serve the description only; the stored document never holds them
    images = [
        (item, item.image)
        for item, _ in document.iterate_items()
        if describing and isinstance(item, PictureItem)
    ]
    for item, _image in images:
        item.image = None
    native_json = _document_json(document)
    for item, image in images:
        item.image = image
    answer = {
        "contract": CONTRACT,
        "status": status,
        "errors": errors[:50],
        "pages": {"count": count, "without_text": without_text, "ocr": ocr, "ocr_replaced": replaced},
        "stats": {
            "chars": text_chars(markdown),
            "tables": tables,
            "pictures": pictures,
            "table_errors": table_errors,
            "seconds": round(time.monotonic() - started, 3),
            "peak_rss_bytes": own_peak_rss_bytes(),
        },
        "markdown": markdown,
        "document_gz_b64": native_json,
        "chunks": chunks,
    }
    answer["stats"].update(_document_chars(document))
    repair = _text_repair(result)
    if repair:
        answer["text_repair"] = repair
    figures = table_chunks.figures(views, marks)
    if figures:
        answer["tables"] = figures
    if not describing:
        return answer
    return _described(answer, document, chunks, emit, views)  # type: ignore[arg-type]


_UNREADABLE = re.compile("[\ufffd\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")


def _text_repair(result: Any) -> dict[str, Any] | None:
    """The repairs of a PDF backend; None when it counted nothing."""
    backend = getattr(getattr(result, "input", None), "_backend", None)
    counts = dict(getattr(backend, "repairs", None) or {})
    if not any(counts.values()):
        return None
    return {**counts, "pages": sorted(backend.repaired_pages)[:10000]}


def _document_chars(document: Any) -> dict[str, int]:
    """Unreadable characters of the Docling document's texts and table cells; zero counts are left out."""
    replacement = private = 0
    for item, _level in document.iterate_items():
        cells = getattr(getattr(item, "data", None), "table_cells", None) or []
        for text in [getattr(item, "text", None), *(c.text for c in cells)]:
            for ch in _UNREADABLE.findall(text or ""):
                if ch == "\ufffd":
                    replacement += 1
                else:
                    private += 1
    found = {"document_replacement_chars": replacement, "document_private_use_chars": private}
    return {key: value for key, value in found.items() if value}


def _described(
    native: dict[str, Any],
    document: Any,
    chunks: list[dict[str, Any]],
    emit: Callable[[dict[str, Any]], None],
    views: dict[str, Any],
) -> dict[str, Any]:
    """Steps 2 to 5 of 3.3 after the native answer went to the parent; native text and stats are kept."""
    from kh_convert import describe, table_chunks
    from kh_convert.settings import load_describe

    settings = load_describe(os.environ)
    if settings is None:
        return native
    emit(native)
    result = describe.describe_document(
        document, chunks, settings, export=lambda d: table_chunks.export_markdown(d, views)
    )
    answer = {**native, "chunks": result.chunks, "enrichment": result.enrichment}
    if result.markdown is not None:
        answer["markdown"] = result.markdown
        answer["document_gz_b64"] = _document_json(document)
    return answer
