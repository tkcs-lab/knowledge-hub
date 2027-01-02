"""The evidence stage of contract v2 (plan 163, 3.5, 3.9 and 3.14).

``run(manifest, parts, settings)`` reads the original and one or two native documents, executes the registered
checks and answers with measurements only. A check module is ``kh_convert.evidence.<name>`` with a function
``check(source, document) -> list[Measurement]`` (a module that compares two readings may also take
``other=``); ``MODULES`` names the modules and the checks each one provides, so that a module that is not
installed still answers ``not_run`` with the reason ``not_installed`` for each of its checks, and a later
phase adds a module by adding a row. A measurement holds a place and numbers, never a word of the document:
``validate`` refuses anything else before the answer leaves the child.

On the wire (``EvidenceV2`` of the hub) a measurement has the status ``pass``, ``uncertain``, ``fail`` or
``not_applicable``. Inside this package a check that did not run has the status ``not_run`` and a ``reason``;
``Measurement.wire()`` writes it as ``not_applicable`` with one item that carries the reason, so the hub's
strict model accepts it and the reason is kept.
"""

from __future__ import annotations

import hashlib
import importlib
import inspect
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from kh_convert import child, frames
from kh_convert.frames import Part

MAX_ITEMS = 500  # per measurement; the hub accepts 2000 in all
MAX_NUMBERS = 20
NATIVE_BYTES = 512 * 1024 * 1024  # a native document after decompression
CHUNKS_BYTES = 128 * 1024 * 1024  # a chunk file after decompression
CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
WIRE_STATUSES = frozenset({"pass", "uncertain", "fail", "not_applicable"})
FACT_STATES = frozenset({"confirmed", "disproven", "unknown", "not_applicable"})
MAX_FACT_PAGES = 2000
MAX_FACTS = 10

# module -> the checks it provides (3.9); the order is the order of the answer
MODULES: Mapping[str, tuple[str, ...]] = {
    "tables": (
        "table_text_coverage",
        "table_header",
        "table_groups",
        "table_boundary",
        "table_alignment",
    ),
    "controls": ("control_state", "label_value"),
    "text": ("text_agreement",),
    "headings": ("heading_scope",),
    "compare": ("cross_recognition",),
    "markup_checks": (
        "table_text_coverage",
        "table_header",
        "table_groups",
        "table_boundary",
        "table_alignment",
        "control_state",
        "label_value",
        "text_agreement",
        "heading_scope",
    ),
    "derived": (
        "derived_tables",
        "derived_headings",
        "derived_unknown_header",
        "derived_coverage",
        "derived_doubt",
    ),
}
# the modules that run for a source kind, in the order of the answer
_COMMON = ("tables", "controls", "text", "headings", "compare", "derived")
MODULES_FOR: Mapping[str, tuple[str, ...]] = {
    "pdf": _COMMON,
    "raster": _COMMON,
    "markup": ("markup_checks", "compare", "derived"),
}
CONTENT_TYPES: Mapping[str, str] = {
    "application/pdf": "pdf",
    "image/png": "raster",
    "image/jpeg": "raster",
    "image/tiff": "raster",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "markup",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "markup",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "markup",
    "text/html": "markup",
}
_ZIP_KINDS = frozenset(
    k
    for k, v in CONTENT_TYPES.items()
    if v == "markup" and k.startswith("application/vnd.openxmlformats-officedocument.")
)


@dataclass(frozen=True)
class Item:
    """A finding: a reason code, the page, the box ``(left, top, right, bottom)`` in points and numbers."""

    reason: str
    page: int | None = None
    box: tuple[float, float, float, float] | None = None
    numbers: tuple[float, ...] = ()

    def wire(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "page": self.page,
            "box": [round(v, 2) for v in self.box] if self.box else None,
            "numbers": [round(float(v), 4) for v in self.numbers[:MAX_NUMBERS]],
        }


@dataclass(frozen=True)
class Measurement:
    check: str
    version: int
    status: str
    items: tuple[Item, ...] = ()
    reason: str | None = None  # of a check that did not run

    def wire(self) -> dict[str, Any]:
        if self.status == "not_run":
            items = [Item(self.reason or "not_run").wire()]
            return {"check": self.check, "version": self.version, "status": "not_applicable", "items": items}
        items = [item.wire() for item in self.items[:MAX_ITEMS]]
        if len(self.items) > MAX_ITEMS:  # said, not hidden: one item that counts the rest
            items.append(Item("items_truncated", numbers=(float(len(self.items)),)).wire())
        return {"check": self.check, "version": self.version, "status": self.status, "items": items}


def not_run(check: str, version: int, reason: str) -> Measurement:
    return Measurement(check, version, "not_run", (), reason)


def finish(check: str, version: int, items: list[Item]) -> Measurement:
    """``pass`` for no item, else ``uncertain``: a check finds doubt and never proves an error."""
    return Measurement(check, version, "uncertain" if items else "pass", tuple(items))


def validate(measurements: list[dict[str, Any]]) -> None:
    """Refuse any measurement that could carry text: only codes, pages, four numbers and numbers."""
    for m in measurements:
        if set(m) != {"check", "version", "status", "items"} or not CODE.match(str(m["check"])):
            raise ValueError("measurement")
        if m["status"] not in WIRE_STATUSES or not isinstance(m["version"], int):
            raise ValueError("status")
        for item in m["items"]:
            if set(item) != {"reason", "page", "box", "numbers"} or not CODE.match(str(item["reason"])):
                raise ValueError("item")
            if item["page"] is not None and not isinstance(item["page"], int):
                raise ValueError("page")
            box = item["box"]
            if box is not None and (len(box) != 4 or not all(isinstance(v, int | float) for v in box)):
                raise ValueError("box")
            numbers = item["numbers"]
            if len(numbers) > MAX_NUMBERS or not all(isinstance(v, int | float) for v in numbers):
                raise ValueError("numbers")


def validate_facts(facts: list[dict[str, Any]]) -> None:
    """Refuse any fact that could carry text: codes, states, pages and counts only (3.17)."""
    if len(facts) > MAX_FACTS:
        raise ValueError("facts")
    for f in facts:
        if set(f) != {"fact", "version", "state", "reason", "pages", "numbers"}:
            raise ValueError("fact")
        if (
            not CODE.match(str(f["fact"]))
            or isinstance(f["version"], bool)
            or not isinstance(f["version"], int)
        ):
            raise ValueError("fact")
        if f["state"] not in FACT_STATES or not _code_or_none(f["reason"]):
            raise ValueError("state")
        if len(f["pages"]) > MAX_FACT_PAGES or len(f["numbers"]) > MAX_NUMBERS:
            raise ValueError("size")
        if not all(isinstance(v, int | float) and not isinstance(v, bool) for v in f["numbers"]):
            raise ValueError("numbers")
        for page in f["pages"]:
            if set(page) != {"page", "state", "reason"} or page["state"] not in FACT_STATES:
                raise ValueError("page")
            if isinstance(page["page"], bool) or not isinstance(page["page"], int) or page["page"] < 1:
                raise ValueError("page")
            if not _code_or_none(page["reason"]):
                raise ValueError("reason")


def _code_or_none(value: Any) -> bool:
    return value is None or (isinstance(value, str) and bool(CODE.match(value)))


def _load(module: str) -> Any | None:
    try:
        return importlib.import_module(f"kh_convert.evidence.{module}")
    except ModuleNotFoundError as exc:
        name = exc.name or ""
        if name == f"kh_convert.evidence.{module}":
            return None
        raise


def _sniff(data: bytes) -> str:
    """The kind of the bytes alone, ``unknown`` when none fits."""
    head = data.lstrip()[:16]
    if head.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*")):
        return "raster"
    if data.startswith(b"PK\x03\x04") or _is_html(data):
        return "markup"
    return "unknown"


def _is_html(data: bytes) -> bool:
    text = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n\x0c")
    return text.startswith(b"<") and _decodes(data)


def _decodes(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            data.decode("latin-1")
        except UnicodeDecodeError:  # pragma: no cover - latin-1 decodes every byte
            return False
    return True


def source_kind(content_type: str | None, data: bytes) -> str:
    """``pdf``, ``raster`` or ``markup`` when the bytes fit the content type (or, without one, are read as
    such); ``mismatch`` when they do not; ``unknown`` when there is no content type and no kind fits."""
    if not content_type:
        return _sniff(data)
    kind = CONTENT_TYPES.get(content_type.split(";")[0].strip().lower())
    if kind is None:
        return "unknown"
    if kind == "pdf":
        return kind if data.lstrip()[:5] == b"%PDF-" else "mismatch"
    if kind == "raster":
        return kind if _sniff(data) == "raster" else "mismatch"
    if content_type.split(";")[0].strip().lower() in _ZIP_KINDS:
        return kind if data.startswith(b"PK\x03\x04") else "mismatch"
    return kind if _is_html(data) else "mismatch"


def execute(
    source: Any,
    document: Any,
    other: Any | None = None,
    derived: Any | None = None,
    only: frozenset[str] | None = None,
    kind: str = "pdf",
) -> list[Measurement]:
    """Every registered check, in order. A module that is not installed gives ``not_run`` for its checks;
    a module that fails gives ``fail`` for each of its checks, with the reason ``check_error``.

    ``derived`` (the Markdown and the chunks) goes to a module that takes it; a module that takes
    ``findings`` gets the measurements of the modules before it. ``only`` names the modules to run; the
    others are left out of the answer."""
    out: list[Measurement] = []
    for name in MODULES_FOR[kind]:
        checks = MODULES[name]
        if only is not None and name not in only:
            continue
        module = _load(name)
        if module is None:
            out += [not_run(check, 0, "not_installed") for check in checks]
            continue
        if kind not in getattr(module, "KINDS", ("pdf",)):
            out += [not_run(check, 0, "source_kind_unsupported") for check in checks]
            continue
        function = module.check
        wanted = inspect.signature(function).parameters
        kwargs: dict[str, Any] = {"other": other} if "other" in wanted else {}
        if "derived" in wanted:
            kwargs["derived"] = derived
        if "findings" in wanted:
            kwargs["findings"] = list(out)
        try:
            shown = None if kind == "markup" and name == "derived" else source  # it has no pages
            out += list(function(shown, document, **kwargs))
        except MemoryError:
            raise
        except Exception:  # noqa: BLE001 - the text of a failure never leaves the child; the code does
            out += [Measurement(check, 0, "fail", (Item("check_error"),)) for check in checks]
    return out


def _document(data: bytes) -> Any:
    from docling_core.types.doc import DoclingDocument

    try:
        return DoclingDocument.model_validate_json(frames.gunzip(data, NATIVE_BYTES))
    except (ValueError, frames.FrameError) as exc:
        raise child.StageFailure("document_invalid") from exc


def _derived(manifest: Mapping[str, Any], parts: Mapping[str, bytes]) -> tuple[Any | None, dict[str, str]]:
    """The stored derivation of the parts ``markdown`` (UTF-8) and ``chunks`` (gzip, canonical JSON), with
    the SHA-256 of both as the hub holds them; ``(None, {})`` when a part is missing."""
    markdown, chunks = parts.get("markdown"), parts.get("chunks")
    if markdown is None or chunks is None:
        return None, {}
    from kh_convert.evidence.derived import Derived

    try:
        raw = frames.gunzip(chunks, CHUNKS_BYTES)
        value = json.loads(raw)
        text = markdown.decode("utf-8")
    except (ValueError, frames.FrameError, RecursionError) as exc:
        raise child.StageFailure("document_invalid") from exc
    if not isinstance(value, list) or not all(isinstance(c, dict) for c in value):
        raise child.StageFailure("document_invalid")
    budget = manifest.get("token_budget")
    if not isinstance(budget, int) or isinstance(budget, bool) or budget < 1:
        budget = None
    shas = {
        "markdown_sha256": hashlib.sha256(markdown).hexdigest(),
        "chunks_sha256": hashlib.sha256(raw).hexdigest(),
    }
    return Derived(text, value, budget), shas


def _base_checks(kind: str) -> list[str]:
    return [check for name in MODULES_FOR[kind] if name != "derived" for check in MODULES[name]]


def _answer(
    measurements: list[dict[str, Any]], shas: dict[str, str], facts: list[dict[str, Any]] | None = None
) -> tuple[dict[str, Any], list[Part]]:
    try:
        validate(measurements)
        if facts is not None:
            validate_facts(facts)
    except ValueError as exc:
        raise child.StageFailure("internal") from exc
    answer: dict[str, Any] = {"measurements": measurements, **shas}
    if facts is not None:
        answer["facts"] = facts
    return answer, []


def _no_source(
    kind: str, code: str, document: Any, derived: Any | None, shas: dict[str, str]
) -> tuple[dict[str, Any], list[Part]]:
    """Every base check of ``kind`` is not run for ``code``; the derived checks read the recognized document,
    not the original, and still run."""
    measurements = [not_run(check, 0, code).wire() for check in _base_checks(kind)]
    measurements += [m.wire() for m in execute(None, document, None, derived, frozenset({"derived"}), kind)]
    from kh_convert.evidence import facts

    return _answer(measurements, shas, [f.wire() for f in facts.unbuilt(kind, code)])


def _run_kind(
    kind: str, original: bytes, content_type: str | None, document: Any, settings: Any
) -> Any:
    """The source of ``kind`` for the original; raises ``SourceError``, or ``ModuleNotFoundError`` when the
    module of a kind is not installed."""
    from kh_convert.evidence.source import Source

    if kind == "pdf":
        return Source(original)
    if kind == "raster":
        from kh_convert.evidence.raster import RasterSource

        sizes = {int(n): (float(p.size.width), float(p.size.height)) for n, p in document.pages.items()}
        return RasterSource(original, sizes, settings)
    from kh_convert.evidence.markup import MarkupSource  # added by its own phase

    return MarkupSource(original, content_type or "")


def run(
    manifest: dict[str, Any], parts: Mapping[str, bytes], settings: Any
) -> tuple[dict[str, Any], list[Part]]:
    """The stage: ``original`` (a PDF, a picture or a Word, PowerPoint, Excel or HTML file), ``native0`` and
    optionally ``native1`` (gzip), answered with ``{"measurements": [...]}`` and no part. The manifest may
    name the ``content_type`` of the original and the ``reading`` (how it was made) and the ``token_budget``.
    The parts ``markdown`` and ``chunks`` are for the derived checks; when both are there the answer also
    holds their SHA-256 (``markdown_sha256``, ``chunks_sha256``). Without them the derived checks are
    ``not_run``."""
    from kh_convert.evidence.source import SourceError

    original, native0 = parts.get("original"), parts.get("native0")
    if original is None or native0 is None:
        raise child.StageFailure("document_invalid")
    document = _document(native0)
    other = _document(parts["native1"]) if parts.get("native1") else None
    derived, shas = _derived(manifest, parts)
    content_type = manifest.get("content_type")
    content_type = content_type if isinstance(content_type, str) else None
    kind = source_kind(content_type, original)
    if kind == "mismatch":
        claimed = CONTENT_TYPES.get((content_type or "").split(";")[0].strip().lower(), "pdf")
        return _no_source(claimed, "source_mismatch", document, derived, shas)
    if kind == "unknown":
        return _no_source("pdf", "source_unknown", document, derived, shas)
    try:
        source = _run_kind(kind, original, content_type, document, settings)
    except ModuleNotFoundError as exc:
        if not (exc.name or "").startswith("kh_convert.evidence."):
            raise
        return _no_source(kind, "not_installed", document, derived, shas)
    except SourceError as exc:
        if exc.code == "password":
            raise child.StageFailure("document_password") from exc
        if exc.code in ("source_unreadable", "source_too_large"):
            return _no_source(kind, exc.code, document, derived, shas)
        if exc.code == "not_a_pdf":  # cannot follow ``source_kind``; a PDF that fails its own check
            return _no_source(kind, "source_mismatch", document, derived, shas)
        raise child.StageFailure("document_invalid") from exc
    source.cache["settings"] = settings  # the OCR command of ``text_agreement``
    if content_type is not None:
        source.cache["content_type"] = content_type
    if isinstance(manifest.get("reading"), Mapping):
        source.cache["reading"] = dict(manifest["reading"])
    try:
        done = execute(source, document, other, derived, kind=kind)
        measurements = [m.wire() for m in done]
        stated = _facts(source, document, done)
    finally:
        source.close()
    return _answer(measurements, shas, stated)


def _facts(source: Any, document: Any, done: list[Measurement]) -> list[dict[str, Any]]:
    """The source facts of 3.17; they change no measurement, and a reader that fails gives ``unknown``."""
    from kh_convert.evidence import facts

    try:
        return [f.wire() for f in facts.facts(source, document, done)]
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - the text of a failure never leaves the child; the code does
        return [f.wire() for f in facts.failed()]
