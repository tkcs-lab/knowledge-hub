"""Quality check of a converter answer (pure)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

PAGED_TYPES = ("application/pdf", "image/png", "image/jpeg", "image/tiff")
FAILURE_CATEGORIES = (
    "password_protected",
    "corrupt",
    "unsupported",
    "too_many_pages",
    "timeout_total",
)


class ConvertResult(Protocol):
    status: str
    errors: Any
    pages: Any
    stats: Any


@dataclass
class Quality:
    state: Literal["passed", "degraded", "failed"]
    reasons: list[str] = field(default_factory=list)
    metrics: dict[str, float | int] = field(default_factory=dict)


def _get(obj: Any, name: str, default: Any = 0) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def assess(resp: ConvertResult, content_type: str) -> Quality:
    pages, stats = resp.pages, resp.stats
    count = _get(pages, "count")
    without = len(_get(pages, "without_text", []) or [])
    ocr = len(_get(pages, "ocr", []) or [])
    chars = _get(stats, "chars")
    metrics: dict[str, float | int] = {
        "pages": count,
        "pages_without_text": without,
        "ocr_pages": ocr,
        "chars": chars,
        "tables": _get(stats, "tables"),
        "pictures": _get(stats, "pictures"),
        "seconds": _get(stats, "seconds"),
        "peak_rss_bytes": _get(stats, "peak_rss_bytes"),
    }
    paged = content_type in PAGED_TYPES
    categories = [_get(e, "category", "other") for e in (resp.errors or [])]

    if resp.status == "failure":
        reason = next((c for c in categories if c in FAILURE_CATEGORIES), "converter_error")
        return Quality("failed", [reason], metrics)
    if paged and count == 0:
        return Quality("failed", ["no_pages"], metrics)
    if chars == 0:
        return Quality("failed", ["empty_text"], metrics)

    reasons: list[str] = []
    if resp.status == "partial_success":
        reasons.append("partial")
        reasons.extend(c for c in dict.fromkeys(categories))
    if paged and count and without / count > 0.2:
        reasons.append("pages_without_text")
    if paged and count and chars / count < 50:
        reasons.append("little_text")
    if _get(stats, "table_errors") > 0:
        reasons.append("table_errors")
    return Quality("degraded" if reasons else "passed", reasons, metrics)
