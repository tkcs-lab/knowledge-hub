"""The recognition stage of the stage contract v2 (plan 163, 3.5 and 3.6).

``run`` takes the original and the name of a profile, resolves the profile for the content type, builds the
format options of Docling from ``Resolved`` and converts with upstream classes only: no PDF backend of ours,
no repair of text or tables. It answers with the part ``native`` (the canonical JSON of the DoclingDocument,
gzip with a zero time stamp) and a manifest with the outcome of every page.

Two pipelines send nothing and one sends pages:

- ``standard`` and ``simple`` never open a connection: ``enable_remote_services`` is set false here, and the
  backends of the declarative formats are held to no remote and no local fetch.
- ``vlm`` sends page images to one route, the approved route of the security policy, with the token of
  ``StageSettings.gate_token_file``. The route and the token come from nowhere else (not from the profile, not
  from the manifest). ``enable_remote_services`` is set here, only after both are found, so a refused route
  never builds a converter. The request timeout is set explicitly.

Nothing that Docling wrote about a document leaves the child: the manifest holds fixed codes and numbers,
never an error text. Docling is imported inside the functions that run it.
"""

from __future__ import annotations

import dataclasses
import gzip
import hashlib
import io
import json
import re
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kh_convert import __version__, child
from kh_convert.frames import Part
from kh_convert.profiles.inventory import Inventory, load_manifest
from kh_convert.profiles.model import ProfileError, Resolved
from kh_convert.profiles.resolve import TESSERACT_KINDS, resolve
from kh_convert.profiles.security import SecurityPolicy, load_policy
from kh_convert.stages import StageSettings

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXTENSIONS: Mapping[str, str] = {
    "application/pdf": ".pdf",
    DOCX: ".docx",
    PPTX: ".pptx",
    XLSX: ".xlsx",
    "text/html": ".html",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/tiff": ".tiff",
}
IMAGES = frozenset({"image/png", "image/jpeg", "image/tiff"})

REQUEST_TIMEOUT_KEY = "vlm_options.model_spec.api_overrides.api.timeout"
REQUEST_CONCURRENCY_KEY = "vlm_options.model_spec.api_overrides.api.concurrency"
DEFAULT_REQUEST_TIMEOUT = 180.0  # the preset's value when neither the profile nor deployment.yaml set one
DEFAULT_CONCURRENCY = 1

OCR_VERSION_SECONDS = 10
# the fixed code of a recognition whose configuration is not the one the hub resolved (the hub retries,
# and its retry resolves again): a changed route model, OCR engine, model inventory or policy meanwhile
CONFIGURATION_CHANGED = "configuration_changed"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
# the manifest key of the gate's configuration hash the hub approved, and the page header that carries it to
# the gate (the gate's upstream.CONFIGURATION_HEADER; fix-9 G)
APPROVED_HASH_KEY = "approved_configuration_hash"
CONFIGURATION_HEADER = "X-KH-Configuration-Hash"

# the codes of one page (the closed set of the hub's PageOutcome and the converter's fixed codes)
PAGE_INFERENCE = "page_inference_error"
PAGE_TRUNCATED = "page_truncated"
PAGE_REPETITION = "page_repetition"
PAGE_WITHOUT_TEXT = "page_without_text"
PAGE_FAILED = "page_failed"
NO_REFERENCE = "no_reference"

# the stop reasons of a model answer that is complete: the page was read to its end
_COMPLETE = frozenset({"stop_sequence", "end_of_sequence", "unspecified"})
_PAGE_OF_STOP: Mapping[str, tuple[str, str]] = {
    "inference_error": ("model_error", PAGE_INFERENCE),
    "length": ("limit", PAGE_TRUNCATED),
    "repetition": ("repetition", PAGE_REPETITION),
    "content_filter": ("model_error", PAGE_INFERENCE),
}


@dataclass(frozen=True)
class Page:
    """What the manifest says about one page: its outcome and a fixed code."""

    number: int
    outcome: str
    code: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"page": self.number, "outcome": self.outcome, "code": self.code}


# --- the run ------------------------------------------------------------------------------------------


def run(
    manifest: dict[str, Any], parts: Mapping[str, bytes], settings: StageSettings
) -> tuple[dict[str, Any], list[Part]]:
    """Recognize one original; ``(manifest, [Part("native", gzip)])`` or ``child.StageFailure(code)``."""
    original = parts.get("original")
    content_type = manifest.get("content_type")
    name = manifest.get("profile")
    if not isinstance(original, bytes) or not original:
        raise child.StageFailure("document_invalid")
    if not isinstance(content_type, str) or content_type not in EXTENSIONS or not isinstance(name, str):
        raise child.StageFailure("recognition_failed")
    _verify_original(original, manifest.get("original_sha256"))

    policy = _policy(settings)
    resolved = _resolve(name, content_type, manifest.get("profiles"), policy, settings)
    _same_configuration(resolved, manifest.get("recognition_input_sha256"))
    route = _route(resolved, policy, settings)  # a refused route stops here, before anything is built
    approved = manifest.get(APPROVED_HASH_KEY)
    if approved is not None:
        if not isinstance(approved, str) or not _HEX64.match(approved):
            raise child.StageFailure("recognition_failed")
        if route is not None:
            route = dataclasses.replace(route, configuration_hash=approved)

    result = _convert(original, resolved, policy, settings, route)
    return _answer(result, resolved, policy)


def _verify_original(original: bytes, expected: Any) -> None:
    """The frame already checked the hash of the part; a hash that the manifest names must agree too."""
    if expected is None:
        return
    if not isinstance(expected, str) or hashlib.sha256(original).hexdigest() != expected:
        raise child.StageFailure("document_invalid")


def recognition_input_sha256(recognition_input: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of a recognition input: sorted keys, no spaces, UTF-8 (the hub's
    ``fingerprints.canonical`` of the ``recognition_input`` that ``/v2/resolve`` answered with)."""
    text = json.dumps(
        recognition_input, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _same_configuration(resolved: Resolved, expected: Any) -> None:
    """A hub that names the hash of the recognition input it resolved gets a recognition of exactly that
    input or none: the route's model, the OCR version or the policy may have changed since its resolve, and
    a page must not go to another model than the one its fingerprint names. Checked before anything is
    built."""
    if expected is None:
        return
    if not isinstance(expected, str) or not _HEX64.match(expected):
        raise child.StageFailure("recognition_failed")
    if recognition_input_sha256(resolved.recognition_input) != expected:
        raise child.StageFailure(CONFIGURATION_CHANGED)


def ocr_version(settings: StageSettings) -> str | None:
    """The version of the OCR engine as the converter reads it (an input of the recognition fingerprint).

    ``/v2/resolve`` and ``recognize`` both read it here, so the input that the hub hashes and the one a
    recognition runs under are the same."""
    command = settings.tesseract_cmd or "tesseract"
    if shutil.which(command) is None:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - the command is the administrator's setting
            [command, "--version"], capture_output=True, text=True, timeout=OCR_VERSION_SECONDS, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = (done.stdout or done.stderr).splitlines()  # older releases print --version to stderr
    words = lines[0].split() if lines else []
    return words[1] if len(words) >= 2 else None


def _policy(settings: StageSettings) -> SecurityPolicy:
    try:
        return load_policy(Path(settings.security_file) if settings.security_file else None)
    except ValueError:
        raise child.StageFailure("recognition_failed") from None


def _inventory(settings: StageSettings) -> Inventory:
    """The models of this converter: the manifest that the image keeps in the artifacts folder (the build
    copies ``convert/models.json`` there; the service verified every file against it at start). A folder
    without one (a test, a development run) has an empty inventory: a profile that needs a model then fails
    to resolve, and a profile that needs none still runs."""
    manifest = Path(settings.artifacts_path) / "models.json"
    try:
        return Inventory(load_manifest(manifest)) if manifest.is_file() else Inventory(())
    except (ProfileError, OSError):
        raise child.StageFailure("recognition_failed") from None


def _resolve(
    name: str, content_type: str, profiles: Any, policy: SecurityPolicy, settings: StageSettings
) -> Resolved:
    book = profiles if isinstance(profiles, dict) else None
    try:
        return resolve(
            name,
            content_type,
            book,
            policy=policy,
            inventory=_inventory(settings),
            ocr_version=ocr_version(settings),
        )
    except ProfileError:
        # the profile's own code, as /v2/resolve answers it; recognition_failed is for the conversion
        raise child.StageFailure("profile_invalid") from None


@dataclass(frozen=True)
class Route:
    """The one place pages may go: the approved address and the token. Never printed, never stored."""

    url: str
    token: str
    model: str | None = None  # the route's model name (SecurityPolicy.gate_model)
    # the gate's configuration hash the hub approved for this run: every page names it, and the gate refuses
    # a page when its own hash differs (fix-9 G), so a run never outlives a real configuration change
    configuration_hash: str | None = None

    def __repr__(self) -> str:
        return "Route(url=<policy>, token=<redacted>)"


def _route(resolved: Resolved, policy: SecurityPolicy, settings: StageSettings) -> Route | None:
    """The route of a profile that sends pages, from the security policy and the token file only."""
    if not resolved.sends_pages:
        return None
    if not policy.allows_sends_pages or policy.gate_route is None or not settings.gate_token_file:
        raise child.StageFailure("recognition_failed")
    try:
        token = Path(settings.gate_token_file).read_text(encoding="utf-8").strip()
    except OSError:
        raise child.StageFailure("recognition_failed") from None
    if not token:
        raise child.StageFailure("recognition_failed")
    return Route(policy.gate_route, token, policy.gate_model)


# --- the options of Docling ---------------------------------------------------------------------------


def _update(model: Any, **values: Any) -> Any:
    """A copy of an option model with those of ``values`` that the model has."""
    fields = type(model).model_fields
    return model.model_copy(update={k: v for k, v in values.items() if k in fields})


def _document_timeout(resolved: Resolved, policy: SecurityPolicy) -> float:
    asked = resolved.operational.get("document_timeout")
    ceiling = policy.ceilings.document_timeout
    return float(min(asked, ceiling)) if asked else float(ceiling)


def _request_timeout(resolved: Resolved, policy: SecurityPolicy) -> float:
    asked = resolved.operational.get(REQUEST_TIMEOUT_KEY)
    return float(min(asked or DEFAULT_REQUEST_TIMEOUT, policy.ceilings.document_timeout))


def pipeline_options(
    resolved: Resolved, policy: SecurityPolicy, settings: StageSettings, route: Route | None
) -> Any:
    """The pipeline options of ``Resolved`` with what only this module sets: no remote services unless
    ``route`` is given, no external plugins, the artifacts folder and the document timeout."""
    options = resolved.options.pipeline
    options = _update(
        options,
        enable_remote_services=False,
        allow_external_plugins=False,
        artifacts_path=settings.artifacts_path,
        document_timeout=_document_timeout(resolved, policy),
    )
    options = _with_tessdata(options, settings)
    if route is None:
        return options
    engine = options.vlm_options.engine_options
    update: dict[str, Any] = {
        "url": route.url,
        "headers": {"Authorization": f"Bearer {route.token}"}
        | ({CONFIGURATION_HEADER: route.configuration_hash} if route.configuration_hash else {}),
        "timeout": _request_timeout(resolved, policy),
        "concurrency": int(resolved.operational.get(REQUEST_CONCURRENCY_KEY) or DEFAULT_CONCURRENCY),
    }
    if route.model is not None:
        update["params"] = _route_params(options.vlm_options, engine, route.model)
    engine = engine.model_copy(update=update)
    vlm = options.vlm_options.model_copy(update={"engine_options": engine})
    return options.model_copy(update={"vlm_options": vlm, "enable_remote_services": True})


def _with_tessdata(options: Any, settings: StageSettings) -> Any:
    """``options`` with the recognition OCR data folder of the settings as ``ocr_options.path`` (Tesseract).

    The recognition fingerprint names the pinned system data of ``profiles.ocr_data``, so Tesseract reads
    that folder, not its own default and not the tessdata_best of the evidence OCR. Docling 2.159.2: ``path``
    becomes ``--tessdata-dir`` of the OCR call; its orientation call names no folder and stays on the
    system's ``osd`` data, which the fingerprint does not cover.
    """
    ocr = getattr(options, "ocr_options", None)
    if not settings.ocr_data_path or ocr is None or "path" not in type(ocr).model_fields:
        return options
    if getattr(ocr, "kind", None) not in TESSERACT_KINDS:
        return options
    return options.model_copy(update={"ocr_options": ocr.model_copy(update={"path": settings.ocr_data_path})})


def _route_params(vlm_options: Any, engine: Any, model: str) -> dict[str, Any]:
    """The request parameters of a page to the route: those Docling would send, with the route's model name.

    Docling sends the preset's ``default_repo_id`` as ``model`` unless the engine's own ``params`` are set,
    and those replace the preset's API parameters as a whole; so the preset's are copied first, then the
    profile's, then the route's model name over both (p32b)."""
    spec = getattr(vlm_options, "model_spec", None)
    base = dict(spec.get_api_params(engine.engine_type)) if spec is not None else {}
    return {**base, **dict(engine.params or {}), "model": model}


def backend_options(resolved: Resolved, content_type: str, policy: SecurityPolicy) -> Any:
    """The backend options of ``Resolved`` (upstream defaults when the profile wrote none), held to no
    fetch of any kind: a remote image, an external relation or a link is never followed."""
    from docling.datamodel import backend_options as bo

    kinds: Mapping[str, type] = {
        "application/pdf": bo.PdfBackendOptions,
        DOCX: bo.MsWordBackendOptions,
        PPTX: bo.MsPowerpointBackendOptions,
        XLSX: bo.MsExcelBackendOptions,
        "text/html": bo.HTMLBackendOptions,
    }
    options = resolved.options.backend
    if options is None:
        cls = kinds.get(content_type)
        if cls is None:
            return None
        options = cls()
    ceilings = policy.ceilings
    return _update(
        options,
        enable_remote_fetch=False,
        enable_local_fetch=False,
        fetch_images=False,
        render_page=False,
        max_total_bytes=ceilings.archive_bytes,
        max_file_bytes=ceilings.archive_bytes,
        max_member_count=ceilings.archive_members,
        max_image_pixels=min(
            getattr(options, "max_image_pixels", ceilings.max_image_pixels), ceilings.max_image_pixels
        ),
    )


def format_options(
    resolved: Resolved, policy: SecurityPolicy, settings: StageSettings, route: Route | None
) -> dict[Any, Any]:
    """``{InputFormat: FormatOption}`` for the content type of ``resolved``; upstream classes only."""
    from docling.datamodel.base_models import InputFormat
    from docling.document_converter import (
        ExcelFormatOption,
        HTMLFormatOption,
        ImageFormatOption,
        PdfFormatOption,
        PowerpointFormatOption,
        WordFormatOption,
    )
    from docling.pipeline.standard_pdf_pipeline import StandardPdfPipeline
    from docling.pipeline.vlm_pipeline import VlmPipeline

    content_type = resolved.content_type
    options = pipeline_options(resolved, policy, settings, route)
    backend = backend_options(resolved, content_type, policy)
    cls = VlmPipeline if resolved.pipeline == "vlm" else StandardPdfPipeline
    if content_type == "application/pdf":
        return {
            InputFormat.PDF: PdfFormatOption(
                pipeline_cls=cls, pipeline_options=options, backend_options=backend
            )
        }
    if content_type in IMAGES:
        return {InputFormat.IMAGE: ImageFormatOption(pipeline_cls=cls, pipeline_options=options)}
    simple: Mapping[str, tuple[Any, Any]] = {
        DOCX: (InputFormat.DOCX, WordFormatOption),
        PPTX: (InputFormat.PPTX, PowerpointFormatOption),
        XLSX: (InputFormat.XLSX, ExcelFormatOption),
        "text/html": (InputFormat.HTML, HTMLFormatOption),
    }
    fmt, option_cls = simple[content_type]
    return {fmt: option_cls(pipeline_options=options, backend_options=backend)}


# --- the conversion -----------------------------------------------------------------------------------


def _convert(
    original: bytes, resolved: Resolved, policy: SecurityPolicy, settings: StageSettings, route: Route | None
) -> Any:
    from docling.document_converter import DocumentConverter
    from docling_core.types.io import DocumentStream

    formats = format_options(resolved, policy, settings, route)
    converter = DocumentConverter(allowed_formats=list(formats), format_options=formats)
    source = DocumentStream(name=f"original{EXTENSIONS[resolved.content_type]}", stream=io.BytesIO(original))
    if route is not None:
        child.declare_sends_pages()  # from here on the job lives only while its lease does
    try:
        return converter.convert(source, raises_on_error=False, max_num_pages=policy.ceilings.pages)
    except child.StageFailure:
        raise
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - Docling's text never leaves the child
        raise child.StageFailure("recognition_failed") from None


def _value(item: Any) -> str:
    return str(getattr(item, "value", item) or "")


def _error_code(errors: list[Any]) -> str:
    """The fixed code of a conversion that produced nothing. Only the child reads the texts."""
    for error in errors:
        text = str(getattr(error, "error_message", "")).lower()
        category = _value(getattr(error, "category", ""))
        if "password" in text or "encrypt" in text:
            return "document_password"
        if category == "timeout" or "timeout" in text:
            return "timeout"
    for error in errors:
        text = str(getattr(error, "error_message", "")).lower()
        category = _value(getattr(error, "category", ""))
        if (
            "max_num_pages" in text
            or "pixel" in text
            or "image size" in text
            or category == "backend_failure"
        ):
            return "document_invalid"
    return "recognition_failed"


# --- the answer ---------------------------------------------------------------------------------------


def _text_pages(document: Any) -> set[int]:
    """The pages that hold text: an item with text, or a table with a cell with text."""
    found: set[int] = set()
    for item, _level in document.iterate_items():
        cells = getattr(getattr(item, "data", None), "table_cells", None) or []
        if getattr(item, "text", None) or any(str(c.text).strip() for c in cells):
            found.update(int(prov.page_no) for prov in getattr(item, "prov", None) or [])
    return found


def _pages(result: Any, document: Any, vlm: bool) -> list[Page]:
    numbers = sorted({int(n) for n in (getattr(document, "pages", None) or {})})
    with_text = _text_pages(document)
    responses: dict[int, Any] = {}
    for page in getattr(result, "pages", None) or []:
        responses[int(page.page_no)] = getattr(getattr(page, "predictions", None), "vlm_response", None)
    failed = {
        int(e.page_no): _value(getattr(e, "category", ""))
        for e in getattr(result, "errors", None) or []
        if getattr(e, "page_no", None) is not None
    }
    out: list[Page] = []
    for number in sorted(set(numbers) | set(responses) | set(failed)):
        out.append(
            _page(
                number, vlm, responses.get(number), number in responses, number in failed, number in with_text
            )
        )
    return out


def _page(number: int, vlm: bool, response: Any, seen: bool, errored: bool, has_text: bool) -> Page:
    if vlm and seen:
        if response is None:
            return Page(number, "model_error", PAGE_INFERENCE)
        outcome = _PAGE_OF_STOP.get(_value(getattr(response, "stop_reason", "")))
        if outcome is not None:
            return Page(number, *outcome)
        return Page(number, "ok") if has_text else Page(number, "skipped", PAGE_WITHOUT_TEXT)
    if errored:
        return Page(number, "failed", PAGE_FAILED)
    return Page(number, "ok") if has_text else Page(number, "skipped", PAGE_WITHOUT_TEXT)


def _seen(result: Any) -> set[int]:
    return {int(p.page_no) for p in getattr(result, "pages", None) or []}


def _answered(result: Any) -> tuple[int, int]:
    """(requests sent, requests answered in full). Each page of the vlm pipeline is one request, so the
    count of sent is every page that entered it; an answer that stopped for another reason than its own end
    (an error, the token limit, a repetition, a filter) or that never came is not answered in full."""
    pages = list(getattr(result, "pages", None) or [])
    answered = 0
    for page in pages:
        response = getattr(getattr(page, "predictions", None), "vlm_response", None)
        if response is not None and _value(getattr(response, "stop_reason", "")) in _COMPLETE:
            answered += 1
    return len(pages), answered


def _recoveries(result: Any) -> list[dict[str, Any]]:
    """Pages whose broken text layer was read by OCR. The earlier layer was unreadable, so it is no
    reference: both figures are null with the reason, never a guess and never a verified recovery."""
    return [
        {"page": int(page.page_no), "before": None, "after": None, "reason": NO_REFERENCE}
        for page in sorted(getattr(result, "pages", None) or [], key=lambda p: int(p.page_no))
        if getattr(page, "_broken_text_layer", False)
    ]


def _versions(resolved: Resolved) -> dict[str, str]:
    found = {str(k): str(v) for k, v in (resolved.recognition_input.get("versions") or {}).items() if v}
    found["kh-convert"] = __version__
    return dict(sorted(found.items()))


def native_bytes(document: Any) -> bytes:
    """The canonical JSON of a DoclingDocument: sorted keys, no spaces, UTF-8; the hub's ``canonical``."""
    value = json.loads(document.model_dump_json())
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _answer(result: Any, resolved: Resolved, policy: SecurityPolicy) -> tuple[dict[str, Any], list[Part]]:
    status = _value(getattr(result, "status", ""))
    errors = list(getattr(result, "errors", None) or [])
    document = getattr(result, "document", None)
    vlm = resolved.pipeline == "vlm"
    pages = _pages(result, document, vlm) if document is not None else []
    if status not in ("success", "partial_success") or document is None:
        # nothing usable: the code of the pages when every page that the model saw failed the same way
        sent = [p for p in pages if p.number in _seen(result)]
        if vlm and sent and all(p.code in (PAGE_INFERENCE, PAGE_TRUNCATED, PAGE_REPETITION) for p in sent):
            raise child.StageFailure(sent[0].code or "recognition_failed")
        raise child.StageFailure(_error_code(errors))
    data = native_bytes(document)
    sent, answered = _answered(result) if vlm else (0, 0)
    partial = status == "partial_success" or any(p.outcome not in ("ok", "skipped") for p in pages)
    diagnostics = [{"code": p.code, "page": p.number} for p in pages if p.code]
    out: dict[str, Any] = {
        "state": "partial" if partial else "succeeded",
        "pages": [p.as_dict() for p in pages],
        "diagnostics": diagnostics,
        "versions": _versions(resolved),
        "model_requests_sent": sent,
        "model_requests_answered": answered,
        "failure_code": None,
        "native_sha256": hashlib.sha256(data).hexdigest(),
        "models": [
            {"id": m["repo_id"], "revision": m["revision"]} for m in resolved.recognition_input["models"]
        ],
        "recoveries": _recoveries(result),
        "effective": resolved.effective,
    }
    if "route_model" in resolved.recognition_input:
        # the identity the requests of this run named, from the same policy the route was built from
        out["route_model"] = resolved.recognition_input["route_model"]
    return out, [Part("native", gzip.compress(data, compresslevel=6, mtime=0))]
