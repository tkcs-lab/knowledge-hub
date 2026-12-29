"""The describe step of the converter (plan 130, 3.3, steps 2 to 5).

Functions over a document, its native chunks and the settings. docling, docling_core and PIL are never
imported at module level: the document and its images are used through the attributes named below, so tests
pass fakes.

Document: `iterate_items()` yielding `(item, level)`, `pages[page_no].size.width/height`,
`export_to_markdown()`.
Picture item: `label`, `self_ref`, `prov[0].page_no` and `.bbox` (l, t, r, b), `get_image(document)`,
`image`, `meta`.
Image: `size`, `resize((w, h))`, `save(buffer, format="PNG")`.
"""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import re
import time
import unicodedata
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from kh_convert.settings import MAX_IMAGE_SIDE, DescribeSettings
from kh_convert.tables import escape_tags

MARKER = "[AI-generated picture description, unverified]"
END_MARKER = "[end of AI description]"
MAX_ANSWER_CHARS = 2000
MAX_RESPONSE_BYTES = 1 << 20
MAX_CHUNKS = 5000
MAX_ITEMS = 200
MAX_FAILURES_IN_A_ROW = 2
GATE_CATEGORIES = frozenset(
    {"forbidden_destination", "unreachable", "timeout", "bad_response", "model_mismatch", "upstream_status"}
)

_SKIPPED = frozenset({"too_small", "no_image", "not_attempted", "budget"})
# control, zero-width, directional and bidirectional-formatting characters: the hub's own normalisation
# (processing/normalize.py) deletes them, so none may stay in an answer or a marker could be rebuilt there
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]")
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_HTML = re.compile(r"</?[A-Za-z!][^>]*>")
_TAG_OPEN = re.compile(r"<(?=/?[A-Za-z!])")
_HEADING = re.compile(r"(?m)^[ \t]*#{1,6}[ \t]*")
_MARKERS = re.compile(
    r"\[\s*AI\s*-\s*generated\s+picture\s+description\s*,\s*unverified\s*\]"
    r"|\[\s*end\s+of\s+AI\s+description\s*\]",
    re.IGNORECASE,
)
_SPACE = re.compile(r"\s+")


class GateError(Exception):
    """A request to the gate failed; `category` is one of the outcome categories."""

    def __init__(self, category: str) -> None:
        super().__init__(category)
        self.category = category


@dataclass(frozen=True)
class GateAnswer:
    text: str
    finish_reason: str
    prompt_tokens: int
    completion_tokens: int
    model: str


Gate = Callable[[bytes, float], GateAnswer]


def clean_answer(text: str) -> str:
    """One plain paragraph: no control characters, images, links, headings, HTML or markers; 2000 chars."""
    # Every step can rebuild what an earlier one removed (a link or marker taken out can join the halves of a
    # tag, a marker or a nested marker), so repeat until nothing changes. Replacements are never longer than
    # what they replace, so this ends, and the result holds no marker, tag, comment or hidden character.
    limit = 4 * MAX_ANSWER_CHARS  # bound the work: the repeat below is slow on long nested input
    # format characters (soft hyphen, word joiner, ...) are deleted and compatibility forms (fullwidth
    # brackets) folded, so a look-alike of a marker becomes the marker and is removed below
    text = unicodedata.normalize("NFKC", "".join(c for c in text[:limit] if unicodedata.category(c) != "Cf"))
    text = text[:limit]
    while True:
        before = text
        text = _CONTROL.sub(" ", text)
        text = _COMMENT.sub(" ", text)
        text = _HTML.sub(" ", text)
        text = _TAG_OPEN.sub(" ", text)
        text = _IMAGE.sub(r"\1", text)
        text = _LINK.sub(r"\1", text)
        text = _HEADING.sub("", text)
        text = _SPACE.sub(" ", text).strip()
        text = _MARKERS.sub(" ", text)
        if text == before:
            break
    # no bracket is left, so nothing in the answer can look like a marker (escaped or homoglyph too)
    return text[:MAX_ANSWER_CHARS].replace("[", "(").replace("]", ")").rstrip()


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def gate_client(settings: DescribeSettings) -> Gate:
    """A callable sending one PNG to `<url>/v1/describe` with http.client: no redirect, no proxy, one attempt.

    The second argument is the total deadline in seconds for the whole exchange.
    """
    parts = urllib.parse.urlsplit(settings.url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise GateError("unreachable")
    path = parts.path.rstrip("/") + "/v1/describe"
    headers = {
        "Authorization": "Bearer " + settings.token.decode("utf-8", "replace"),
        "Content-Type": "image/png",
    }

    def call(png: bytes, deadline_seconds: float) -> GateAnswer:
        end = time.monotonic() + deadline_seconds

        def left() -> float:
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise GateError("timeout")
            return remaining

        base = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection

        class Held(base):  # type: ignore[valid-type, misc]
            hold = True

            def close(self) -> None:
                # getresponse() closes the connection of a "Connection: close" answer before its body is
                # read; keep the socket open until the exchange is done so its timeout can still be set.
                if not self.hold:
                    super().close()

        conn = Held(parts.hostname, parts.port, timeout=left())
        try:
            conn.request("POST", path, body=png, headers=headers)
            kept = conn.sock  # our own reference: getresponse() sets conn.sock to None
            kept.settimeout(left())  # type: ignore[union-attr]
            response = conn.getresponse()
            body = bytearray()
            while len(body) <= MAX_RESPONSE_BYTES:
                kept.settimeout(left())  # type: ignore[union-attr]
                chunk = response.read1(65536)
                if not chunk:
                    break
                body += chunk
            status = response.status
        except GateError:
            raise
        except TimeoutError as exc:
            raise GateError("timeout") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise GateError("unreachable") from exc
        finally:
            conn.hold = False
            conn.close()
        if len(body) > MAX_RESPONSE_BYTES:
            raise GateError("bad_response")
        return _parse_answer(status, bytes(body))

    return call


def _parse_answer(status: int, body: bytes) -> GateAnswer:
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if status == 502:
        category = data.get("error") if isinstance(data, dict) else None
        raise GateError(category if category in GATE_CATEGORIES else "bad_response")
    if status != 200:
        raise GateError(
            "upstream_status"
        )  # 3xx is never followed; 401, 413, 415, 429 are not an answer either
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("text"), str)
        or not isinstance(data.get("model"), str)
    ):
        raise GateError("bad_response")
    finish = data.get("finish_reason")
    return GateAnswer(
        text=data["text"],
        finish_reason=finish if isinstance(finish, str) else "",
        prompt_tokens=_int(data.get("prompt_tokens")),
        completion_tokens=_int(data.get("completion_tokens")),
        model=data["model"],
    )


def to_png(image: Any, max_side: int = MAX_IMAGE_SIDE) -> bytes:
    """PNG bytes of the image, scaled down so that the longest side is at most `max_side`."""
    width, height = image.size
    longest = max(width, height)
    if longest > max_side:
        factor = max_side / longest
        image = image.resize((max(1, round(width * factor)), max(1, round(height * factor))))
    if getattr(image, "mode", "RGB") not in ("1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"):
        image = image.convert("RGB")  # CMYK and the like cannot be saved as PNG
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@dataclass
class Picture:
    item: Any
    ref: str
    page: int | None
    box: tuple[float, float, float, float] | None
    headings: list[str]  # the heading trail the native chunks around the picture carry
    fraction: float | None  # share of the page area, None when unknown


def _label(item: Any) -> str:
    label = getattr(item, "label", None)
    return str(getattr(label, "value", label) or "")


def collect_pictures(document: Any) -> list[Picture]:
    """Pictures in document order with heading trail, page, box and share of the page."""
    pictures: list[Picture] = []
    by_level: dict[int, str] = {}  # as the native chunker: a title is level 0, a header its own level
    for item, _level in document.iterate_items():
        label = _label(item)
        if label in ("title", "section_header"):
            text = str(getattr(item, "text", "") or "").strip()
            if text:
                level = 0 if label == "title" else int(getattr(item, "level", 1) or 1)
                by_level[level] = text
                for deeper in [k for k in by_level if k > level]:
                    del by_level[deeper]
        elif label == "picture":
            page: int | None = None
            box = None
            fraction = None
            prov = (getattr(item, "prov", None) or [None])[0]
            if prov is not None:
                page = int(prov.page_no)
                bbox = prov.bbox
                box = (float(bbox.l), float(bbox.t), float(bbox.r), float(bbox.b))
                size = getattr(document.pages.get(page), "size", None) if hasattr(document, "pages") else None
                if size is not None and size.width > 0 and size.height > 0:
                    fraction = abs((box[2] - box[0]) * (box[1] - box[3])) / (size.width * size.height)
            trail = [by_level[k] for k in sorted(by_level)]
            pictures.append(Picture(item, str(getattr(item, "self_ref", "")), page, box, trail, fraction))
    return pictures


@dataclass
class _Outcome:
    ref: str
    image_sha256: str | None = None
    page: int | None = None
    outcome: str = ""
    seconds: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    text: str = ""


@dataclass
class DescribeResult:
    chunks: list[dict[str, Any]]
    markdown: str | None  # None: nothing was described, the native markdown stands
    enrichment: dict[str, Any]


def _accept(answer: GateAnswer) -> tuple[str, str]:
    """(outcome, cleaned text): described, truncated or empty."""
    if answer.finish_reason != "stop":
        return "truncated", ""
    text = clean_answer(answer.text)
    if not text:
        return "empty", ""
    return "described", text


def _set_description(item: Any, text: str) -> None:
    from docling_core.types.doc.document import DescriptionMetaField, PictureMeta  # lazy: needs the image

    meta = getattr(item, "meta", None) or PictureMeta()
    meta.description = DescriptionMetaField(text=text, created_by="kh-convert")
    item.meta = meta


def _ai_chunk(pic: Picture, text: str) -> dict[str, Any]:
    marked = escape_tags(f"{MARKER} {text}")
    headings = [escape_tags(h) for h in pic.headings]
    boxes = [[pic.page, *pic.box]] if pic.page is not None and pic.box is not None else []
    return {
        "text": marked,
        "embed_text": "\n".join([*headings, marked]),
        "headings": headings,
        "page_from": pic.page,
        "page_to": pic.page,
        "table": None,
        "boxes": boxes,
        "ai": True,
    }


def describe_document(
    document: Any,
    native_chunks: list[dict[str, Any]],
    settings: DescribeSettings,
    *,
    gate: Gate | None = None,
    clock: Callable[[], float] = time.monotonic,
    set_description: Callable[[Any, str], None] = _set_description,
    export: Callable[[Any], str] = lambda document: document.export_to_markdown(),
) -> DescribeResult:
    """Steps 2 to 5 of 3.3. Native chunks are returned unchanged; AI chunks are appended after them."""
    call = gate or gate_client(settings)
    started = clock()
    pictures = collect_pictures(document)
    outcomes: list[_Outcome] = []
    results: dict[str, _Outcome] = {}  # per distinct image: the outcome of its one request
    requests = tokens = in_a_row = 0
    answered_model: str | None = None
    stopped = False

    for pic in pictures:
        out = _Outcome(ref=pic.ref, page=pic.page)
        outcomes.append(out)
        if pic.fraction is not None and pic.fraction < settings.min_area:
            out.outcome = "too_small"
            continue
        # Rendering is the slow step: once stopped or out of time no picture is rendered, so the loop ends
        # within max_seconds. A picture over the count or token budget is still rendered, because a repeat
        # of an answered picture costs no request.
        if stopped:
            out.outcome = "not_attempted"
            continue
        if settings.max_seconds - (clock() - started) <= 0:
            out.outcome = "budget"
            continue
        try:
            image = pic.item.get_image(document)
            png = to_png(image) if image is not None else None
        except Exception:  # an unreadable or unsupported image is no image
            png = None
        if png is None:
            out.outcome = "no_image"
            continue
        out.image_sha256 = hashlib.sha256(png).hexdigest()
        known = results.get(out.image_sha256)
        if known is not None:  # one request per distinct image, one chunk per occurrence
            out.outcome, out.text = known.outcome, known.text
            continue
        remaining = settings.max_seconds - (clock() - started)  # rendering took time
        if requests >= settings.max_pictures or remaining <= 0 or tokens >= settings.max_total_tokens:
            out.outcome = "budget"
            continue
        began = clock()
        requests += 1
        try:
            answer = call(png, min(float(settings.timeout_seconds), remaining))
        except GateError as exc:
            out.outcome = exc.category
        else:
            answered_model = answer.model
            out.prompt_tokens, out.completion_tokens = answer.prompt_tokens, answer.completion_tokens
            tokens += answer.prompt_tokens + answer.completion_tokens
            out.outcome, out.text = _accept(answer)
        out.seconds = round(max(0.0, clock() - began), 3)
        results[out.image_sha256] = out
        if out.outcome == "described":
            in_a_row = 0
        else:
            in_a_row += 1
            stopped = in_a_row >= MAX_FAILURES_IN_A_ROW

    ai_chunks: list[dict[str, Any]] = []
    for pic, out in zip(pictures, outcomes, strict=True):
        if out.outcome == "described":
            ai_chunks.append(_ai_chunk(pic, out.text))
            set_description(pic.item, f"{MARKER} {out.text} {END_MARKER}")
    for pic in pictures:
        if getattr(pic.item, "image", None) is not None:
            pic.item.image = None  # image data is never stored with the document
    markdown = export(document) if ai_chunks else None
    return DescribeResult(
        chunks=[*native_chunks, *ai_chunks[: max(0, MAX_CHUNKS - len(native_chunks))]],
        markdown=markdown,
        enrichment=_enrichment(outcomes, settings, answered_model),
    )


def _enrichment(outcomes: list[_Outcome], settings: DescribeSettings, model: str | None) -> dict[str, Any]:
    described = sum(o.outcome == "described" for o in outcomes)
    skipped = sum(o.outcome in _SKIPPED for o in outcomes)
    failed = len(outcomes) - described - skipped
    if failed:
        status = "failed"
    elif any(o.outcome == "budget" for o in outcomes):
        status = "limited"
    elif not outcomes:
        status = "none"
    else:
        status = "complete"
    indexes = list(range(len(outcomes)))
    if len(indexes) > MAX_ITEMS:  # only skipped ones are dropped, never described ones
        firm = [i for i in indexes if outcomes[i].outcome not in _SKIPPED]
        rest = [i for i in indexes if outcomes[i].outcome in _SKIPPED]
        indexes = sorted((firm + rest)[:MAX_ITEMS])
    kept = [outcomes[i] for i in indexes]
    return {
        "status": status,
        "pictures": len(outcomes),
        "described": described,
        "skipped": skipped,
        "failed": failed,
        "model": model,
        "model_revision": settings.model_revision,
        "prompt_sha256": settings.prompt_sha256,
        "items": [
            {
                "ref": o.ref,
                "image_sha256": o.image_sha256,
                "page": o.page,
                "outcome": o.outcome,
                "seconds": o.seconds,
                "prompt_tokens": o.prompt_tokens,
                "completion_tokens": o.completion_tokens,
            }
            for o in kept
        ],
    }


def failed_enrichment(settings: DescribeSettings, pictures: int = 0) -> dict[str, Any]:
    """The enrichment of a native answer whose describe step was cut short by the parent (3.3, step 1)."""
    return {
        "status": "failed",
        "pictures": pictures,
        "described": 0,
        "skipped": 0,
        "failed": max(pictures, 1),
        "model": None,
        "model_revision": settings.model_revision,
        "prompt_sha256": settings.prompt_sha256,
        "items": [],
    }
